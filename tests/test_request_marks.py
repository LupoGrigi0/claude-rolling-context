#!/usr/bin/env python3
"""Every request row carries `cache_read=<n>` and `raw_chars=<n>` (ferry-tags
DESIGN §5 "Request rows", §11 stage 0; ship card T38 marks, T40 "raw_chars= on
every request row", T1's row-identity list).

  cache_read= -- the upstream's cache_read_input_tokens, BLANK (not 0) when the
                 upstream sent null or nothing (OpenRouter sends null; T38).
                 0 is a value and is written as 0.
  raw_chars=  -- compressor._count_chars of the RAW messages Claude Code sent,
                 pre-injection: the first number of "Injecting: RAW -> wire".

An in-process proxy on port 0 in front of a stub upstream whose reply shape is
chosen by the request's model name:
  m-stream-cr      streaming, message_start usage cache_read_input_tokens=12345
  m-stream-null    streaming, cache_read_input_tokens: null
  m-stream-absent  streaming, no cache_read key at all
  m-delta-only     converter shape: usage only in message_delta, no cache_read
  m-stream-zero    streaming, cache_read_input_tokens: 0 (zero is a value)
  m-json-cr        non-streaming JSON, cache_read_input_tokens: 777 -- master
                   reads NO usage from a non-streaming body (server.py buffers
                   only when is_streaming; the `elif not is_streaming and
                   buffer` branch is unreachable), so the row is an estimate
                   and cache_read= is BLANK. Stage 0 changes no behaviour;
                   this file records the fact rather than hiding it.

T1: the body reaching the upstream is byte-identical for each fixture whether
the marks are written or planted away (the marks are text in `note`, after the
response). Control: _stage0_marks planted to return [] -> the next request row
has neither mark (the regexes FAIL); _cache_read_of planted to turn null into 0
-> the blank assertion FAILS. Both plants are restored.
"""
import shutil
import atexit
import csv
import hashlib
import http.client
import importlib.util
import json
import os
import re
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _isolate import home_env  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({ctx})" if ctx else ""))


# --- the stub upstream --------------------------------------------------------
class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    bodies = []            # sha256 of every body that reached the upstream

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("content-length", 0)))
        Up.bodies.append(hashlib.sha256(raw).hexdigest())
        model = json.loads(raw).get("model", "")
        if model.startswith("m-json"):
            usage = {"input_tokens": 1000, "output_tokens": 1,
                     "cache_read_input_tokens": 0 if model == "m-json-zero" else 777}
            out = json.dumps({"id": "m", "type": "message", "role": "assistant", "model": model,
                              "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
                              "usage": usage}).encode()
            ctype = "application/json"
        else:
            if model == "m-stream-cr":
                usage = {"input_tokens": 1000, "output_tokens": 1, "cache_read_input_tokens": 12345}
            elif model == "m-big":            # past the 800k trigger: forces a curation, so the NEXT turn injects
                usage = {"input_tokens": 900000, "output_tokens": 1, "cache_read_input_tokens": 1}
            elif model == "m-stream-zero":
                usage = {"input_tokens": 1000, "output_tokens": 1, "cache_read_input_tokens": 0}
            elif model == "m-stream-null":
                usage = {"input_tokens": 1000, "output_tokens": 1, "cache_read_input_tokens": None}
            elif model == "m-delta-only":
                usage = None
            else:                                   # m-stream-absent
                usage = {"input_tokens": 1000, "output_tokens": 1}
            start = {"id": "m", "type": "message", "role": "assistant", "model": model, "content": []}
            if usage is not None:
                start["usage"] = usage
            delta_usage = {"output_tokens": 2}
            if model == "m-delta-only":
                delta_usage = {"input_tokens": 1000, "output_tokens": 2}
            ev = [{"type": "message_start", "message": start},
                  {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": delta_usage},
                  {"type": "message_stop"}]
            out = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev).encode()
            ctype = "text/event-stream"
        self.send_response(200)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


up = ThreadingHTTPServer(("127.0.0.1", 0), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()

# --- the proxy, in process ----------------------------------------------------
root = Path(tempfile.mkdtemp(prefix="ferry-marks-"))

def _keep_or_remove_root():
    """The temp root goes at exit; it is KEPT, path printed, only when a check failed
    (stage-0 review finding 10: every run left its mkdtemp root behind)."""
    if globals().get("failed", 1):      # a crash before the counters exist keeps the dir too
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


atexit.register(_keep_or_remove_root)

work = root / "proxyhome"
data = work / "data"
(work / ".claude").mkdir(parents=True)
os.environ.pop("FERRY_TAGS_JSON", None)
os.environ.update(home_env(work), FERRY_DATA=str(data), ROLLING_CONTEXT_CURATION="ferry",
                  ROLLING_CONTEXT_PORT="15798", ROLLING_CONTEXT_UPSTREAM=f"http://127.0.0.1:{up.server_port}",
                  ROLLING_CONTEXT_TRIGGER="800000", ROLLING_CONTEXT_TARGET="600000",
                  ROLLING_CONTEXT_LOG=str(work / "debug.log"))
sys.path.insert(0, str(REPO / "proxy"))
spec = importlib.util.spec_from_file_location("ferry_server_marks", REPO / "proxy" / "server.py")
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)
px = srv.ThreadedHTTPServer(("127.0.0.1", 0), srv.ProxyHandler)
threading.Thread(target=px.serve_forever, daemon=True).start()


