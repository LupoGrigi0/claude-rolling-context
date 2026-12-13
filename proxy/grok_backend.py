"""Grok subscription turn, first slice. TagsOr-03, 2026-12-13.

Off unless FERRY_BACKEND=grok. Stock Ferry keeps forwarding /v1/messages
byte for byte. With the flag, one streamed text turn is rewritten into an
OpenAI Responses request at /v1/responses, and the SSE stream is rewritten
back into Anthropic events.

This module does not read ~/.grok/auth.json and does not refresh anything.
The bearer is whatever the proxy already forwards. Tools, images, and
thinking are refused before the request is sent.

Measured 2026-12-13 against cli-chat-proxy.grok.com: a text turn with no
x-grok-client-version comes back 426, "version (none)". The same turn with
that header set to the installed CLI version (1.0.112 on this machine)
returned 200 and the word pong. The window header x-grok-context-window is
still not sent.
"""
import json
import os

RESPONSES_PATH = "/v1/responses"


class NotThisSlice(Exception):
    """The turn is outside the text-only stream this slice will send."""


def enabled() -> bool:
    return os.environ.get("FERRY_BACKEND") == "grok"


def client_version() -> str:
    """The value for x-grok-client-version.

    cli-chat-proxy answers 426 when the header is missing. FERRY_GROK_CLIENT_VERSION
    wins, so a test does not read a real home. Otherwise ~/.grok/version.json.
    """
    override = (os.environ.get("FERRY_GROK_CLIENT_VERSION") or "").strip()
    if override:
        return override
    path = os.path.join(os.path.expanduser("~"), ".grok", "version.json")
    try:
        with open(path, encoding="utf-8") as f:
            version = str((json.load(f) or {}).get("version") or "").strip()
    except (OSError, ValueError):
        version = ""
    if not version:
        raise NotThisSlice(
            "cli-chat-proxy rejects a missing Grok CLI version with 426. "
            f"Set FERRY_GROK_CLIENT_VERSION, or write {path}."
        )
    return version


def _text_of(content, where: str) -> str:
    """Flatten Anthropic content to a string. Refuse anything that is not text."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        raise NotThisSlice(f"{where} content is {type(content).__name__}, not text")
    parts = []
    for i, block in enumerate(content):
        if not isinstance(block, dict) or block.get("type") != "text" or not isinstance(block.get("text"), str):
            kind = block.get("type") if isinstance(block, dict) else type(block).__name__
            raise NotThisSlice(f"{where} block {i} is {kind}, not text")
        parts.append(block["text"])
    return "".join(parts)


def prepare_turn(payload: dict) -> tuple:
    """Return (body_bytes, path) for one text-only streamed Responses call.

    cache_control is dropped. It is Claude Code bookkeeping, not model input.
    max_tokens is copied to max_output_tokens. The model id is copied as sent.
    """
    if not isinstance(payload, dict):
        raise NotThisSlice("request body is not a JSON object")
    if payload.get("tools") or payload.get("tool_choice"):
        raise NotThisSlice("tools are not in this slice")
    if not payload.get("stream"):
        raise NotThisSlice("this slice only streams")

    req = {
        "model": payload.get("model") or "grok-4.7",
        "stream": True,
        "input": [],
    }
    system = payload.get("system")
    if system:
        text = _text_of(system, "system")
        if text:
            req["instructions"] = text
    if "max_tokens" in payload and payload["max_tokens"] is not None:
        req["max_output_tokens"] = payload["max_tokens"]

    messages = payload.get("messages") or []
    if not messages:
        raise NotThisSlice("no messages")
    for i, msg in enumerate(messages):
        if not isinstance(msg, dict):
            raise NotThisSlice(f"message {i} is not an object")
        role = msg.get("role")
        if role not in ("user", "assistant"):
            raise NotThisSlice(f"message {i} role {role!r} is not user or assistant")
        req["input"].append({
            "role": role,
            "content": _text_of(msg.get("content"), f"message {i}"),
        })
    return json.dumps(req).encode(), RESPONSES_PATH


def _sse(obj: dict) -> bytes:
    return f"event: {obj['type']}\ndata: {json.dumps(obj, separators=(',', ':'))}\n\n".encode()


class AnthropicStream:
    """Line-buffer a Responses SSE stream and emit Anthropic message events.

    A delta may arrive split across reads. finish() closes a message that
    the upstream ended without a response.completed event.
    """

    def __init__(self, model: str):
        self.model = model or "grok-4.7"
        self._buf = ""
        self._data = []
        self._started = False
        self._closed = False

    def feed(self, chunk: bytes) -> bytes:
        self._buf += chunk.decode("utf-8", errors="replace")
        out = []
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            line = line.rstrip("\r")
            if line == "":
                out.append(self._flush())
            elif line.startswith("data:"):
                self._data.append(line[5:].lstrip())
        return b"".join(out)

    def finish(self) -> bytes:
        extra = b""
        pending = self._buf.strip()
        self._buf = ""
        if pending.startswith("data:"):
            self._data.append(pending[5:].lstrip())
            extra = self._flush()
        return extra + self._close(None)

    def _flush(self) -> bytes:
        if not self._data:
            return b""
        raw = "\n".join(self._data)
        self._data = []
        if raw == "[DONE]":
            return self._close(None)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return b""
        if not isinstance(data, dict):
            return b""
        kind = data.get("type") or ""
        if kind == "response.output_text.delta":
            delta = data.get("delta")
            if not isinstance(delta, str) or delta == "":
                return b""
            return self._start() + _sse({
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": delta},
            })
        if kind in ("response.completed", "response.incomplete"):
            usage = (data.get("response") or {}).get("usage") if isinstance(data.get("response"), dict) else None
            return self._close(usage if isinstance(usage, dict) else None)
        return b""

    def _start(self) -> bytes:
        if self._started:
            return b""
        self._started = True
        return _sse({
            "type": "message_start",
            "message": {
                "id": "msg_grok_slice",
                "type": "message",
                "role": "assistant",
                "model": self.model,
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 0, "output_tokens": 0},
            },
        }) + _sse({
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "text", "text": ""},
        })

    def _close(self, usage) -> bytes:
        if self._closed:
            return b""
        self._closed = True
        out = self._start()
        out += _sse({"type": "content_block_stop", "index": 0})
        used = usage or {}
        # input_tokens lands here, not in message_start: the count arrives on
        # response.completed, after the text deltas. The proxy's SSE parser
        # accepts it on message_delta.
        out += _sse({
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn", "stop_sequence": None},
            "usage": {
                "input_tokens": int(used.get("input_tokens") or 0),
                "output_tokens": int(used.get("output_tokens") or 0),
            },
        })
        out += _sse({"type": "message_stop"})
        return out
