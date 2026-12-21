#!/usr/bin/env python3
"""T40, the raw-size alarm (ferry-tags DESIGN §8 "raw-size"; Crossing F-2).

The raw body Claude Code sends is the mind's LOCAL history, and that history has
a wall of its own. Ferry's wire can look calm (500k chars after curation) while
Claude Code holds 2.1M, so the proxy alarms on the RAW size: status.json
ok:false, /health.alarm kind raw-size, one alarm row -- persistent while the
cause holds (a 200 does not clear it), refreshed at most once per rearm window,
cleared by a MAIN-chain turn under the limit. The instrument reads the main
chain only (F3's rule): a side call (0 tools, 1-2 messages), a subagent
(x-claude-code-agent-id) or a /v1/messages/count_tokens probe neither raises nor
clears it -- otherwise the side call Claude Code issues around every main turn
cleared the slot and the alarm flickered once per turn (stage-0 review finding 1;
NOTE-raw-size-flicker). A stage-0 instrument: it fires with tags off and NEVER
changes the forwarded body (T1). The canary does NOT fail on it (pinned below).

Run: python3 tests/test_raw_size_alarm.py
"""
import shutil
import atexit
import csv
import hashlib
import http.client
import importlib.util
import json
import os
import shlex
import subprocess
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


# --- 1. the config carrier: hooks/ferry_config.py env -----------------------
root = Path(tempfile.mkdtemp(prefix="ferry-rawsize-"))

def _keep_or_remove_root():
    """The temp root goes at exit; it is KEPT, path printed, only when a check failed
    (stage-0 review finding 10: every run left its mkdtemp root behind)."""
    if globals().get("failed", 1):      # a crash before the counters exist keeps the dir too
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


atexit.register(_keep_or_remove_root)

home = root / "home"
(home / ".claude").mkdir(parents=True)
cenv = {k: v for k, v in os.environ.items()
        if not k.startswith(("ROLLING_CONTEXT_", "FERRY_", "ANTHROPIC_")) and k != "CLAUDE_CONFIG_DIR"}
cenv.update(home_env(home), CLAUDE_CONFIG_DIR=str(home / ".claude"))


def prefs(block):
    (home / "preferences.json").write_text(json.dumps({"ferry": {"port": 15799, **block}}))


def conf_env():
    r = subprocess.run([sys.executable, str(REPO / "hooks" / "ferry_config.py"), "env"],
                       env=cenv, capture_output=True, text=True)
    out = {}
    for line in r.stdout.splitlines():
        if line.startswith("export ") and "=" in line:
            k, _, v = line[len("export "):].partition("=")
            out[k] = shlex.split(v)[0] if v else ""
    return out


prefs({"tags": {"raw_size_alarm_chars": 2100000, "enabled": False}})
e = conf_env()
check("ferry.tags crosses the env as FERRY_TAGS_JSON, raw_size_alarm_chars intact, no error",
      json.loads(e.get("FERRY_TAGS_JSON") or "{}").get("raw_size_alarm_chars") == 2100000
      and not e.get("FERRY_CONFIG_ERROR"), e)
# DESIGN §9: a tags error is NEVER a FERRY_CONFIG_ERROR that stops the hook
# starting a proxy (a budget is not a secret the proxy cannot run without). The
# resolver still names the bad field (tags_error); the proxy runs with the
# default and alarms "tags config invalid: <field>" (tests/test_tags_health.py).
sys.path.insert(0, str(REPO / "hooks"))
import ferry_config as _fc  # noqa: E402
for label, bad in (("zero", 0), ("negative", -5), ("a string", "2M"), ("a float", 2.5), ("a bool", True)):
    prefs({"tags": {"raw_size_alarm_chars": bad}})
    e = conf_env()
    err = _fc.tags_error(e.get("FERRY_TAGS_JSON", ""))
    check(f"raw_size_alarm_chars {label} -> tags_error names the field, NOT a config error (the hook still starts)",
          err is not None and err[0] == "tags.raw_size_alarm_chars" and not e.get("FERRY_CONFIG_ERROR"),
          (err, e.get("FERRY_CONFIG_ERROR")))