def request_rows():
    p = data / "metrics.csv"
    if not p.exists():
        return []
    return [r for r in csv.DictReader(open(p, encoding="utf-8")) if r["event"] == "request"]


def body_of(model, stream, messages):
    d = {"model": model, "max_tokens": 5, "messages": messages}
    if stream:
        d["stream"] = True
    return json.dumps(d).encode()


def turn(body):
    before = len(request_rows())
    c = http.client.HTTPConnection("127.0.0.1", px.server_address[1], timeout=60)
    c.request("POST", "/v1/messages", body, {"content-type": "application/json",
                                            "X-Claude-Code-Session-Id": "sess-marks"})
    r = c.getresponse()
    r.read()
    c.close()
    for _ in range(200):                 # the row lands after the client has the last byte
        if len(request_rows()) > before:
            break
        time.sleep(0.05)
    rows = request_rows()
    return r.status, (rows[-1] if len(rows) > before else None)


CR_RE = re.compile(r"(?:^|, )cache_read=(\d*)(?:,|$)")
RAW_RE = re.compile(r"(?:^|, )raw_chars=(\d+)(?:,|$)")


def mark(row, rx):
    m = rx.search(row["note"] or "")
    return m.group(1) if m else None


FIX = [
    [{"role": "user", "content": "hello " * 100}],
    [{"role": "user", "content": [{"type": "text", "text": "a" * 2500},
                                  {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]},
     {"role": "assistant", "content": "b" * 700},
     {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "c" * 1200}]}],
    [{"role": "user", "content": "<system-reminder>x</system-reminder>" + "d" * 50},
     {"role": "assistant", "content": "e" * 60},
     {"role": "user", "content": "f" * 70}],
]
counter = srv.compressor._count_chars if hasattr(srv, "compressor") else None
check("the raw counter is server.py's compressor._count_chars (the 'Injecting: RAW' number)",
      callable(counter))

print("1. the two marks on every request row")
st, row = turn(body_of("m-stream-cr", True, FIX[0]))
check("stream, cache_read_input_tokens=12345 -> 200 and a request row", st == 200 and row is not None, (st, row))
check("cache_read=12345 on the row", mark(row, CR_RE) == "12345", row and row["note"])
check("raw_chars= equals _count_chars of the raw messages",
      mark(row, RAW_RE) == str(counter(FIX[0])), (row and row["note"], counter(FIX[0])))

st, row = turn(body_of("m-stream-null", True, FIX[1]))
check("stream, cache_read_input_tokens: null -> cache_read= BLANK, not 0 (T38)",
      row is not None and mark(row, CR_RE) == "", row and row["note"])
check("...and raw_chars= on that row too (list content: text + tool_use + tool_result)",
      row is not None and mark(row, RAW_RE) == str(counter(FIX[1])), (row and row["note"], counter(FIX[1])))

st, row = turn(body_of("m-stream-absent", True, FIX[2]))
check("stream, no cache_read key at all -> cache_read= BLANK",
      row is not None and mark(row, CR_RE) == "", row and row["note"])
check("raw_chars counts the reminder text as sent (RAW is what Claude Code sent, unstripped)",
      row is not None and mark(row, RAW_RE) == str(counter(FIX[2])) == str(len(FIX[2][0]["content"]) + 130),
      row and row["note"])

st, row = turn(body_of("m-delta-only", True, FIX[0]))
check("converter shape (usage only in message_delta, no cache_read) -> cache_read= BLANK, raw_chars present",
      row is not None and mark(row, CR_RE) == "" and mark(row, RAW_RE) == str(counter(FIX[0])), row and row["note"])

st, row = turn(body_of("m-stream-zero", True, FIX[0]))
check("stream, cache_read_input_tokens: 0 -> cache_read=0 (zero is a value; blank is absence)",
      row is not None and mark(row, CR_RE) == "0", row and row["note"])
