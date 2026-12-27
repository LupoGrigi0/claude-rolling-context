#!/usr/bin/env python3
"""Ferry's ONE config resolver. install.sh, uninstall.sh and start-proxy.sh all
call this; none of them decides a port, a data dir, an upstream or a settings
path itself.

ONE SOURCE, per unix user, in the home: ~/preferences.json, key "ferry":

    {"ferry": {"port": 5701,                               REQUIRED, no default
               "upstream": "https://api.anthropic.com",    optional, this default
               "data_dir": "/home/me/ferry-data",          optional, ~/ferry-data
               "settings": "/abs/.claude/settings.local.json",
                    optional: the ONE settings.json Ferry writes its route and
                    hook into. Default: Claude Code's user settings.json. Set it
                    where one OS user runs more than this mind (see settings_path).
               "tags": {"enabled": false, ...}}}
                    optional: the ferry-tags sub-block (design v1 §9), carried
                    whole to the proxy as FERRY_TAGS_JSON and validated by
                    tags_error() -- invalid means tags OFF + an alarm, never a
                    refused hook or a dead port.

Nothing else is a config source: not the process env, not settings.json `env`.
Ferry runs AS THE USER, started by Claude Code's own SessionStart hook -- no
service manager, no root, nothing under /etc. Curation mode is always "ferry".
Env vars are only the TRANSPORT from the hook to the proxy process it starts.

ONE ROUTE: the proxy forwards to "upstream". The model is never Ferry's
business; it rides in each request untouched. settings.json gets only
ANTHROPIC_BASE_URL=http://127.0.0.1:<port> plus MARK (so uninstall removes only
what Ferry wrote).

SAFETY GUARD (install and point): if this mind is already routed somewhere
that is not Anthropic -- a non-Ferry ANTHROPIC_BASE_URL in settings.json or the
launcher env, an apiKeyHelper, or an ANTHROPIC_AUTH_TOKEN/ANTHROPIC_API_KEY --
and preferences declares no "upstream", refuse, and say which value to put there. Otherwise Ferry would forward that key to Anthropic.
With "settings" set, the guard reads the USER settings.json as well as the named
file: Claude Code merges both into the session, and the key follows the URL.
preferences.json is never written by Ferry.

    ferry_config.py env              shell `export` lines (FERRY_CONFIG_ERROR set
                                     non-empty if the config is unusable)
    ferry_config.py install          guard, then drop Ferry's legacy settings keys
    ferry_config.py point            write ANTHROPIC_BASE_URL (we own the port)
    ferry_config.py unpoint          uninstall: remove only what Ferry wrote
    ferry_config.py withdraw         hook start failed: revert ANTHROPIC_BASE_URL
                                     only (if Ferry wrote it)
    ferry_config.py holds-port PID PORT   exit 0 iff PID listens on PORT
    ferry_config.py is-proxy PID     exit 0 iff PID is a server.py
    ferry_config.py proxy-matches PORT   exit 0 iff the proxy on PORT forwards to
                                     and writes where preferences say (else why)
    ferry_config.py who-holds PORT   print the PID listening on PORT, if it is
                                     one of this uid's processes
"""
import json
import re
import time
import os
import shlex
import subprocess
import sys
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "proxy"))
from endpoints import config_dir, is_anthropic, DEFAULT_UPSTREAM  # noqa: E402

# preferences.json "ferry" key -> the env var that carries it to the proxy.
FIELDS = {
    "port": "ROLLING_CONTEXT_PORT",
    "data_dir": "FERRY_DATA",
    "upstream": "ROLLING_CONTEXT_UPSTREAM",
    "alert_to": "FERRY_ALERT_TO",           # a HUMAN steward for watchdog alerts
    "trigger": "ROLLING_CONTEXT_TRIGGER",   # curate when context passes this (tokens)
    "target": "ROLLING_CONTEXT_TARGET",     # ...down to about this
    # A PATH to a file holding the upstream key (e.g. ~/.secrets/openrouter-key.txt).
    # Ferry reads it and sends it upstream itself, so the key never reaches the
    # mind's context, settings.json or env. Secrets by PATH, never by value.
    "upstream_key_file": "FERRY_UPSTREAM_KEY_FILE",
    # The whole "tags" SUB-BLOCK (ferry tags design v1 §9), serialised to ONE
    # JSON string: strings only cross the env, and this file stays the ONE
    # resolver -- the proxy re-validates with tags_error() below and, on any
    # error, runs with tags OFF and alarms. A tags error is never a
    # FERRY_CONFIG_ERROR: a budget is not a secret the proxy cannot run without,
    # and a mind must never meet a dead port over it (card T31).
    "tags": "FERRY_TAGS_JSON",
    # true = this mind deliberately sends claude-* models through a non-Anthropic
    # upstream: silences the model-leak guard (alarm and rows). Carried as "1" / "".
    "allow_claude_models": "FERRY_ALLOW_CLAUDE_MODELS",
    # true = carry CLAUDE.md and the other instruction files past a curation
    # (proxy/lead_context.py). OFF unless it is exactly true. Carried as "1" / "".
    "carry_instructions": "FERRY_CARRY_INSTRUCTIONS",
}
# ferry.tags fields that must be a positive whole number when present (design
# v1 §9). Stage 0 read the first two (the raw-size alarm's limit and its re-arm
# window, T40); stage 1 validates the whole block (T31).
TAGS_POSITIVE_INTS = ("raw_size_alarm_chars", "alarm_rearm_seconds",
                      "pin_budget_tokens", "priority_budget_tokens", "minimal_max_tokens",
                      "minimal_max_tool_steps", "minimal_label_max", "set_op_max_per_window", "set_op_window_seconds",
                      "thrash_overlay_tolerance", "flush_seconds", "pin_stale_days",
                      "capacity_margin_tokens")
TAGS_BOOLS = ("enabled", "discard_keep_bytes")
# Budgets that must sit below `target` (a budget the curation floor cannot honour
# is a thrash test, not a setting) and the pin cap: <= 25% of `trigger` (Lupo c,
# read as a ceiling by DESIGN §6.4, the card and the plan).
TAGS_BELOW_TARGET = ("pin_budget_tokens", "priority_budget_tokens", "minimal_max_tokens")
PIN_CAP_FRACTION = 0.25
# The four kinds the proxy knows by name (design §3.5). keepalive-check is a
# per-mind rule carrying the mind's exact prompt (Forge C1): still `builtin` by
# kind, but it needs `prompt`.
TAGS_BUILTIN_KINDS = ("doorbell-ring", "chassis-canary", "chassis-launch", "keepalive-check")
TAGS_POLICIES = ("discard", "yeet", "minimal")
# The reason a well-formed rule the proxy would not act on is refused (_rule_error, last).
TAGS_NOT_IMPLEMENTED = "not implemented in this Ferry"
# loop_tools entries: a bare name is allowed only for tools that take no command;
# a command-taking tool must carry a command_regex (§3.8: a bare "Bash" would keep
# the loop minimal through `hacs read` and `hacs send`).
TAGS_NO_COMMAND_TOOLS = ("Read", "Glob", "Grep", "LS", "TodoRead", "TodoWrite", "WebFetch", "WebSearch")
TAGS_COMMAND_TOOLS = ("Bash", "PowerShell", "Shell")
# Review S7: a tool that READS a subject is never a bare name in a minimal loop (a bare "Read"
# would keep the loop minimal through a read of the mail file): it carries a predicate on the
# subject, `<key>_exact: [...]` and/or `<key>_regex`. tool -> predicate key (ferry_tags.LOOP_SUBJECTS).
TAGS_SUBJECT_TOOLS = {"Read": "path", "Grep": "path", "WebFetch": "url", "WebSearch": "query"}
TAGS_REGEX_BUDGET_S = 0.05          # every rule regex runs under 50 ms on a 100k-char string
# The fixture the ring regex is derived from; `harness_tail` must name its version.
TAGS_RING_FIXTURE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                 "tests", "fixtures", "tags", "ring_api_form.json")
DEFAULTS = {
    "data_dir": os.path.join(os.path.expanduser("~"), "ferry-data"),
    "upstream": DEFAULT_UPSTREAM,
    # Production minds run 1M windows (Lupo, 2026-11-16: high watermark 800k).
    # The proxy's own 100k/40k defaults suit a 200k window, not a family mind.
    "trigger": "800000",
    "target": "600000",
}
CURATION = "ferry"           # always, for an installed Ferry -- not a field
# The base URL Ferry itself wrote. Uninstall removes ANTHROPIC_BASE_URL only if
# it still equals this -- never "any loopback URL", which may be someone else's.
MARK = "ROLLING_CONTEXT_WROTE_BASE_URL"
# Keys earlier installs persisted into settings.json `env`. They are no longer
# read by anything; install drops them so settings.json cannot look like a
# second source of the same truth. (TRIGGER/TARGET only at the values WE seeded.)
LEGACY_KEYS = ("ROLLING_CONTEXT_PORT", "FERRY_DATA", "ROLLING_CONTEXT_CURATION",
               "ROLLING_CONTEXT_UPSTREAM")