prefs({"tags": [1, 2]})
e = conf_env()
err = _fc.tags_error(e.get("FERRY_TAGS_JSON", ""))
check("tags that is not an object -> tags_error 'must be an object', still no config error",
      err is not None and "must be an object" in err[1] and not e.get("FERRY_CONFIG_ERROR"), (err, e))
prefs({})
e = conf_env()
check("control: no tags block -> no error, FERRY_TAGS_JSON empty (the proxy takes the default)",
      not e.get("FERRY_CONFIG_ERROR") and e.get("FERRY_TAGS_JSON", "") == "", e)

# --- 2. the proxy, in process, in front of a stub upstream --------------------


class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    bodies = []            # sha256 of every body that reached the upstream

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("content-length", 0)))
        Up.bodies.append(hashlib.sha256(raw).hexdigest())
        ev = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant",
               "model": "m", "content": [], "usage": {"input_tokens": 1000, "output_tokens": 1,
                                                       "cache_read_input_tokens": 0}}},
              {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
              {"type": "message_stop"}]
        out = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self):
        out = b'{"data": []}'
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


up = ThreadingHTTPServer(("127.0.0.1", 0), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()
work = root / "proxyhome"
data = work / "data"
(work / ".claude").mkdir(parents=True)
# The default is OFF (None) since Forge's PR #7 review; this proxy SETS the limit so the
# alarm path is exercised. Section H below proves the default is off.
os.environ["FERRY_TAGS_JSON"] = json.dumps({"raw_size_alarm_chars": 2000000})
os.environ.update(home_env(work), FERRY_DATA=str(data), ROLLING_CONTEXT_CURATION="ferry",
                  ROLLING_CONTEXT_PORT="15799", ROLLING_CONTEXT_UPSTREAM=f"http://127.0.0.1:{up.server_port}", FERRY_ALLOW_CLAUDE_MODELS="1",
                  ROLLING_CONTEXT_TRIGGER="800000", ROLLING_CONTEXT_TARGET="600000",
                  ROLLING_CONTEXT_LOG=str(work / "debug.log"))
sys.path.insert(0, str(REPO / "proxy"))
spec = importlib.util.spec_from_file_location("ferry_server_rawsize", REPO / "proxy" / "server.py")
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)
px = srv.ThreadedHTTPServer(("127.0.0.1", 0), srv.ProxyHandler)
threading.Thread(target=px.serve_forever, daemon=True).start()


def health():
    c = http.client.HTTPConnection("127.0.0.1", px.server_address[1], timeout=10)
    c.request("GET", "/health")
    h = json.loads(c.getresponse().read())
    c.close()
    return h


def status():
    p = data / "status.json"
    return json.load(open(p)) if p.exists() else None


def alarm_rows():
    p = data / "metrics.csv"
    if not p.exists():
        return []
    return [r for r in csv.DictReader(open(p, encoding="utf-8")) if r["event"] == "alarm"]


# The main loop's shape as Claude Code sends it (F3, measured 2026-11-29): the
# session's full tool set AND streaming. A side call (title generation, post-turn
# calls) carries 0 tools, 1-2 messages, and does not stream.
TOOLS = [{"name": n, "description": n, "input_schema": {"type": "object", "properties": {}}}
         for n in ("Bash", "Read", "Edit")]


def messages_of(n_chars, tag):
    """RAW messages holding exactly n_chars of content (the proxy's
    compressor._count_chars measure)."""
    per, msgs, left, i = 30000, [], n_chars, 0
    while left > 0:
        n = min(per, left)
        role = "user" if i % 2 == 0 else "assistant"
        msgs.append({"role": role, "content": f"{tag}-{i} " + "x" * (n - len(f"{tag}-{i} "))})
        left -= n
        i += 1
    if msgs[-1]["role"] != "user":
        msgs.append({"role": "user", "content": ""})     # a turn ends on the user; adds 0 chars
    return msgs


