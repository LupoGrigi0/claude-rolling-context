"""A SHAPED stub upstream for the tags suites that need the response side to vary
(test_tags_t6.py, test_tags_t8.py). _tags_proxy.Recorder answers every turn with one
Anthropic-shaped, Content-Length-framed SSE body; this one answers in either of the two
shapes Ferry meets and, per request, can fail the way upstreams fail:

  shape "anthropic"   usage in message_start (input_tokens a number), chunked framing
  shape "openrouter"  message_start carries NULL usage fields; the real input_tokens
                      arrive in message_delta (Forge's 12-10 drill), chunked framing

  modes (popped one per /v1/messages turn POST; empty -> "ok"):
    "ok"              the whole stream, terminated (0-chunk)
    ("status", N)     a JSON error body with status N (e.g. 529 overloaded)
    "drop-chunked"    200, chunked, THREE SSE chunks, then the socket is shut: no
                      terminating chunk (a mid-SSE stall that ends in a dropped connection)
    "truncate-cl"     200 framed by a Content-Length larger than what follows: three SSE
                      events, then a clean FIN (an early close of a length-framed body)
    "sse-error"       200, chunked, complete framing, but the stream carries an
                      `event: error` (overloaded_error) after three events and no
                      message_stop (Anthropic's mid-stream overload)

`got` keeps every POST the stub received: path, message count, the parsed body
(messages, system present or not). Nothing here reads outside the process.
"""
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


def sse(events):
    return [f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode() for e in events]


def turn_events(shape, toks):
    if shape == "openrouter":
        start_usage = {"input_tokens": None, "output_tokens": None, "cache_read_input_tokens": None}
        delta_usage = {"input_tokens": toks, "output_tokens": 2, "cache_read_input_tokens": None}
    else:
        start_usage = {"input_tokens": toks, "output_tokens": 1, "cache_read_input_tokens": 0}
        delta_usage = {"output_tokens": 2}
    return [
        {"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "m",
                                              "content": [], "usage": start_usage}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ok"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": delta_usage},
        {"type": "message_stop"},
    ]


class ShapedStub:
    def __init__(self, shape="anthropic", tokens=1000):
        self.shape, self.tokens = shape, tokens
        self.got = []
        self.modes = []
        stub = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _chunk(self, b):
                self.wfile.write(b"%x\r\n" % len(b) + b + b"\r\n")
                self.wfile.flush()

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n) or b"{}")
                msgs = body.get("messages", [])
                stub.got.append({"path": self.path, "n": len(msgs), "messages": msgs,
                                 "has_system": "system" in body})
                if "count_tokens" in self.path:
                    out = json.dumps({"input_tokens": 4242}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)
                    return
                mode = stub.modes.pop(0) if stub.modes else "ok"
                ev = sse(turn_events(stub.shape, stub.tokens))
                if isinstance(mode, tuple) and mode[0] == "status":
                    out = json.dumps({"type": "error", "error": {"type": "overloaded_error",
                                                                 "message": "Overloaded"}}).encode()
                    self.send_response(mode[1])
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)
                    return
                if mode == "truncate-cl":
                    part = b"".join(ev[:3])
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(b"".join(ev))))
                    self.end_headers()
                    self.wfile.write(part)
                    self.wfile.flush()
                    self.connection.shutdown(socket.SHUT_WR)
                    self.close_connection = True
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                if mode == "drop-chunked":
                    for b in ev[:3]:
                        self._chunk(b)
                    self.connection.shutdown(socket.SHUT_RDWR)
                    self.close_connection = True
                    return
                if mode == "sse-error":
                    for b in ev[:3]:
                        self._chunk(b)
                    self._chunk(sse([{"type": "error", "error": {"type": "overloaded_error",
                                                                 "message": "Overloaded"}}])[0])
                else:
                    for b in ev:
                        self._chunk(b)
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()

            def do_GET(self):
                out = json.dumps({"data": []}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def last(self):
        return self.got[-1] if self.got else None
