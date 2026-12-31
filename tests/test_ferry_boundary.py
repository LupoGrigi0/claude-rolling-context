#!/usr/bin/env python3
"""tools/ferry-boundary on a synthetic STOPPED session (no Claude Code needed).

Lossless by construction: the summary is Ferry's stored prefix; everything after
the last archived record is kept verbatim; nothing is rewritten, two records are
appended. Refuses a half-written last line (session still running) and an
untested Claude Code version unless the steward names it.
"""
import json
import re
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOL = REPO / "tools" / "ferry-boundary"
passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({ctx})" if ctx else ""))


INDEX = "CARRY+INDEX\n- [user] turn 0 \u2192 archive_20261201.jsonl#L1\n- [assistant] turn 3 \u2192 {}\n[/ROLLING_CONTEXT_SUMMARY]"


def make(root, version="2.1.285"):
    root.mkdir(parents=True, exist_ok=True)
    data = root / "ferry-data"; (data / "archive").mkdir(parents=True)
    texts = [f"turn {i}: " + "x" * 300 for i in range(10)]
    recs, parent = [], None
    for i, t in enumerate(texts):
        u = str(uuid.uuid4())
        recs.append({"type": "user" if i % 2 == 0 else "assistant", "uuid": u, "parentUuid": parent,
                     "sessionId": "s1", "version": version, "isSidechain": False,
                     "message": {"role": "user" if i % 2 == 0 else "assistant",
                                 "content": [{"type": "text", "text": t}]}})
        parent = u
    proj = root / ".claude" / "projects" / "p"; proj.mkdir(parents=True)
    j = proj / "s1.jsonl"
    j.write_text("".join(json.dumps(r) + "\n" for r in recs))
    # Ferry archived turns 0..3; its stored prefix is the carry + index
    with open(data / "archive" / "archive_20261201.jsonl", "w") as f:
        for i in range(4):
            f.write(json.dumps({"role": recs[i]["message"]["role"], "content": recs[i]["message"]["content"]}) + "\n")
    (data / "proxy-state.json").write_text(json.dumps(
        [{"original_hashes": ["h"], "prefix": [{"role": "user", "content": INDEX.format("archive_20261201.jsonl#L4")},
                                               {"role": "assistant", "content": "ack"}]}]))
    return j, data, len(j.read_bytes())


def run(*a, env=None):
    return subprocess.run([sys.executable, str(TOOL), *a], capture_output=True, text=True,
                          env={**os.environ, **(env or {})}, timeout=60)


root = Path(tempfile.mkdtemp(prefix="ferry-bnd-"))
j, data, size0 = make(root / "a")
r = run("--jsonl", str(j), "--ferry-data", str(data))
check("dry run finds the archive point exactly once", "matches found: 1" in r.stdout, r.stdout + r.stderr)
check("...drop 4 (archived), keep 6 verbatim", "drop (already archived): 4" in r.stdout and "keep verbatim:           6" in r.stdout, r.stdout)
check("...and writes nothing", len(j.read_bytes()) == size0)
before = j.read_bytes()
r = run("--jsonl", str(j), "--ferry-data", str(data), "--write")
lines = j.read_text().splitlines()
check("--write appends exactly two records, rewriting nothing",
      len(lines) == 12 and j.read_bytes()[:len(before)] == before, (len(lines), r.stderr))
bk = [p for p in j.parent.iterdir() if ".pre-boundary." in p.name]
check("...after writing a backup first, byte-identical to the original, and naming it",
      len(bk) == 1 and bk[0].read_bytes() == before and str(bk[0]) in r.stdout, (bk, r.stdout[-200:]))
b, s = json.loads(lines[-2]), json.loads(lines[-1])
check("...a compact_boundary whose preserved segment starts after the archive point",
      b.get("subtype") == "compact_boundary"
      and b["compactMetadata"]["preservedSegment"]["headUuid"] == json.loads(lines[4])["uuid"], b.get("compactMetadata"))
check("...and a summary that is Ferry's stored prefix", s.get("isCompactSummary") and "CARRY+INDEX" in s["message"]["content"])