def body_of(n_chars, tag):
    """A MAIN-loop request whose RAW messages hold exactly n_chars, as Claude
    Code would send it: the tool set, streaming."""
    return json.dumps({"model": "m", "max_tokens": 5, "stream": True, "tools": TOOLS,
                       "messages": messages_of(n_chars, tag)}).encode()


def side_of(n_chars, tag):
    """A SIDE call (title generation): no tools, not streaming, 1-2 messages."""
    return json.dumps({"model": "m", "max_tokens": 5, "stream": False,
                       "messages": messages_of(n_chars, tag)}).encode()


def all_rows():
    p = data / "metrics.csv"
    if not p.exists():
        return 0
    return sum(1 for _ in csv.DictReader(open(p, encoding="utf-8")))


def turn(body, path="/v1/messages", agent=None):
    before = all_rows()
    headers = {"content-type": "application/json", "X-Claude-Code-Session-Id": "sess-rawsize"}
    if agent:
        headers["x-claude-code-agent-id"] = agent
    c = http.client.HTTPConnection("127.0.0.1", px.server_address[1], timeout=120)
    c.request("POST", path, body, headers)
    r = c.getresponse()
    r.read()
    c.close()
    # The proxy's post-response bookkeeping (metrics rows) finishes AFTER the
    # client has the last byte: poll for this request's row (request, side or
    # probe -- every 200 writes one), never race it.
    for _ in range(200):
        if all_rows() > before:
            break
        time.sleep(0.05)
    return r.status


def canary():
    """tools/ferry-canary as a human runs it, against the in-process proxy."""
    r = subprocess.run([sys.executable, str(REPO / "tools" / "ferry-canary"),
                        "--port", str(px.server_address[1]), "--data", str(data)],
                       capture_output=True, text=True, timeout=60)
    return r.returncode, (r.stdout + r.stderr).strip()


check("configured limit -> /health reports it, 2,000,000 chars",
      health().get("raw_size_alarm_chars") == 2000000, health().get("raw_size_alarm_chars"))
check("...and the alarm slot starts empty", health().get("alarm") is None)

# A. 2.1M raw chars -> the three signals
big = body_of(2_100_000, "big")
assert srv.compressor._count_chars(json.loads(big)["messages"]) == 2_100_000
code = turn(big)
check("2.1M-char raw body: the client still gets 200 (an instrument, not a gate)", code == 200, code)
a = health().get("alarm") or {}
check("...signal 1: /health.alarm kind raw-size with raw_chars and limit",
      a.get("kind") == "raw-size" and a.get("raw_chars") == 2_100_000 and a.get("limit") == 2_000_000, a)
st = status()
check("...signal 2: status.json ok:false, kind raw-size",
      st is not None and st.get("ok") is False and st.get("kind") == "raw-size", st)
rows = alarm_rows()
check("...signal 3: exactly ONE alarm row, note 'raw-size; kind=raw-size; raw_chars=2100000; limit=2000000'",
      len(rows) == 1 and rows[0]["note"] == "raw-size; kind=raw-size; raw_chars=2100000; limit=2000000",
      [r["note"] for r in rows])
check("...the 200 did NOT clear it: the cause (the local history) outlives one good response",
      (health().get("alarm") or {}).get("kind") == "raw-size")

# B. the same cause again inside the rearm window -> held, no second row
turn(body_of(2_100_000, "big2"))
check("a second over-limit request within alarm_rearm_seconds: alarm held, still ONE row (rate-limited)",
      (health().get("alarm") or {}).get("kind") == "raw-size" and len(alarm_rows()) == 1,
      len(alarm_rows()))
