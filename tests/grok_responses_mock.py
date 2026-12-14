"""Responses-only stand-in. Records every POST. Speaks /v1/responses and
rejects /v1/messages, which is what stock Ferry sends.

  python tests/grok_responses_mock.py <port> <logfile>
"""
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

PORT = int(sys.argv[1])
LOG = sys.argv[2]


def note(detail):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(detail) + "\n")


def _events(events):
    return [f"data: {json.dumps(ev)}\n\n".encode() for ev in events]


def text_sse(text):
    return _events([
        {"type": "response.output_text.delta", "delta": text},
        {"type": "response.completed", "response": {
            "status": "completed",
            "usage": {"input_tokens": 12, "output_tokens": 3},
        }},
    ])


def tool_sse():
    """The shape measured from cli-chat-proxy on 2026-12-13, reasoning omitted."""
    return _events([
        {"type": "response.output_item.added", "output_index": 1, "item_id": "fc_mock",
         "item": {"type": "function_call", "id": "fc_mock", "call_id": "call-mock-1",
                  "name": "ping", "arguments": ""}},
        {"type": "response.function_call_arguments.delta", "item_id": "fc_mock",
         "output_index": 1, "delta": "{\"n\":1}"},
        {"type": "response.function_call_arguments.done", "item_id": "fc_mock",
         "output_index": 1, "name": "ping", "arguments": "{\"n\":1}"},
        {"type": "response.completed", "response": {
            "status": "completed",
            "usage": {"input_tokens": 20, "output_tokens": 8},
        }},
    ])


def choose_sse(payload):
    items = payload.get("input") or []
    if any(isinstance(it, dict) and it.get("type") == "function_call_output" for it in items):
        return text_sse("used the tool")
    if payload.get("tools"):
        return tool_sse()
    return text_sse("hello from grok")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(n)
        try:
            payload = json.loads(raw)
        except Exception:
            payload = None
        note({
            "path": self.path.split("?", 1)[0],
            "authorization": self.headers.get("authorization"),
            "x-grok-client-version": self.headers.get("x-grok-client-version"),
            "body": payload,
        })
        path = self.path.split("?", 1)[0]
        if path == "/v1/responses" and not (payload or {}).get("stream"):
            body = json.dumps({
                "id": "resp_mock",
                "status": "completed",
                "output": [{
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "pong"}],
                }],
                "usage": {"input_tokens": 12, "output_tokens": 1},
            }).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path != "/v1/responses":
            body = json.dumps({
                "error": "responses-only mock",
                "path": path,
            }).encode()
            self.send_response(404)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        chunks = choose_sse(payload or {})
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        for chunk in chunks:
            self.wfile.write(chunk)
            self.wfile.flush()


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