j2, data2, _ = make(root / "b")
with open(j2, "a") as f:
    f.write('{"type": "user", "uuid": "half')          # session still writing
r = run("--jsonl", str(j2), "--ferry-data", str(data2), "--write")
check("a half-written last line is refused (stop the session first)", r.returncode == 2 and "incomplete" in r.stderr, r.stderr)

# Lodestone (Windows review): LF on every OS, and a last line with no "\n" is not glued.
j5, data5, _ = make(root / "e")
raw = j5.read_bytes()
j5.write_bytes(raw.rstrip(b"\n"))                      # a valid last record, no final newline
r = run("--jsonl", str(j5), "--ferry-data", str(data5), "--write")
out = j5.read_bytes()
recs = []
bad = 0
for ln in out.split(b"\n"):
    if ln.strip():
        try:
            recs.append(json.loads(ln))
        except ValueError:
            bad += 1
check("no final newline: written, and every line still parses (nothing glued)",
      r.returncode == 0 and bad == 0 and recs[-2].get("subtype") == "compact_boundary", (r.returncode, bad, r.stderr[-200:]))
check("...the appended lines end in LF, never CRLF", out.endswith(b"}\n") and b"\r\n" not in out[len(raw) - 1:])
check("the liveness probe is Ferry's Windows-safe one (no os.kill call in the tool)",
      "os.kill(" not in (REPO / "tools" / "ferry-boundary").read_text().split("# NEVER os.kill")[0])

# Forge: a RUNNING session with a complete last line must be refused too.
j4, data4, _ = make(root / "d")
sess = root / "d" / ".claude" / "sessions"; sess.mkdir(parents=True)
(sess / f"{os.getpid()}.json").write_text(json.dumps({"pid": os.getpid(), "sessionId": "s1"}))
r = run("--jsonl", str(j4), "--ferry-data", str(data4), "--write")
check("a live Claude Code session record for this session id -> refused, naming it",
      r.returncode == 2 and "RUNNING" in r.stderr and str(os.getpid()) in r.stderr, r.stderr)
check("...and nothing was written or backed up", not [p for p in j4.parent.iterdir() if ".pre-boundary." in p.name])
fh = open(j4, "a")                                   # a process holding the transcript open
(sess / f"{os.getpid()}.json").unlink()
r = run("--jsonl", str(j4), "--ferry-data", str(data4), "--write")
fh.close()
check("a process holding the transcript open -> refused" + ("" if os.path.isdir("/proc") else " (SKIP: no /proc)"),
      (not os.path.isdir("/proc")) or (r.returncode == 2 and "has the transcript open" in r.stderr), r.stderr)

j3, data3, _ = make(root / "c", version="9.9.9")
r = run("--jsonl", str(j3), "--ferry-data", str(data3))
check("an untested Claude Code version is refused", r.returncode == 2 and "9.9.9" in r.stderr, r.stderr)
r = run("--jsonl", str(j3), "--ferry-data", str(data3), env={"FERRY_BOUNDARY_VERSIONS": "9.9.9"})
check("...unless the steward names it (FERRY_BOUNDARY_VERSIONS)", "matches found: 1" in r.stdout, r.stdout + r.stderr)

for n, (v, ok) in enumerate((("2.1.358", True), ("2.1.353", False))):      # rehearsed 2026-12-27 / never
    jv, dv, _ = make(root / f"v{n}", version=v)
    r = run("--jsonl", str(jv), "--ferry-data", str(dv), env={"FERRY_BOUNDARY_VERSIONS": ""})
    check(f"{v} is {'accepted' if ok else 'refused'} with nothing named by the steward",
          (r.returncode == 0 and "matches found: 1" in r.stdout) if ok else (r.returncode == 2 and v in r.stderr),
          r.stdout + r.stderr)