# ...and past the window it is refreshed (one more row), still raised
srv._raw_size_raised_at -= srv.ALARM_REARM_SECONDS + 1
turn(body_of(2_100_000, "big3"))
check("...past the rearm window the cause is re-raised: a second row, alarm still up",
      (health().get("alarm") or {}).get("kind") == "raw-size" and len(alarm_rows()) == 2, len(alarm_rows()))

# C. a MAIN turn under the limit clears it
turn(body_of(1_900_000, "under"))
check("1.9M-char MAIN turn (under the limit) -> alarm cleared in /health", health().get("alarm") is None,
      health().get("alarm"))
st = status()
check("...status.json ok:true, keeping the raw-size alarm as previous_alarm",
      st and st.get("ok") is True and (st.get("previous_alarm") or {}).get("kind") == "raw-size", st)
check("...no alarm row written for the clear (rows stay at 2)", len(alarm_rows()) == 2, len(alarm_rows()))

# D. the next over-limit request re-raises at once (the slot is empty, no rate limit applies)
turn(body_of(2_100_000, "big4"))
check("the next over-limit request re-raises at once: alarm up, a third row",
      (health().get("alarm") or {}).get("kind") == "raw-size" and len(alarm_rows()) == 3, len(alarm_rows()))
turn(body_of(1_000, "small"))
check("...and a small MAIN turn clears it again (the history was reset: /clear, a fresh session)",
      health().get("alarm") is None)

# D2. THE FLICKER (stage-0 review finding 1; NOTE-raw-size-flicker): Claude Code
# issues a side call around every main turn. Before the main-chain gate, that
# side call (under the limit) cleared the slot, the next main turn re-raised at
# once (held was False, so the rearm limiter never applied), and the alarm wrote
# a row per turn while reading null most of the time. Now: a side call, a
# count_tokens probe and a subagent neither raise nor clear; only a MAIN turn does.
n0 = len(alarm_rows())
turn(body_of(2_100_000, "flick1"))
check("flicker scenario: 2.1M main turn raises, one new row",
      (health().get("alarm") or {}).get("kind") == "raw-size" and len(alarm_rows()) == n0 + 1,
      len(alarm_rows()) - n0)
turn(side_of(900, "title"))
check("...a 900-char SIDE call (0 tools, not streaming, 1 message) does NOT clear it",
      (health().get("alarm") or {}).get("kind") == "raw-size", health().get("alarm"))
check("...status.json still ok:false", (status() or {}).get("ok") is False, status())
turn(body_of(900, "probe"), path="/v1/messages/count_tokens")
check("...a POST /v1/messages/count_tokens probe (900 chars) does NOT clear it",
      (health().get("alarm") or {}).get("kind") == "raw-size", health().get("alarm"))
turn(body_of(900, "agent"), agent="agent-1")
check("...a SUBAGENT request (x-claude-code-agent-id) under the limit does NOT clear it",
      (health().get("alarm") or {}).get("kind") == "raw-size", health().get("alarm"))
turn(body_of(2_100_000, "flick2"))
check("...the next 2.1M main turn inside the rearm window: HELD, still exactly one row (no flicker, limiter alive)",
      (health().get("alarm") or {}).get("kind") == "raw-size" and len(alarm_rows()) == n0 + 1,
      len(alarm_rows()) - n0)
turn(side_of(900, "title2"))
turn(body_of(2_100_000, "flick3"))
check("...(turn, side call, turn) x2: still one row -- the rows no longer count the turns",
      (health().get("alarm") or {}).get("kind") == "raw-size" and len(alarm_rows()) == n0 + 1,
      len(alarm_rows()) - n0)
turn(body_of(2_100_000, "agentbig"), agent="agent-2")
check("...a SUBAGENT with a 2.1M history is its own transcript: no new row, the slot unchanged",
      len(alarm_rows()) == n0 + 1, len(alarm_rows()) - n0)
