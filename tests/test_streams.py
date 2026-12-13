#!/usr/bin/env python3
"""F3: each request row says which STREAM it is, and streams never poison each
other's delta chains (Zara-c207, 2026-11-28).

Her case: a curation runs; a post-turn SIDE call (full history, 0 tools, not
streaming) arrives first, then the MAIN loop's curated request. With one chain
per session, the side call became the baseline and the main loop's real drop
read as "unexplained" -> labelled interleaved. 36 of 36 of hers were.
"""
import csv
import os
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "proxy"))
os.environ.setdefault("ROLLING_CONTEXT_LOG", os.devnull)
import metrics  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({ctx})" if ctx else ""))


d = tempfile.mkdtemp(prefix="ferry-streams-")
path = os.path.join(d, "metrics.csv")
w = metrics.MetricsWriter(path)
MAIN, SIDE = "opus/187t/s", "opus/0t/n"
w.row("request", session="S1", stream_key=MAIN, stream="main", context_tokens=800_000)
w.row("curation", cycle=1)
w._cycle = 1
# her real timeline (21-forensics): side call first (curated), then the main
# loop keeps growing on uncurated held state, THEN its curated request lands.
w.row("request", session="S1", stream_key=SIDE, stream="side", context_tokens=363_000)
w.row("request", session="S1", stream_key=MAIN, stream="main", context_tokens=837_000)
w.row("request", session="S1", stream_key=MAIN, stream="main", context_tokens=390_000, note="injected")
w.row("request", session="S1", stream_key=MAIN, stream="main", context_tokens=395_000)
rows = list(csv.DictReader(open(path)))
req = [r for r in rows if r["event"] == "request"]
check("every request row carries its session", all(r["session"] == "S1" for r in req), [r["session"] for r in req])
check("...and its stream label", [r["stream"] for r in req] == ["main", "side", "main", "main", "main"], [r["stream"] for r in req])
check("Zara's case: the main loop's curated request (390k) is NOT 'interleaved'",
      "interleaved" not in (req[3]["note"] or ""), req[3]["note"])
check("the next main step chains on the MAIN baseline (+5000), not the side call's",
      req[4]["tokens_in"] == "5000", req[4]["tokens_in"])

# control: with ONE chain per session (the old behaviour) the same rows mislabel
d2 = tempfile.mkdtemp(prefix="ferry-streams-old-")
p2 = os.path.join(d2, "metrics.csv")
w2 = metrics.MetricsWriter(p2)
for ctx, cyc, note in ((800_000, 0, ""), (363_000, 1, "injected"), (837_000, 1, ""), (390_000, 1, "")):
    w2._cycle = cyc
    w2.row("request", session="S1", context_tokens=ctx, note=note)   # old keying, and no
    # injected mark on the main landing: the information the old rule lacked
old = [r for r in csv.DictReader(open(p2)) if r["event"] == "request"]
check("control: without stream keys the main request IS mislabelled interleaved",
      "interleaved" in (old[3]["note"] or ""), old[3]["note"])

# header upgrade: a file written under the OLD header gets the new one, data intact
d3 = tempfile.mkdtemp(prefix="ferry-streams-up-")
p3 = os.path.join(d3, "metrics.csv")
oldh = ",".join(metrics.HEADER[:metrics.HEADER.index("seq") + 1])
with open(p3, "w") as f:
    f.write(oldh + "\n2026-11-01T00:00:00Z,request,,1000,,,,,,opus,,,1\n")
os.chmod(p3, 0o600)
metrics.MetricsWriter(p3)
lines = open(p3).read().splitlines()
check("old header upgraded to the current one", lines[0] == metrics.HEADER_LINE, lines[0])
check("...old data row intact", lines[1] == "2026-11-01T00:00:00Z,request,,1000,,,,,,opus,,,1", lines[1])
if os.name != "nt":   # POSIX modes only; Windows reports 0o666 and privacy is the profile ACL (Lantern)
    check("...file mode kept (0600)", oct(os.stat(p3).st_mode & 0o777) == "0o600", oct(os.stat(p3).st_mode & 0o777))
with open(p3 + ".foreign", "w") as f:
    f.write("a,b,c\n1,2,3\n")
metrics.MetricsWriter(p3 + ".foreign")
check("control: a file that is not ours is left alone", open(p3 + ".foreign").read() == "a,b,c\n1,2,3\n")