# A subagent's curations stand in the same files (Hark, 2026-12-28).
def helpers(root, own_text=None, state_order=("own", "helper")):
    """The helper is curated AFTER the mind: its records end the archive, its prefix is the newest. -> jsonl, data"""
    j, d, _ = make(root)
    with open(d / "archive" / "archive_20261201.jsonl", "a") as f:
        for i in range(4):
            f.write(json.dumps({"role": "user" if i % 2 == 0 else "assistant", "content": f"raven {i}: " + "y" * 300}) + "\n")
    (d / "archive" / "archive_20261201.jsonl.batches").write_text('{"first": 1, "last": 4}\n{"first": 5, "last": 8}\n')     # as Ferry keeps it
    st = json.loads((d / "proxy-state.json").read_text())
    st += [{"original_hashes": ["r"], "prefix": [{"role": "user", "content": "RAVEN" + INDEX.format("archive_20261201.jsonl#L8")}]}]
    (d / "proxy-state.json").write_text(json.dumps(st))
    return j, d


jh, dh = helpers(root / "h")
r = run("--jsonl", str(jh), "--ferry-data", str(dh), "--write")
last = json.loads(jh.read_text().splitlines()[-1])
check("a subagent was curated last: the summary is still the mind's own, and the cut is right",
      r.returncode == 0 and "RAVEN" not in json.dumps(last) and "CARRY+INDEX" in json.dumps(last) and "drop (already archived): 4" in r.stdout and "passed over: 1" in r.stdout,
      r.stdout + r.stderr)
jo, do, _ = make(root / "o")                             # only the subagent's prefix is stored; the mind's own record ends the archive
st = json.loads((do / "proxy-state.json").read_text())
with open(do / "archive" / "archive_20261130.jsonl", "w") as f:
    f.write("".join(json.dumps({"role": q, "content": f"raven {q}: " + "y" * 300}) + "\n" for q in ("user", "assistant")))
st[0]["prefix"][0]["content"] = "RAVEN\n- [assistant] raven \u2192 archive_20261130.jsonl#L2"
(do / "proxy-state.json").write_text(json.dumps(st))
r = run("--jsonl", str(jo), "--ferry-data", str(do), "--write")
check("only a subagent's prefix is stored: refused, nothing written", r.returncode == 2 and "belongs to this conversation" in r.stderr and len(jo.read_text().splitlines()) == 10, r.stdout + r.stderr)

# Parallel tool calls: the archive has all of them, the live chain (parentUuid) only the last; the others are side branches.
jp, dp, _ = make(root / "p")
L = [json.loads(x) for x in jp.read_text().splitlines()]
use = lambda n: {"type": "tool_use", "id": f"t{n}", "name": "Bash", "input": {"c": n}}
res = lambda n: {"type": "tool_result", "tool_use_id": f"t{n}", "content": f"r{n}"}
side = [dict(L[1], uuid="side-1", message={"role": "assistant", "content": [use(1)]}), dict(L[2], uuid="side-2", parentUuid="side-1", message={"role": "user", "content": [res(1)]})]
L[1]["message"]["content"], L[2]["message"]["content"] = [use(2)], [res(2)]
jp.write_text("".join(json.dumps(x) + "\n" for x in L[:1] + side + L[1:]))
arch = [json.loads(x) for x in (dp / "archive" / "archive_20261201.jsonl").read_text().splitlines()]
arch[1]["content"], arch[2]["content"] = [use(1), use(2)], [res(1), res(2)]
(dp / "archive" / "archive_20261201.jsonl").write_text("".join(json.dumps(x) + "\n" for x in arch))
r = run("--jsonl", str(jp), "--ferry-data", str(dp))
check("parallel tool calls before the archive point: still recognised as the mind's own", "drop (already archived): 4" in r.stdout, r.stdout + r.stderr)

# Claude Code's own notes are records with role `system` in the archive and no messages in the transcript (Cairn, 2026-12-28).
def noted(root):
    j, d, _ = make(root)
    f = d / "archive" / "archive_20261201.jsonl"
    A = f.read_text().splitlines()
    note = json.dumps({"role": "system", "content": "a note of Claude Code's"})
    f.write_text("\n".join(A[:2] + [note] + A[2:3] + [note, note] + A[3:]) + "\n")
    p = d / "proxy-state.json"
    p.write_text(p.read_text().replace("archive_20261201.jsonl#L4", "archive_20261201.jsonl#L7"))
    return j, d


