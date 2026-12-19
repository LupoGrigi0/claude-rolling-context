#!/usr/bin/env python3
"""T31, the clauses the card listed UNBUILT: ferry_config.tags_error (THE ONE resolver
install, hook registration and the proxy at start all call) refuses

  R. a rule regex (a non-builtin `match.text_regex`, a minimal rule's `command_regex`)
     that does not run under the 50 ms budget on a 100k-char string
     (TAGS_REGEX_BUDGET_S; the probe runs in a child with a hard timeout);
  B. `priority_budget_tokens` and `minimal_max_tokens` at or above `target`
     (the pin budget half is test_tags_pin.py / test_tags_core.py);
  M. a `minimal` rule with no `loop_tools`, and every command-taking tool given without
     a `command_regex` (bare PowerShell / Shell names, and {tool: Bash|PowerShell} objects
     with no regex), beyond test_tags_core's one bare-"Bash" case;
  D. a non-builtin `discard` rule missing `found_markers` or `reply_max_chars`
     (test_tags_core covers the missing `why`).

Each section names the field the refusal reports (the installer prints it) and shows a
valid neighbour accepted, so the check measures the rule, not a validator that refuses
everything. CONTROL per section (must FAIL the claim): a COPY of hooks/ferry_config.py
(tests/_tags_proxy.plant_tree, needles found exactly once) with that one check removed,
imported under another name: it accepts the bad block. The module under test is never
edited. Synthetic patterns and names only. Hark, 2026-12-19.
"""
import importlib.util
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "hooks"))
import ferry_config as fc  # noqa: E402
import _tags_proxy as px  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:400]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-tags-t31-"))
TRIGGER, TARGET = 800000, 600000


def err(block, mod=fc):
    """-> (field, why) or None, exactly as install and the proxy call it."""
    return mod.tags_error(json.dumps(block), TRIGGER, TARGET)


def field(block, mod=fc):
    e = err(block, mod)
    return e[0] if e else None


