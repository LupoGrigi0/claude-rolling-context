#!/usr/bin/env python3
"""An alarm written while the proxy was down is adopted at start and cleared by the
next successful turn (WakeTest-8bc1, 2026-12-10: status.json kept saying DEAF after
ferry-restart had fixed the mind).
"""
import http.client
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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

    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length", 0)))
        ev = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant",
               "model": "m", "content": [], "usage": {"input_tokens": 1000, "output_tokens": 1}}},
              {"type": "message_stop"}]
        out = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


up = ThreadingHTTPServer(("127.0.0.1", 0), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()
work = tempfile.mkdtemp(prefix="ferry-stale-")
data = os.path.join(work, "data")
os.makedirs(data)
os.makedirs(os.path.join(work, ".claude"))
with open(os.path.join(data, "status.json"), "w") as f:
    json.dump({"ok": False, "alarm": "NOT CONVERGING -- curation disabled (thrash lockout)",
               "kind": "thrash", "at": "2026-12-14T01:34:56Z"}, f)
os.environ.update(HOME=work, FERRY_DATA=data, ROLLING_CONTEXT_CURATION="ferry", ROLLING_CONTEXT_PORT="15799",
                  ROLLING_CONTEXT_UPSTREAM=f"http://127.0.0.1:{up.server_port}",
                  ROLLING_CONTEXT_LOG=os.path.join(work, "debug.log"))
sys.path.insert(0, str(REPO / "proxy"))
spec = importlib.util.spec_from_file_location("ferry_server_stale", REPO / "proxy" / "server.py")
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)
px = srv.ThreadedHTTPServer(("127.0.0.1", 0), srv.ProxyHandler)
threading.Thread(target=px.serve_forever, daemon=True).start()


def get(path):
    c = http.client.HTTPConnection("127.0.0.1", px.server_address[1], timeout=10)
    c.request("GET", path)
    r = c.getresponse()
    b = json.loads(r.read())
    c.close()
    return b


def waitfor(pred, timeout=5.0):
    """The proxy finishes its post-response bookkeeping (alarm clear, status.json,
    last_session) AFTER the client has the last byte: poll, never race it. Under
    full-suite load a fixed read flaked (Hark, 2026-12-13 and 12-19)."""
    end = time.monotonic() + timeout
    while True:
        try:
            if pred():
                return True
        except (OSError, ValueError, KeyError):
            pass
        if time.monotonic() > end:
            return False
        time.sleep(0.05)


check("a THRASH alarm left in status.json is adopted at start (/health shows it)",
      (get("/health").get("alarm") or {}).get("alarm", "").startswith("NOT CONVERGING"), get("/health").get("alarm"))
check("...as a carried kind, not a live persistent one (this process holds no lockout)",
      (get("/health").get("alarm") or {}).get("kind") == "carried:thrash", get("/health").get("alarm"))
check("...marked as carried over, so a reader knows it may be stale",
      "carried_over" in (get("/health").get("alarm") or {}))
body = json.dumps({"model": "m", "max_tokens": 5, "stream": True,
                   "messages": [{"role": "user", "content": "hi"}]}).encode()
c = http.client.HTTPConnection("127.0.0.1", px.server_address[1], timeout=10)
c.request("POST", "/v1/messages", body, {"content-type": "application/json"})
c.getresponse().read()
c.close()
check("the next successful turn clears it in /health", waitfor(lambda: get("/health").get("alarm") is None))
check("/health names this proxy's data dir", get("/health").get("data_dir") == data, get("/health").get("data_dir"))
check("...and has no last session before a request carries one", get("/health").get("last_session") is None)
c = http.client.HTTPConnection("127.0.0.1", px.server_address[1], timeout=10)
c.request("POST", "/v1/messages", body, {"content-type": "application/json", "X-Claude-Code-Session-Id": "sess-HARK"})
c.getresponse().read(); c.close()
check("...then the main session's id (Hark's ask)", waitfor(lambda: (get("/health").get("last_session") or {}).get("id") == "sess-HARK"))
waitfor(lambda: json.load(open(os.path.join(data, "status.json"))).get("ok") is True)
st = json.load(open(os.path.join(data, "status.json")))
check("...and status.json says ok, keeping the old alarm as previous_alarm",
      st.get("ok") is True and "NOT CONVERGING" in (st.get("previous_alarm") or {}).get("alarm", ""), st)
# --- thrash lockout raises a PERSISTENT alarm (Hark, 2026-12-13) ---
import logging as _lg
# The previous request's handler may still be in its post-response bookkeeping, and that
# includes _thrash_maybe_clear: a 1,000-token turn is below target, so it would clear the
# lockout this section is about to set (seen under load: 2 of 30 runs). Let every handler
# thread finish before touching the convergence state.
waitfor(lambda: not [t for t in threading.enumerate()
                     if t is not threading.current_thread() and getattr(t, "_target", None) is not None and getattr(t._target, "__name__", "") == "process_request_thread"], 10)
WHO = ("", "")                                  # the requests below carry no session id
srv._watch_landing({}, [], WHO)
srv._conv(WHO).update(strikes=srv.THRASH_STRIKES - 1, locked_out=False)
srv._thrash_note_landing(srv.TARGET_TOKENS * 10, _lg.getLogger("t"), None, who=WHO)
a = get("/health").get("alarm") or {}
check("thrash lockout raises an alarm of kind 'thrash'", a.get("kind") == "thrash", a)
st = json.load(open(os.path.join(data, "status.json")))
check("...in status.json too", st.get("ok") is False and "thrash" in json.dumps(st))
_real_clear = srv._thrash_maybe_clear
srv._thrash_maybe_clear = lambda *a, **k: None      # lockout still in force
srv._raise_alarm("upstream 400 TWICE (simulated)", kind="f13")   # overwrites the one slot
srv._clear_alarm()                                               # ...then a 200 clears it
check("an F13 alarm overwriting a live thrash lockout -> thrash comes back when it clears",
      (get("/health").get("alarm") or {}).get("kind") == "thrash", get("/health").get("alarm"))
c = http.client.HTTPConnection("127.0.0.1", px.server_address[1], timeout=10)
c.request("POST", "/v1/messages", body, {"content-type": "application/json"})
c.getresponse().read(); c.close()
time.sleep(0.5)   # a NEGATIVE check: give the post-response bookkeeping time to (wrongly) clear
check("...and a successful turn does NOT clear it (a locked-out proxy still serves)",
      (get("/health").get("alarm") or {}).get("kind") == "thrash")
srv._thrash_maybe_clear = _real_clear
c = http.client.HTTPConnection("127.0.0.1", px.server_address[1], timeout=10)
c.request("POST", "/v1/messages", body, {"content-type": "application/json"})
c.getresponse().read(); c.close()
# The proxy finishes its post-response bookkeeping AFTER the client has the
# last byte, so poll briefly rather than race it.
for _ in range(50):
    if get("/health").get("alarm") is None:
        break
    time.sleep(0.05)
check("...only the lockout ending clears it (context fell below target)",
      get("/health").get("alarm") is None and not srv._conv(WHO)["locked_out"])
px.shutdown()
up.shutdown()
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
