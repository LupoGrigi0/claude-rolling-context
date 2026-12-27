#!/usr/bin/env python3
"""tools/ferry-boundary on a synthetic STOPPED session (no Claude Code needed).

Lossless by construction: the summary is Ferry's stored prefix; everything after
the last archived record is kept verbatim; nothing is rewritten, two records are
appended. Refuses a half-written last line (session still running) and an
untested Claude Code version unless the steward names it.
"""
import json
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
        [{"original_hashes": ["h"], "prefix": [{"role": "user", "content": "CARRY+INDEX"},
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

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