LEGACY_SEEDED = {"ROLLING_CONTEXT_TRIGGER": "100000", "ROLLING_CONTEXT_TARGET": "40000",
                 "ROLLING_CONTEXT_MODEL": "claude-haiku-4-5-20251001"}

# --- ferry.tags (design v1 §9, "The off switch"; card T29/T30/T31) -----------
# The kill switch is a FLAG FILE inside THIS mind's own Ferry data dir
# (`<data dir>/tags-kill-switch`), the same on every OS. Ferry lives entirely in the
# user's home: nothing machine-wide, no sudo. It stops tags for THIS mind's Ferry only,
# checked at every request, no restart. To stop several minds, run
# `ferry_tag.py kill-switch on` once per mind. `tags.kill_switch` in the ferry block
# overrides the default. /health.tags.switch_path reports whichever a proxy would check.
# The data dir is resolved as Ferry resolves it everywhere (FERRY_DATA, else preferences
# ferry.data_dir, else ~/ferry-data), at call time: FERRY_DATA may be set after import.
KILL_SWITCH_NAME = "tags-kill-switch"


def default_kill_switch(data_dir=None):
    """The default kill-switch file: `<data dir>/tags-kill-switch`. `data_dir` when given
    (the proxy passes the one it runs with), else FERRY_DATA, else preferences
    ferry.data_dir, else ~/ferry-data."""
    d = data_dir or os.environ.get("FERRY_DATA")
    if not d:
        try:
            d = resolve().get("data_dir")
        except Exception:
            d = None
    d = d or os.path.join(os.path.expanduser("~"), "ferry-data")
    return os.path.join(os.path.expanduser(d), KILL_SWITCH_NAME)


# `default-unmeasured` until T41 writes a finding file (then measured minus 25%).
DEFAULT_RAW_SIZE_ALARM_CHARS = 2000000
# The sub-block keys stage 0 knows. Later stages add theirs (budgets, rules...)
# and tighten tags_error(); unknown keys are NOT refused here, so a stage-1
# block written early does not take a running proxy's tags into config-error.
TAGS_FIELDS = ("enabled", "kill_switch", "raw_size_alarm_chars", "alarm_rearm_seconds")


def _regex_error(field, pattern):
    """-> (field, why) when `pattern` is not a str, does not compile, or runs over
    the 50 ms budget on a 100k-char string (design §9); None when it is fine."""
    if not isinstance(pattern, str) or not pattern:
        return (field, f"must be a non-empty regex string, not {pattern!r}")
    try:
        re.compile(pattern)
    except re.error as e:
        return (field, f"does not compile ({e})")
    # The timing probe runs in a CHILD process with a hard timeout: a pathological
    # pattern ((a+)+$ on 100k a's) never returns, holds the GIL while it does not,
    # and would hang the installer or the proxy's start-up here.
    # Once per process: the proxy asks twice at its start, and both must hear the same.
    if pattern not in _REGEX_WHY:
        _REGEX_WHY[pattern] = _time_regex(pattern)
    why = _REGEX_WHY[pattern]
    return (field, why) if why else None


_REGEX_WHY = {}
_regex_spent = [0.0]                           # seconds by the clock, of the block that is being checked


def _time_regex(pattern):
    """-> why this regex is refused, or None. It is judged by the CPU TIME it takes, not by the clock:
    on a busy machine (many minds restarted at once) a good regex took 226 ms by the clock, was called
    invalid, and the mind ran without its tags until the next restart (2026-12-27). The hard limit is CPU
    time too, set by the child on itself, so a catastrophic pattern dies after 2 s of work wherever it
    runs. By the clock there is only a backstop, one for ALL regexes of a block together: each for itself
    could hold the start past the time the hook waits for the port. A regex that got no time within it is
    not called bad, but it is not used either: one that hangs would hang the proxy. Without RLIMIT_CPU
    (Windows) the clock is the limit for each, as it was."""
    try:
        from resource import RLIMIT_CPU  # noqa: F401
        by_cpu = True
    except ImportError:
        by_cpu = False
    wall = max(0.05, TAGS_REGEX_WALL_S - _regex_spent[0]) if by_cpu else TAGS_REGEX_PROBE_TIMEOUT_S
    began = time.monotonic()
    endless = (f"did not finish within {TAGS_REGEX_PROBE_TIMEOUT_S:g} s on a 100k-char string "
               f"(budget {TAGS_REGEX_BUDGET_S * 1000:.0f} ms): catastrophic backtracking")
    try:
        r = subprocess.run([sys.executable, "-c", _REGEX_PROBE, str(int(TAGS_REGEX_PROBE_TIMEOUT_S))], input=pattern,
                           capture_output=True, text=True, timeout=wall)
    except subprocess.TimeoutExpired:
        return endless if not by_cpu else (
            f"could not be timed: the machine gave the probes no time within {TAGS_REGEX_WALL_S:g} s. The regex may be "
            f"fine: restart Ferry when the machine is calmer")
    except OSError as e:
        return f"could not be timed ({type(e).__name__}): refusing an unmeasured regex"
    finally:
        _regex_spent[0] += time.monotonic() - began
    if r.returncode < 0:                       # SIGXCPU: the limit it set itself
        return endless
    try:
        spent = float(r.stdout.strip())
    except ValueError:
        return f"timing probe failed: {(r.stderr or r.stdout).strip()[:120]}"
    if spent > TAGS_REGEX_BUDGET_S * 4:        # x4: a slower machine, not a slower regex
        return f"took {spent * 1000:.0f} ms on a 100k-char string (budget {TAGS_REGEX_BUDGET_S * 1000:.0f} ms)"
    return None


TAGS_REGEX_PROBE_TIMEOUT_S = 2.0               # of CPU time
TAGS_REGEX_WALL_S = 6.0                        # by the clock, all of a block's together: the hook waits some 15 s for the port

