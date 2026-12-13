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


def responses_sse():
    events = [
        {"type": "response.output_text.delta", "delta": "hello "},
        {"type": "response.output_text.delta", "delta": "from grok"},
        {"type": "response.completed", "response": {
            "status": "completed",
            "usage": {"input_tokens": 12, "output_tokens": 3},
        }},
    ]
    chunks = []
    for ev in events:
        chunks.append(f"data: {json.dumps(ev)}\n\n".encode())
    return chunks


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
        chunks = responses_sse()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        for chunk in chunks:
            self.wfile.write(chunk)
            self.wfile.flush()


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