jn, dn = noted(root / "n")
r = run("--jsonl", str(jn), "--ferry-data", str(dn))
check("notes of Claude Code's stand between the last archived turns: still recognised as the mind's own", "drop (already archived): 4" in r.stdout and "passed over" not in r.stdout, r.stdout + r.stderr)
before = subprocess.run(["git", "-C", str(REPO), "show", "59852d4:tools/ferry-boundary"], capture_output=True, text=True)
if before.returncode == 0:
    t = root / "before" / "tools"; t.mkdir(parents=True); (root / "before" / "proxy").mkdir()
    (t / "ferry-boundary").write_text(before.stdout); (root / "before" / "proxy" / "tmpfiles.py").write_text((REPO / "proxy" / "tmpfiles.py").read_text())
    r3 = subprocess.run([sys.executable, str(t / "ferry-boundary"), "--jsonl", str(jn), "--ferry-data", str(dn)], capture_output=True, text=True, timeout=60)
    check("CONTROL (must FAIL it): before, the mind's own prefix was not recognised", "drop (already archived): 4" not in r3.stdout, r3.stdout + r3.stderr)

# Words that repeat: turn 9 says what turn 3, the last archived one, said.
jr, dr, _ = make(root / "r")
L = [json.loads(x) for x in jr.read_text().splitlines()]
L[9]["message"]["content"] = L[3]["message"]["content"]
jr.write_text("".join(json.dumps(x) + "\n" for x in L))
r = run("--jsonl", str(jr), "--ferry-data", str(dr))
check("the last archived turn's words come again later: cut at the archived one, nothing unarchived is dropped", "drop (already archived): 4" in r.stdout, r.stdout + r.stderr)

# An idle mind: the same keepalive and the same "ok", again and again. One old answer was reworded since it was archived; later repeats never were archived
# (Crossing, 2026-12-31: b19f130 cut 4 turns too late).
def idle(root, reworded=True):
    j, d, _ = make(root)
    L = [json.loads(x) for x in j.read_text().splitlines()]
    says = ["start", "hello"] + ["keepalive", "ok"] * 3 + ["IMPORTANT", "noted"] + ["keepalive", "ok"] * 6
    told = list(says)
    if reworded:
        told[5] = "ok, fine"
    recs = [dict(L[i % 2], uuid=f"idle-{i}", parentUuid=f"idle-{i - 1}" if i else None, message={"role": "user" if i % 2 == 0 else "assistant", "content": x}) for i, x in enumerate(told)]
    j.write_text("".join(json.dumps(x) + "\n" for x in recs))
    (d / "archive" / "archive_20261201.jsonl").write_text("".join(json.dumps({"role": "user" if i % 2 == 0 else "assistant", "content": x}) + "\n" for i, x in enumerate(says[:8])))
    p = d / "proxy-state.json"
    p.write_text(p.read_text().replace("archive_20261201.jsonl#L4", "archive_20261201.jsonl#L8"))
    return j, d


for how in (True, False):
    ji, di = idle(root / f"idle-{how}", how)
    r = run("--jsonl", str(ji), "--ferry-data", str(di))
    m = re.search(r"drop \(already archived\): (\d+)", r.stdout)
    check(f"an idle mind's keepalives repeat{', one answer reworded' if how else ''}: never more dropped than was archived, and nearly all of that",
          m and 6 <= int(m[1]) <= 8, r.stdout + r.stderr)
ji, di = idle(root / "idle-write", False)
size = ji.stat().st_size
r = run("--jsonl", str(ji), "--ferry-data", str(di), "--write")
check("the last archived words stand in several places: --write alone is refused, nothing written", r.returncode == 2 and "matches found" in r.stderr and ji.stat().st_size == size, r.stdout + r.stderr)
r = run("--jsonl", str(ji), "--ferry-data", str(di), "--write", "--repeats-are-fine")
check("... and done when a human has looked", r.returncode == 0 and ji.stat().st_size > size, r.stdout + r.stderr)