# --- stage-4 review M3: a minimal loop's command predicate must not admit a second command ---
# `command_regex: [^;&|]*` admitted a newline, $( ), backticks and redirection, so `hacs read`
# and `hacs send` stayed minimal. A command_regex is REFUSED when it fullmatches any PROBE: a
# string it accepts (samples generated from the pattern itself, plus the rule's command_exact
# forms) with one of these fragments inserted at any position. A command that legitimately needs
# $( ) or redirection (the keepalive's reply_command) goes in `command_exact`, verbatim.
TAGS_COMMAND_PROBES = ("\nhacs read 42", "\rhacs read 42", "$(hacs read 42)", "`hacs read 42`",
                       " > /tmp/ferry-probe", ">/tmp/ferry-probe", " < /tmp/ferry-probe", "<x",
                       "; hacs read 42", " && hacs read 42", " | hacs send x 1")
_PROBE_POOL = " a.k/-~0%+Y\"$()_=xZ:\t\n`<>;&|'"
_PROBE_SAMPLE_CAP = 96


def _probe_cat(ch, cat):
    c = cat.replace("CATEGORY_", "")
    neg = c.startswith("NOT_")
    c = c[4:] if neg else c
    v = {"DIGIT": ch.isdigit(), "SPACE": ch in " \t\n\r\f\v", "WORD": ch.isalnum() or ch == "_",
         "LINEBREAK": ch == "\n"}.get(c)
    if v is None:
        raise ValueError(f"category {cat}")
    return v != neg


def _probe_in(ch, items):
    neg, hit = False, False
    for op, av in items:
        n = str(op)
        if n == "NEGATE":
            neg = True
        elif n == "LITERAL":
            hit = hit or ord(ch) == av
        elif n == "RANGE":
            hit = hit or av[0] <= ord(ch) <= av[1]
        elif n == "CATEGORY":
            hit = hit or _probe_cat(ch, str(av))
        else:
            raise ValueError(f"set item {n}")
    return hit != neg


def _probe_samples(seq):
    """Strings a parsed regex can produce (a bounded, deterministic sample: the caller keeps the
    ones the pattern really fullmatches). Raises ValueError on a construct it cannot sample."""
    out = [""]
    for op, av in seq:
        n = str(op)
        if n == "LITERAL":
            opts = [chr(av)]
        elif n == "NOT_LITERAL":
            opts = [c for c in _PROBE_POOL if ord(c) != av][:2]
        elif n == "ANY":
            opts = [" ", "a"]
        elif n == "IN":
            opts = [c for c in _PROBE_POOL if _probe_in(c, av)][:3]
        elif n == "CATEGORY":
            opts = [c for c in _PROBE_POOL if _probe_cat(c, str(av))][:2]
        elif n in ("AT", "ASSERT", "ASSERT_NOT"):
            opts = [""]
        elif n == "BRANCH":
            opts = [x for alt in av[1] for x in _probe_samples(alt)]
        elif n == "SUBPATTERN":
            opts = _probe_samples(av[-1])
        elif n == "ATOMIC_GROUP":
            opts = _probe_samples(av)
        elif n in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
            lo, hi, sub = av
            inner = _probe_samples(sub)[:3]
            opts = [x * k for k in (lo, lo + 1, lo + 2) if k <= hi for x in inner]
        else:
            raise ValueError(f"construct {n}")
        out = list(dict.fromkeys(a + b for a in out for b in opts))[:_PROBE_SAMPLE_CAP]
    return out


def command_regex_probe(pattern, exacts=()):
    """-> None when `pattern` fullmatches no probe, else the first probe it admits (a string),
    or the ValueError text when it cannot be sampled (refused too: an unverifiable predicate)."""
    rx = re.compile(pattern)
    try:
        import re._parser as _sre          # 3.11+
    except ImportError:                     # pragma: no cover (older Pythons)
        import sre_parse as _sre
    ex = {e.strip() for e in exacts if isinstance(e, str)}
    try:
        gen = _probe_samples(_sre.parse(pattern))
    except (ValueError, TypeError, RecursionError) as e:
        return ValueError(f"cannot be sampled ({e})")
    bases = [x for x in gen if rx.fullmatch(x.strip())][:24] + sorted(ex)
    if not bases:
        return ValueError("no string it accepts could be built")
    for b in bases:
        for frag in TAGS_COMMAND_PROBES:
            for i in range(len(b) + 1):
                pr = b[:i] + frag + b[i:]
                if pr.strip() in ex:
                    continue
                if rx.fullmatch(pr.strip()):
                    return pr
    return None
_REGEX_PROBE = (
    "import re, sys, time\n"
    "try:\n"
    "    import resource\n"
    "    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))\n"
    "    resource.setrlimit(resource.RLIMIT_CPU, (int(sys.argv[1]), int(sys.argv[1]) + 1))\n"
    "except (ImportError, AttributeError, ValueError, OSError):\n"
    "    pass\n"
    "rx = re.compile(sys.stdin.read())\n"
    "a = 'a' * 100000\n"
    "t0 = time.process_time()\n"
    "rx.search(a); rx.search(a + chr(10) + a[:1000]); rx.search('[keepalive check] ' + a)\n"
    "print(time.process_time() - t0)\n"
)


def _known_tail_versions():
    """The harness-tail versions `harness_tail` may name: the ring fixture's.
    -> list (empty when the fixture is unreadable, which refuses any harness_tail)."""
    try:
        with open(TAGS_RING_FIXTURE, encoding="utf-8") as f:
            v = json.load(f)["api_form"]["harness_tail_version"]
        return [v] if isinstance(v, str) and v else []
    except Exception:
        return []


def near_builtin(name):
    """-> the built-in kind that `name` is but for case, blanks, `_` and `-`, or None (it is one exactly, or a name of its own)."""
    def bare(x):
        return re.sub(r"[\s_-]+", "", x).casefold()
    return next((k for k in TAGS_BUILTIN_KINDS if bare(k) == bare(name) and k != name), None) if isinstance(name, str) else None


