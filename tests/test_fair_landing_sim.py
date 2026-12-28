#!/usr/bin/env python3
"""The landing rule against a world that knows the truth (_landing_sim.py), on fixed seeds.

The findings of the adversarial review of the rule (2026-12-26), each with the tree before their fix as
its control: the parent, from history, of the commit that gave every conversation its own record.

  A  two conversations that both curate over the ceiling, taking turns: each is locked out
     (before: they replaced each other's watch, and neither ever was). One that thrashes beside a healthy
     one: only that one is, and the healthy one goes on being curated, whichever is the mind
  S  side calls (a title, a call over the whole history without the tools) share the session: they neither end a
     lockout nor pass for a landing
  B  thinking and images have no characters: with them in every turn a real thrash is still seen, and with screenshots
     near the ceiling the verdicts are right (before, half the good landings got a strike). Late thinking is a known limit:
     printed, not counted
  C  curation-not-landing ends with its conversation: at a /compact, or an hour after a helper is gone
  D  a history whose FIRST message changes with every request raises it
  R  24 random worlds, one to three conversations: no lockout that the truth does not bear out more
     often than before, and no conversation with 5 landings in a row over the ceiling and no lockout

Run: python3 tests/test_fair_landing_sim.py      (stdlib only; a few minutes, two processes)
"""
import json
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
from _tags_s3 import Checker  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-landing-sim-")).resolve()
RUNS = []
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))    # interrupted: the `finally` below stops the two worlds


def world(name, tree):
    (root / name).mkdir()
    p = subprocess.Popen([sys.executable, str(REPO / "tests" / "_landing_sim.py"), str(tree), str(root / name / "work")],
                         stdout=open(root / name / "out", "w"), stderr=open(root / name / "err", "w"), cwd=str(root / name))
    RUNS.append(p)
    return name, p


def result(run):
    name, p = run
    p.wait(timeout=800)
    lines = (root / name / "out").read_text(encoding="utf-8").strip().splitlines()
    if p.returncode or not lines:
        check(f"the world on the {name} tree ran", False, (root / name / "err").read_text(encoding="utf-8")[-900:])
        return None
    return json.loads(lines[-1])


try:
    old_tree, _parent, sha = tp.history_tree(root, "before", "_conversations = collections", "proxy/server.py")
    check(f"the control tree is the one before each conversation had its record, from history ({str(sha)[:10]})", old_tree is not None, sha)
    if old_tree is None:
        raise SystemExit(1)
    new, old = [result(x) for x in (world("new", REPO), world("old", old_tree))]
    if new and old:
        for key, what in (("two_minds", "two main loops"), ("mind_and_helper", "a main loop and its subagent")):
            check(f"A {what}, both over the ceiling, taking turns: both locked out, within 12 curations",
                  all(o["ready"] and o["locked"] == [True, True] and o["curations"] <= 12 for o in new[key]), new[key])
            check(f"A CONTROL: before, {what} were never locked out, over dozens of curations",
                  all(o["ready"] and o["locked"] == [False, False] and o["curations"] > 20 for o in old[key]), old[key])
        for key, what, want in (("helper_thrashes", "the helper", [False, True]), ("mind_thrashes", "the mind", [True, False])):
            check(f"A only {what} is over: only it is locked out, and the other goes on being curated",
                  all(o["ready"] and o["locked"] == want and o["goes_on"] for o in new[key]), new[key])
        check("A CONTROL: before, that never locked out the right one alone",
              not any(o["locked"] == [False, True] and o["goes_on"] for o in old["helper_thrashes"]), old["helper_thrashes"])

        check("S side calls after every turn: a mind over the ceiling is locked out, within 8 curations, and stays so",
              all(o["ready"] and o["locked_after"] and o["locked_after"] <= 8 and o["still"] and not o["ended_by_a_small_one"]
                  for o in new["side_calls"]), new["side_calls"])
        check("S CONTROL: before, it was never locked out, or the next title ended it",
              not any(o["still"] for o in old["side_calls"]), old["side_calls"])

        lag = [None if o["locked_after"] is None or o["truth"] is None else o["locked_after"] - o["truth"] for o in new["hidden"]]
        check(f"B thinking and screenshots in every turn: a real thrash is seen, at most 3 curations after the truth {lag}",
              all(o["ready"] for o in new["hidden"]) and all(x is not None and x <= 3 for x in lag), new["hidden"])
        n, b = new["images"], old["images"]
        check(f"B a screenshot in every turn, landings near the ceiling: none of {n['under']} good ones gets a strike, and at most one in "
              f"ten of the {n['over']} others passes (judged {n['off']:+,} tokens off)", n["under"] > 10 and n["over"] > 10 and not n["struck"]
              and 10 * n["passed"] <= n["over"], n)
        check(f"B CONTROL: before, {b['struck']} of {b['under']} good ones got one ({b['off']:+,} off)", 4 * b["struck"] > b["under"], b)
        n = new["thinking"]
        check.finding("B known limit: late THINKING has no characters and no fair estimate, so it stays in the landing",
                      n["struck"] == 0, f"{n['struck']} of {n['under']} good landings near the ceiling get a strike ({n['off']:+,} tokens off, "
                      "three late turns with 1,500 each); before the review's fix the same")

        n, b = new["never_used"], old["never_used"]
        check("D the first message changes with every request: the alarm, within a few curations", n["first_message"] and n["first_message"] <= 5, n)
        check("D CONTROL: before, nothing was said", b["first_message"] is None, b)
        check("C the alarm ends at the /compact", n["old_message"] and n["after_compact"] is None, n)
        check("C ... and an hour after the helper it is about was last seen", n["helper"] and n["helper_gone"][0] == "curation-not-landing"
              and n["helper_gone"][-1] is None, n)
        check("C CONTROL: before, it stood in both cases", b["after_compact"] == b["helper_gone"][-1] == "curation-not-landing", b)

        n, b = new["worlds"], old["worlds"]
        print(f"  (24 worlds: locked out {n['locked']}, wrongly {len(n['false'])}, missed {len(n['missed'])}; "
              f"before: {b['locked']}, {len(b['false'])}, {len(b['missed'])})")
        check(f"R no thrash goes unseen: never five landings in a row over the ceiling since the last lockout; {n['again']} were let go, "
              "had grown no better, and were locked out again", not n["missed"] and n["again"] > 5, (n["missed"], n["again"]))
        check("R lockouts the truth does not bear out: no more than before, and not one in four", len(n["false"]) <= len(b["false"])
              and 4 * len(n["false"]) <= max(4, n["locked"]), (n["false"], b["false"]))
        check("R no error in the log", n["errors"] == 0, n["errors"])
finally:
    for p in RUNS:
        if p.poll() is None:
            p.kill()
    if check.failed or not check.passed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed or not check.passed else 0)