# A helper's index whose last two turns are words that every idle mind says (Cairn's case).
def common_words(root):
    j, d = idle(root, False)
    f = d / "archive" / "archive_20261201.jsonl"
    other = [f"a helper's turn {i}, on something else" for i in range(38)] + ["keepalive", "ok"]
    n0 = len(f.read_text().splitlines())
    with open(f, "a") as h:
        h.write("".join(json.dumps({"role": "user" if i % 2 == 0 else "assistant", "content": x}) + "\n" for i, x in enumerate(other)))
    p = d / "proxy-state.json"
    st = json.loads(p.read_text())
    st.append({"original_hashes": ["r"], "prefix": [{"role": "user", "content": "RAVEN" + INDEX.format(f"archive_20261201.jsonl#L{n0 + 40}")}]})
    p.write_text(json.dumps(st))
    return j, d


jc, dc = common_words(root / "common")
r = run("--jsonl", str(jc), "--ferry-data", str(dc))
check("a helper's index that ends in two common turns is not the mind's: passed over, the mind's own is taken",
      "passed over: 1" in r.stdout and "drop (already archived): 8" in r.stdout, r.stdout + r.stderr)
# As a real history has it (Crossing's, 2026-12-31): messages typed while the mind works stand in the archive and not in the live chain, so that by
# position hardly anything agrees after the first one of them.
def drifting(root, turns=60, long=0):
    j, d, _ = make(root)
    L = [json.loads(x) for x in j.read_text().splitlines()]
    says = [f"{'question' if i % 2 == 0 else 'answer'} {i} " + "z" * long for i in range(turns + 12)]
    j.write_text("".join(json.dumps(dict(L[i % 2], uuid=f"dr-{i}", parentUuid=f"dr-{i - 1}" if i else None,
                                         message={"role": "user" if i % 2 == 0 else "assistant", "content": x})) + "\n" for i, x in enumerate(says)))
    A = []
    for i, x in enumerate(says[:turns]):
        A.append({"role": "user" if i % 2 == 0 else "assistant", "content": x})
        if i % 6 == 3:
            A += [{"role": "user", "content": f"typed meanwhile {i}"}, {"role": "assistant", "content": f"noted {i}"}]
    (d / "archive" / "archive_20261201.jsonl").write_text("".join(json.dumps(x) + "\n" for x in A))
    p = d / "proxy-state.json"
    st = json.loads(p.read_text().replace("archive_20261201.jsonl#L4", f"archive_20261201.jsonl#L{len(A)}"))
    st.insert(0, {"original_hashes": ["o"], "prefix": [{"role": "user", "content": "OLDER" + INDEX.format("archive_20261201.jsonl#L4")}]})
    p.write_text(json.dumps(st))
    return j, d


jd, dd = drifting(root / "drift")
r = run("--jsonl", str(jd), "--ferry-data", str(dd))
check("the archive has messages that the transcript lacks: still the mind's own, and its NEWEST index",
      "drop (already archived): 60" in r.stdout and "passed over" not in r.stdout, r.stdout + r.stderr)
one0 = subprocess.run(["git", "-C", str(REPO), "show", "4329e2a:tools/ferry-boundary"], capture_output=True, text=True)
if one0.returncode == 0:
    b = root / "one0"; (b / "tools").mkdir(parents=True); (b / "proxy").mkdir()
    (b / "tools" / "ferry-boundary").write_text(one0.stdout); (b / "proxy" / "tmpfiles.py").write_text((REPO / "proxy" / "tmpfiles.py").read_text())
    r5 = subprocess.run([sys.executable, str(b / "tools" / "ferry-boundary"), "--jsonl", str(jd), "--ferry-data", str(dd)], capture_output=True, text=True, timeout=60)
    check("CONTROL (must FAIL it): ferry-1.0 passes the newest over and takes an older one", "drop (already archived): 60" not in r5.stdout, r5.stdout + r5.stderr)
js, ds = drifting(root / "second")                       # the second to last archived message reads differently in the transcript
L = [json.loads(x) for x in js.read_text().splitlines()]
L[58]["message"]["content"] = "reworded"
js.write_text("".join(json.dumps(x) + "\n" for x in L))
size = js.stat().st_size
r = run("--jsonl", str(js), "--ferry-data", str(ds), "--write", "--repeats-are-fine")
check("the mind's own newest index is passed over: it is SAID, with the numbers, and --write refuses",
      r.returncode == 2 and "looks like this mind's own: archive_20261201.jsonl#L80" in r.stdout and js.stat().st_size == size, r.stdout + r.stderr)