st, row = turn(body_of("m-json-cr", False, FIX[1]))
check("non-streaming JSON (master reads no usage from it: estimate row) -> cache_read= BLANK, raw_chars= present",
      row is not None and "estimate:chars/4" in row["note"] and mark(row, CR_RE) == ""
      and mark(row, RAW_RE) == str(counter(FIX[1])), row and row["note"])

rows = request_rows()
check("EVERY request row so far matches cache_read=(\\d+)? and raw_chars=\\d+ (T38's regexes)",
      len(rows) == 6 and all(mark(r, CR_RE) is not None and mark(r, RAW_RE) is not None for r in rows),
      [r["note"] for r in rows])
check("the marks are appended after the existing ones (a reader splitting on ',' keeps working)",
      all(r["note"].split(", ")[-2].startswith("cache_read=") and r["note"].split(", ")[-1].startswith("raw_chars=")
          for r in rows), [r["note"] for r in rows])
check("context_tokens is still what master wrote (input + cache_read from the upstream; chars/4 for the estimate row)",
      [r["context_tokens"] for r in rows] == ["13345", "1000", "1000", "1000", "1000", str(counter(FIX[1]) // 4)],
      [r["context_tokens"] for r in rows])

print("2. T1: the forwarded body is untouched by the instrument")
Up.bodies.clear()
expected = []
for i, fx in enumerate(FIX):
    b = body_of("m-stream-cr", True, fx)
    expected.append(hashlib.sha256(json.dumps(json.loads(b)).encode()).hexdigest())
    turn(b)
with_marks = list(Up.bodies)
check("3/3 bodies reaching the upstream equal the client's body re-serialised (nothing added, nothing stripped)",
      with_marks == expected, (with_marks, expected))
_real_marks = srv._stage0_marks
srv._stage0_marks = lambda cr, rc: []                 # the instrument planted away
Up.bodies.clear()
for fx in FIX:
    turn(body_of("m-stream-cr", True, fx))
without = list(Up.bodies)
check("3/3 bodies byte-identical with the marks and with the marks planted away (T1)",
      without == with_marks, (without, with_marks))

print("3. controls (plants restored afterwards)")
_, row = turn(body_of("m-stream-cr", True, FIX[0]))      # still planted
check("control: _stage0_marks planted to [] -> the row has NO cache_read= and NO raw_chars= (the positive checks would FAIL)",
      row is not None and mark(row, CR_RE) is None and mark(row, RAW_RE) is None, row and row["note"])
srv._stage0_marks = _real_marks
_real_cr = srv._cache_read_of
srv._cache_read_of = lambda usage, cur: (usage or {}).get("cache_read_input_tokens") or 0   # null -> 0
_, row = turn(body_of("m-stream-null", True, FIX[0]))
check("control: _cache_read_of planted to turn null into 0 -> cache_read=0 (the BLANK check would FAIL)",
      row is not None and mark(row, CR_RE) == "0", row and row["note"])
srv._cache_read_of = _real_cr
_, row = turn(body_of("m-stream-null", True, FIX[0]))
check("plants restored: null reads BLANK again and both marks are back",
      row is not None and mark(row, CR_RE) == "" and mark(row, RAW_RE) == str(counter(FIX[0])), row and row["note"])

print("5. an INJECTED turn: raw_chars= is the RAW size, not the wire size (Forge, volunteer run of PR #7)")
# Build a history big enough to curate (>= 6 messages, well over the floor), report 900k input
# tokens from the stub so Ferry curates it, then send the same history again: that turn is
# injected (prefix + tail), and the mark must equal the RAW count of what the client sent,
# never the injected body's count (the number the pre-fix code carried).
BIG = []
for i in range(40):
    BIG.append({"role": "user", "content": f"u{i} " + "x" * 3000})
    BIG.append({"role": "assistant", "content": f"a{i} " + "y" * 3000})
st, row0 = turn(body_of("m-big", True, BIG))
check("the over-trigger turn is accepted (200)", st == 200, st)
time.sleep(1.0)                              # let the curation thread land
st, row = turn(body_of("m-big", True, BIG))
raw_n = counter(BIG)
injected = row is not None and "injected" in (row["note"] or "")
check("the follow-up turn is INJECTED (the curation happened; the case T40's fixture lacked)",
      injected, row and row["note"][:120])
if injected:
    wire_n = int(mark(row, RAW_RE))
    check(f"raw_chars= on the injected row equals the RAW count ({raw_n}), not the wire count",
          wire_n == raw_n, (wire_n, raw_n))
    check("control: the injected body is SMALLER than the raw, so the two numbers differ (the pre-fix mark would FAIL the check above)",
          raw_n > 100000 and wire_n == raw_n and counter(BIG) != 0, (raw_n,))
else:
    check("COULD-NOT-LOOK: no injection happened, the raw-vs-wire case was not exercised", False, row and row["note"])

px.shutdown()
up.shutdown()
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