# control: a NON-injected drop with no curation is still interleaved (the
# subagent/side-query guard must keep working)
d4 = tempfile.mkdtemp(prefix="ferry-streams-sub-")
w4 = metrics.MetricsWriter(os.path.join(d4, "metrics.csv"))
w4.row("request", session="S9", stream_key=MAIN, context_tokens=120_000)
w4.row("request", session="S9", stream_key=MAIN, context_tokens=4_000)
r4 = [r for r in csv.DictReader(open(os.path.join(d4, "metrics.csv"))) if r["event"] == "request"]
_ok = "interleaved" in (r4[1]["note"] or "") and r4[1]["tokens_in"] == ""
print(("  ok   " if _ok else "  FAIL ") + "control: an un-injected, unexplained drop is still interleaved, delta blank")
passed += _ok; failed += (not _ok)


# ---- Forge's hardening: a row appended DURING the upgrade must survive ----
d5 = tempfile.mkdtemp(prefix="ferry-streams-race-")
p5 = os.path.join(d5, "metrics.csv")
with open(p5, "w") as f:
    f.write(oldh + "\n2026-11-01T00:00:00Z,request,,1000,,,,,,opus,,,1\n")
_real_fsync = metrics.os.fsync
_fired = []
def _racing_fsync(fd):
    _real_fsync(fd)
    if not _fired:                         # once: another process appends NOW
        _fired.append(1)
        time.sleep(0.01)                   # make mtime_ns move on coarse clocks
        with open(p5, "a") as g:
            g.write("2026-11-01T00:00:01Z,fetch,,,,,,,,,,ptr#L1,\n")
metrics.os.fsync = _racing_fsync
try:
    metrics.MetricsWriter(p5)
finally:
    metrics.os.fsync = _real_fsync
l5 = open(p5).read().splitlines()
check("a row appended mid-upgrade is NOT lost (re-stat + retry)", any(",fetch," in x for x in l5), l5)
check("...and the header still ends up upgraded", l5[0] == metrics.HEADER_LINE, l5[0])
check("...no .tmp left behind", not os.path.exists(p5 + ".tmp"))

import importlib.util as _u2
_fs = _u2.spec_from_file_location("ferry_fetch_hdr", REPO / "core" / "fetch.py")
_fm = _u2.module_from_spec(_fs); _fs.loader.exec_module(_fm)
check("ferry-fetch's header == the proxy's (a fresh file is born current)",
      _fm.METRICS_HEADER == metrics.HEADER, (_fm.METRICS_HEADER[-3:], metrics.HEADER[-3:]))

# ---- the classifier (server.classify_stream) -------------------------------
import importlib.util as _u
_td = tempfile.mkdtemp(prefix="ferry-cls-")
os.makedirs(os.path.join(_td, ".claude"))
os.environ.update(HOME=_td, FERRY_DATA=os.path.join(_td, "fd"), ROLLING_CONTEXT_PORT="15799")
_sp = _u.spec_from_file_location("ferry_server_cls", REPO / "proxy" / "server.py")
_srv = _u.module_from_spec(_sp); _sp.loader.exec_module(_srv)
c = _srv.classify_stream
_res = [
    ("main loop: full tools, streaming, no agent id -> main", c("", 187, True, "S", "opus")[0] == "main"),
    ("side call: 0 tools, not streaming -> side", c("", 0, False, "S", "opus")[0] == "side"),
    # Zara's concern: a subagent with the IDENTICAL tool set (measured header decides)
    ("subagent with the main loop's 187 tools -> agent:, NOT main",
     c("a0296d9bf47cfc770", 187, True, "S", "opus")[0].startswith("agent:")),
    # Forge (Den): subagents have side calls too -> split inside the agent
    ("an agent's full-tools streaming request -> agent:<id>:main",
     c("agentX", 51, True, "S", "opus")[0] == "agent:agentX:main"),
    ("...its 0-tool side call -> agent:<id>:side, on a DIFFERENT chain",
     c("agentX", 0, False, "S", "opus")[0] == "agent:agentX:side"
     and c("agentX", 0, False, "S", "opus")[1] != c("agentX", 51, True, "S", "opus")[1]),
    ("each agent gets its own chain", c("aaa", 187, True, "S", "opus")[1] != c("bbb", 187, True, "S", "opus")[1]),
    ("control: main loop still main after agents were seen", c("", 187, True, "S", "opus")[0] == "main"),
]
for _d, _ok in _res:
    print(("  ok   " if _ok else "  FAIL ") + _d)
    passed += _ok; failed += (not _ok)
print(f"\n{passed} passed, {failed} failed (incl. classifier)")
sys.exit(1 if failed else 0)
