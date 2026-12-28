#!/usr/bin/env python3
"""metrics.csv says whose curation a row is about (2026-12-28).

curation, archive_write and plan rows had blank `session` and `stream` columns, so a helper's curation counted as the mind's: 86
"curations" of one mind, 28 of them its own. They have those of the request that started the curation, spelt as in its own row.

  TOGETHER   a real proxy: a mind and two helpers over the trigger at the same moment, curations overlapping. Each curation's three rows
             name one conversation, and the archive lines it wrote hold that conversation's words and no other's
  EMERGENCY  the provider refuses the FIRST request of a mind, and of a helper: curated before any row of theirs is written
  FORCED     a page made private behind a stored prefix forces a re-curation: the mind's
  SIDE       the fourth call in a row without the tools starts a curation: `side`, as its request row
  BLANK      no session header: blank session; a curation that nobody named: both blank, never guessed
  HEADER     byte for byte as before
  Control: the tree before, from history: every one of these rows is blank

Run: python3 tests/test_curation_rows.py      (stdlib only)
"""
import csv
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
from _tags_s3 import Checker, asst, honest, user, work  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-curation-rows-")).resolve()
PROCS = []
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))    # interrupted: the `finally` below stops the proxies
H1, H2, H3 = "a1b2c3d4e5f60718293a", "a99887766554433221100", "ae0e0e0e0e0e0e0e0e0e"
MIND = "0aa1b2c3-1111-4222-8333-444455556666"
KINDS = ("curation", "archive_write", "plan")


class Stub(BaseHTTPRequestHandler):
    """Counts what it is sent. OVER in the last message: 30,000 tokens more. TOOBIG: refused, as long as no prefix stands at the head."""
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        ms = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"]
        last, curated = json.dumps(ms[-1]), "[ROLLING_CONTEXT" in json.dumps(ms[0])
        if "TOOBIG" in last and not curated:
            status, ctype = 400, "application/json"
            out = b'{"type":"error","error":{"type":"invalid_request_error","message":"prompt is too long: 250000 tokens > 200000 maximum"}}'
        else:
            n = honest(ms) + (30000 if "OVER" in last else 0)
            ev = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "m", "content": [],
                                                        "usage": {"input_tokens": n, "output_tokens": 1}}},
                  {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}}, {"type": "message_stop"}]
            status, ctype, out = 200, "text/event-stream", "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


class Mine:
    """One conversation: every message of it carries its word."""

    def __init__(self, px, word, session=MIND, agent=None, n=26):
        self.px, self.word, self.session, self.agent = px, word, session, agent
        self.hist = [self.mark(m) for m in work(n, "w", chars=900)] + [user(f"{word} go")]
        self.names = (session, f"agent:{agent[:12]}:main" if agent else "main")

    def mark(self, m):
        return json.loads(json.dumps(m).replace("lorem", self.word).replace("ok w-", f"ok {self.word}-"))

    def send(self, text=None, tools=fx.TOOLS_MAIN):
        if text:
            self.hist += [asst(f"{self.word} k"), user(f"{self.word} {text}")]
        head = {"x-claude-code-agent-id": self.agent} if self.agent else {}
        tp.send(self.px.port, fx.payload(self.hist, tools=tools), session=self.session, extra_headers=head)


def rows(data, *events):
    with open(Path(data) / "metrics.csv", encoding="utf-8", newline="") as f:
        return [r for r in csv.DictReader(f) if not events or r["event"] in events]


def curations(data):
    """[{cycle, names: {event: (session, stream)}, words: whose words stand in the archive lines it wrote}], by cycle."""
    out, plans = [], rows(data, "plan")
    for c in rows(data, "curation"):
        a = next(r for r in rows(data, "archive_write") if r["cycle"] == c["cycle"])
        # `plan` has no cycle: the first one behind the archive row, at the same count
        p = next((r for r in plans if int(r["seq"]) > int(a["seq"]) and r["context_tokens"] == c["context_tokens"]), None)
        m = re.match(r"(archive_\d+\.jsonl)#L(\d+)-L(\d+)", a["note"])
        lines = (Path(data) / "archive" / m[1]).read_text(encoding="utf-8").splitlines()[int(m[2]) - 1:int(m[3])]
        out.append({"cycle": int(c["cycle"]), "names": {r["event"]: (r["session"], r["stream"]) for r in (c, a, p) if r},
                    "words": sorted({w for ln in lines for w in re.findall(r"WORD[A-Z0-9]+", ln)}), "at": c["context_tokens"]})
    return out


def start(name, tree, block=None, **env):
    return tp.start_proxy(root, name, block, UP.server_port, PROCS, tree=tree, trigger=30000, target=16000,
                          extra_env={"ROLLING_CONTEXT_MIN_INTERVAL": "0", "ROLLING_CONTEXT_MAX_CYCLES": "50", "FERRY_TEST_HOOKS": "1", **env})