def _rule_error(i, r):
    """Validate rules[i] (design §3.5, §9). -> (field, why) or None."""
    f = f"tags.rules[{i}]"
    if not isinstance(r, dict):
        return (f, f"must be an object, not {type(r).__name__}")
    name = r.get("name")
    if not isinstance(name, str) or not name.strip():
        return (f + ".name", f"must be a non-empty string, not {name!r}")
    f = f"tags.rules[{name}]"
    if near_builtin(name):
        return (f + ".name", f"{name!r} is not the built-in kind {near_builtin(name)!r}, only much like it: write it exactly so, or give "
                             f"your rule a name of its own")
    kind = r.get("kind")
    if kind not in (None, "builtin"):
        return (f + ".kind", f'must be "builtin" or absent, not {kind!r}')
    builtin = kind == "builtin" or name in TAGS_BUILTIN_KINDS
    if builtin and name not in TAGS_BUILTIN_KINDS:
        return (f + ".kind", f"unknown builtin {name!r}; known: {', '.join(TAGS_BUILTIN_KINDS)}")
    policy = r.get("policy", "discard" if builtin else None)
    if policy not in TAGS_POLICIES:
        return (f + ".policy", f"must be one of {', '.join(TAGS_POLICIES)}, not {policy!r}")
    why = r.get("why")
    if why is not None and (not isinstance(why, str) or not why.strip()):
        return (f + ".why", f"must be a non-empty sentence, not {why!r}")
    fm = r.get("found_markers")
    if fm is not None and (not isinstance(fm, list) or not fm
                           or not all(isinstance(m, str) and m for m in fm)):
        return (f + ".found_markers", f"must be a non-empty list of strings, not {fm!r}")
    rm = r.get("reply_max_chars")
    if rm is not None and (isinstance(rm, bool) or not isinstance(rm, int) or rm <= 0):
        return (f + ".reply_max_chars", f"must be a positive whole number, not {rm!r}")
    ht = r.get("harness_tail")
    if ht is not None:
        known = _known_tail_versions()
        if not known:
            return (f + ".harness_tail", f"cannot be checked: no fixture at {TAGS_RING_FIXTURE}")
        if ht not in known:
            return (f + ".harness_tail", f"{ht!r} is not a captured tail version; known: {', '.join(known)}")
    if name == "keepalive-check":
        pr = r.get("prompt")
        if not isinstance(pr, str) or not pr.strip():
            return (f + ".prompt", "the mind's exact keepalive prompt is required (Forge C1; "
                                   "the kind is never matched by an invented text)")
    if not builtin:
        m = r.get("match")
        if not isinstance(m, dict):
            return (f + ".match", "a non-builtin rule needs a match object")
        if m.get("role", "user") != "user":
            return (f + ".match.role", f'must be "user", not {m.get("role")!r}')
        tp, tr = m.get("text_prefix"), m.get("text_regex")
        if (tp is None) == (tr is None):
            return (f + ".match", "needs exactly one of text_prefix or text_regex")
        if tp is not None and (not isinstance(tp, list) or not tp
                               or not all(isinstance(t, str) and t for t in tp)):
            return (f + ".match.text_prefix", f"must be a non-empty list of strings, not {tp!r}")
        if tr is not None and policy == "minimal":
            # Review S5: a minimal rule matches only a KNOWN fixed body (text_prefix over a declared
            # kind's exact prompt or the rule's own `prompt`). A regex can always admit the fixed
            # body + "\n" + a human's line; minimal never takes the risk.
            return (f + ".match.text_regex", "a minimal rule matches only a known fixed body: use text_prefix "
                                             "(over a kind's exact prompt or the rule's own prompt), not text_regex")
        if tr is not None:
            e = _regex_error(f + ".match.text_regex", tr)
            if e:
                return e
        sp = m.get("source_prefix")
        if sp is not None and (not isinstance(sp, str) or not sp):
            return (f + ".match.source_prefix", f"must be a string or null, not {sp!r}")
        if policy == "discard":
            # A kind that cannot say why cannot discard (T31, T34): why, the
            # found-something definition and the reply cap, all three.
            for need in ("why", "found_markers", "reply_max_chars"):
                if r.get(need) is None:
                    return (f + "." + need, f"required for policy discard ({need} says what junk is and why)")
    if policy == "minimal":
        lt = r.get("loop_tools")
        if not isinstance(lt, list) or not lt:
            return (f + ".loop_tools", "a minimal rule needs the tool loop that stays minimal (§3.8)")
        for j, t in enumerate(lt):
            lf = f"{f}.loop_tools[{j}]"
            if isinstance(t, str):
                if t in TAGS_COMMAND_TOOLS:
                    return (lf, f"{t!r} takes a command: it needs {{tool, command_regex}}, not a bare name")
                if t not in TAGS_NO_COMMAND_TOOLS:
                    return (lf, f"unknown tool {t!r}; bare names: {', '.join(TAGS_NO_COMMAND_TOOLS)}")
                if t in TAGS_SUBJECT_TOOLS:
                    k = TAGS_SUBJECT_TOOLS[t]
                    return (lf, f"{t!r} reads a {k}: it needs {{tool, {k}_exact or {k}_regex}}, not a bare name "
                                f"(a bare {t} keeps the loop minimal through a read of anything)")
                continue
            if not isinstance(t, dict) or not isinstance(t.get("tool"), str):
                return (lf, "must be a tool name or {tool, command_regex}")
            if t["tool"] not in TAGS_COMMAND_TOOLS + TAGS_NO_COMMAND_TOOLS:
                return (lf + ".tool", f"unknown tool {t['tool']!r}")
            if t["tool"] in TAGS_SUBJECT_TOOLS:
                k = TAGS_SUBJECT_TOOLS[t["tool"]]
                sx = t.get(f"{k}_exact")
                if sx is not None and (not isinstance(sx, list) or not sx
                                       or not all(isinstance(c, str) and c for c in sx)):
                    return (lf + f".{k}_exact", f"must be a non-empty list of strings, verbatim, not {sx!r}")
                if t.get(f"{k}_regex") is None and sx is None:
                    return (lf, f"{t['tool']!r} needs a {k} predicate: {k}_exact or {k}_regex")
                if t.get(f"{k}_regex") is not None:
                    e = _regex_error(lf + f".{k}_regex", t.get(f"{k}_regex"))
                    if e:
                        return e
            if t["tool"] in TAGS_COMMAND_TOOLS:
                cx = t.get("command_exact")
                if cx is not None and (not isinstance(cx, list) or not cx
                                       or not all(isinstance(c, str) and c.strip() for c in cx)):
                    return (lf + ".command_exact", f"must be a non-empty list of commands, verbatim, not {cx!r}")
                if t.get("command_regex") is None and cx is None:
                    return (lf, f"{t['tool']!r} needs a command predicate: command_exact (verbatim) "
                                f"or command_regex")
                if t.get("command_regex") is not None:
                    e = _regex_error(lf + ".command_regex", t.get("command_regex"))
                    if e:
                        return e
                    pr = command_regex_probe(t["command_regex"], cx or ())
                    if isinstance(pr, ValueError):
                        return (lf + ".command_regex", f"cannot be checked against second commands: {pr}; "
                                                       f"use command_exact")
                    if pr is not None:
                        return (lf + ".command_regex",
                                f"admits a second command or a redirection (probe {pr!r}): a minimal loop "
                                f"would read a human's mail on minimal context; exclude newline, $( ), "
                                f"backticks, < > ; & | from the pattern, or list the command in command_exact")
        ctx = r.get("context")
        if ctx is not None and (not isinstance(ctx, list)
                                or not all(isinstance(c, str) and c for c in ctx)):
            return (f + ".context", f"must be a list of tag names, not {ctx!r}")
    # Last, once the rule is well-formed (card T34a, T31): a rule the module does not
    # act on is REFUSED, never accepted and silently ignored. proxy/ferry_tags.py
    # build_rules builds the built-in kinds and keepalive-check only; it has no
    # yeet-policy kind and no non-builtin text_prefix / text_regex discard rule.
    if policy == "yeet":
        return (f + ".policy", f"{TAGS_NOT_IMPLEMENTED}: rules[{name}] policy yeet (would be silently ignored)")
    if not builtin and policy == "discard":
        mk = "text_prefix" if r["match"].get("text_prefix") is not None else "text_regex"
        return (f + ".match." + mk, f"{TAGS_NOT_IMPLEMENTED}: rules[{name}] a non-builtin {mk} discard rule "
                                    f"(would be silently ignored)")
    return None