turn(body_of(1_000, "clearmain"))
check("...an under-limit MAIN turn clears it", health().get("alarm") is None, health().get("alarm"))
turn(side_of(2_100_000, "sidebig"))
check("...a 2.1M-char SIDE-shaped request (0 tools) raises nothing: the instrument reads the main chain only",
      health().get("alarm") is None and len(alarm_rows()) == n0 + 1, (health().get("alarm"), len(alarm_rows()) - n0))
# The rule the gate implements is exactly F3's, read-only:
check("_is_main_request: turn path + no agent + tools + streaming -> main",
      srv._is_main_request("/v1/messages", "", 3, True, "sess-rawsize") is True)
check("_is_main_request: a subagent, a probe path, no tools, or not streaming -> not main",
      not srv._is_main_request("/v1/messages", "agent-1", 3, True, "sess-rawsize")
      and not srv._is_main_request("/v1/messages/count_tokens", "", 3, True, "sess-rawsize")
      and not srv._is_main_request("/v1/messages", "", 0, True, "sess-rawsize")
      and not srv._is_main_request("/v1/messages", "", 3, False, "sess-rawsize"))
check("_is_main_request: fewer tools than the session's largest set -> side (F3)",
      not srv._is_main_request("/v1/messages", "", 1, True, "sess-rawsize"))

# D3. THE CANARY IS PINNED TO EXIT 0 ON A RAW-SIZE ALARM. tools/ferry-watchdog
# restarts on canary exit 1 and bin/ferry-restart then rolls back and WITHDRAWS;
# a raw-size alarm is the mind's own history, which a restart cannot shrink, so
# wiring the canary to it would withdraw Ferry from every mind past 2M chars (the
# UPSTREAM-DOWN split exists for exactly this class). Card T40's "ferry-canary
# exit 1" is therefore struck (stage-0 review findings 2 and 5), and this check
# measures the decision instead of leaving the row unmeasured.
turn(body_of(2_100_000, "canary"))
rc, out = canary()
check("raw-size alarm raised -> ferry-canary still exits 0 (OK): the alarm is for a human, not the watchdog",
      (health().get("alarm") or {}).get("kind") == "raw-size" and rc == 0 and out.startswith("ferry-canary: OK"),
      (rc, out[:160]))
turn(body_of(1_000, "canaryclear"))

# E. byte-identical forwarding: the same body with and without the alarm
same = body_of(2_100_000, "same")
Up.bodies.clear()
turn(same)                                              # alarm raised
with_alarm = Up.bodies[-1]
check("forwarding with the alarm raised: upstream received exactly one body", len(Up.bodies) == 1)
_real_limit = srv.RAW_SIZE_ALARM_CHARS
srv.RAW_SIZE_ALARM_CHARS = 10 ** 12                     # the SAME body, no alarm possible
turn(same)
srv.RAW_SIZE_ALARM_CHARS = _real_limit
without_alarm = Up.bodies[-1]
check("the body forwarded is byte-identical with and without the alarm (T1: an instrument changes nothing)",
      with_alarm == without_alarm and len(Up.bodies) == 2, (with_alarm[:12], without_alarm[:12]))
check("...and equals the re-serialised body the client sent (nothing injected, nothing curated)",
      with_alarm == hashlib.sha256(json.dumps(json.loads(same)).encode()).hexdigest())
turn(body_of(1_000, "reset"))                           # back to a clean slot

# F. control: the threshold check planted away -> 2.1M raises nothing.
# This is what proves A-D measure the feature and not the harness: with the
# check gone the positive assertions above would FAIL, and here nothing fires.
check("control precondition: the slot is empty before the plant", health().get("alarm") is None)
_real_check = srv._check_raw_size
srv._check_raw_size = lambda n: None
n_rows = len(alarm_rows())
turn(body_of(2_100_000, "planted"))
srv._check_raw_size = _real_check
check("control: threshold check planted away -> NO alarm at 2.1M, no row, status still ok "
      "(so the raw-size assertions above depend on the feature, and would FAIL without it)",
      health().get("alarm") is None and len(alarm_rows()) == n_rows and (status() or {}).get("ok") is True,
      (health().get("alarm"), len(alarm_rows()) - n_rows))

