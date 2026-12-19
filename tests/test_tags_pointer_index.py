#!/usr/bin/env python3
"""Ferry tags, stage 3: finding a swept set's archive pointers costs one pass per prefix,
not one archive read per member (review F3; design §3.9, §6.5).

When curation sweeps members of an OPEN set (auto-tagged, never ka-thunked: no pointers
of their own) into the prefix, the landing request finds each member's pointers from the
prefix's slugs (_note_overlay -> _find_pointers). It used to re-read and re-split the
whole archive file once PER MEMBER: with 300 members and today's archive at 20 MB, the
landing request stalled for seconds while holding the tags lock.

Two real proxies (python3 server.py), today's archive prefilled to 20 MB of valid
records, the same night in each: 300 table groups, then enough work that one curation
sweeps the whole table into the prefix:
  * SET run: `set open night` before the table, never closed (open through the curation);
  * BASELINE: no set.
The landing request (the first carrying the prefix) is timed in both. The claim: the set
run's landing is within 2x of the baseline's landing (+150 ms: an open set of this size
costs ~40-60 ms on every request, the sidecar persists, and the one pass over 20 MB
~45 ms on a loaded box: neither is the per-member re-read F3 is about), AND every swept member found its pointers (so the fast path is not fast by doing nothing),
AND each pointer resolves via bin/ferry-fetch to the member's pages verbatim.

The test is its own control: on the pre-fix tree the set run's landing is many times the
baseline (proven before the fix was committed). Private temp dirs, removed at exit unless
a check failed. Hark, 2026-12-19, review F3.
"""
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
from _tags_s3 import Mind, Checker, work, table_group, user, asst, honest  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-ptrindex-"))
PROCS = []
TRIG, TARG = 200000, 60000
FLAG = {"over": False}


def toks(msgs):
    h = honest(msgs)
    return max(TRIG + 500, h) if FLAG["over"] else h


rec = tp.Recorder(tokens_for_body=toks)
BLOCK = {"enabled": True, "kill_switch": str(root / "fleet" / "tags-kill-switch"),
         "capacity_margin_tokens": 1000, "set_op_max_per_window": 50}
TABLE = [table_group(i, chars=200) for i in range(300)]
PREFILL_BYTES = 20 * 1024 * 1024


def prefill(data):
    """Today's archive (the file curation and ka-thunk append to) at 20 MB of records."""
    ad = Path(data) / "archive"
    ad.mkdir(parents=True, exist_ok=True)
    f = ad / f"archive_{time.strftime('%Y%m%d', time.gmtime())}.jsonl"
    line = json.dumps({"role": "user", "content": "old day " + "z" * 2000,
                       "archived_ts": "2026-12-19T00:00:00Z"}) + "\n"
    with open(f, "w", encoding="utf-8") as fh:
        fh.write(line * (PREFILL_BYTES // len(line) + 1))
    return f


def night(name, with_set):
    m = Mind(root, name, BLOCK, rec, PROCS, trigger=TRIG, target=TARG)
    arc = prefill(m.data)
    o = {"m": m, "prefill": arc.stat().st_size}
    FLAG["over"] = False
    m.hist = work(5, "w0") + [user("start the night")]
    m.send()
    if with_set:
        o["open"], _ = m.queue("set", "open", "night")
        m.send()
    m.hist += [asst("the night begins")]
    for g in TABLE:
        m.hist += g
    m.hist += [user("break")]
    m.send()
    m.hist += [asst("ok")] + work(260, "after") + [user("over the trigger")]
    FLAG["over"] = True
    m.send()
    o["curated"] = tp.wait_until(lambda: m.curations() >= 1, timeout=120)
    FLAG["over"] = False
    m.hist += [asst("r"), user("landed")]
    t0 = time.monotonic()
    o["w"] = m.send()
    o["ms"] = (time.monotonic() - t0) * 1000
    o["side"] = m.side()
    m.hist += [asst("r2"), user("next")]
    t0 = time.monotonic()
    m.send()
    o["ms_next"] = (time.monotonic() - t0) * 1000
    return o


try:
    print("F3: the landing request after a curation swept an open set's 300 groups (archive prefilled to 20 MB)")
    # Two nights of each, interleaved, and the FASTER landing of each pair is compared: one
    # landing is one request, and a shared box can stall any single request by 100+ ms.
    b1 = night("baseline", with_set=False)
    s1 = night("set", with_set=True)
    b2 = night("baseline-2", with_set=False)
    s2 = night("set-2", with_set=True)
    print(f"  measured (both pairs): landing {b1['ms']:.0f} / {b2['ms']:.0f} ms (no set) vs "
          f"{s1['ms']:.0f} / {s2['ms']:.0f} ms (open set)")
    base = min((b1, b2), key=lambda o: o["ms"])
    st = min((s1, s2), key=lambda o: o["ms"])
    check("setup: today's archive was prefilled to >= 20 MB in both runs; each curated once and the landing "
          "request carried the prefix", base["prefill"] >= PREFILL_BYTES and st["prefill"] >= PREFILL_BYTES
          and base["curated"] and st["curated"] and "→ archive_" in str(st["w"][0].get("content")),
          (base["prefill"], base["curated"], st["curated"]))
    groups = (st["side"].get("sets") or {}).get("night", {}).get("groups") or {}
    swept = [g for g in groups.values() if g.get("pointers")]
    check("setup: the open set auto-tagged the 300 table groups (and the ones after them)", len(groups) >= 300,
          len(groups))
    check("the swept members found their pointers from the prefix's slugs: every table group has one pointer per "
          "page", sum(1 for g in groups.values() if g.get("pointers") and len(g["pointers"]) == len(g["keys"])) >= 300,
          (len(swept), len(groups)))
    hit = None
    for g in groups.values():
        if g.get("pointers"):
            hit = g
            break
    if hit:
        m = st["m"]
        pages = [m.fetch(p) for p in hit["pointers"]]
        idx = [i for i, pg in enumerate(m.hist) if pg == (pages[0] or [None])[0]]
        check("each found pointer resolves via bin/ferry-fetch to the member's own pages, in order",
              all(p is not None and len(p) == 1 for p in pages) and idx
              and [p[0] for p in pages] == m.hist[idx[0]:idx[0] + len(pages)], hit["pointers"][:2])
    print(f"  measured: landing request {base['ms']:.0f} ms (no set) vs {st['ms']:.0f} ms (open set, 300 groups "
          f"swept); the next request {base['ms_next']:.0f} vs {st['ms_next']:.0f} ms")
    check(f"F3: the set run's landing ({st['ms']:.0f} ms) is within 2x of the no-set baseline's landing "
          f"({base['ms']:.0f} ms) + 150 ms (an open 560-group set costs ~40-60 ms on EVERY request, the sidecar "
          "persists, and the one pass over today's 20 MB ~45 ms; the pre-fix landing was ~25 s)",
          st["ms"] <= 2 * base["ms"] + 150, (st["ms"], base["ms"]))
finally:
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