def planted(name, needle, repl):
    """A copy of the tree with ONE edit in hooks/ferry_config.py, imported as its own module."""
    tree, problems = px.plant_tree(root, name, {"hooks/ferry_config.py": [(needle, repl)]})
    if problems:
        return None, problems
    spec = importlib.util.spec_from_file_location(f"fc_{name.replace('-', '_')}", tree / "hooks" / "ferry_config.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, problems


def junk_rule(**kw):
    r = {"name": "junk", "match": {"text_prefix": ["[synthetic junk]"]}, "policy": "discard",
         "why": "a synthetic junk ping", "found_markers": ["mail"], "reply_max_chars": 200}
    r.update(kw)
    return {k: v for k, v in r.items() if v is not None}


def hb_rule(loop_tools="__absent__"):
    r = {"name": "hb", "match": {"text_prefix": ["[synthetic heartbeat]"]}, "policy": "minimal"}
    if loop_tools != "__absent__":
        r["loop_tools"] = loop_tools
    return r


BLK = lambda *rules, **kw: dict({"enabled": True, "rules": list(rules)}, **kw)  # noqa: E731
EVIL = r"^(a+)+b"            # exponential on 'a' * 100000 with no b: never finishes
FINE = r"^\[synthetic junk\] "
GOOD_LOOP = [{"tool": "Bash", "command_regex": r"^stat -c %Y \S+$"}, "Read"]

try:
    # =========================================================================================
    print("R. every rule regex runs under the 50 ms budget on a 100k-char string, or is refused")
    # =========================================================================================
    check("the budget is 50 ms (TAGS_REGEX_BUDGET_S) and the child probe has a hard timeout",
          fc.TAGS_REGEX_BUDGET_S == 0.05 and fc.TAGS_REGEX_PROBE_TIMEOUT_S > 0)
    t0 = time.monotonic()
    e = err(BLK(junk_rule(match={"text_regex": EVIL})))
    spent = time.monotonic() - t0
    check("a catastrophic text_regex ^(a+)+b is REFUSED, naming tags.rules[junk].match.text_regex",
          e is not None and e[0] == "tags.rules[junk].match.text_regex", e)
    check("...the reason says it ran over budget (catastrophic backtracking / did not finish)",
          e is not None and ("did not finish" in e[1] or "took" in e[1]) and "100k-char" in e[1], e)
    check("...and the resolver itself did not hang (returned within the probe timeout + 3 s)",
          spent < fc.TAGS_REGEX_PROBE_TIMEOUT_S + 3, round(spent, 2))
    e = err(BLK(hb_rule([{"tool": "Bash", "command_regex": EVIL}])))
    check("a catastrophic loop_tools command_regex is REFUSED, naming tags.rules[hb].loop_tools[0].command_regex",
          e is not None and e[0] == "tags.rules[hb].loop_tools[0].command_regex", e)
    check("a text_regex that does not compile is refused, naming the field",
          field(BLK(junk_rule(match={"text_regex": "([unclosed"}))) == "tags.rules[junk].match.text_regex")
    check("neighbours accepted: an anchored text_regex and an anchored command_regex pass (None)",
          err(BLK(junk_rule(match={"text_regex": FINE}))) is None and err(BLK(hb_rule(GOOD_LOOP))) is None,
          (err(BLK(junk_rule(match={"text_regex": FINE}))), err(BLK(hb_rule(GOOD_LOOP)))))
    m, probs = planted("plant-no-timing", "    # The timing probe runs in a CHILD process with a hard timeout: a pathological\n",
                       "    return None  # PLANTED: compile only, never timed\n"
                       "    # The timing probe runs in a CHILD process with a hard timeout: a pathological\n")
    check("control setup: the timing-probe needle occurs exactly once (the plant took)", m is not None, probs)
    if m is not None:
        check("CONTROL (must FAIL R): the ferry_config copy with the timing probe removed ACCEPTS ^(a+)+b "
              "in both a text_regex and a command_regex",
              err(BLK(junk_rule(match={"text_regex": EVIL})), m) is None
              and err(BLK(hb_rule([{"tool": "Bash", "command_regex": EVIL}])), m) is None)

    # =========================================================================================
    print("B. priority_budget_tokens and minimal_max_tokens each below target")
    # =========================================================================================
    for k in ("priority_budget_tokens", "minimal_max_tokens"):
        check(f"{k} == target ({TARGET}) is refused, naming tags.{k}",
              field({"enabled": True, k: TARGET}) == f"tags.{k}", err({"enabled": True, k: TARGET}))
        check(f"{k} above target (700,000) is refused, naming tags.{k}; the reason says `below target`",
              field({"enabled": True, k: 700000}) == f"tags.{k}"
              and "below target" in (err({"enabled": True, k: 700000}) or ("", ""))[1])
        check(f"{k} one below target (599,999) is accepted", err({"enabled": True, k: TARGET - 1}) is None,
              err({"enabled": True, k: TARGET - 1}))
    m, probs = planted("plant-below-target",
                       'TAGS_BELOW_TARGET = ("pin_budget_tokens", "priority_budget_tokens", "minimal_max_tokens")\n',
                       'TAGS_BELOW_TARGET = ("pin_budget_tokens",)  # PLANTED: only the pin budget checked\n')
    check("control setup: the TAGS_BELOW_TARGET needle occurs exactly once", m is not None, probs)
    if m is not None:
        check("CONTROL (must FAIL B): the copy checking only the pin budget ACCEPTS priority 600,000 and minimal 700,000",
              err({"enabled": True, "priority_budget_tokens": TARGET}, m) is None
              and err({"enabled": True, "minimal_max_tokens": 700000}, m) is None)

    # =========================================================================================
    print("M. a minimal rule has loop_tools; every command-taking tool in it carries a command_regex")
    # =========================================================================================
    check("a minimal rule with NO loop_tools is refused, naming tags.rules[hb].loop_tools",
          field(BLK(hb_rule())) == "tags.rules[hb].loop_tools", err(BLK(hb_rule())))
    check("a minimal rule with an EMPTY loop_tools list is refused, naming tags.rules[hb].loop_tools",
          field(BLK(hb_rule([]))) == "tags.rules[hb].loop_tools")
    CASES = [
        (["PowerShell"], "tags.rules[hb].loop_tools[0]"),
        (["Read", "Shell"], "tags.rules[hb].loop_tools[1]"),
        ([{"tool": "Bash"}], "tags.rules[hb].loop_tools[0].command_regex"),
        ([{"tool": "PowerShell", "command_regex": ""}], "tags.rules[hb].loop_tools[0].command_regex"),
        ([{"tool": "Read"}, {"tool": "Shell"}], "tags.rules[hb].loop_tools[1].command_regex"),
    ]
    got = [(lt, field(BLK(hb_rule(lt)))) for lt, _ in CASES]
    check("five command-taking tools without a regex (bare PowerShell, bare Shell, {Bash}, {PowerShell, ''}, "
          "{Shell}) each refused naming the exact entry",
          all(g == f for (_, g), (_, f) in zip(got, CASES)), got)
    check("neighbours accepted: bare no-command tools (Read, Grep) and {Bash, command_regex}",
          err(BLK(hb_rule(["Read", "Grep"]))) is None and err(BLK(hb_rule(GOOD_LOOP))) is None)
    m, probs = planted("plant-no-minimal", '    if policy == "minimal":\n',
                       '    if False:  # PLANTED: the minimal-rule checks skipped\n')
    check("control setup: the minimal-rule needle occurs exactly once", m is not None, probs)
    if m is not None:
        check("CONTROL (must FAIL M): the copy without the minimal checks ACCEPTS no loop_tools and {Bash} with no regex",
              err(BLK(hb_rule()), m) is None and err(BLK(hb_rule([{"tool": "Bash"}])), m) is None
              and err(BLK(hb_rule(["PowerShell"])), m) is None)

    # =========================================================================================
    print("D. a non-builtin discard rule missing found_markers or reply_max_chars is refused")
    # =========================================================================================
    check("the complete non-builtin discard rule is accepted (the neighbour)", err(BLK(junk_rule())) is None,
          err(BLK(junk_rule())))
    check("no found_markers: refused, naming tags.rules[junk].found_markers",
          field(BLK(junk_rule(found_markers=None))) == "tags.rules[junk].found_markers",
          err(BLK(junk_rule(found_markers=None))))
    check("no reply_max_chars: refused, naming tags.rules[junk].reply_max_chars",
          field(BLK(junk_rule(reply_max_chars=None))) == "tags.rules[junk].reply_max_chars",
          err(BLK(junk_rule(reply_max_chars=None))))
    check("...the reason says it is required for policy discard",
          "required for policy discard" in (err(BLK(junk_rule(reply_max_chars=None))) or ("", ""))[1])
    check("empty found_markers [] and reply_max_chars 0 are refused too (present but not usable)",
          field(BLK(junk_rule(found_markers=[]))) == "tags.rules[junk].found_markers"
          and field(BLK(junk_rule(reply_max_chars=0))) == "tags.rules[junk].reply_max_chars")
    check("a built-in discard kind (doorbell-ring) needs neither: the code defaults apply (accepted)",
          err(BLK({"name": "doorbell-ring", "kind": "builtin"})) is None)
    m, probs = planted("plant-why-only", '            for need in ("why", "found_markers", "reply_max_chars"):\n',
                       '            for need in ("why",):  # PLANTED: only why required\n')
    check("control setup: the required-fields needle occurs exactly once", m is not None, probs)
    if m is not None:
        check("CONTROL (must FAIL D): the copy requiring only `why` ACCEPTS a discard rule with neither field",
              err(BLK(junk_rule(found_markers=None, reply_max_chars=None)), m) is None)
finally:
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