# G. the proxy's own fallback: a configured limit is honoured; an unusable one
# never breaks the proxy (ferry_config refuses it first; this is the second wall)
check("an in-proxy configured limit is read from the tags block", srv._tags_int({"raw_size_alarm_chars": 7}, "raw_size_alarm_chars") == 7)
check("...and an unusable value falls back to the default, which is OFF (None), rather than crash",
      srv._tags_int({"raw_size_alarm_chars": "2M"}, "raw_size_alarm_chars") is None
      and srv._tags_int({"raw_size_alarm_chars": True}, "raw_size_alarm_chars") is None)
check("no block at all -> the limit is None (OFF until T41 measures it)",
      srv._tags_int({}, "raw_size_alarm_chars") is None)

# H. THE DEFAULT IS OFF: with no tags block, a 2.1M main turn raises NOTHING (Forge, PR #7:
# an absolute default fired on a healthy mind). Control: the same turn with the limit set raises.
_saved = srv.RAW_SIZE_ALARM_CHARS
srv.RAW_SIZE_ALARM_CHARS = None
srv._alarm = None
_n0 = len(alarm_rows())
srv._check_raw_size(2_100_000)
check("DEFAULT OFF: 2.1M chars with the limit unset -> no alarm, no row",
      srv._alarm is None and len(alarm_rows()) == _n0, (srv._alarm, len(alarm_rows()) - _n0))
srv.RAW_SIZE_ALARM_CHARS = 2_000_000
srv._check_raw_size(2_100_000)
check("control: the same 2.1M with the limit SET -> raw-size raised (the instrument works when on)",
      (srv._alarm or {}).get("kind") == "raw-size", srv._alarm)
srv._alarm = None; srv.RAW_SIZE_ALARM_CHARS = _saved

# I. T40 RAW vs WIRE IN ONE REQUEST: a 2.1M-char raw body whose wire is ~500k after a tags
# OVERLAY (card T40: "a calm-looking wire must never hide it"). A REAL proxy (tests/_tags_proxy)
# with tags ENABLED and raw_size_alarm_chars 2,000,000; the keepalive rule is configured with a
# synthetic 100,000-char prompt, and the history carries 17 such keepalive groups: 16 leave the
# wire as the kind (about 1.6M chars), the newest stays. The alarm must read the RAW size.
# CONTROL: a COPY of the tree whose server.py checks the size of the WIRE instead (after the
# overlay): no alarm at ~500k -- the claim fails. The module under test is never edited.
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tpx  # noqa: E402
import _tags_fixtures as tfx  # noqa: E402

BIG_PROMPT = "[keepalive check] synthetic oversized prompt for T40. " + ("z" * 99_946)


def big_keepalive():
    g = tfx.keepalive_group()
    g[0]["content"][0]["text"] = BIG_PROMPT
    return g


T40_HIST = tfx.slab(3)
for _ in range(17):
    T40_HIST += big_keepalive()
T40_HIST += [m for m in messages_of(390_000, "t40-filler") if m["content"]]
if T40_HIST[-1]["role"] == "user":
    T40_HIST.append({"role": "assistant", "content": [{"type": "text", "text": "ok"}]})
T40_HIST += tfx.event("go")
T40_RAW = srv.compressor._count_chars(T40_HIST)
T40_BLOCK = {"enabled": True, "kill_switch": str(root / "t40-fleet" / "kill"), "raw_size_alarm_chars": 2_000_000,
             "rules": [{"name": "keepalive-check", "prompt": BIG_PROMPT}]}
T40_PROCS = []


