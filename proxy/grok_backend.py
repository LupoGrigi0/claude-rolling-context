"""Grok subscription turn. TagsOr-03, 2026-12-13.

Off unless FERRY_BACKEND=grok. Stock Ferry keeps forwarding /v1/messages
byte for byte. With the flag, a streamed turn is rewritten into an OpenAI
Responses request at /v1/responses, and the SSE stream is rewritten back
into Anthropic events.

When the flag is on, the client's Authorization is dropped and replaced
with the access token from FERRY_GROK_AUTH_FILE, or ~/.grok/auth.json.
The file is read only. An expired token is refused. This slice does not
refresh. Images and thinking blocks are refused before the request is
sent. Reasoning events from the upstream are ignored.

Measured against cli-chat-proxy.grok.com:
  * no x-grok-client-version -> 426, version "(none)". Header 1.0.112 -> 200.
  * a forced tool call arrives as response.output_item.added (function_call,
    call_id, name, empty arguments) then response.function_call_arguments.delta
    and .done. A follow-up input of function_call + function_call_output is
    accepted and answered with response.output_text.delta.
The window header x-grok-context-window is still not sent.
"""
import json
import os
from datetime import datetime, timezone

RESPONSES_PATH = "/v1/responses"


class NotThisSlice(Exception):
    """The turn uses a block this translator will not send."""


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


def auth_path() -> str:
    override = (os.environ.get("FERRY_GROK_AUTH_FILE") or "").strip()
    if override:
        return override
    return os.path.join(os.path.expanduser("~"), ".grok", "auth.json")