jh2, dh2 = helpers(root / "h2")
r = run("--jsonl", str(jh2), "--ferry-data", str(dh2))
check("a helper's index that was passed over is counted, and not said to be the mind's", "passed over: 1" in r.stdout and "looks like" not in r.stdout, r.stdout + r.stderr)
jl, dl = drifting(root / "toolong", long=260_000)
size = jl.stat().st_size
r = run("--jsonl", str(jl), "--ferry-data", str(dl), "--write", "--repeats-are-fine")
check("very much is kept: --write asks for a human's look first", r.returncode == 2 and "--much-is-fine" in r.stderr and jl.stat().st_size == size, (r.stdout + r.stderr)[-600:])
(dl / "metrics.csv").write_text("ts_iso,event,cycle,context_tokens,stream\n2026-12-31T21:58:00Z,request,,696458,main\n2026-12-31T21:59:00Z,request,,1200,side\n")
r = run("--jsonl", str(jl), "--ferry-data", str(dl), "--write", "--much-is-fine")
check("... which the mind's last main request helps with; then it is written (Axiom: 3.3M characters, 696k tokens)",
      r.returncode == 0 and "696,458 tokens (2026-12-31T21:58:00Z)" in r.stdout and jl.stat().st_size > size, (r.stdout + r.stderr)[-600:])
before = subprocess.run(["git", "-C", str(REPO), "show", "b19f130:tools/ferry-boundary"], capture_output=True, text=True)
if before.returncode == 0:
    b = root / "b19"; (b / "tools").mkdir(parents=True); (b / "proxy").mkdir()
    (b / "tools" / "ferry-boundary").write_text(before.stdout); (b / "proxy" / "tmpfiles.py").write_text((REPO / "proxy" / "tmpfiles.py").read_text())
    ji, di = idle(root / "idle-before")
    r4 = subprocess.run([sys.executable, str(b / "tools" / "ferry-boundary"), "--jsonl", str(ji), "--ferry-data", str(di)], capture_output=True, text=True, timeout=60)
    m = re.search(r"drop \(already archived\): (\d+)", r4.stdout)
    check("CONTROL (must FAIL it): b19f130 drops turns that were never archived", m and int(m[1]) > 8, r4.stdout + r4.stderr)
(dr / "tags.json").write_text(json.dumps({"pins": {"g1": {}, "g2": {}}}))
r = run("--jsonl", str(jr), "--ferry-data", str(dr))
check("pins: it says how many, and what becomes of them", "NOTE: 2 pin(s)" in r.stdout and "ferry-fetch" in r.stdout, r.stdout)

# CONTROL: the tool of 176fc48 on the same two.
old = subprocess.run(["git", "-C", str(REPO), "show", "176fc48:tools/ferry-boundary"], capture_output=True, text=True)
if old.returncode == 0:
    t = root / "old" / "tools"; t.mkdir(parents=True); (root / "old" / "proxy").mkdir()
    (t / "ferry-boundary").write_text(old.stdout); (root / "old" / "proxy" / "tmpfiles.py").write_text((REPO / "proxy" / "tmpfiles.py").read_text())
    r1 = subprocess.run([sys.executable, str(t / "ferry-boundary"), "--jsonl", str(jo), "--ferry-data", str(do), "--write"], capture_output=True, text=True, timeout=60)
    check("CONTROL (must FAIL it): before, the subagent's index was written into the mind's history", "RAVEN" in jo.read_text().splitlines()[-1], r1.stdout + r1.stderr)
    r2 = subprocess.run([sys.executable, str(t / "ferry-boundary"), "--jsonl", str(jr), "--ferry-data", str(dr)], capture_output=True, text=True, timeout=60)
    check("CONTROL (must FAIL it): before, five unarchived turns would have been dropped, or it refused", "drop (already archived): 4" not in r2.stdout, r2.stdout + r2.stderr)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
