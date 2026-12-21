#!/usr/bin/env python3
"""F13: a 400 on a full-history turn -> curate NOW, retry once; a second 400 -> ALARM.

Zara-c207, 2026-11-30: after a reattach her stored curation no longer matched
(106 of 594 hashes), the raw 1,386-message history went out, Anthropic answered
400, and since a 400 carries no token count the trigger never fired again. Lupo:
do not depend on the error's wording; scream somewhere visible without HACS.
"""
import csv
import http.client
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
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
    limit = 30          # refuse requests with more messages than this
    status = 400        # what "too long" answers with (413 = too large in bytes)
    seen = []
    error_text = b'{"type":"error","error":{"type":"invalid_request_error","message":"some wording we do not parse"}}'

    def do_POST(self):
        n = int(self.headers.get("content-length", 0))
        body = json.loads(self.rfile.read(n))
        k = len(body.get("messages", []))
        Up.seen.append(k)
        if Up.limit is not None and k > Up.limit:
            self.send_response(Up.status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(Up.error_text)))
            self.end_headers()
            self.wfile.write(Up.error_text)
            return
        ev = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant",
               "model": "claude-opus-5-5", "content": [],
               "usage": {"input_tokens": 10, "cache_read_input_tokens": 1000 * k, "output_tokens": 1}}},
              {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
              {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ok"}},
              {"type": "content_block_stop", "index": 0},
              {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
              {"type": "message_stop"}]
        out = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


up = HTTPServer(("127.0.0.1", 0), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()
work = tempfile.mkdtemp(prefix="ferry-f13-")
data = os.path.join(work, "data")
os.makedirs(os.path.join(work, ".claude"))
os.environ.update(HOME=work, FERRY_DATA=data, ROLLING_CONTEXT_CURATION="ferry", ROLLING_CONTEXT_PORT="15799",
                  ROLLING_CONTEXT_UPSTREAM=f"http://127.0.0.1:{up.server_port}", FERRY_ALLOW_CLAUDE_MODELS="1",
                  ROLLING_CONTEXT_TRIGGER="50000", ROLLING_CONTEXT_TARGET="30000",   # same PROPORTIONS as a 1M mind
                  ROLLING_CONTEXT_LOG=os.path.join(work, "debug.log"),
                  ROLLING_CONTEXT_HOME=os.path.join(work, "rch"))
sys.path.insert(0, str(REPO / "proxy"))
spec = importlib.util.spec_from_file_location("ferry_server_f13", REPO / "proxy" / "server.py")
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)
px = srv.ThreadedHTTPServer(("127.0.0.1", 0), srv.ProxyHandler)
threading.Thread(target=px.serve_forever, daemon=True).start()


def turn(n_pairs, tag):
    msgs = []
    for i in range(n_pairs):
        msgs.append({"role": "user", "content": f"{tag} question {i} " + "x" * 3000})
        msgs.append({"role": "assistant", "content": f"{tag} answer {i} " + "y" * 3000})
    msgs.append({"role": "user", "content": f"{tag} latest"})
    body = json.dumps({"model": "claude-opus-5-5", "max_tokens": 10, "stream": True, "messages": msgs,
                       "system": "s" * 2000}).encode()
    c = http.client.HTTPConnection("127.0.0.1", px.server_address[1], timeout=60)
    c.request("POST", "/v1/messages?beta=true", body,
              {"content-type": "application/json", "X-Claude-Code-Session-Id": "f13"})
    r = c.getresponse()
    r.read()
    c.close()
    return r.status


def health():
    c = http.client.HTTPConnection("127.0.0.1", px.server_address[1], timeout=10)
    c.request("GET", "/health")
    r = c.getresponse()
    h = json.loads(r.read())
    c.close()
    return h


def status():
    p = os.path.join(data, "status.json")
    return json.load(open(p)) if os.path.exists(p) else None


# A. too long -> curate, retry, success
Up.seen.clear()
code = turn(30, "A")                          # 61 messages > limit 20
check("too-long turn: the CLIENT gets 200 (curated retry succeeded)", code == 200, (code, Up.seen))
check("...upstream saw exactly 2 requests: raw, then curated and smaller",
      len(Up.seen) == 2 and Up.seen[1] < Up.seen[0], Up.seen)
check("...no alarm", health().get("alarm") is None, health().get("alarm"))

# F. 413 (too large in BYTES) gets the same remedy (Forge)
Up.seen.clear(); Up.status = 413
code = turn(30, "F")
check("413 on a full-history turn: curated retry, client gets 200",
      code == 200 and len(Up.seen) == 2 and Up.seen[1] < Up.seen[0], (code, Up.seen))
Up.status = 400

# G. the estimate counts system + tools, not messages alone (Forge)
_seen_total = []
_real_est = srv._estimate_tokens_from_400
srv._estimate_tokens_from_400 = lambda b, total: (_seen_total.append(total), _real_est(b, total))[1]
Up.seen.clear()
turn(30, "G")
srv._estimate_tokens_from_400 = _real_est
check("estimate is given messages + system chars (system here is 2,000 chars)",
      _seen_total and _seen_total[0] >= 2000 + 30 * 2 * 3000, _seen_total)

# C. control: a short request's 400 is passed through, never retried
Up.seen.clear(); Up.limit = 0
code = turn(2, "C")                           # 5 messages
check("control: short request (<6 messages) 400 -> passed through, ONE upstream call",
      code == 400 and len(Up.seen) == 1, (code, Up.seen))

# E. curation cannot help (it produces nothing) -> no resend at all, alarm
Up.seen.clear(); Up.limit = 0
_real = srv._do_background_compression
srv._do_background_compression = lambda entry, *a, **k: entry.update(pending=None)
try:
    code = turn(30, "E")
finally:
    srv._do_background_compression = _real
check("curation produced nothing: NO resend (one upstream call), 400 passed on, alarm raised",
      code == 400 and len(Up.seen) == 1 and "could not shrink" in (health().get("alarm") or {}).get("alarm", ""),
      (code, Up.seen, health().get("alarm")))
Up.limit = None; turn(2, "E2")                # clear it for the next case

# B. always refusing -> alarm
Up.seen.clear(); Up.limit = 0
code = turn(30, "B")
check("always-400: client gets 400 after ONE retry (no loop)", code == 400 and len(Up.seen) == 2, (code, Up.seen))
h = health()
check("...ALARM in /health, saying TWICE", h.get("alarm") and "TWICE" in h["alarm"]["alarm"], h.get("alarm"))
st = status()
check("...ALARM in ~/ferry-data/status.json (no HACS needed)", st and st.get("ok") is False and "TWICE" in st.get("alarm", ""), st)
rows = list(csv.DictReader(open(os.path.join(data, "metrics.csv"))))
check("...an 'alarm' row in metrics.csv for the Observatory", any(r["event"] == "alarm" for r in rows))

# D. recovery clears it
Up.seen.clear(); Up.limit = None
code = turn(2, "D")
check("next success -> 200", code == 200, code)
check("...alarm cleared in /health", health().get("alarm") is None, health().get("alarm"))
st = status()
check("...status.json says ok, keeping the previous alarm for the record",
      st and st.get("ok") is True and st.get("previous_alarm"), st)

px.shutdown(); up.shutdown()
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