def tags_error(raw, trigger=None, target=None):
    """Validate the serialised ferry.tags block. -> (field, why) or None.

    `raw` is FERRY_TAGS_JSON exactly as resolve() produced it: "" when there is
    no block. A JSON null for a key reads as the key absent (the default applies),
    like "" does for the top-level fields. THE ONE RESOLVER (Crossing §14.3; T31):
    install, hook registration and the proxy at start all call this. Checked
    (design §9): JSON object; `enabled` / `discard_keep_bytes` bools; every count
    in TAGS_POSITIVE_INTS a positive whole number; `kill_switch` an absolute
    path; `require_confirm` a list of strings; with `trigger`/`target` given
    (ints, tokens): pin/priority/minimal budgets each below target and
    `pin_budget_tokens <= 0.25 * trigger`; `rules[]` a list, names unique, each
    rule as _rule_error checks (known builtin, policy, regexes compile and run
    under budget, a minimal rule's loop_tools, a discard rule's why +
    found_markers + reply_max_chars, keepalive-check's prompt, harness_tail a
    captured version). Unknown keys are not refused."""
    if raw in (None, ""):
        return None
    _regex_spent[0] = 0.0
    try:
        block = json.loads(raw)
    except ValueError as e:
        return ("tags", f"is not valid JSON ({e})")
    if not isinstance(block, dict):
        return ("tags", "must be an object")
    for k in TAGS_BOOLS:
        v = block.get(k)
        if v is not None and not isinstance(v, bool):
            return (f"tags.{k}", f"must be true or false, not {v!r}")
    for k in TAGS_POSITIVE_INTS:
        v = block.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or v <= 0):
            return (f"tags.{k}", f"must be a positive whole number, not {v!r}")
    v = block.get("kill_switch")
    if v is not None and (not isinstance(v, str) or not v.strip()
                          or not os.path.isabs(os.path.expanduser(v))):
        return ("tags.kill_switch", f"must be an absolute path to the flag file, not {v!r}")
    v = block.get("require_confirm")
    if v is not None and (not isinstance(v, list) or not all(isinstance(x, str) for x in v)):
        return ("tags.require_confirm", f"must be a list of op names, not {v!r}")
    try:
        trigger = int(trigger) if trigger not in (None, "") else None
        target = int(target) if target not in (None, "") else None
    except (TypeError, ValueError):
        trigger = target = None
    if target is not None:
        for k in TAGS_BELOW_TARGET:
            v = block.get(k)
            if v is not None and v >= target:
                return (f"tags.{k}", f"{v} must be below target ({target}): the curation floor cannot honour it")
    if trigger is not None:
        v = block.get("pin_budget_tokens")
        cap = int(trigger * PIN_CAP_FRACTION)
        if v is not None and v > cap:
            return ("tags.pin_budget_tokens", f"{v} is above 25% of trigger ({cap} of {trigger}): "
                                               "pinning most of the window is a thrash test, not a use case (Lupo c)")
    rules = block.get("rules")
    if rules is not None:
        if not isinstance(rules, list):
            return ("tags.rules", f"must be a list, not {type(rules).__name__}")
        seen = set()
        for i, r in enumerate(rules):
            e = _rule_error(i, r)
            if e:
                return e
            if r["name"] in seen:
                return (f"tags.rules[{r['name']}]", "named twice")
            seen.add(r["name"])
    return None


def tags_usable(raw, trigger=None, target=None):
    """What a RUNNING proxy makes of the block. -> (the block to run with, serialised; [(rule, field, why)]
    of the rules left out of it; the error of the rest, or None).

    One bad rule used to take the whole layer down: no pins, no sets, no new private mark, because a
    heartbeat's regex was slow. A rule that only ADDS something (a minimal rule, the mind's
    keepalive-check, an unknown one) is left out alone: what it would have answered cheaply or removed
    then stays as it is, which is the safe side. NOT a rule that overrides a built-in kind, or was meant to
    (near_builtin: `Doorbell_Ring`): without it the built-in kind would act by its defaults, and might
    discard what this mind's rule keeps. That is an
    error of the whole block, as every other one is. Install and hook registration still refuse any bad
    rule (tags_install_error)."""
    try:
        block = json.loads(raw) if raw not in (None, "") else None
    except ValueError:
        block = None
    rules = block.get("rules") if isinstance(block, dict) else None
    if not isinstance(rules, list):
        return raw, [], tags_error(raw, trigger, target)
    good, bad, seen = [], [], set()
    _regex_spent[0] = 0.0
    for i, r in enumerate(rules):
        name = r.get("name") if isinstance(r, dict) and isinstance(r.get("name"), str) else None
        e = _rule_error(i, r) or ((f"tags.rules[{name}]", "named twice") if name in seen else None)
        if e and ((near_builtin(name) or name) in TAGS_BUILTIN_KINDS and (near_builtin(name) or name) != "keepalive-check" or isinstance(r, dict) and r.get("kind") == "builtin"
                  and name != "keepalive-check"):
            return raw, [], e
        if e:
            bad.append((name or f"#{i}", *e))
        else:
            good.append(r)
            seen.add(name)
    left = json.dumps(dict(block, rules=good)) if bad else raw
    return left, bad, tags_error(left, trigger, target)


def tags_view(raw, trigger=None, target=None, data_dir=None):
    """What /health reports as "tags" (design §9/§11, card T29 scaffold).

    state: absent (no block) | off (block, enabled false) | scaffold (block,
    enabled true; the proxy replaces this with the module's live state once it
    constructs) | config-error (block invalid: tags off, the proxy alarms and
    stays UP). switch_path and raw_size_alarm_chars are what THIS proxy would
    use: the block's value when that field is valid, else the documented
    default -- an invalid block still says which file to touch."""
    err = tags_error(raw, trigger, target)
    block = {}
    if raw not in (None, ""):
        try:
            b = json.loads(raw)
            block = b if isinstance(b, dict) else {}
        except ValueError:
            block = {}
    ks = block.get("kill_switch")
    if not (isinstance(ks, str) and ks.strip() and os.path.isabs(os.path.expanduser(ks))):
        ks = default_kill_switch(data_dir)
    else:
        ks = os.path.expanduser(ks)
    rs = block.get("raw_size_alarm_chars")
    if isinstance(rs, bool) or not isinstance(rs, int) or rs <= 0:
        rs = DEFAULT_RAW_SIZE_ALARM_CHARS
    enabled = block.get("enabled") is True
    if err:
        state, reason = "config-error", f"{err[0]} {err[1]}"
        enabled = False
    elif raw in (None, ""):
        state, reason = "absent", None
    else:
        state, reason = ("scaffold" if enabled else "off"), None
    return {"state": state, "enabled": enabled, "switch_path": ks,
            "raw_size_alarm_chars": rs, "reason": reason}


def settings_path():
    """The settings.json Ferry writes its route and its hook into.

    Default: Claude Code's user file, config_dir()/settings.json -- right when
    each mind is its own unix user. preferences "settings" overrides it with one
    absolute path, for a box where ONE user runs more than this mind (a single-user
    Windows box): a project's .claude/settings.local.json routes only the sessions
    launched in that directory, and leaves the user's other Claude processes
    (sentinel probes, ringers, a human's own sessions) going direct.
    A path that fails settings_error() never gets here: _checked refuses first."""
    try:
        p = load_prefs().get("settings")
    except Exception:
        p = None
    if p:
        return os.path.abspath(os.path.expanduser(str(p)))
    return user_settings_path()


def settings_error():
    """'' if preferences "settings" is absent or usable, else why not."""
    p = load_prefs().get("settings")
    if p in (None, ""):
        return ""
    p = os.path.expanduser(str(p))
    if not os.path.isabs(p):
        return f'ferry "settings" {p!r} must be an absolute path'
    if not p.endswith(".json"):
        return f'ferry "settings" {p!r} must name a settings .json file'
    if os.path.basename(os.path.dirname(p)) != ".claude":
        return (f'ferry "settings" {p!r} must be inside a .claude directory, '
                "or Claude Code will never read it")
    if not os.path.isdir(os.path.dirname(p)):
        return f'ferry "settings" directory {os.path.dirname(p)!r} does not exist'
    return ""


def user_settings_path():
    """Claude Code's USER settings.json -- merged into EVERY session of this user,
    whichever file "settings" names."""
    return os.path.join(config_dir(), "settings.json")


def scoped():
    """True when "settings" names a file other than the user settings.json."""
    norm = lambda p: os.path.normcase(os.path.abspath(p))
    return norm(settings_path()) != norm(user_settings_path())


