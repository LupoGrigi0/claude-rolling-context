#!/usr/bin/env python3
"""A torn archive tail must not shift the next batch's pointers.

The bug (a reviewer's finding, confirmed by Crossing): a SIGKILL mid-append
leaves the daily archive ending in a partial line with no "\\n". The next batch
computed first = count_lines + 1, counting the fragment as a line, and glued its
first record onto it: a replayed 3-record batch claimed #L5-L7 in a 6-line file,
replay-0 was lost inside an unparseable line, and after restart every pointer
resolved to the neighbouring record.

The fix (Crossing's spec): truncate back to the last newline before appending --
but only when the batch ledger names nothing inside the fragment. If it does,
refuse, alarm, and skip the write.

  1. torn tail healed: fragment gone, each new pointer resolves to its own record,
     the file parses line by line.
  2. CONTROL: scenario 1 run against a COPY of the tree with the pre-fix
     proxy/curation.py (origin/master) planted in it -- must FAIL there.
  3. a fragment the ledger names: refused, alarmed, nothing truncated.

Run: python3 tests/test_archive_torn_tail.py
"""
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
# TORN_TAIL_TREE: the tree whose proxy/ is under test (the control points it at
# a planted copy). Unset = this repo.
TREE = Path(os.environ.get("TORN_TAIL_TREE") or REPO)
CONTROL_ONLY = bool(os.environ.get("TORN_TAIL_TREE"))

TMP = Path(tempfile.mkdtemp(prefix="torn-tail-"))
os.environ["HOME"] = str(TMP / "home")
os.environ["ROLLING_CONTEXT_CURATION"] = "ferry"
os.environ["FERRY_DATA"] = str(TMP / "unused-default")
os.environ.setdefault("FERRY_CORE", str(TREE / "core"))
sys.path.insert(0, str(TREE / "proxy"))

from curation import FerryCurationProducer  # noqa: E402

passed = failed = 0


