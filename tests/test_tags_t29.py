#!/usr/bin/env python3
"""T29, the clauses the card listed UNBUILT, measured on a REAL proxy (tags enabled, a
recording stub upstream):

  K. /health.tags: the keys of the card's 19-key list that the product carries, each
     with its type, asserted together (the other suites assert only the keys they use).
     The card's list is DESIGN §10's; the keys the product does NOT carry are printed
     as `FINDING` lines, never asserted as present (they are the card's finding, not
     this suite's pass).
  R. docs/RUNBOOK.md §6 (Tags) names the operator step for ALL 16 tags alarm strings:
     `tags config invalid: <field>` and the raw-size alarm (a paragraph each), and the
     14 of DESIGN §8 / the code (one row each of §6's alarm table, a meaning and a
     non-empty operator step). Was: the 14 printed as `FINDING` lines.

  C. tools/ferry-canary reads /health.tags (card T29/T30): exit 1 with the reason on
     tags.state config-error (a refused block), module-error (the module raised at
     start), unreadable (tags.json missing while tags.receipts.jsonl proves a store
     existed), and on a tags-* alarm with no failing state (a corrupt tags.json:
     off:sidecar-corrupt + tags-sidecar); exit 0 on a healthy layer; under the kill
     switch (off:kill-switch) exit 0 and print "tags off: kill switch (<path>)".
     Pin starvation's exit 1 is test_tags_pin.py's (T13), unchanged.

CONTROL C (must FAIL), from HISTORY: the canary of the parent of the commit that
`git log -S TAGS_FAIL_STATES -- tools/ferry-canary` names, run against the same proxies:
it exits 0 on every broken layer and prints nothing under the kill switch.
CONTROL K (must FAIL): a copy of the tree (tests/_tags_proxy.plant_tree) whose
ferry_tags.health() drops `priority_est` and returns `pinned_est` as a string: the same
key/type check run on that proxy's /health fails. CONTROL R (must FAIL): the same grep on
a copy of RUNBOOK §6 with the `tags config invalid` paragraph removed finds nothing; and,
from HISTORY, the RUNBOOK of the parent of the commit that `git log -S "The other tags
alarm strings" -- docs/RUNBOOK.md` names carries none of the 14 rows.
The module under test is never edited. Hark, 2026-12-19.
"""
import json
import os
import re
import shutil
import subprocess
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
    print("R. docs/RUNBOOK.md §6 names the operator step for all 16 tags alarm strings")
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
    def table_rows(sec):
        """{alarm string: (meaning, step)} for every row of §6's alarm table (3 cells)."""
        out = {}
        for ln in sec.splitlines():
            cells = [c.strip() for c in ln.strip().strip("|").split("|")] if ln.lstrip().startswith("|") else []
            if len(cells) == 3 and not set(cells[0]) <= set("-: "):
                out[cells[0]] = (cells[1], cells[2])
        return out

    def rows_naming(sec):
        rows = table_rows(sec)
        return {a: any(a in k and m and st_ for k, (m, st_) in rows.items()) for a in DESIGN8}

    have = rows_naming(sec6)
    check(f"§6's alarm table has one row per DESIGN §8 string, each with a meaning and an operator step "
          f"({len(DESIGN8)} strings)", all(have.values()), [a for a, ok in have.items() if not ok])
    check(f"all {len(CARRIED) + len(DESIGN8)} tags alarm strings are named in §6 with their step "
          f"(2 paragraphs + {len(DESIGN8)} rows)",
          len(CARRIED) + len(DESIGN8) == 16 and all(names_step(sec6, a, w) for a, w in CARRIED) and all(have.values()))
    htree, hsha, hintro = px.history_tree(root, "hist-pre-runbook", "The other tags alarm strings", "docs/RUNBOOK.md",
                                          dirs=("docs",))
    old_rb = (htree / "docs" / "RUNBOOK.md").read_text(encoding="utf-8") if htree is not None else ""
    om = re.search(r"^## 6\. Tags.*?(?=^## |\Z)", old_rb, re.S | re.M)
    old_have = rows_naming(om.group(0) if om else "")
    check(f"control R2 setup: pre-fix RUNBOOK from history = {hsha[:7]} (parent of {hintro[:7] or '?'}, the commit "
          f"`git log -S 'The other tags alarm strings' -- docs/RUNBOOK.md` names) has a §6",
          htree is not None and om is not None, (hsha, hintro))
    check("CONTROL R2 (must FAIL R): the pre-fix §6 has a row for none of the 14", om is not None and not any(old_have.values()),
          [a for a, ok in old_have.items() if ok])
    cut = re.sub(r"\*\*`tags config invalid: <field>`\*\*.*?(?=\n\s*\n|\Z)", "", sec6, flags=re.S)
    check("CONTROL (must FAIL R): with the `tags config invalid` paragraph cut from a copy of §6 the grep finds no step",
          cut != sec6 and not names_step(cut, "tags config invalid", CARRIED[0][1]))

    # =========================================================================================
    print("C. tools/ferry-canary reads /health.tags: broken layer -> exit 1 with the reason; kill switch -> exit 0 + said")
    # =========================================================================================
    def canary(p, tool=REPO / "tools" / "ferry-canary"):
        c = subprocess.run([sys.executable, str(tool), "--port", str(p.port), "--data", os.path.realpath(p.data)],
                           capture_output=True, text=True, timeout=90)
        return c.returncode, (c.stdout + c.stderr).strip()

    CASES = {}
    try:
        CASES["healthy"] = px.start_proxy(root, "c-healthy", BLOCK, rec.port, PROCS)
        CASES["config-error"] = px.start_proxy(root, "c-config", dict(BLOCK, pin_budget_tokens=300000), rec.port, PROCS)
        mtree, mprob = px.plant_tree(root, "c-module-tree", {"proxy/ferry_tags.py": [
            ("def build_rules(block_rules, api_form=None, chassis=None):\n",
             "def build_rules(block_rules, api_form=None, chassis=None):\n"
             "    raise RuntimeError('SCENARIO: the module cannot build its rules')\n")]})
        check("C setup: the module-error scenario's tree took (build_rules raises at start)", not mprob, mprob)
        CASES["module-error"] = px.start_proxy(root, "c-module", BLOCK, rec.port, PROCS, tree=mtree)
        dmiss = root / "c-missing" / "ferry-data"
        dmiss.mkdir(parents=True)
        (dmiss / "tags.receipts.jsonl").write_text("")
        CASES["unreadable"] = px.start_proxy(root, "c-missing", BLOCK, rec.port, PROCS, data=dmiss)
        dcorr = root / "c-corrupt" / "ferry-data"
        dcorr.mkdir(parents=True)
        (dcorr / "tags.json").write_text("{not json")
        CASES["tags-alarm"] = px.start_proxy(root, "c-corrupt", BLOCK, rec.port, PROCS, data=dcorr)
        ks = root / "c-ks" / "fleet" / "tags-kill-switch"
        ks.parent.mkdir(parents=True)
        ks.write_text("steward: tags off\n")
        CASES["kill-switch"] = px.start_proxy(root, "c-ks", dict(BLOCK, kill_switch=str(ks)), rec.port, PROCS)
    except px.CouldNotLook as e:
        print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
    hs = {k: px.health(p.port) for k, p in CASES.items()}
    st = {k: (h.get("tags") or {}).get("state") for k, h in hs.items()}
    check("C setup: each scenario's /health reads as intended (on, config-error, module-error, unreadable with "
          "store missing, off:sidecar-corrupt with a tags-sidecar alarm, off:kill-switch)",
          st == {"healthy": "on", "config-error": "config-error", "module-error": "module-error",
                 "unreadable": "unreadable", "tags-alarm": "off:sidecar-corrupt", "kill-switch": "off:kill-switch"}
          and (hs["unreadable"]["tags"].get("store") == "missing")
          and (hs["tags-alarm"].get("alarm") or {}).get("kind") == "tags-sidecar", (st, hs["tags-alarm"].get("alarm")))
    got = {k: canary(p) for k, p in CASES.items()}
    check("the healthy layer: canary exit 0, OK, no tags line", got["healthy"][0] == 0
          and got["healthy"][1].startswith("ferry-canary: OK") and "tags off" not in got["healthy"][1], got["healthy"])
    for k, want in (("config-error", "pin_budget_tokens"), ("module-error", "SCENARIO: the module cannot build its rules"),
                    ("unreadable", "store missing"), ("tags-alarm", "tags-sidecar")):
        check(f"{k}: canary exit 1, FAIL, the reason in the line (`{want}`)", 
              got[k][0] == 1 and "ferry-canary: FAIL: tags" in got[k][1] and want in got[k][1], got[k])
    check(f"kill switch: canary exit 0 and prints `tags off: kill switch ({ks})`",
          got["kill-switch"][0] == 0 and f"tags off: kill switch ({ks})" in got["kill-switch"][1]
          and "ferry-canary: OK" in got["kill-switch"][1], got["kill-switch"])
    htree, hsha, hintro = px.history_tree(root, "hist-pre-canary", "TAGS_FAIL_STATES", "tools/ferry-canary",
                                          dirs=("tools", "hooks"))
    check(f"control C setup: pre-fix canary from history = {hsha[:7]} (parent of {hintro[:7] or '?'}, the commit "
          f"`git log -S TAGS_FAIL_STATES -- tools/ferry-canary` names); it has no tags check",
          htree is not None and "TAGS_FAIL_STATES" not in (htree / "tools" / "ferry-canary").read_text(encoding="utf-8"),
          (hsha, hintro))
    if htree is not None:
        old = {k: canary(p, htree / "tools" / "ferry-canary") for k, p in CASES.items()}
        check("CONTROL (must FAIL C): the pre-fix canary exits 0 on all four broken layers and prints no kill-switch "
              "line", all(old[k][0] == 0 for k in ("config-error", "module-error", "unreadable", "tags-alarm"))
              and "kill switch" not in old["kill-switch"][1], old)
    for p in CASES.values():
        p.stop()
finally:
    teardown()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
