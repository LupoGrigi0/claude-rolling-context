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

And without a budget (card T17, T36, T16):
  4. a set whose old half a curation swept and whose new half is still in the raw tail:
     `re-thunk mixed` (no --budget) brings EVERY member back -- the tail ones in place, the swept
     ones mapped in after the ack -- each byte-identical to its archive record (T16).
     control: the map-in planted out -> the swept half never returns;
  5. a set larger than the room left (the wire grown near trigger): `re-thunk big` (no --budget)
     restores the NEWEST members up to the recomputed headroom (trigger - margin - frame - resident,
     computed here from the wire the stub received) and not one group past it; the rest pointers.
     control: no default budget -> the whole set comes back, past the headroom.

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

    # =====================================================================================
    print("T16/T17: `re-thunk` with NO --budget after a curation in between: every member back")
    # =====================================================================================
    OLD = [table_group(600 + i, beacon=f"MIXOLD{i:02d}X", chars=200) for i in range(20)]
    NEW = [table_group(640 + i, beacon=f"MIXNEW{i:02d}X", chars=200) for i in range(20)]
    for g in OLD + NEW:
        g[0]["content"] = "MIXSEL " + g[0]["content"]

    def flat(groups):
        return [pg for g in groups for pg in g]

    def mixed_run(name, tree=REPO):
        mm = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=TRIG, target=TARG)
        FLAG["over"] = False
        mm.hist = work(3, "m0") + flat(OLD) + work(260, "m1") + flat(NEW) + work(3, "m2") + [user("go")]
        mm.send()
        oa, _ = mm.queue("add", "mixed", "--grep", "MIXSEL")
        mm.send()
        ok_, _ = mm.queue("ka-thunk", "mixed")
        mm.send()
        FLAG["over"] = True
        mm.send()
        cur = tp.wait_until(lambda: mm.curations() >= 1, timeout=90)
        FLAG["over"] = False
        mm.hist += [asst("r"), user("landed")]
        w0 = mm.send()
        mem = (mm.side()["sets"]["mixed"].get("members") or {}).values()
        o = {"setup": (mm.status(oa)[0], mm.status(ok_)[0], cur), "off": "MIXSEL" not in str(w0[2:]),
             "before": (list(mem).count("archived"), list(mem).count("withheld"))}
        ort, _ = mm.queue("re-thunk", "mixed")
        o["w"] = mm.send()
        o["rt"] = mm.status(ort)
        ptrs = [p for g in sorted(mm.side()["sets"]["mixed"]["groups"].values(), key=lambda g: g["pointers"][0].split("#L")[0]
                                  + g["pointers"][0].split("#L")[1].zfill(9)) for p in g["pointers"]]
        o["archive"] = [(mm.fetch(p) or [None])[0] for p in ptrs]
        o["hist"] = list(mm.hist)
        mm.stop()
        return o

    def mixed_claim(o):
        w = o["w"]
        return (o["rt"][0] == 0 and find_run(w, flat(OLD)) == 2 and find_run(w, flat(NEW)) is not None and pairs_ok(w)
                and w[2 + len(flat(OLD)):] == o["hist"][len(o["hist"]) - (len(w) - 2 - len(flat(OLD))):])

    o = mixed_run("mixed")
    r = o["rt"][1]
    check("T16 setup: the set was ka-thunked; a curation in between swept its OLD half behind the prefix (80 pages "
          "`archived`) and left the NEW half withheld in the raw tail (80 `withheld`); none of it was on the wire",
          o["setup"] == (0, 0, True) and o["off"] and o["before"] == (80, 80), (o["setup"], o["off"], o["before"]))
    check("T16/T17: `re-thunk mixed` with no --budget: EVERY member is back on the wire: the swept 20 groups mapped in "
          "right after the ack, the 20 in the raw tail in place, chronological, tool pairs intact, nothing else changed",
          mixed_claim(o), (o["rt"][0], find_run(o["w"], flat(OLD)), find_run(o["w"], flat(NEW))))
    check("T16: the receipt says so: 20 in place, 20 mapped in, remainder 0, none unplaced",
          (r.get("in_place"), r.get("mapped_in"), r.get("remainder"), r.get("unplaced")) == (20, 20, 0, None),
          {k: r.get(k) for k in ("in_place", "mapped_in", "remainder", "unplaced")})
    check("T16: each of the 160 pages is byte-identical to its archive record (its own pointer, bin/ferry-fetch)",
          o["archive"] == flat(OLD + NEW), (len(o["archive"]), o["archive"].count(None)))
    tree, prob = tp.plant_tree(root, "plant-nomapin", {"proxy/ferry_tags.py": [(
        '                g["mapped_in"] = True\n                spent += est',
        '                g["mapped_in"] = False  # PLANTED: behind the prefix, never mapped in\n                spent += est')]})
    oc = mixed_run("mixed-plant", tree)
    check("CONTROL (must FAIL T16): with the map-in planted out the swept half never comes back",
          not prob and oc["before"] == (80, 80) and not mixed_claim(oc) and "MIXOLD" not in str(oc["w"][2:]), prob)

    # =====================================================================================
    print("T17/T36: `re-thunk` with NO --budget restores up to the recomputed headroom, never the whole set")
    # =====================================================================================
    BIG = [table_group(700 + i, beacon=f"BIGSET{i:02d}X", chars=2600) for i in range(50)]
    MARGIN = BLOCK["capacity_margin_tokens"]

    def est(msgs):
        """chars/4 of the content (the tags layer's est), without the frame."""
        import json as _j
        return sum(len(_j.dumps(pg.get("content", ""), ensure_ascii=False)) for pg in msgs) // 4

    def big_run(name, tree=REPO):
        mb = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=TRIG, target=TARG)
        FLAG["over"] = False
        mb.hist = work(3, "b0") + flat(BIG) + work(230, "b1") + [user("go")]
        mb.send()
        oa, _ = mb.queue("add", "big", "--grep", "BIGSET")
        mb.send()
        ok_, _ = mb.queue("ka-thunk", "big")
        mb.send()
        FLAG["over"] = True
        mb.send()
        cur = tp.wait_until(lambda: mb.curations() >= 1, timeout=90)
        FLAG["over"] = False
        mb.hist += [asst("r"), user("landed")]
        wb = mb.send()
        frame = honest([])
        while est(wb) < TRIG - MARGIN - frame - 20000:                 # leave ~20k: about half the set
            mb.hist += [asst("more")] + work(2, f"grow{len(mb.hist)}", chars=8000) + [user("on")]
            wb = mb.send()
        mb.send()
        o = {"setup": (mb.status(oa)[0], mb.status(ok_)[0], cur), "off": "BIGSET" not in str(wb[2:]),
             "curations0": mb.curations(), "room": TRIG - MARGIN - frame - est(rec.last["messages"])}
        ort, _ = mb.queue("re-thunk", "big")
        o["w"] = mb.send()
        o["rt"] = mb.status(ort)
        o["wire_est"], o["frame"] = est(o["w"]), frame
        mb.stop()
        return o

    g_est = est(BIG[0])

    def big_claim(o):
        r_ = o["rt"][1]
        k_ = r_.get("mapped_in") or 0
        return (o["rt"][0] == 0 and 0 < k_ < len(BIG) and find_run(o["w"], flat(BIG[-k_:])) == 2
                and f"BIGSET{len(BIG) - k_ - 1:02d}X" not in str(o["w"][2:])
                and o["wire_est"] + o["frame"] <= TRIG - MARGIN + 100
                and (k_ + 1) * g_est > o["room"] - 100)

    o = big_run("big")
    r = o["rt"][1]
    k = r.get("mapped_in") or 0
    check(f"T17/T36 setup: the 50-group set (~{50 * g_est:,} est) is behind the prefix and the wire has grown until "
          f"~{o['room']:,} est of room is left before the next curation", o["setup"] == (0, 0, True) and o["off"]
          and g_est * 5 < o["room"] < g_est * 45, (o["setup"], o["off"], o["room"]))
    check(f"T17/T36: with no --budget the budget IS the recomputed headroom: {r.get('budget')} == restore_headroom_est "
          f"{r.get('restore_headroom_est')} == trigger - margin - frame - resident as this suite computes it from the "
          f"received wire ({o['room']}, +-50)", r.get("budget") == r.get("restore_headroom_est")
          and abs((r.get("budget") or 0) - o["room"]) <= 50, (r.get("budget"), r.get("restore_headroom_est"), o["room"]))
    check(f"T17/T36: it restores UP TO that headroom, never the whole set: the newest {k} of 50 groups after the ack; the "
          "wire stays under trigger - margin; one more group would not have fitted", big_claim(o),
          (k, o["wire_est"], o["room"], g_est))
    check("T17/T36: the rest stay pointers (remainder, remainder_pointers) and the restore itself started no curation",
          r.get("remainder") == 50 - k and bool(r.get("remainder_pointers")) and o["curations0"] == 1,
          (r.get("remainder"), o["curations0"]))
    tree, prob = tp.plant_tree(root, "plant-nodefault", {"proxy/ferry_tags.py": [(
        "        if want is None:\n            budget = headroom",
        "        if want is None:\n            budget = 10 ** 9  # PLANTED: no default budget, the whole set")]})
    oc = big_run("big-plant", tree)
    check("CONTROL (must FAIL T17/T36): with no default budget the WHOLE set is mapped in, past the headroom",
          not prob and oc["rt"][1].get("mapped_in") == 50 and not big_claim(oc)
          and oc["wire_est"] + oc["frame"] > TRIG - MARGIN, (prob, oc["rt"][1].get("mapped_in"), oc["wire_est"]))
finally:
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