def check(label, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {label}")
    else:
        failed += 1
        print(f"  FAIL  {label}{' -- ' + str(detail) if detail else ''}")


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.records = []

    def emit(self, record):
        self.records.append(record.getMessage())


PTR = re.compile(r"→ (archive_[0-9]{8}\.jsonl)#L([0-9]+)$")


def turns(*texts):
    return [{"role": "user" if i % 2 == 0 else "assistant", "content": t}
            for i, t in enumerate(texts)]


def setup(name):
    data = TMP / name
    p = FerryCurationProducer(data_dir=data)
    first = turns("orig-0: the first durable record", "orig-1: the second")
    p.produce(first, 0, len(first))
    files = sorted(p.archive_dir.glob("archive_*.jsonl"))
    return p, data, files[0]


def plant_fragment(path):
    # A SIGKILL mid-append: the start of replay-0's line, no newline.
    frag = json.dumps({"role": "user", "content": "replay-0: the batch"})[:23]
    with open(path, "ab") as f:
        f.write(frag.encode())
    return frag


REPLAY = turns("replay-0: the batch that was torn",
               "replay-1: second of three", "replay-2: third of three")


def scenario_heal():
    print("\n[1] torn tail is truncated; new pointers resolve to their own records")
    p, data, path = setup("heal")
    check("setup: two records, file ends in newline",
          path.read_bytes().count(b"\n") == 2 and path.read_bytes().endswith(b"\n"))
    plant_fragment(path)
    check("setup: fragment planted (no trailing newline)",
          not path.read_bytes().endswith(b"\n"))

    payload = p.produce(REPLAY, 0, len(REPLAY))
    ptrs = [(m.group(1), int(m.group(2))) for m in
            (PTR.search(ln) for ln in payload.splitlines()) if m]
    check("three pointers emitted", len(ptrs) == 3, ptrs)

    raw = path.read_bytes()
    check("file ends in newline after the batch", raw.endswith(b"\n"))
    lines = raw.decode("utf-8").split("\n")[:-1]
    check("file has exactly 5 lines (2 + 3, fragment gone)", len(lines) == 5, len(lines))
    parsed, bad = [], []
    for n, ln in enumerate(lines, 1):
        try:
            parsed.append(json.loads(ln))
        except ValueError:
            parsed.append(None)
            bad.append(f"L{n}: {ln[:60]}")
    check("every line parses as JSON", not bad, bad)
    check("no line carries the fragment glued on",
          all(ln.startswith('{"role"') and ln.count('{"role"') == 1 for ln in lines))
    for i, (fname, n) in enumerate(ptrs):
        want = REPLAY[i]["content"]
        rec = parsed[n - 1] if 1 <= n <= len(parsed) else "PAST END OF FILE"
        got = rec.get("content") if isinstance(rec, dict) else rec
        check(f"pointer {fname}#L{n} resolves to exactly {want[:8]!r}", got == want,
              f"got {got!r}")
    check("pointers are L3-L5", [n for _, n in ptrs] == [3, 4, 5], ptrs)


def scenario_refuse():
    print("\n[3] a fragment the ledger names: refuse, alarm, do not truncate")
    p, data, path = setup("refuse")
    frag = plant_fragment(path)
    ledger = Path(str(path) + ".batches")
    with open(ledger, "a", encoding="utf-8") as f:
        f.write(json.dumps({"sha256": "planted", "first": 3, "last": 3,
                            "batch_chars": len(frag), "ts": "planted"}) + "\n")
    before, ledger_before = path.read_bytes(), ledger.read_bytes()

    cap = _Capture()
    logging.getLogger("rolling-context").addHandler(cap)
    try:
        payload = p.produce(REPLAY, 0, len(REPLAY))
    finally:
        logging.getLogger("rolling-context").removeHandler(cap)

    check("archive bytes untouched (no truncate, no append)", path.read_bytes() == before)
    check("ledger untouched", ledger.read_bytes() == ledger_before)
    check("no curation payload this cycle", payload == "", repr(payload[:80]))
    alarms = [m for m in cap.records if "[FERRY] ALARM:" in m]
    check("ALARM logged", len(alarms) == 1, cap.records)
    if alarms:
        print(f"        {alarms[0]}")
    rows = []
    mcsv = data / "metrics.csv"
    if mcsv.exists():
        rows = [ln for ln in mcsv.read_text().splitlines()
                if ",alarm," in ln and "archive-torn-tail" in ln]
    check("alarm row written to metrics.csv (kind=archive-torn-tail)", len(rows) == 1, rows)
    check("alarm names ledger_last=3 vs complete_lines=2",
          bool(alarms) and "'ledger_last': 3" in alarms[0]
          and "'complete_lines': 2" in alarms[0], alarms)


def control():
    print("\n[2] CONTROL: scenario 1 against a copy of the tree with pre-fix curation.py")
    pre = subprocess.run(["git", "-C", str(REPO), "show", "origin/master:proxy/curation.py"],
                         capture_output=True, text=True)
    if pre.returncode != 0 or "_heal_torn_tail" in pre.stdout:
        check("pre-fix curation.py available from origin/master",
              False, pre.stderr.strip() or "origin/master already has the fix")
        return
    tree = TMP / "control-tree"
    shutil.copytree(REPO, tree, ignore=shutil.ignore_patterns(".git", "__pycache__"))
    (tree / "proxy" / "curation.py").write_text(pre.stdout, encoding="utf-8")
    env = dict(os.environ, TORN_TAIL_TREE=str(tree), FERRY_CORE=str(tree / "core"),
               PYTHONDONTWRITEBYTECODE="1")
    r = subprocess.run([sys.executable, str(Path(__file__).resolve())],
                       capture_output=True, text=True, env=env, timeout=120)
    fails = [ln.strip() for ln in r.stdout.splitlines() if ln.strip().startswith("FAIL")]
    for ln in fails:
        print(f"        (pre-fix) {ln}")
    check("the new test FAILS on the pre-fix code (non-zero exit)", r.returncode != 0,
          r.stdout[-400:] + r.stderr[-400:])
    check("pre-fix: pointers misalign (a pointer resolves to the wrong record)",
          any("resolves to exactly" in ln for ln in fails), fails)
    check("pre-fix: pointers are not L3-L5", any("pointers are L3-L5" in ln for ln in fails))


try:
    scenario_heal()
    if not CONTROL_ONLY:
        control()
        scenario_refuse()
finally:
    shutil.rmtree(TMP, ignore_errors=True)
    check("temp dirs removed", not TMP.exists())

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
