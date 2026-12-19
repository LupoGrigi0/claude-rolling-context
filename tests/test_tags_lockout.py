#!/usr/bin/env python3
"""Ferry tags, stage 3: the thrash lockout must be able to END while a set is withheld
(review F1, the deadlock; design §4 H6, server.py _thrash_maybe_clear).

The bug: server.py skipped _thrash_maybe_clear whenever the request carried a withheld set
(withheld_est > tags.thrash_overlay_tolerance). The guard was meant for exit 1 ("context
below target": a withheld set makes the wire look smaller than the conversation is), but
it blocked exit 2 too ("context well above the floor we locked out at"), so with a set
ka-thunked a lockout NEVER cleared: curation off, the context climbing toward the model's
hard limit. The 2026-08-26 deadlock, reintroduced.

One real proxy per run (python3 server.py), trigger 200k, target 60k, THRASH_STRIKES=1,
a stub upstream whose reported input_tokens the suite DICTATES (so both runs walk the
same numbers):
  1. a history of old work + 300 table groups (~32k est); in the SET run they are a named
     set, ka-thunked (withheld from the wire, ~32k withheld_est on every request);
  2. one curation (reported 250k), landing reported at 120k > 75k (target x 1.25):
     strike 1 = locked out, floor 120k; retry_at = max(trigger, floor + (trigger-target)/2)
     = 200k;
  3. the reported context walks 150k, 180k, 199k, 200k, 230k: the no-set control clears
     at 200k (exit 2). The claim: the SET run clears at the SAME point.

The test is its own control: on the pre-fix tree the SET run never clears (proven before
the fix was committed). The withheld set is checked to be riding every walked request
(the request row's withheld_est mark > the tolerance), so the claim is not vacuous.

Private temp dirs, removed at exit unless a check failed. Hark, 2026-12-19, review F1.
"""
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
from _tags_s3 import Mind, Checker, work, table_group, user, asst, honest  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-lockout-"))
PROCS = []
TRIG, TARG = 200000, 60000
SAY = {"toks": None}


def toks(msgs):
    return SAY["toks"] if SAY["toks"] is not None else honest(msgs)


rec = tp.Recorder(tokens_for_body=toks)
BLOCK = {"enabled": True, "kill_switch": str(root / "fleet" / "tags-kill-switch"),
         "capacity_margin_tokens": 1000, "set_op_max_per_window": 50}
TABLE = [table_group(i, chars=160) for i in range(300)]
WALK = (150000, 180000, 199000, 200000, 230000)


def run(name, with_set):
    m = Mind(root, name, BLOCK, rec, PROCS, trigger=TRIG, target=TARG,
             env={"ROLLING_CONTEXT_THRASH_STRIKES": "1"})
    o = {"m": m}
    SAY["toks"] = None
    m.hist = work(120, "old") + [user("start the night")]
    m.send()
    if with_set:
        o["open"], _ = m.queue("set", "open", "night")
        m.send()
    m.hist += [asst("the night begins")]
    for g in TABLE:
        m.hist += g
    m.hist += [user("break")]
    m.send()
    if with_set:
        o["kt"], _ = m.queue("ka-thunk", "night")
        m.send()
        o["kt_status"] = m.status(o["kt"])
    m.hist += [asst("ok"), user("over the trigger")]
    SAY["toks"] = 250000
    m.send()
    o["curated"] = tp.wait_until(lambda: m.curations() >= 1, timeout=90)
    SAY["toks"] = 120000
    m.hist += [asst("r"), user("landed")]
    m.send()
    o["locked"] = tp.wait_until(lambda: tp.health(m.px.port).get("curation_locked_out") is True, timeout=5)
    o["walk"] = []
    for t in WALK:
        SAY["toks"] = t
        m.hist += [asst(f"r{t}"), user(f"at {t}")]
        m.send()
        # the clear runs after the response is relayed: give it a moment, never a race
        free = tp.wait_until(lambda: tp.health(m.px.port).get("curation_locked_out") is False, timeout=2)
        o["walk"].append((t, not free))
    reqs = tp.request_rows(m.data)[-len(WALK):]
    o["withheld"] = [int(next((x.split("=")[1] for x in tp.marks(r) if x.startswith("withheld_est=")), 0))
                     for r in reqs]
    SAY["toks"] = None
    m.stop()
    return o


def cleared_at(o):
    return next((t for (t, locked) in o["walk"] if not locked), None)


try:
    print("F1: a lockout clears via exit 2 at the same point with a ka-thunked set as without one")
    ctl = run("no-set", with_set=False)
    st = run("set", with_set=True)
    check("setup: the no-set control curated once, the landing (120k > 75k) locked it out (STRIKES=1)",
          ctl["curated"] and ctl["locked"] is True, (ctl["curated"], ctl["locked"]))
    check("setup: the set run ka-thunked (status 0), curated once and locked out the same way",
          st["kt_status"][0] == 0 and st["curated"] and st["locked"] is True,
          (st["kt_status"][0], st["curated"], st["locked"]))
    check("setup: the set is withheld on every walked request (withheld_est > the 20,000 tolerance), so the old "
          "guard WOULD have applied", all(w > 20000 for w in st["withheld"]), st["withheld"])
    check("the no-set control clears via exit 2 at 200k (retry_at = max(trigger, floor + (trigger-target)/2))",
          cleared_at(ctl) == 200000, ctl["walk"])
    check("F1: with the set withheld the lockout clears at the SAME point (exit 2 is not blocked by the withheld "
          "set; only exit 1 accounts for it)", cleared_at(st) == cleared_at(ctl) == 200000, st["walk"])
finally:
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