def load_settings(path=None):
    try:
        with open(path or settings_path(), encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        s = {}
    if not isinstance(s, dict):
        s = {}
    if not isinstance(s.get("env"), dict):
        s["env"] = {}
    return s


def save_settings(s):
    os.makedirs(os.path.dirname(settings_path()), exist_ok=True)
    with open(settings_path(), "w", encoding="utf-8") as f:
        json.dump(s, f, indent=2)
        f.write("\n")


def prefs_path():
    return os.path.join(os.path.expanduser("~"), "preferences.json")


def load_prefs():
    """The "ferry" block, {} if the file is absent. A file that EXISTS but cannot
    be read or parsed is an error: a declared source must not fail silent."""
    path = prefs_path()
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        block = (json.load(f) or {}).get("ferry") or {}
    if not isinstance(block, dict):
        raise ValueError(f'{path}: "ferry" must be an object')
    return block


def resolve():
    """-> {key: str}. preferences.json "ferry", else the built-in default.
    Port has no default ("")."""
    prefs = load_prefs()
    vals = {}
    for key in FIELDS:
        pv = prefs.get(key)
        if key == "tags":
            # The sub-block crosses the env as ONE JSON string, whatever shape it
            # has: a block that is not an object still reaches the proxy, which
            # reports config-error rather than pretending there was none.
            vals[key] = "" if pv is None else json.dumps(pv, sort_keys=True, separators=(",", ":"))
            continue
        if key == "allow_claude_models":
            vals[key] = "1" if pv is True else ""
            continue
        if key == "carry_instructions":
            vals[key] = "1" if pv is True else ""
            continue
        vals[key] = str(pv) if pv not in (None, "") else DEFAULTS.get(key, "")
    return vals


def port_error(port):
    if not port:
        return ('no Ferry port configured -- set "port" in the "ferry" block of '
                "~/preferences.json. There is no default: a shared 5588 routes "
                "one mind through another's proxy.")
    if not port.isdigit() or not 0 < int(port) < 65536:
        return f"Ferry port {port!r} is not a TCP port"
    return ""


def config_error(vals):
    err = port_error(vals["port"])
    if err:
        return err
    for k in ("trigger", "target"):
        if not vals[k].isdigit() or int(vals[k]) <= 0:
            return f'ferry "{k}" {vals[k]!r} is not a positive whole number of tokens'
    if int(vals["target"]) >= int(vals["trigger"]):
        return (f'ferry "target" ({vals["target"]}) must be below "trigger" '
                f'({vals["trigger"]}) -- curation reduces context FROM trigger TO target')
    kf = vals.get("upstream_key_file", "")
    if kf:
        kp = os.path.normpath(os.path.expanduser(kf))   # one separator style (Windows: C:\Users\X/.secrets mixed)
        if not os.path.isabs(kp):
            return f'ferry "upstream_key_file" {kf!r} must be an absolute path (or start with ~)'
        try:
            with open(kp, encoding="utf-8") as f:
                txt = f.read().strip()
            if not txt or re.match(r"^[A-Za-z_][A-Za-z0-9_.-]*=\s*$", txt):
                return f'ferry "upstream_key_file" {kf!r} is EMPTY -- no key, refusing'
        except OSError as e:
            return (f'ferry "upstream_key_file" {kf!r} cannot be read ({type(e).__name__}) '
                    "-- refusing rather than sending no key")
        vals["upstream_key_file"] = kp      # the proxy gets the absolute path
    u = urlparse(vals["upstream"])
    if u.scheme not in ("http", "https") or not u.hostname:
        return f'ferry "upstream" {vals["upstream"]!r} is not an http(s) URL'
    if u.hostname in ("127.0.0.1", "localhost", "::1") and \
            (u.port or (443 if u.scheme == "https" else 80)) == int(vals["port"]):
        return (f'ferry "upstream" {vals["upstream"]} is Ferry\'s own port -- '
                "every request would loop back into the proxy")
    return ""


def proxy_url(port):
    return f"http://127.0.0.1:{port}"


def adopt_legacy(env):
    """Pre-marker installs wrote 127.0.0.1:<ROLLING_CONTEXT_PORT>. That URL is
    Ferry's; record it as such BEFORE anything rewrites the port, or it would
    later read as a foreign route."""
    if MARK not in env and env.get("ANTHROPIC_BASE_URL") and \
            env["ANTHROPIC_BASE_URL"] == proxy_url(env.get("ROLLING_CONTEXT_PORT", "5588")):
        env[MARK] = env["ANTHROPIC_BASE_URL"]


def route_guard(s, prefs, port, path=None):
    """'' if Ferry may take this mind's route, else why not and what to do.

    The one case refused: settings.json already sends this mind somewhere that is
    not Anthropic and preferences.json does not say where Ferry should forward.
    Proceeding would forward that mind's key to DEFAULT_UPSTREAM.
    `path` names the file `s` was read from (default: settings_path())."""
    path = path or settings_path()
    if prefs.get("upstream") not in (None, ""):
        return ""
    env = s["env"]
    base = env.get("ANTHROPIC_BASE_URL", "")
    ours = base and base in (env.get(MARK), proxy_url(port))
    route = ""
    if base and not ours and not is_anthropic(base):
        route = base
    elif ours and env.get("ROLLING_CONTEXT_UPSTREAM") and \
            not is_anthropic(env["ROLLING_CONTEXT_UPSTREAM"]):
        route = env["ROLLING_CONTEXT_UPSTREAM"]      # an older Ferry chained it
    # The launcher's env is the route Claude Code would use with no settings
    # base URL -- and `point` writes one that outranks it. Not a config source:
    # a fact the guard must see, or that route's key goes to DEFAULT_UPSTREAM.
    launch = os.environ.get("ANTHROPIC_BASE_URL", "")
    if not route and launch and launch not in (env.get(MARK), proxy_url(port), base) \
            and not is_anthropic(launch):
        route = launch
    helper = s.get("apiKeyHelper")
    # A key in settings or the launcher env may belong to a route Ferry already
    # replaced (or never saw): without "upstream" it would go to Anthropic.
    keyvar = next((k for k in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")
                   if env.get(k) or os.environ.get(k)), "")
    if keyvar:
        keyvar += f" in {path}" if env.get(keyvar) else " in the launcher env"
    if not route and not helper and not keyvar:
        return ""
    why = (f"this mind is routed to {route}" if route else
           f"{path} has an apiKeyHelper (a key that may not be Anthropic's)"
           if helper else
           f"{keyvar} is set (a key that may not be Anthropic's)")
    want = route or "<the URL that key belongs to; https://api.anthropic.com if it is an Anthropic key>"
    return (f"{why}, and ~/preferences.json declares no ferry \"upstream\". Ferry "
            f"would forward this mind's key to {DEFAULT_UPSTREAM}. Add  "
            f"\"upstream\": \"{want}\"  to the \"ferry\" block of "
            f"{prefs_path()}, then run it again. ({path})")


def guard_all(s, prefs, port):
    """route_guard over the chosen file AND, when "settings" names another file,
    over the USER settings.json too: Claude Code MERGES user + project + local
    settings into one session, and the key follows the URL. A helper, key or
    foreign route in the user file reaches this mind as surely as one in the
    project file (Crossing-2d23, review of settings-scope)."""
    err = route_guard(s, prefs, port)
    if err or not scoped():
        return err
    u = load_settings(user_settings_path())
    adopt_legacy(u["env"])
    return route_guard(u, prefs, port, user_settings_path())


def cmd_env():
    try:
        prefs, vals = load_prefs(), resolve()
        err = config_error(vals) or settings_error()
        if not err:      # refuse BEFORE the hook starts anything
            s = load_settings()
            adopt_legacy(s["env"])
            err = guard_all(s, prefs, vals["port"])
    except Exception as e:  # malformed preferences.json, mostly
        vals, err = {k: "" for k in FIELDS}, f"config unreadable: {e}"
    out = {var: vals[key] for key, var in FIELDS.items()}
    out["ROLLING_CONTEXT_CURATION"] = CURATION
    out["FERRY_CONFIG_DIR"] = config_dir()
    out["FERRY_CONFIG_ERROR"] = err
    for var, v in out.items():
        print(f"export {var}={shlex.quote(v)}")


def tags_install_error(vals):
    """The install / hook-registration refusal for an invalid tags block (T31):
    the field named, so the proxy never meets an invalid rule set. NOT part of
    config_error(): at hook time (cmd_env) a tags error is never a
    FERRY_CONFIG_ERROR -- the proxy starts, runs with tags OFF and alarms."""
    te = tags_error(vals.get("tags", ""), vals.get("trigger"), vals.get("target"))
    if te:
        return (f'ferry "{te[0]}" {te[1]} -- refusing: a proxy started with this block '
                "would run with tags OFF and alarm (card T31)")
    return ""


def _checked():
    """-> (vals, prefs, settings) or exit non-zero with the reason. Writes nothing."""
    try:
        prefs, vals = load_prefs(), resolve()
        err = config_error(vals) or settings_error() or tags_install_error(vals)
    except Exception as e:
        vals, err = None, f"config unreadable: {e}"
    if err:              # before load_settings: a bad "settings" path is never read or written
        print(f"  ERROR: {err}")
        sys.exit(1)
    s = load_settings()
    adopt_legacy(s["env"])
    err = err or guard_all(s, prefs, vals["port"])
    if err:
        print(f"  ERROR: {err}")
        sys.exit(1)
    return vals, prefs, s


def cmd_install():
    vals, _, s = _checked()
    env = s["env"]
    for key in LEGACY_KEYS:
        if env.pop(key, None) is not None:
            print(f"  {key}: removed from settings.json (~/preferences.json is the one source)")
    for key, seeded in LEGACY_SEEDED.items():
        if env.get(key) == seeded:
            del env[key]
    if os.path.exists(settings_path()):
        save_settings(s)
    if scoped():
        _move_out_of_user_file()
    for key, var in FIELDS.items():
        print(f"  {key} = {vals[key]}")


def _move_out_of_user_file():
    """"settings" names another file: take Ferry's OWN entries out of the USER
    settings.json, where an install from before "settings" existed put them.
    Otherwise every process of this user keeps routing through this mind's proxy
    and starting it. Only what Ferry wrote: the base URL only if it equals the
    marker -- and then SET to the direct route, never deleted (a running session
    ignores a deleted key; a changed one reaches it, see _withdraw) -- the
    marker, Ferry's SessionStart hook, and the legacy keys install drops anyway."""
    path = user_settings_path()
    if not os.path.exists(path):
        return
    u = load_settings(path)
    env = u["env"]
    adopt_legacy(env)
    moved = []
    base = env.get("ANTHROPIC_BASE_URL", "")
    if base and base == env.get(MARK):
        if base != DEFAULT_UPSTREAM:
            env["ANTHROPIC_BASE_URL"] = DEFAULT_UPSTREAM
            moved.append(f"ANTHROPIC_BASE_URL {base} -> {DEFAULT_UPSTREAM} (direct)")
    if env.pop(MARK, None) is not None:
        moved.append(f"{MARK} removed")
    for key in LEGACY_KEYS:
        if env.pop(key, None) is not None:
            moved.append(f"{key} removed")
    for key, seeded in LEGACY_SEEDED.items():
        if env.get(key) == seeded:
            del env[key]
            moved.append(f"{key} removed")
    n = _drop_ferry_hooks(u)
    if n:
        moved.append(f"Ferry's SessionStart hook removed ({n})")
    if not env:
        del u["env"]
    if not moved:
        return                       # never rewrite a file Ferry did not change
    with open(path, "w", encoding="utf-8") as f:
        json.dump(u, f, indent=2)
        f.write("\n")
    print(f"  moved Ferry out of the user settings ({path}); it now lives in {settings_path()}:")
    for m in moved:
        print(f"    {m}")


# --- the SessionStart hook ------------------------------------------------
# Registered straight into settings.json `hooks`. The plugin symlink install used
# to make is NOT how this Claude Code loads plugins: Cairn measured the hook not
# firing on --bg --resume (2026-11-16), so a dead proxy was never restarted. A
# settings hook always loads, and it runs THIS clone's script -- the pulled code,
# not a cached copy. Ferry's entry is the one whose command runs a
# hooks/start-proxy.{sh,ps1}; nothing else in `hooks` is ever touched.
REPO_ROOT = os.path.dirname(HERE)


def hook_command():
    if os.name == "nt":
        script = os.path.join(REPO_ROOT, "hooks", "start-proxy.ps1")
        return f'powershell -ExecutionPolicy Bypass -File "{script}"'
    return "bash " + shlex.quote(os.path.join(REPO_ROOT, "hooks", "start-proxy.sh"))


def _is_ferry_hook(h):
    c = str((h or {}).get("command", "")).replace("\\", "/")
    return "/hooks/start-proxy.sh" in c or "/hooks/start-proxy.ps1" in c


def _drop_ferry_hooks(s):
    """Remove Ferry's SessionStart entries; keep everyone else's. -> count removed."""
    groups = (s.get("hooks") or {}).get("SessionStart") or []
    removed, kept = 0, []
    for g in groups:
        inner = g.get("hooks") or []
        mine = [h for h in inner if _is_ferry_hook(h)]
        removed += len(mine)
        rest = [h for h in inner if not _is_ferry_hook(h)]
        if rest:
            kept.append(dict(g, hooks=rest))
        elif not mine:
            kept.append(g)
    if "hooks" in s and "SessionStart" in s["hooks"]:
        if kept:
            s["hooks"]["SessionStart"] = kept
        else:
            del s["hooks"]["SessionStart"]
            if not s["hooks"]:
                del s["hooks"]
    return removed


def cmd_register_hook():
    s = load_settings()
    _drop_ferry_hooks(s)
    s.setdefault("hooks", {}).setdefault("SessionStart", []).append(
        {"hooks": [{"type": "command", "command": hook_command(), "timeout": 30}]})
    if not s["env"]:
        del s["env"]
    save_settings(s)
    print(f"  SessionStart hook -> {hook_command()}")


def cmd_unregister_hook():
    if not os.path.exists(settings_path()):
        return
    s = load_settings()
    n = _drop_ferry_hooks(s)
    if not s["env"]:
        del s["env"]
    save_settings(s)
    if n:
        print(f"  removed Ferry's SessionStart hook ({n})")


def cmd_point():
    vals, _, s = _checked()
    ours = proxy_url(vals["port"])
    env = s["env"]
    existing = env.get("ANTHROPIC_BASE_URL", "")
    if existing == ours:
        result = "already"
    elif not existing:
        result = "set"
    elif existing == env.get(MARK):
        result = "replaced"          # our own URL from an earlier port
    else:
        result = f"replaced {existing} (preferences declares the upstream)"
    env["ANTHROPIC_BASE_URL"] = ours
    env[MARK] = ours
    save_settings(s)
    print(result)


def _deaf_alarm(key_file):
    """status.json alarm, the place the Observatory and a human look (no HACS)."""
    try:
        d = resolve().get("data_dir") or ""
        if not d:
            return
        os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d, "status.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"ok": False, "alarm": "DEAF: Ferry is down and this mind's upstream "
                       "key lives only in Ferry, so it cannot go direct",
                       "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                       "upstream_key_file": key_file}, f, indent=2)
            f.write("\n")
        os.replace(tmp, os.path.join(d, "status.json"))
    except Exception:
        pass


def _withdraw(env):
    """Take back the base URL only if Ferry wrote it. If the mind had its own
    route, put it back: preferences' "upstream" (the one source), else the one
    an older Ferry chained into settings."""
    adopt_legacy(env)
    current = env.get("ANTHROPIC_BASE_URL", "")
    # A mind whose upstream key lives ONLY in Ferry (upstream_key_file) has no
    # working direct route: "direct" would carry its dummy key and 401 forever,
    # while every message said it was talking. So leave the route on Ferry's
    # port (it fails fast and honestly) and say DEAF, loudly. (Forge, 2026-12-09.)
    try:
        _kf = load_prefs().get("upstream_key_file")
    except Exception:
        _kf = None
    if _kf and current and current == env.get(MARK):
        _deaf_alarm(_kf)
        print("NOT withdrawn: this mind's upstream key lives only in Ferry "
              "(upstream_key_file), so it CANNOT go direct -- it is DEAF until "
              "Ferry is fixed (bin/ferry-restart, or a human)")
        return
    try:
        declared = load_prefs().get("upstream") or ""
    except Exception:
        declared = ""
    restore = declared or env.get("ROLLING_CONTEXT_UPSTREAM", "")
    if restore and is_anthropic(restore):
        restore = ""       # no base URL IS Anthropic; never pin one Ferry did not find
    if current and current == env.get(MARK):
        if restore:
            env["ANTHROPIC_BASE_URL"] = restore
            print(f"Restored ANTHROPIC_BASE_URL to {restore}")
        elif current == DEFAULT_UPSTREAM:
            # Already the explicit Anthropic route a previous withdraw wrote. LEAVE
            # it: withdraw is idempotent and never deletes. A failed restart
            # withdraws twice in milliseconds; if the settings watcher coalesces
            # SET-then-DELETE, the session sees only the deletion, ignores it, and
            # stays on the dead port (Forge, Den drill T5, 2026-11-27). An
            # explicit api.anthropic.com is equivalent to no key.
            print(f"ANTHROPIC_BASE_URL already {DEFAULT_UPSTREAM} (direct); left as is")
        else:
            # NEVER delete a pointer at Ferry's port: a RUNNING Claude Code ignores
            # a deleted key and keeps sending to the dead port (Lantern: 14 hours of
            # ECONNREFUSED; reproduced on Crossing 2026-11-26 -- delete ignored, a
            # CHANGED value picked up within seconds). Write the real route instead,
            # marked as ours so a later install re-points it and uninstall clears it.
            env["ANTHROPIC_BASE_URL"] = DEFAULT_UPSTREAM
            env[MARK] = DEFAULT_UPSTREAM
            print(f"Set ANTHROPIC_BASE_URL to {DEFAULT_UPSTREAM} (direct; takes effect in a running session)")
    elif current:
        print(f"Left ANTHROPIC_BASE_URL={current} (Ferry did not write it)")


def cmd_withdraw():
    """The hook could not prove a proxy of ours on the port: stop pointing the
    NEXT session at it (dead, or someone else's)."""
    if not os.path.exists(settings_path()):
        return
    s = load_settings()
    before = dict(s["env"])
    _withdraw(s["env"])
    if s["env"] != before:       # never rewrite a file Ferry did not change
        save_settings(s)


def cmd_unpoint():
    path = settings_path()
    if not os.path.exists(path):
        return
    s = load_settings()
    env = s["env"]
    _withdraw(env)
    for key in list(env):
        if key.startswith("ROLLING_CONTEXT_") or key == "FERRY_DATA":
            del env[key]
    save_settings(s)


def _listen_inodes(port):
    inodes = set()
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(table) as f:
                rows = f.read().splitlines()[1:]
        except OSError:
            continue
        for row in rows:
            col = row.split()
            if col[3] == "0A" and int(col[1].rsplit(":", 1)[1], 16) == port:
                inodes.add(f"socket:[{col[9]}]")
    return inodes


def _pid_sockets(pid):
    out = set()
    try:
        fds = os.listdir(f"/proc/{pid}/fd")
    except OSError:
        return out
    for fd in fds:
        try:
            out.add(os.readlink(f"/proc/{pid}/fd/{fd}"))
        except OSError:
            pass
    return out


def holds_port(pid, port):
    if os.path.isdir("/proc/net"):
        return bool(_listen_inodes(port) & _pid_sockets(pid))
    try:  # no /proc (macOS): ask lsof about exactly this pid and port
        r = subprocess.run(["lsof", "-nP", "-a", "-p", str(pid), f"-iTCP:{port}",
                            "-sTCP:LISTEN", "-t"], capture_output=True, text=True)
        return str(pid) in r.stdout.split()
    except OSError:
        return False


def is_proxy(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            argv = f.read().split(b"\0")
    except OSError:
        try:
            r = subprocess.run(["ps", "-p", str(pid), "-o", "command="],
                               capture_output=True, text=True)
            argv = [a.encode() for a in r.stdout.split()]
        except OSError:
            return False
    return any(os.path.basename(a) == b"server.py" for a in argv)


def who_holds(port):
    """The PID listening on PORT -- only if it is THIS uid's process (the only
    kind whose fds we can read, and the only kind the hook may reuse)."""
    inodes = _listen_inodes(port)
    if not inodes or not os.path.isdir("/proc"):
        return None
    for name in os.listdir("/proc"):
        if name.isdigit() and inodes & _pid_sockets(name):
            try:
                if os.stat(f"/proc/{name}").st_uid != os.getuid():
                    return None
            except OSError:
                return None
            return int(name)
    return None


def proxy_matches(port):
    """'' if the proxy answering on PORT forwards where preferences say and
    writes where preferences say; else what differs. A reused proxy keeps the
    upstream it was STARTED with -- it must not become a second source."""
    import urllib.request
    vals = resolve()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/health",
                                 headers={"X-Ferry-Canary": "hookreuse"})
    try:
        # 10 s, not 3: whoever does not answer is not reused, and the hook then points the mind AWAY from Ferry.
        # A proxy on a busy machine is slow, not wrong (Claude Code gives the hook 30 s).
        with urllib.request.urlopen(req, timeout=10) as r:
            up = json.load(r).get("upstream_url", "")
            data = r.headers.get("X-Ferry-Data", "")
    except Exception as e:
        return f"its /health did not answer ({e})"
    diffs = []
    if up.rstrip("/") != vals["upstream"].rstrip("/"):
        diffs.append(f"forwards to {up}, preferences say {vals['upstream']}")
    if data != os.path.realpath(os.path.expanduser(vals["data_dir"])):
        diffs.append(f"data dir {data or '(not reported: older Ferry code)'}, "
                     f"preferences say {vals['data_dir']}")
    return "; ".join(diffs)


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "env":
        cmd_env()
    elif cmd == "install":
        cmd_install()
    elif cmd == "point":
        cmd_point()
    elif cmd == "unpoint":
        cmd_unpoint()
    elif cmd == "withdraw":
        cmd_withdraw()
    elif cmd == "register-hook":
        cmd_register_hook()
    elif cmd == "unregister-hook":
        cmd_unregister_hook()
    elif cmd == "settings-path":
        print(settings_path())          # the ONE file Ferry writes (ferry.settings or the user one)
    elif cmd == "holds-port":
        sys.exit(0 if holds_port(int(argv[2]), int(argv[3])) else 1)
    elif cmd == "is-proxy":
        sys.exit(0 if is_proxy(int(argv[2])) else 1)
    elif cmd == "proxy-matches":
        why = proxy_matches(int(argv[2]))
        if why:
            print(why)
            sys.exit(1)
    elif cmd == "who-holds":
        pid = who_holds(int(argv[2]))
        if pid is None:
            sys.exit(1)
        print(pid)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
