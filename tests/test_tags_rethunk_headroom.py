#!/usr/bin/env python3
"""Ferry tags, stage 3: re-thunk's restore headroom is the room before the NEXT curation
(trigger), not the room under target (review F5a; design v1 §6.5, §3.9).

The bug: re-thunk's budget is clamped to a headroom computed against TARGET,
`target - margin - frame - pinned - resident`. In a long-running session curation lands
the wire AT target and the conversation grows from there, so that headroom is ~0 all
session long and `re-thunk NAME --budget 5k` maps nothing in, ever. The room that matters
is the room before the next curation (trigger); mapped-in groups are what the plan
releases first when it cannot reach target (lossless: they are archived), so mapping
against trigger can never strand an unevictable block on the wire.

One real proxy (python3 server.py) against a stub upstream reporting chars/4 of the body
it received, trigger 200k, target 60k:
  1. 60 table groups as set `lore`, ka-thunked; a long night of work; one curation sweeps
     the set behind the prefix; the session goes on until the wire is NEAR TARGET
     (the landing's est plus more work, still under trigger);
  2. `re-thunk lore --budget 5k`: applied, maps > 0 groups after the ack within the
     budget; the receipt names restore_headroom_est (against trigger), and for the groups
     that did not fit, next_group_est and shortfall_est;
  3. a NEW Claude Code conversation (a history that does not carry the set's pages):
     `re-thunk lore` reports every group as UNPLACED with its pointers (never silently
     skipped).

The test is its own control: on the pre-fix tree step 2 maps 0 groups (headroom 0) and
step 3 reports no unplaced groups (proven before the fix was committed).
Private temp dirs, removed at exit unless a check failed. Hark, 2026-12-19, review F5a.
"""
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
from _tags_s3 import Mind, Checker, work, table_group, user, asst, honest, find_run, pairs_ok  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-rethunk-"))
PROCS = []
TRIG, TARG = 200000, 60000
FLAG = {"over": False}


def toks(msgs):
    h = honest(msgs)
    return max(TRIG + 500, h) if FLAG["over"] else h


rec = tp.Recorder(tokens_for_body=toks)
BLOCK = {"enabled": True, "kill_switch": str(root / "fleet" / "tags-kill-switch"),
         "capacity_margin_tokens": 1000, "set_op_max_per_window": 50}
LORE = [table_group(500 + i, beacon=f"LORE{i:02d}X", chars=200) for i in range(60)]

try:
    m = Mind(root, "rt", BLOCK, rec, PROCS, trigger=TRIG, target=TARG)
    m.hist = work(5, "w0") + [user("tell me the lore")]
    m.send()
    o_open, _ = m.queue("set", "open", "lore")
    m.send()
    m.hist += [asst("the lore begins")]
    for g in LORE:
        m.hist += g
    m.hist += [user("enough lore")]
    m.send()
    o_kt, _ = m.queue("ka-thunk", "lore")
    m.send()
    kt = m.status(o_kt)
    m.hist += [asst("ok")] + work(220, "night") + [user("long night")]
    FLAG["over"] = True
    m.send()
    curated = tp.wait_until(lambda: m.curations() >= 1, timeout=90)
    FLAG["over"] = False
    m.hist += [asst("r"), user("landed")]
    m.send()
    # the session goes on: grow the wire to target (est; the curation landed it a little under), well under trigger
    wire_est = honest(rec.last["messages"])
    i = 0
    while wire_est < TARG - 100 and i < 400:
        m.hist += [asst(f"more {i}")] + work(1, f"later{i}") + [user(f"go {i}")]
        m.send()
        wire_est = honest(rec.last["messages"])
        i += 1
    m.send()
    side = m.side()
    view = side.get("overlay_view") or {}
    check("setup: the set was ka-thunked (status 0), one curation swept it behind the prefix, and the wire is NEAR "
          f"TARGET (est {wire_est:,} vs target {TARG:,}; trigger {TRIG:,})",
          kt[0] == 0 and curated and TARG - 4000 <= wire_est < TRIG and int(view.get("evicted") or 0) > 0,
          (kt[0], curated, wire_est, view))
    o_rt, _ = m.queue("re-thunk", "lore", "--budget", "5k")
    w = m.send()
    rc, r = m.status(o_rt)
    k = r.get("mapped_in") or 0
    check(f"F5a: `re-thunk lore --budget 5k` applied and mapped {k} > 0 groups in (budget {r.get('budget')}, "
          f"restore_headroom_est {r.get('restore_headroom_est')})",
          rc == 0 and k > 0 and (r.get("mapped_in_est") or 0) <= (r.get("budget") or -1) <= 5000, r)
    check("F5a: the headroom is the room before the next CURATION: trigger - margin - frame - pinned - resident "
          "(> 0 with the wire at target)",
          (r.get("restore_headroom_est") or 0) > 5000 and r.get("budget") == 5000, r.get("restore_headroom_est"))
    newest = [pg for g in LORE[60 - k:] for pg in g] if k else []
    check("F5a: the newest members ride after the ack, verbatim, tool pairs intact",
          k > 0 and find_run(w, newest) == 2 and pairs_ok(w), (k, find_run(w, newest) if k else None))
    check("F5a: the groups that did not fit are named: remainder, next_group_est and shortfall_est "
          "(next_group_est - what was left of the budget)",
          r.get("remainder", 0) > 0 and (r.get("next_group_est") or 0) > 0
          and r.get("shortfall_est") == r["next_group_est"] - (r["budget"] - (r.get("mapped_in_est") or 0)),
          {x: r.get(x) for x in ("remainder", "next_group_est", "shortfall_est", "budget", "mapped_in_est")})
    # a NEW Claude Code conversation: the set's pages are not in this history at all
    m.hist = work(3, "fresh") + [user("a new conversation")]
    m.send(session="sess-new")
    o_rt2, _ = m.queue("re-thunk", "lore")
    m.send(session="sess-new")
    rc2, r2 = m.status(o_rt2)
    ptrs = r2.get("unplaced_pointers") or []
    check("F5a: in a conversation that does not carry the set, `re-thunk lore` reports all 61 groups UNPLACED with "
          "their pointers (never silently skipped)",
          rc2 == 0 and r2.get("unplaced") == 61 and ptrs and all("#L" in p for p in ptrs),
          {x: r2.get(x) for x in ("outcome", "unplaced", "in_place", "mapped_in", "note")})
    check("F5a: each unplaced pointer resolves via bin/ferry-fetch (the set is reachable from the new conversation)",
          bool(ptrs) and all(m.fetch(p) for p in ptrs[:5]), ptrs[:2])
    m.stop()
finally:
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