def _parse_expiry(value):
    """A timezone-aware datetime, or None if the field is absent or unreadable.

    Unreadable is not expired. The caller refuses only a time it could parse
    that is already past.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    if "." in text:
        head, tail = text.split(".", 1)
        frac = []
        rest = ""
        for i, ch in enumerate(tail):
            if ch.isdigit():
                frac.append(ch)
            else:
                rest = tail[i:]
                break
        text = head + "." + ("".join(frac) + "000000")[:6] + rest
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _auth_records(data) -> list:
    if not isinstance(data, dict):
        return []
    if isinstance(data.get("key"), str):
        return [data]
    return [value for value in data.values()
            if isinstance(value, dict) and isinstance(value.get("key"), str)]


def access_token() -> str:
    """The Grok access token. Never the refresh token. Never logged by us.

    Raises NotThisSlice when the file is missing, empty, or the only token
    in it is already expired. Does not write the file and does not refresh.
    """
    path = auth_path()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        raise NotThisSlice(f"cannot read Grok auth file {path}: {exc.__class__.__name__}")
    now = datetime.now(timezone.utc)
    saw_expired = False
    for record in _auth_records(data):
        token = record["key"].strip()
        if not token:
            continue
        expires = _parse_expiry(record.get("expires_at"))
        if expires is not None and expires <= now:
            saw_expired = True
            continue
        return token
    if saw_expired:
        raise NotThisSlice(
            f"Grok access token in {path} is expired. This slice does not refresh."
        )
    raise NotThisSlice(f"Grok auth file {path} has no access token")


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


def _as_json(value) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value if value is not None else {}, separators=(",", ":"))


def _tool_choice(choice):
    if choice is None:
        return None
    if choice in ("auto", "none"):
        return choice
    if choice == "any":
        return "required"
    if isinstance(choice, dict):
        kind = choice.get("type")
        if kind == "auto":
            return "auto"
        if kind == "any":
            return "required"
        if kind == "none":
            return "none"
        if kind == "tool" and choice.get("name"):
            return {"type": "function", "name": choice["name"]}
    raise NotThisSlice(f"tool_choice {choice!r} is not in this slice")


def _tools(tools) -> list:
    out = []
    for i, tool in enumerate(tools or []):
        if not isinstance(tool, dict) or not tool.get("name"):
            raise NotThisSlice(f"tool {i} has no name")
        item = {
            "type": "function",
            "name": tool["name"],
            "parameters": tool.get("input_schema") or {"type": "object", "properties": {}},
        }
        if tool.get("description"):
            item["description"] = tool["description"]
        out.append(item)
    return out


def _message_items(msg: dict, index: int) -> list:
    role = msg.get("role")
    if role not in ("user", "assistant"):
        raise NotThisSlice(f"message {index} role {role!r} is not user or assistant")
    content = msg.get("content")
    if isinstance(content, str) or content is None:
        return [{"role": role, "content": content or ""}]
    if not isinstance(content, list):
        raise NotThisSlice(f"message {index} content is {type(content).__name__}")
    items = []
    text = []

    def flush():
        if text:
            items.append({"role": role, "content": "".join(text)})
            text.clear()

    for bi, block in enumerate(content):
        if not isinstance(block, dict):
            raise NotThisSlice(f"message {index} block {bi} is not an object")
        kind = block.get("type")
        where = f"message {index} block {bi}"
        if kind == "text":
            if not isinstance(block.get("text"), str):
                raise NotThisSlice(f"{where} text is not a string")
            text.append(block["text"])
        elif kind == "tool_use":
            if role != "assistant":
                raise NotThisSlice(f"{where} tool_use is on a {role} message")
            if not block.get("id"):
                raise NotThisSlice(f"{where} tool_use has no id")
            flush()
            items.append({
                "type": "function_call",
                "call_id": block["id"],
                "name": block.get("name") or "",
                "arguments": _as_json(block.get("input")),
            })
        elif kind == "tool_result":
            if role != "user":
                raise NotThisSlice(f"{where} tool_result is on a {role} message")
            if not block.get("tool_use_id"):
                raise NotThisSlice(f"{where} tool_result has no tool_use_id")
            flush()
            result = block.get("content")
            if result is None:
                output = ""
            elif isinstance(result, str):
                output = result
            else:
                output = _text_of(result, where)
            if block.get("is_error"):
                output = "Error: " + output
            items.append({
                "type": "function_call_output",
                "call_id": block["tool_use_id"],
                "output": output,
            })
        else:
            raise NotThisSlice(f"{where} is {kind}, not text, tool_use, or tool_result")
    flush()
    return items


def prepare_turn(payload: dict) -> tuple:
    """Return (body_bytes, path) for one streamed Responses call.

    cache_control is dropped. It is Claude Code bookkeeping, not model input.
    max_tokens is copied to max_output_tokens. The model id is copied as sent.
    """
    if not isinstance(payload, dict):
        raise NotThisSlice("request body is not a JSON object")

    req = {
        "model": payload.get("model") or "grok-4.7",
        "stream": bool(payload.get("stream")),
        "input": [],
    }
    # Claude Code puts some instructions in the messages array as
    # role "system" (message 1 on the first real turn). The Responses
    # API takes those as instructions, not as a chat turn.
    instructions = []
    system = payload.get("system")
    if system:
        text = _text_of(system, "system")
        if text:
            instructions.append(text)
    if "max_tokens" in payload and payload["max_tokens"] is not None:
        req["max_output_tokens"] = payload["max_tokens"]
    tools = _tools(payload.get("tools") or [])
    if tools:
        req["tools"] = tools
    choice = _tool_choice(payload.get("tool_choice"))
    if choice is not None:
        req["tool_choice"] = choice

    messages = payload.get("messages") or []
    if not messages:
        raise NotThisSlice("no messages")
    for i, msg in enumerate(messages):
        if not isinstance(msg, dict):
            raise NotThisSlice(f"message {i} is not an object")
        if msg.get("role") == "system":
            text = _text_of(msg.get("content"), f"message {i}")
            if text:
                instructions.append(text)
            continue
        req["input"].extend(_message_items(msg, i))
    if instructions:
        req["instructions"] = "\n\n".join(instructions)
    if not req["input"]:
        raise NotThisSlice("no messages")
    return json.dumps(req).encode(), RESPONSES_PATH


def responses_to_anthropic(data: dict, model: str) -> dict:
    """One completed Responses object, as an Anthropic message.

    Claude Code's /model probe is a non-streaming /v1/messages call. Reasoning
    items are dropped, same as on the stream.
    """
    if not isinstance(data, dict):
        raise NotThisSlice("upstream body is not a JSON object")
    content = []
    saw_tool = False
    for item in data.get("output") or []:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "message":
            for part in item.get("content") or []:
                if not isinstance(part, dict):
                    continue
                if part.get("type") in ("output_text", "text") and isinstance(part.get("text"), str):
                    content.append({"type": "text", "text": part["text"]})
        elif kind == "function_call":
            saw_tool = True
            raw_args = item.get("arguments")
            if isinstance(raw_args, dict):
                parsed = raw_args
            elif isinstance(raw_args, str) and raw_args:
                try:
                    parsed = json.loads(raw_args)
                except json.JSONDecodeError:
                    parsed = {}
            else:
                parsed = {}
            content.append({
                "type": "tool_use",
                "id": item.get("call_id") or item.get("id") or "tool",
                "name": item.get("name") or "",
                "input": parsed if isinstance(parsed, dict) else {},
            })
    if not content:
        content = [{"type": "text", "text": ""}]
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    return {
        "id": "msg_grok_slice",
        "type": "message",
        "role": "assistant",
        "model": model or "grok-4.7",
        "content": content,
        "stop_reason": "tool_use" if saw_tool else "end_turn",
        "stop_sequence": None,
        "usage": {
            "input_tokens": int(usage.get("input_tokens") or 0),
            "output_tokens": int(usage.get("output_tokens") or 0),
        },
    }


def _sse(obj: dict) -> bytes:
    return f"event: {obj['type']}\ndata: {json.dumps(obj, separators=(',', ':'))}\n\n".encode()


class AnthropicStream:
    """Line-buffer a Responses SSE stream and emit Anthropic message events.

    A delta may arrive split across reads. finish() closes a message that
    the upstream ended without a response.completed event. Text and tool
    calls are separate content blocks. Reasoning events are dropped.
    Argument deltas are forwarded once; the matching .done event is used
    only when no delta arrived for that call.
    """

    def __init__(self, model: str):
        self.model = model or "grok-4.7"
        self._buf = ""
        self._data = []
        self._started = False
        self._closed = False
        self._block = None
        self._index = -1
        self._saw_tool = False
        self._tools = {}
        self._tool_bytes = {}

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
            return self._open_text() + _sse({
                "type": "content_block_delta",
                "index": self._block["index"],
                "delta": {"type": "text_delta", "text": delta},
            })
        if kind == "response.output_item.added":
            return self._on_tool_added(data)
        if kind == "response.function_call_arguments.delta":
            return self._on_tool_delta(data)
        if kind == "response.function_call_arguments.done":
            return self._on_tool_done(data)
        if kind in ("response.completed", "response.incomplete"):
            usage = (data.get("response") or {}).get("usage") if isinstance(data.get("response"), dict) else None
            return self._close(usage if isinstance(usage, dict) else None)
        return b""

    def _message_start(self) -> bytes:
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
        })

    def _close_block(self) -> bytes:
        if not self._block:
            return b""
        index = self._block["index"]
        self._block = None
        return _sse({"type": "content_block_stop", "index": index})

    def _open_text(self) -> bytes:
        if self._block and self._block["kind"] == "text":
            return b""
        out = self._close_block()
        self._index += 1
        self._block = {"kind": "text", "index": self._index}
        return out + self._message_start() + _sse({
            "type": "content_block_start",
            "index": self._index,
            "content_block": {"type": "text", "text": ""},
        })

    def _open_tool(self, item_id, call_id, name) -> bytes:
        if item_id in self._tools:
            return b""
        out = self._close_block()
        self._index += 1
        self._saw_tool = True
        self._tools[item_id] = self._index
        self._block = {"kind": "tool", "index": self._index, "item_id": item_id}
        return out + self._message_start() + _sse({
            "type": "content_block_start",
            "index": self._index,
            "content_block": {
                "type": "tool_use",
                "id": call_id or item_id,
                "name": name or "",
                "input": {},
            },
        })

    def _on_tool_added(self, data) -> bytes:
        item = data.get("item") if isinstance(data.get("item"), dict) else {}
        if item.get("type") != "function_call":
            return b""
        item_id = data.get("item_id") or item.get("id") or item.get("call_id")
        return self._open_tool(item_id, item.get("call_id") or item_id, item.get("name") or "")

    def _json_delta(self, item_id, partial) -> bytes:
        index = self._tools[item_id]
        self._tool_bytes[item_id] = self._tool_bytes.get(item_id, 0) + len(partial)
        return _sse({
            "type": "content_block_delta",
            "index": index,
            "delta": {"type": "input_json_delta", "partial_json": partial},
        })

    def _on_tool_delta(self, data) -> bytes:
        partial = data.get("delta")
        if not isinstance(partial, str) or partial == "":
            return b""
        item_id = data.get("item_id") or data.get("output_index")
        out = self._open_tool(item_id, data.get("call_id") or item_id, data.get("name") or "")
        return out + self._json_delta(item_id, partial)

    def _on_tool_done(self, data) -> bytes:
        item_id = data.get("item_id") or data.get("output_index")
        if self._tool_bytes.get(item_id, 0) > 0:
            return b""
        arguments = data.get("arguments")
        if not isinstance(arguments, str) or arguments == "":
            return b""
        out = self._open_tool(item_id, data.get("call_id") or item_id, data.get("name") or "")
        return out + self._json_delta(item_id, arguments)

    def _close(self, usage) -> bytes:
        if self._closed:
            return b""
        self._closed = True
        out = self._close_block()
        out += self._message_start()
        if self._index < 0:
            out += self._open_text()
            out += self._close_block()
        used = usage or {}
        # input_tokens lands here, not in message_start: the count arrives on
        # response.completed, after the text deltas. The proxy's SSE parser
        # accepts it on message_delta.
        out += _sse({
            "type": "message_delta",
            "delta": {
                "stop_reason": "tool_use" if self._saw_tool else "end_turn",
                "stop_sequence": None,
            },
            "usage": {
                "input_tokens": int(used.get("input_tokens") or 0),
                "output_tokens": int(used.get("output_tokens") or 0),
            },
        })
        out += _sse({"type": "message_stop"})
        return out
