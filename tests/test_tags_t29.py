#!/usr/bin/env python3
"""T29, the clauses the card listed UNBUILT, measured on a REAL proxy (tags enabled, a
recording stub upstream):

  K. /health.tags: the keys of the card's 19-key list that the product carries, each
     with its type, asserted together (the other suites assert only the keys they use).
     The card's list is DESIGN §10's; the keys the product does NOT carry are printed
     as `FINDING` lines, never asserted as present (they are the card's finding, not
     this suite's pass).
  R. docs/RUNBOOK.md §6 (Tags) names the operator step for the tags alarm strings it
     carries: `tags config invalid: <field>` and the raw-size alarm. The design §8
     strings it does not carry are printed as `FINDING` lines.

CONTROL K (must FAIL): a copy of the tree (tests/_tags_proxy.plant_tree) whose
ferry_tags.health() drops `priority_est` and returns `pinned_est` as a string: the same
key/type check run on that proxy's /health fails. CONTROL R (must FAIL): the same grep on
a copy of RUNBOOK §6 with the `tags config invalid` paragraph removed finds nothing.
The module under test is never edited. Hark, 2026-12-19.
"""
import re
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as px  # noqa: E402
from _tags_fixtures import block_for  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:400]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-tags-t29-"))
PROCS = []

# The card's / DESIGN §10's 19 keys, in its order.
CARD_KEYS = ["state", "enabled", "schema", "rules", "bad_rules", "pinned_est", "pin_budget", "priority_est",
             "target", "sets", "pending_proposals", "last_rule_fire_at", "last_op_at", "store", "stale",
             "kill_switch", "local_limit", "raw_chars", "reason"]
STATES = re.compile(r"^(on|off|absent|scaffold|config-error|unreadable|module-error|off:[a-z-]+)$")
# The keys the product carries, with the type each must have. `kill_switch` is carried
# under the spelling `switch_path` (test_tags_health.py asserts that name).
TYPED = {
    "state": lambda v: isinstance(v, str) and bool(STATES.match(v)),
    "enabled": lambda v: v is True,
    "rules": lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v),
    "pinned_est": lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= 0,
    "pin_budget": lambda v: isinstance(v, int) and not isinstance(v, bool) and v > 0,
    "priority_est": lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= 0,
    "target": lambda v: isinstance(v, int) and not isinstance(v, bool) and v > 0,
    "sets": lambda v: isinstance(v, dict),
    "store": lambda v: isinstance(v, str) and v in ("ok", "unreadable", "unwritable", "missing"),
    "reason": lambda v: v is None or isinstance(v, str),
    "switch_path": lambda v: isinstance(v, str) and v.startswith("/"),
}


def key_type_problems(t):
    return [(k, t.get(k, "<absent>")) for k, ok in TYPED.items() if k not in t or not ok(t[k])]


def teardown():
    px.stop_all(PROCS)
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


rec = px.Recorder()
try:
    # =========================================================================================
    print("K. /health.tags: every carried key of the card's list, with its type, on a configured proxy")
    # =========================================================================================
    BLOCK = block_for(root)
    try:
        live = px.start_proxy(root, "live", BLOCK, rec.port, PROCS, target=600000)
    except px.CouldNotLook as e:
        print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
    t = px.health(live.port).get("tags") or {}
    probs = key_type_problems(t)
    check(f"/health.tags carries {', '.join(TYPED)} with their types (state on, enabled true, "
          f"ints for the estimates and budgets, sets a dict, store ok)", not probs, probs)
    check("the values agree with the configuration: state on, target 600,000, switch_path the block's kill_switch, "
          "rules lists keepalive-check", t.get("state") == "on" and t.get("target") == 600000
          and t.get("switch_path") == BLOCK["kill_switch"] and "keepalive-check" in (t.get("rules") or []), t)
    absent = [k for k in CARD_KEYS if k not in t and not (k == "kill_switch" and "switch_path" in t)]
    for k in absent:
        print(f"  FINDING (not a check): /health.tags has no `{k}` (card T29 / DESIGN §10 list it)")
    check("bookkeeping: the carried and the absent keys partition the card's 19 (kill_switch as switch_path)",
          len(CARD_KEYS) == 19 and sorted(set(CARD_KEYS) - set(absent))
          == sorted(k if k != "switch_path" else "kill_switch" for k in TYPED), absent)
    live.stop()

    needle_prio = '"spool_trust": self.spool_trust(), "sets": sets, "priority_est": prio,'
    needle_pin = '"pinned_est": pinned, '
    tree, problems = px.plant_tree(root, "plant-health", {"proxy/ferry_tags.py": [
        (needle_prio, '"spool_trust": self.spool_trust(), "sets": sets,'), (needle_pin, '"pinned_est": str(pinned), ')]})
    check("control setup: both health() needles occur exactly once in ferry_tags.py (the plant took)",
          not problems, problems)
    if not problems:
        try:
            ctl = px.start_proxy(root, "plant-health", BLOCK, rec.port, PROCS, tree=tree, target=600000)
        except px.CouldNotLook as e:
            print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
        cp = key_type_problems(px.health(ctl.port).get("tags") or {})
        check("CONTROL (must FAIL K): the planted health() (no priority_est, pinned_est a str) is caught by the "
              "same key/type check, naming exactly those two keys",
              sorted(k for k, _ in cp) == ["pinned_est", "priority_est"], cp)
        ctl.stop()

    # =========================================================================================
    print("R. docs/RUNBOOK.md §6 names the operator step for the tags alarm strings it carries")
    # =========================================================================================
    rb = (REPO / "docs" / "RUNBOOK.md").read_text(encoding="utf-8")
    m = re.search(r"^## 6\. Tags.*?(?=^## |\Z)", rb, re.S | re.M)
    sec6 = m.group(0) if m else ""
    check("docs/RUNBOOK.md has a §6 Tags section", bool(sec6))

    def names_step(sec, alarm, step_words):
        """The alarm string is in §6 and, in the same paragraph, an operator step."""
        for para in re.split(r"\n\s*\n", sec):
            if alarm in para and all(w in para for w in step_words):
                return True
        return False

    CARRIED = [("tags config invalid", ("Fix the named", "ferry-restart")),
               ("raw-size", ("watchdog must never restart", "alert"))]
    for alarm, words in CARRIED:
        check(f"§6 names `{alarm}` with its operator step ({' / '.join(words)})", names_step(sec6, alarm, words))
    # DESIGN §8's tags alarm strings (and the kinds the product raises) not in §6:
    DESIGN8 = ["tag-store-missing", "tag-store-unreadable", "tags: overlay refused", "pin_starvation",
               "set_thrash", "tags: overlay dropped on retry", "ring-tail-unrecognised", "spool-untrusted",
               "refused:capacity", "off:kill-switch", "tags: sidecar unusable", "tags: pin refused: budget",
               "tags: receipts not written", "tags module failed to start"]
    for s in DESIGN8:
        if s not in rb:
            print(f"  FINDING (not a check): docs/RUNBOOK.md does not name the alarm string `{s}`")
    cut = re.sub(r"\*\*`tags config invalid: <field>`\*\*.*?(?=\n\s*\n|\Z)", "", sec6, flags=re.S)
    check("CONTROL (must FAIL R): with the `tags config invalid` paragraph cut from a copy of §6 the grep finds no step",
          cut != sec6 and not names_step(cut, "tags config invalid", CARRIED[0][1]))
finally:
    teardown()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