def t40_run(name, tree=REPO):
    rec = tpx.Recorder()
    p = tpx.start_proxy(root, name, T40_BLOCK, rec.port, T40_PROCS, tree=tree)
    tpx.send(p.port, tfx.payload(T40_HIST), session="sess-t40")
    tpx.wait_until(lambda: len(tpx.request_rows(p.data)) >= 1)
    h = tpx.health(p.port)
    st = json.load(open(p.data / "status.json")) if (p.data / "status.json").exists() else {}
    rows = tpx.request_rows(p.data)
    marks = tpx.marks(rows[-1]) if rows else []
    out = {"health": h, "status": st, "wire": srv.compressor._count_chars(rec.last["messages"]) if rec.last else None,
           "wire_n": rec.last["n"] if rec.last else None,
           "raw_mark": next((m for m in marks if m.startswith("raw_chars=")), None),
           "alarm_rows": [r for r in tpx.rows_of(p.data) if r["event"] == "alarm" and "raw-size" in (r.get("note") or "")]}
    p.stop()
    return out


def t40_claim(o):
    a = o["health"].get("alarm") or {}
    return (a.get("kind") == "raw-size" and a.get("raw_chars") == T40_RAW and a.get("limit") == 2_000_000
            and (o["status"] or {}).get("ok") is False and len(o["alarm_rows"]) == 1)


try:
    check(f"T40 raw/wire setup: the raw history is {T40_RAW:,} chars (over the 2,000,000 limit)",
          2_050_000 <= T40_RAW <= 2_200_000, T40_RAW)
    o40 = t40_run("t40-real")
    check("T40 raw/wire setup: tags ON at the proxy, the keepalive rule loaded",
          (o40["health"].get("tags") or {}).get("state") == "on"
          and "keepalive-check" in ((o40["health"].get("tags") or {}).get("rules") or []), o40["health"].get("tags"))
    check(f"T40 raw/wire setup: the overlay removed 16 keepalive groups: the stub received {o40['wire_n']} of "
          f"{len(T40_HIST)} messages, {o40['wire']:,} chars (about 500k, under the limit)",
          o40["wire_n"] == len(T40_HIST) - 64 and o40["wire"] is not None and 400_000 <= o40["wire"] <= 600_000,
          (o40["wire_n"], o40["wire"]))
    check(f"T40 raw/wire: ONE request, wire ~500k, raw {T40_RAW:,}: /health.alarm is raw-size with raw_chars == the RAW "
          "count and limit 2,000,000; status.json ok:false; exactly one raw-size alarm row",
          t40_claim(o40), (o40["health"].get("alarm"), (o40["status"] or {}).get("ok"), len(o40["alarm_rows"])))
    check("T40 raw/wire: the request row's raw_chars= mark is the RAW count, not the wire",
          o40["raw_mark"] == f"raw_chars={T40_RAW}", (o40["raw_mark"], o40["wire"]))
    needle = "                wire_chars = compressor._count_chars(_wire)\n"
    tree40, prob40 = tpx.plant_tree(root, "plant-t40-wire", {"proxy/server.py": [
        ("            _check_raw_size(raw_chars)      # an instrument on the RAW size; changes nothing\n",
         "            pass  # PLANTED: the raw-size check moved to the wire\n"),
        (needle, needle + "                _check_raw_size(wire_chars)  # PLANTED: reads the WIRE\n")]})
    oc40 = t40_run("t40-plant", tree40) if not prob40 else None
    check("CONTROL (must FAIL T40 raw/wire): a tree copy whose proxy checks the WIRE size raises NO alarm for the same "
          "request (the calm wire hides the 2.1M transcript)",
          not prob40 and oc40["wire_n"] == len(T40_HIST) - 64 and oc40["health"].get("alarm") is None
          and not t40_claim(oc40), (prob40, oc40 and oc40["health"].get("alarm")))
except tpx.CouldNotLook as e:
    check(f"T40 raw/wire: COULD-NOT-LOOK ({e})", False)
finally:
    tpx.stop_all(T40_PROCS)


px.shutdown()
up.shutdown()
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
