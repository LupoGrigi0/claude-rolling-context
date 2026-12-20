#!/usr/bin/env python3
"""Usage reported only in message_delta (OpenRouter) must count cached tokens too.

Hark, ferrylab or-01, 2026-12-20: OpenRouter sends message_start usage as zeros
and the real usage in message_delta. Ferry summed input + cache_creation +
cache_read for message_start but took only input_tokens from message_delta, so
a cached OpenRouter conversation read as tiny and would never curate.
"""
import http.client
import importlib.util
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "proxy"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _testlog import private_log  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({ctx})" if ctx else ""))


class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length", 0)))
        ev = [("message_start", {"type": "message_start", "message": {
                  "id": "m", "type": "message", "role": "assistant", "model": "x", "content": [],
                  "usage": {"input_tokens": 0, "output_tokens": 0,
                            "cache_creation_input_tokens": None, "cache_read_input_tokens": None}}}),
              ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"},
                                 "usage": {"input_tokens": 2302, "output_tokens": 5,
                                           "cache_creation_input_tokens": 0,
                                           "cache_read_input_tokens": 15104}}),
              ("message_stop", {"type": "message_stop"})]
        out = "".join(f"event: {t}\ndata: {json.dumps(d)}\n\n" for t, d in ev).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


up = ThreadingHTTPServer(("127.0.0.1", 0), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()
work = tempfile.mkdtemp(prefix="ferry-delta-")
data = os.path.join(work, "data")
os.makedirs(os.path.join(work, ".claude"))
os.environ.update(HOME=work, FERRY_DATA=data, ROLLING_CONTEXT_CURATION="ferry", ROLLING_CONTEXT_PORT="15796",
                  ROLLING_CONTEXT_UPSTREAM=f"http://127.0.0.1:{up.server_port}", ROLLING_CONTEXT_LOG=private_log())
spec = importlib.util.spec_from_file_location("ferry_srv_delta", REPO / "proxy" / "server.py")
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)
px = srv.ThreadedHTTPServer(("127.0.0.1", 0), srv.ProxyHandler)
threading.Thread(target=px.serve_forever, daemon=True).start()

body = json.dumps({"model": "x", "max_tokens": 5, "stream": True,
                   "messages": [{"role": "user", "content": "hi"}]}).encode()
c = http.client.HTTPConnection("127.0.0.1", px.server_address[1], timeout=10)
c.request("POST", "/v1/messages", body, {"content-type": "application/json"})
c.getresponse().read(); c.close()

import time
rows = []
for _ in range(50):
    p = os.path.join(data, "metrics.csv")
    if os.path.exists(p):
        rows = [l.split(",") for l in open(p) if ",request," in l]
        if rows:
            break
    time.sleep(0.05)
ctx = rows[-1][3] if rows else None
check("usage only in message_delta: context = input + cache_read (17,406), not input alone (2,302)",
      ctx == "17406", ctx)
px.shutdown(); up.shutdown()
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
