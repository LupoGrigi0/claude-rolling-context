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
     (test_tags_core covers the missing `why`);
  N. a well-formed rule the module does not act on (a non-builtin text_prefix /
     text_regex discard rule, a `policy: yeet` kind): "not implemented in this Ferry:
     <rule> (would be silently ignored)", naming the field, in-process and through
     `install`. Its control is from HISTORY: the parent of the commit that `git log -S
     TAGS_NOT_IMPLEMENTED -- hooks/ferry_config.py` names accepts all of them.

A complete non-builtin discard rule is therefore never ACCEPTED now: sections R and D
read "accepted" as "passes every field check, refused only as not implemented".

Each section names the field the refusal reports (the installer prints it) and shows a
valid neighbour accepted, so the check measures the rule, not a validator that refuses
everything. CONTROL per section (must FAIL the claim): a COPY of hooks/ferry_config.py
(tests/_tags_proxy.plant_tree, needles found exactly once) with that one check removed,
imported under another name: it accepts the bad block. The module under test is never
edited. Synthetic patterns and names only. Hark, 2026-12-19.
"""
import importlib.util
import json
import os
import subprocess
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
from _isolate import home_env  # noqa: E402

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


def NI(e):
    """True when the refusal is the not-implemented one (and so no field check fired first)."""
    return (e is not None and e[1].startswith("not implemented in this Ferry: ")
            and e[1].endswith("(would be silently ignored)"))


BLK = lambda *rules, **kw: dict({"enabled": True, "rules": list(rules)}, **kw)  # noqa: E731
EVIL = r"^(a+)+b"            # exponential on 'a' * 100000 with no b: never finishes
FINE = r"^\[synthetic junk\] "
# STAGE 4's rule (its adversarial review): a minimal loop's accepted neighbours are a command_exact, or a
# command_regex that admits NO probe (no newline, redirect, ; & | $( ) backtick), and Read/Grep carry a
# path predicate. The pre-stage-4 neighbour r"^stat -c %Y \S+$" is REFUSED now: \S+ admits
# `stat -c %Y >/tmp/x`, so `hacs read` could stay minimal through such a regex; a bare Read admits any file.
SAFE_RX = r"^stat -c %Y [A-Za-z0-9_./-]+$"
LEAKY_RX = r"^stat -c %Y \S+$"
GOOD_LOOP = [{"tool": "Bash", "command_regex": SAFE_RX}, {"tool": "Read", "path_exact": ["/tmp/ferry-mtime"]}]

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
    check("neighbours: an anchored command_regex passes (None); an anchored text_regex passes the budget and is "
          "refused ONLY as not implemented (a non-builtin discard rule, section N)",
          NI(err(BLK(junk_rule(match={"text_regex": FINE})))) and err(BLK(hb_rule(GOOD_LOOP))) is None,
          (err(BLK(junk_rule(match={"text_regex": FINE}))), err(BLK(hb_rule(GOOD_LOOP)))))
    m, probs = planted("plant-no-timing", "    # The timing probe runs in a CHILD process with a hard timeout: a pathological\n",
                       "    return None  # PLANTED: compile only, never timed\n"
                       "    # The timing probe runs in a CHILD process with a hard timeout: a pathological\n")
    check("control setup: the timing-probe needle occurs exactly once (the plant took)", m is not None, probs)
    if m is not None:
        check("CONTROL (must FAIL R): the ferry_config copy with the timing probe removed ACCEPTS ^(a+)+b "
              "in a command_regex, and lets it through a text_regex (only the not-implemented refusal is left)",
              NI(err(BLK(junk_rule(match={"text_regex": EVIL})), m))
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
    RD = {"tool": "Read", "path_exact": ["/tmp/ferry-mtime"]}
    CASES = [
        (["PowerShell"], "tags.rules[hb].loop_tools[0]"),
        ([RD, "Shell"], "tags.rules[hb].loop_tools[1]"),
        ([{"tool": "Bash"}], "tags.rules[hb].loop_tools[0]"),
        ([{"tool": "PowerShell", "command_regex": ""}], "tags.rules[hb].loop_tools[0].command_regex"),
        ([RD, {"tool": "Shell"}], "tags.rules[hb].loop_tools[1]"),
    ]
    got = [(lt, field(BLK(hb_rule(lt)))) for lt, _ in CASES]
    check("five command-taking tools without a command predicate (bare PowerShell, bare Shell, {Bash}, "
          "{PowerShell, ''}, {Shell}) each refused naming the exact entry (stage 4: a missing predicate "
          "names the entry itself, an empty regex names .command_regex)",
          all(g == f for (_, g), (_, f) in zip(got, CASES)), got)
    msgs = [(err(BLK(hb_rule(lt))) or ("", ""))[1] for lt, _ in CASES]
    check("...and each reason names the tool and the missing predicate (takes a command / needs a command "
          "predicate / non-empty regex)",
          "'PowerShell' takes a command" in msgs[0] and "'Shell' takes a command" in msgs[1]
          and "'Bash' needs a command predicate" in msgs[2] and "non-empty regex" in msgs[3]
          and "'Shell' needs a command predicate" in msgs[4], msgs)
    check("neighbours accepted (stage 4's rule): Read/Grep with path_exact / path_regex, {Bash, command_exact} "
          "and a command_regex that admits no probe",
          err(BLK(hb_rule([RD, {"tool": "Grep", "path_regex": r"^/tmp/[a-z]+$"}]))) is None
          and err(BLK(hb_rule([{"tool": "Bash", "command_exact": ["stat -c %Y /tmp/ferry-mtime"]}]))) is None
          and err(BLK(hb_rule(GOOD_LOOP))) is None,
          (err(BLK(hb_rule(GOOD_LOOP))),))
    e_rx = err(BLK(hb_rule([{"tool": "Bash", "command_regex": LEAKY_RX}])))
    e_rd = err(BLK(hb_rule(["Read", "Grep"])))
    check("neighbours REFUSED (stage 4 review): an anchored command_regex that admits a redirect "
          "(`stat -c %Y >/tmp/x`) names .command_regex and the probe; a bare Read / Grep names the entry "
          "and says it needs a path predicate",
          e_rx is not None and e_rx[0] == "tags.rules[hb].loop_tools[0].command_regex"
          and "admits a second command or a redirection" in e_rx[1]
          and e_rd is not None and e_rd[0] == "tags.rules[hb].loop_tools[0]" and "path_exact or path_regex" in e_rd[1],
          (e_rx, e_rd))
    # CONTROL from HISTORY: the parent of the commit that brought the probe refusal in
    # (git log -S command_regex_probe -- hooks/ferry_config.py) ACCEPTS the leaky regex and a bare Read.
    htree, hsha, hintro = px.history_tree(root, "hist-pre-probe", "command_regex_probe", "hooks/ferry_config.py")
    check(f"control M setup: pre-stage-4 ferry_config from history = {hsha[:7]} (parent of {hintro[:7] or '?'}, "
          f"the commit `git log -S command_regex_probe -- hooks/ferry_config.py` names)",
          htree is not None and (htree / "hooks" / "ferry_config.py").exists()
          and "command_regex_probe" not in (htree / "hooks" / "ferry_config.py").read_text(encoding="utf-8"),
          (hsha, hintro))
    if htree is not None:
        spec = importlib.util.spec_from_file_location("fc_hist_pre_probe", htree / "hooks" / "ferry_config.py")
        hmod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hmod)
        check("CONTROL (must FAIL M): the pre-stage-4 ferry_config ACCEPTS the regex that admits "
              "`stat ... >/tmp/x` and a bare Read, which this suite now refuses",
              err(BLK(hb_rule([{"tool": "Bash", "command_regex": LEAKY_RX}])), hmod) is None
              and err(BLK(hb_rule(["Read", "Grep"])), hmod) is None,
              (err(BLK(hb_rule([{"tool": "Bash", "command_regex": LEAKY_RX}])), hmod),
               err(BLK(hb_rule(["Read", "Grep"])), hmod)))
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
    check("the complete non-builtin discard rule passes every field check: its ONLY refusal is not implemented "
          "(the neighbour; section N)", NI(err(BLK(junk_rule()))), err(BLK(junk_rule())))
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
        check("CONTROL (must FAIL D): the copy requiring only `why` lets a discard rule with neither field past the "
              "field checks (only the not-implemented refusal is left)",
              NI(err(BLK(junk_rule(found_markers=None, reply_max_chars=None)), m)))

    # =========================================================================================
    print("N. a rule the module does not act on is REFUSED (card T34a, T31): never accepted and ignored")
    # =========================================================================================
    YEET = {"name": "junk-yeet", "policy": "yeet", "match": {"text_prefix": ["[synthetic junk]"]}}
    NOT_ACTED = [
        (BLK(junk_rule()), "tags.rules[junk].match.text_prefix",
         "not implemented in this Ferry: rules[junk] a non-builtin text_prefix discard rule (would be silently ignored)"),
        (BLK(junk_rule(match={"text_regex": FINE})), "tags.rules[junk].match.text_regex",
         "not implemented in this Ferry: rules[junk] a non-builtin text_regex discard rule (would be silently ignored)"),
        (BLK(YEET), "tags.rules[junk-yeet].policy",
         "not implemented in this Ferry: rules[junk-yeet] policy yeet (would be silently ignored)"),
        (BLK({"name": "doorbell-ring", "kind": "builtin", "policy": "yeet"}), "tags.rules[doorbell-ring].policy",
         "not implemented in this Ferry: rules[doorbell-ring] policy yeet (would be silently ignored)"),
    ]
    got = [err(b) for b, _, _ in NOT_ACTED]
    check("four rules the module does not act on (non-builtin text_prefix and text_regex discard, a non-builtin "
          "yeet kind, a built-in given policy yeet) are each REFUSED naming the field, with the exact reason",
          all(g == (fl, why) for g, (_, fl, why) in zip(got, NOT_ACTED)), got)
    ACTED = [BLK({"name": k, "kind": "builtin"}) for k in ("doorbell-ring", "chassis-canary", "chassis-launch")] + [
        BLK({"name": "keepalive-check", "prompt": "synthetic keepalive prompt"}),
        BLK({"name": "doorbell-ring", "why": "a synthetic why", "found_markers": ["mail"], "reply_max_chars": 99}),
        BLK(hb_rule(GOOD_LOOP))]
    check("neighbours accepted: the three built-in kinds, keepalive-check with a prompt, a built-in override "
          "(why / found_markers / reply_max_chars), a well-formed minimal rule",
          all(err(b) is None for b in ACTED), [err(b) for b in ACTED])
    # install says the same (the one resolver): exit non-zero, the field named, nothing written
    ihome = root / "n-home"
    (ihome / ".claude").mkdir(parents=True)
    (ihome / ".claude" / "settings.json").write_text('{"env": {}}\n')
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("ROLLING_CONTEXT_", "FERRY_", "ANTHROPIC_")) and k != "CLAUDE_CONFIG_DIR"}
    env.update(home_env(ihome), CLAUDE_CONFIG_DIR=str(ihome / ".claude"))
    outs = []
    for b, fl, _ in NOT_ACTED:
        (ihome / "preferences.json").write_text(json.dumps(
            {"ferry": {"port": 15752, "trigger": TRIGGER, "target": TARGET, "tags": b}}))
        r = subprocess.run([sys.executable, str(REPO / "hooks" / "ferry_config.py"), "install"], env=env,
                           capture_output=True, text=True)
        o = r.stdout + r.stderr
        outs.append((r.returncode, f'"{fl}"' in o, "not implemented in this Ferry" in o))
    check("`ferry_config.py install` refuses each of the four: exit non-zero, the field and the reason printed, "
          "settings.json untouched", all(c != 0 and a and b for c, a, b in outs)
          and (ihome / ".claude" / "settings.json").read_text() == '{"env": {}}\n', outs)
    # CONTROL from HISTORY: the parent of the commit that brought TAGS_NOT_IMPLEMENTED into
    # hooks/ferry_config.py (git log -S): there every one of the four is ACCEPTED (None).
    htree, hsha, hintro = px.history_tree(root, "hist-pre-ni", "TAGS_NOT_IMPLEMENTED", "hooks/ferry_config.py")
    check(f"control N setup: pre-fix ferry_config from history = {hsha[:7]} (parent of {hintro[:7] or '?'}, the "
          f"commit `git log -S TAGS_NOT_IMPLEMENTED -- hooks/ferry_config.py` names)",
          htree is not None and (htree / "hooks" / "ferry_config.py").exists()
          and "TAGS_NOT_IMPLEMENTED" not in (htree / "hooks" / "ferry_config.py").read_text(encoding="utf-8"),
          (hsha, hintro))
    if htree is not None:
        spec = importlib.util.spec_from_file_location("fc_hist_pre_ni", htree / "hooks" / "ferry_config.py")
        hmod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hmod)
        check("CONTROL (must FAIL N): the pre-fix ferry_config ACCEPTS all four (they would be silently ignored)",
              all(err(b, hmod) is None for b, _, _ in NOT_ACTED), [err(b, hmod) for b, _, _ in NOT_ACTED])
finally:
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