def log_of(name):
    return (root / name / "debug.log").read_text(encoding="utf-8", errors="replace")


def stories(name, tree):
    o, px = {}, start(name, tree, FERRY_TEST_SLOW_CURATION="1.5")
    # ---- TOGETHER
    all3 = [Mine(px, "WORDMIND"), Mine(px, "WORDONE", agent=H1), Mine(px, "WORDTWO", agent=H2)]
    for c in all3:
        c.send()
    for _ in range(12):                                   # a helper waits while the helpers' lane is taken: it asks again, as it would
        done = {w for c in curations(px.data) for w in c["words"]}
        if len(done) == 3:
            break
        [c.send("next") for c in all3 if c.word in done]  # (its curation lands, and the lane is free again)
        todo = [threading.Thread(target=c.send, args=("OVER",)) for c in all3 if c.word not in done]
        [t.start() for t in todo], [t.join() for t in todo]
        tp.wait_until(lambda: log_of(name).count("[BG] Starting") == log_of(name).count("[BG] Compression ready"), timeout=20)
        time.sleep(0.2)
    at, most = 0, 0
    for ln in log_of(name).splitlines():
        at += ("[BG] Starting" in ln) - ("[BG] Compression ready" in ln)
        most = max(most, at)
    o["at once"], o["together"] = most, curations(px.data)
    o["requests"] = sorted({(r["session"], r["stream"]) for r in rows(px.data, "request")})
    # ---- EMERGENCY: nothing of these two was ever seen before
    first = [Mine(px, "WORDFIRST", session="0bb-new-session"), Mine(px, "WORDHELPER", session="0bb-new-session", agent=H3)]
    n = len(curations(px.data))
    for c in first:
        c.hist[-1] = user(f"{c.word} TOOBIG")
        c.send()
    o["emergency"], o["refused"] = curations(px.data)[n:], log_of(name).count("curating NOW and retrying once")
    o["emergency requests"] = [(r["session"], r["stream"]) for r in rows(px.data, "request")][-2:]
    # ---- SIDE
    s = Mine(px, "WORDSIDE", session="0cc-side-session")
    s.send()
    n = len(curations(px.data))
    for _ in range(4):
        s.send("OVER", tools=[])
    tp.wait_until(lambda: len(curations(px.data)) > n, timeout=20)
    o["side"], o["side request"] = curations(px.data)[n:], rows(px.data, "request")[-1]["stream"]
    s.send("next")
    # ---- BLANK: a client that names no session
    tp.wait_until(lambda: log_of(name).count("[BG] Starting") == log_of(name).count("[BG] Compression ready"), timeout=20)
    b, n = Mine(px, "WORDNOBODY", session=""), len(curations(px.data))
    b.send()
    for k in range(6):
        b.send("OVER")
        if tp.wait_until(lambda: len(curations(px.data)) > n, timeout=4):
            break
    o["no session"], o["no session request"] = curations(px.data)[n:], [(r["session"], r["stream"]) for r in rows(px.data, "request")][-1]
    o["header"] = (px.data / "metrics.csv").read_bytes().split(b"\n")[0].decode()
    px.stop()
    return o


def forced(name, tree):
    """The stored ack carries a tool call of a run; the run is made private: the raw history is curated again, by force."""
    px = start(name, tree, {"enabled": True, "kill_switch": str(root / "no-switch"), "capacity_margin_tokens": 500})
    m = Mine(px, "WORDFORCED", n=8)

    def run(a, b):
        return [x for i in range(a, b) for x in (
            {"role": "assistant", "content": [{"type": "text", "text": f"WORDFORCED step {i}"}, {"type": "tool_use", "id": f"toolu_{i:03d}", "name": "Bash",
                                                                                                 "input": {"command": f"echo {i} " + "c" * 500}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"toolu_{i:03d}", "content": "r" * 1500}]})]
    m.hist = m.hist[:-1] + [user("WORDFORCED RUNSEL start the run")] + run(0, 20)
    real = m.hist
    for more in ([], run(20, 40)):
        m.hist = real = real + more
        n = log_of(name).count("[BG] Compression ready")
        # the last message of a run is a tool result: OVER goes into its text
        last = json.loads(json.dumps(real[-1]).replace('"content": "r', '"content": "OVER r', 1))
        m.hist = real = real[:-1] + [last]
        m.send()
        tp.wait_until(lambda: log_of(name).count("[BG] Compression ready") > n, timeout=30)
    m.send("next")
    env = dict(os.environ, CLAUDE_CODE_SESSION_ID=MIND)
    q = subprocess.run([sys.executable, str(Path(tree) / "proxy" / "ferry_tag.py"), "--data", str(px.data), "add", "private", "--grep", "RUNSEL"], env=env,
                       capture_output=True, text=True, timeout=60)
    m.hist += tp.ran(q.stdout, ["add", "private", "--grep", "RUNSEL"])       # the command and its answer stand in the mind's own history
    n = len(curations(px.data))
    m.send("a")
    tp.wait_until(lambda: len(curations(px.data)) > n and len(rows(px.data, "plan")) > n, timeout=30)
    o = {"queued": q.returncode, "forced": log_of(name).count("private-recurate: forcing a re-curation"), "rows": curations(px.data)[n:]}
    px.stop()
    return o


