#!/usr/bin/env python3
"""A lone surrogate in an evicted turn must not stop curation (2026-12-25).

json.dumps(ensure_ascii=False) keeps a lone surrogate as a str that UTF-8
cannot encode, so the batch digest and the archive write raised
UnicodeEncodeError: that curation failed, and every later one including the
page. The archive now escapes it instead: valid JSON, identical on json.loads.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "proxy"))
import curation  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({ctx})" if ctx else ""))


bad = "ring from " + chr(0xD800) + "x"
turns = [{"role": "user", "content": bad}, {"role": "assistant", "content": "ok"}]
d = tempfile.mkdtemp(prefix="ferry-surr-")
prod = curation.FerryCurationProducer(d)
try:
    res = prod._archive_turns(turns)
    err = None
except Exception as e:  # noqa: BLE001
    res, err = None, e
check("archiving a turn with a lone surrogate does not raise", err is None, repr(err))
files = sorted(Path(d, "archive").glob("archive_*.jsonl"))
recs = [json.loads(l) for f in files for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
check("...the record reads back with the IDENTICAL string (lossless)",
      any(r.get("content") == bad for r in recs), [r.get("content") for r in recs][:2])
check("ordinary text is still written unescaped (byte-identical to before)",
      curation._json_text({"c": "héllo"}) == json.dumps({"c": "héllo"}, ensure_ascii=False))
import shutil
shutil.rmtree(d, ignore_errors=True)   # /tmp is tmpfs here: never leave test dirs
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