NOBODY = r"""
import csv, os, sys
sys.path.insert(0, sys.argv[1] + "/proxy")
os.environ.update(FERRY_DATA=sys.argv[2], ROLLING_CONTEXT_CURATION="ferry")
import curation
t = [{"role": "user", "content": f"turn {i}"} for i in range(6)]
curation.FerryCurationProducer(sys.argv[2]).produce(t, 0, 4, real_tokens=99)
print([(r["event"], r["session"], r["stream"]) for r in csv.DictReader(open(sys.argv[2] + "/metrics.csv"))])
"""


def whose(got, want):
    """Do these curations carry exactly the names in `want` ({word: (session, stream)}), on all three rows, and wrote only that one's words?"""
    return sorted(w for c in got for w in c["words"]) == sorted(want) and all(
        len(c["words"]) == 1 and sorted(c["names"]) == sorted(KINDS) and set(c["names"].values()) == {want[c["words"][0]]} for c in got)


try:
    UP = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=UP.serve_forever, daemon=True).start()
    before, sha = tp.history_tree_before(root, "before", "def _row_names(", "proxy/server.py")
    check(f"the control tree is the parent of the change, from history ({str(sha)[:10]})", before is not None, sha)
    new, old = stories("now", REPO), stories("old", before)
    helper = lambda a: f"agent:{a[:12]}:main"  # noqa: E731
    print("TOGETHER")
    check("setup: two curations ran at the same time, three in all, one of each conversation", new["at once"] == 2 and len(new["together"]) == 3, (new["at once"], new["together"]))
    check("each one's three rows name the conversation whose words it archived, and no other's words are there", whose(new["together"], {
        "WORDMIND": (MIND, "main"), "WORDONE": (MIND, helper(H1)), "WORDTWO": (MIND, helper(H2))}), new["together"])
    check("spelt as in the request rows: the same three names", new["requests"] == sorted({n for c in new["together"] for n in c["names"].values()}), new["requests"])
    print("EMERGENCY")
    check("the first request of a mind and of a helper is refused, curated, and answered; its rows name it, as the request rows after them", new["refused"] == 2
          and whose(new["emergency"], {"WORDFIRST": ("0bb-new-session", "main"), "WORDHELPER": ("0bb-new-session", helper(H3))})
          and new["emergency requests"] == [("0bb-new-session", "main"), ("0bb-new-session", helper(H3))], (new["refused"], new["emergency"], new["emergency requests"]))
    print("FORCED")
    f, fo = forced("forced", REPO), forced("forced-old", before)
    check("a forced re-curation: the mind's", f["queued"] == 0 and f["forced"] == 1 and f["rows"] and all(
        sorted(c["names"]) == sorted(KINDS) and set(c["names"].values()) == {(MIND, "main")} and c["words"] == ["WORDFORCED"] for c in f["rows"]), f)
    print("SIDE")
    check("started by a call without the tools: `side`, as that request's row", new["side request"] == "side" and whose(new["side"], {"WORDSIDE": ("0cc-side-session", "side")}), new["side"])
    print("BLANK")
    check("no session header: a blank session, as in its request row", new["no session request"] == ("", "main") and whose(new["no session"], {"WORDNOBODY": ("", "main")}),
          (new["no session request"], new["no session"]))
    (root / "nobody").mkdir()
    r = subprocess.run([sys.executable, "-c", NOBODY, str(REPO), str(root / "nobody")], capture_output=True, text=True, timeout=60)
    check("a curation that nobody named: both blank", r.stdout.strip() == "[('curation', '', ''), ('archive_write', '', '')]", (r.stdout, r.stderr[-300:]))
    print("HEADER")
    check("the header is byte for byte the one before", new["header"] == old["header"] and new["header"].endswith(",seq,session,stream"), (new["header"], old["header"]))
    blank = [n for c in old["together"] + old["emergency"] + old["side"] + fo["rows"] for n in c["names"].values()]
    check(f"CONTROL (must FAIL all of it): before, all {len(blank)} rows of the same curations were blank", len(blank) >= 18 and set(blank) == {("", "")}, sorted(set(blank)))
except tp.CouldNotLook as e:
    print(f"COULD-NOT-LOOK: {e}")
    check("the proxies came up", False, e)
finally:
    tp.stop_all(PROCS)
    if check.failed or not check.passed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed or not check.passed else 0)
