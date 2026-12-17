"""Ferry tags, stage 1 CORE: the optional module (design v1 §3, §4, §5, §6.2, §9).

What lives here and nowhere else:
  * the kill switch (H0): a flag file at `ferry.tags.kill_switch`, checked on EVERY
    request, no restart; on -> the null decision, the sidecar untouched;
  * the classifier (H1), READ-ONLY: owner = (session, agent-id, F3 shape key);
    shape PROBE / SHORT (<6, never acted on) / FULL; history-reset / -rewrite by
    shape against the owner's last full count; the occurrence-counted seen-ledger;
    rule matching over CLOSED HISTORY groups. It mutates nothing and returns a
    Decision; any exception inside is the null decision plus an `error` row;
  * the plan (H2): removal of whole recognised closed groups from a WIRE-ONLY
    shallow copy, by identity (`id(msg)`), the most recent instance of each kind
    kept, the trailing event never touched; `_validate_tool_pairs`, alternation,
    the last message and the 2-message floor checked after, or the overlay is
    REFUSED (un-overlaid body ships, alarm). Never inserts, never rewrites:
    every element of the wire `is` an element of the raw list (Forge);
  * mark-seen (H4): only on a 200 for a FULL turn-path request;
  * discard records (§6.2): the first instance of a kind to leave the wire is
    archived verbatim as an ordinary record (the kind's `example` pointer), every
    later one is dropped (bytes_discarded; archived too only under
    discard_keep_bytes), each with a `tag` row saying WHAT and WHY;
  * the sidecar: ONE file $FERRY_DATA/tags.json, schema ferry-tags/1, atomic
    replace of tags.json.tmp.<pid>, mode 0600, one in-process threading.Lock,
    never proxy-state.json, never message content (hashes and counts only);
  * the rules: built-ins doorbell-ring and chassis-canary (wrapped: preface +
    cross-session wrapper + body + close tag, then a VERSIONED harness tail,
    all DERIVED from tests/fixtures/tags/ring_api_form.json, a captured
    forwarded body, never typed; the open tag carries the KIND's source_prefix;
    the derived ring rule must match the fixture's own example or no rule is
    built), chassis-launch (plain, two text variants from chassis_kinds.json,
    no wrapper: source_prefix null), and keepalive-check as a per-mind config
    rule carrying the mind's exact prompt (Forge C1; plain; the 4-message
    group user / assistant(one Bash stat) / user(tool_result) / assistant(text)
    dropped as a unit; a run_in_background re-arm or a second tool keeps it;
    two byte-identical copies in one message are still the kind). Every kind
    has the found-something exclusion on its REPLY (found_markers,
    reply_max_chars). An unrecognised tail or source, a wrapped launch text or
    an unwrapped canary body is counted, alarmed after three, and NEVER
    removed (FULL on anything unrecognised).

stdlib only. server.py imports it the way it imports metrics (try/except),
constructs it only when the block exists and `enabled` is true, and guards every
call site. With no block, `enabled: false`, the flag file present or the sidecar
unusable this module decides NOTHING and the wire is master's (T1, T28, T30).
"""
import hashlib
import json
import os
import re
import threading
import time
from collections import OrderedDict

try:
    from pagekey import hash_messages, strip_volatile_tags
except ImportError:                                   # imported from outside proxy/
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from pagekey import hash_messages, strip_volatile_tags

SCHEMA = "ferry-tags/1"
SHORT_FLOOR = 6                      # len(messages) < 6 is SHORT: deltas live here (§3.2)
LEDGER_MAX_HASHES = 20000            # per owner, LRU (§3.3)
OWNERS_MAX = 8
RECEIPTS_MAX = 500
FIRED_MAX = 1000
LEFT_MAX = 5000                      # page keys per kind: discard row written, counted as a fire, counted, kept
DEFAULT_KILL_SWITCH = (os.path.join(os.environ.get("ProgramData") or r"C:\ProgramData",
                                    "ferry", "tags-kill-switch")
                       if os.name == "nt" else "/etc/ferry/tags-kill-switch")
FIXTURE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "tests", "fixtures", "tags")
BUILTIN_KINDS = ("doorbell-ring", "chassis-canary", "chassis-launch", "keepalive-check")
CAPTURED_SOURCE_PREFIX = "hacs-ringer-"   # the from-name prefix the captured open tag carries (ring_api_form.json)
DEFAULT_WHY = {
    "doorbell-ring": "doorbell ring, text-only reply, nothing found: the notification is repeated by design",
    "chassis-canary": "chassis launch check: a fixed phrase echoed back, no content",
    "chassis-launch": "chassis launch acknowledgement: one short line by instruction, no content",
    "keepalive-check": "keepalive check, stat only, nothing found",
}
DEFAULT_FOUND_MARKERS = ["new message", "mail", "[doorbell]", "event"]
DEFAULT_REPLY_MAX_CHARS = 240
# The keepalive's one permitted tool call: a stat / echo-age of keepalive.last (§3.8).
KEEPALIVE_STAT_RE = re.compile(r"^(stat|date|echo|cat|test)\b[^;&|]*keepalive\.last[^;&|]*$")
UNRECOGNISED_TAIL = "doorbell-ring-unrecognised-tail"      # ONE spelling (§3.5, card T2)
UNSOURCED = "doorbell-ring-unsourced"
CHASSIS_UNRECOGNISED = "chassis-kind-unrecognised"
RING_TAIL_ALARM = "ring-tail-unrecognised"               # the RUNBOOK string (T29)


# Ring senders (card G2, Lupo 2026-12-17): a ring kind's fire records WHO the ring
# named, so the record answers "when did I get a notification from Lupo". Read from
# the ring body exactly as it states them ("[doorbell] <channel>: N new message(s)
# from <senders>. ..."), split on ", "; never resolved or validated. The senders end
# at the first ". " followed by the next sentence (an email address keeps its dots),
# else at the end of the line.
RING_KINDS = ("doorbell-ring",)
# The senders sit between " new message(s) from " and the doorbell's OWN fixed tail ". Read with: "
# (doorbell.py: hacs, email; telegram per Cairn). Anchoring on that tail, not on prose punctuation,
# keeps a human display name intact: "Dr. Paula Tobar <...>" was cut to "Dr" when the end was the first
# ". <Capital>" (Forge, PR #12 review). The LAST occurrence on the ring's line is the tail. Known limit:
# senders are joined with ", " by doorbell.py, so a display name that itself contains ", " splits;
# the fix for that is the marker spec's machine field, not more parsing.
RING_HEAD_RE = re.compile(r"\[doorbell\] ([^:\s]+): \d+ new message\(s\) from ")
RING_TAIL = ". Read with: "


def ring_sender(text):
    """-> (channel, [senders]) from a ring's body, or (None, None) when it states none."""
    m = RING_HEAD_RE.search(text or "")
    if not m:
        return None, None
    line = text[m.end():].split("\n", 1)[0]
    end = line.rfind(RING_TAIL)
    senders = (line[:end] if end >= 0 else line.rstrip(". ")).strip()
    if not senders:
        return m.group(1), None
    return m.group(1), senders.split(", ")


def fire_entry(e):
    """A kind record's fired[] entry in either shape -> {"ts", "channel", "from"}.
    Old sidecars carry a plain timestamp (or None, backfilled after a reset); a
    ring kind's entry since G2 is {"ts", "channel", "from"}. Readers use this."""
    if isinstance(e, dict):
        return {"ts": e.get("ts"), "channel": e.get("channel"), "from": e.get("from")}
    return {"ts": e, "channel": None, "from": None}


def fire_ts(e):
    return fire_entry(e)["ts"]


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------------------------------------------------------------------------
# fixtures the built-in rules are derived from
# ---------------------------------------------------------------------------

def load_api_form(path=None):
    """ring_api_form.json: the forwarded form of a ring (preface, wrapper, body,
    close tag, versioned harness tail). The regex is BUILT from this, never typed."""
    p = path or os.path.join(FIXTURE_DIR, "ring_api_form.json")
    with open(p, encoding="utf-8") as f:
        return json.load(f)["api_form"]


def load_chassis(path=None):
    p = path or os.path.join(FIXTURE_DIR, "chassis_kinds.json")
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def known_tail_versions(path=None):
    """The harness-tail versions a `harness_tail` config value may name."""
    try:
        return [load_api_form(path)["harness_tail_version"]]
    except Exception:
        return []


def harness_tails(form):
    """Every captured harness tail the fixture carries, verbatim: `harness_tail`
    (the plain tail) and any in `harness_tails` (the mid-turn "After completing
    your current task..." variant once it is captured). Never typed here: a tail
    the fixture does not carry is an unrecognised tail (§3.5, T2)."""
    tails = [form["harness_tail"]]
    for t in form.get("harness_tails") or []:
        if isinstance(t, str) and t and t not in tails:
            tails.append(t)
    return tails


def wrapper_regex(form, body_pattern, close, source_prefix):
    """The prefix regex of a WRAPPED kind, DERIVED from the captured forwarded
    form (never typed): preface + open tag + body + close tag. The open tag is
    the capture's pattern with the captured from-name prefix replaced by the
    KIND's `source_prefix` (per kind, Forge part 2 #4): the doorbell ring and the
    chassis canary name `hacs-ringer-`; a `web-bridge-*` or sunrise source is
    not that prefix and never matches. A kind without a source_prefix has no
    wrapper and must not be built here."""
    if not source_prefix:
        raise ValueError("a wrapped kind needs a source_prefix")
    open_pat = form["open_tag_pattern"]
    captured = form.get("source_prefix") or CAPTURED_SOURCE_PREFIX
    if captured not in open_pat:
        raise ValueError(f"open_tag_pattern does not carry the captured from-name prefix {captured!r}")
    open_pat = open_pat.replace(captured, re.escape(source_prefix))
    return re.compile(re.escape(form["preface"]) + open_pat + body_pattern + close)


# ---------------------------------------------------------------------------
# message helpers (pure)
# ---------------------------------------------------------------------------

def _blocks(msg):
    c = msg.get("content", "")
    if isinstance(c, str):
        return [{"type": "text", "text": c}]
    return [b for b in c if isinstance(b, dict)] if isinstance(c, list) else []


def _has(msg, btype):
    return any(b.get("type") == btype for b in _blocks(msg))


def _text_only(msg):
    """The page's text after `strip_volatile_tags`, or None when any block is not
    text (tool_result, tool_use, image): the `only_content` definition (§3.5)."""
    out = []
    for b in _blocks(msg):
        if b.get("type") != "text" or not isinstance(b.get("text"), str):
            return None
        out.append(strip_volatile_tags(b["text"]))
    return "".join(out)


def _reply_text(msg):
    """Assistant reply text; thinking blocks are allowed beside text, tools are not."""
    out = []
    for b in _blocks(msg):
        t = b.get("type")
        if t == "text" and isinstance(b.get("text"), str):
            out.append(b["text"])
        elif t in ("thinking", "redacted_thinking"):
            continue
        else:
            return None
    return "".join(out)


def _legal_start(msg):
    return msg.get("role") == "user" and not _has(msg, "tool_result")


def segment(messages):
    """-> [(start, end)] closed-or-open groups: each begins at a user message
    without tool_result (the `legal()` boundary) and runs to the next such message.
    Pages before the first boundary belong to no group (a curated prefix, say)."""
    starts = [i for i, m in enumerate(messages) if isinstance(m, dict) and _legal_start(m)]
    groups = []
    for k, s in enumerate(starts):
        e = starts[k + 1] if k + 1 < len(starts) else len(messages)
        groups.append((s, e))
    return groups


def is_closed(messages, s, e):
    """A closed group: roles alternate, the last page is an assistant turn with no
    tool_use, every tool_use has its tool_result inside the group."""
    if e - s < 2 or messages[e - 1].get("role") != "assistant" or _has(messages[e - 1], "tool_use"):
        return False
    uses, results = set(), set()
    for i in range(s, e):
        m = messages[i]
        if m.get("role") != ("user" if (i - s) % 2 == 0 else "assistant"):
            return False
        for b in _blocks(m):
            if b.get("type") == "tool_use":
                uses.add(b.get("id"))
            elif b.get("type") == "tool_result":
                results.add(b.get("tool_use_id"))
    return uses == results


def alternates(messages):
    return all(messages[i].get("role") != messages[i - 1].get("role") for i in range(1, len(messages)))


def page_chars(msg):
    try:
        return len(json.dumps(msg.get("content", ""), ensure_ascii=False))
    except Exception:
        return 0


# ---------------------------------------------------------------------------
# rules
# ---------------------------------------------------------------------------

class Rule:
    """One fixed-marker rule. `match_group` never mutates; it reads a closed group
    and says kind / unrecognised-tail / unsourced / kept-found-something / None."""

    def __init__(self, name, *, policy="discard", why=None, wrapped=False, prefix_re=None,
                 tails=None, exact_texts=None, reply_tools="none", found_markers=None,
                 reply_max_chars=None, source_prefix=None, builtin=True, tail_version=None,
                 counter_unrecognised=UNRECOGNISED_TAIL):
        self.name = name
        self.policy = policy
        self.why = why or DEFAULT_WHY.get(name) or ""
        self.wrapped = wrapped
        self.prefix_re = prefix_re                       # compiled; wrapped kinds
        self.tails = list(tails or [])                   # known harness tails, verbatim
        self.exact_texts = list(exact_texts or [])       # plain kinds: the whole prompt
        self.reply_tools = reply_tools
        self.found_markers = [m.lower() for m in (found_markers or DEFAULT_FOUND_MARKERS)]
        self.reply_max_chars = reply_max_chars or DEFAULT_REPLY_MAX_CHARS
        self.source_prefix = source_prefix
        self.builtin = builtin
        self.tail_version = tail_version
        self.counter_unrecognised = counter_unrecognised

    # -- the prompt ------------------------------------------------------------
    def _match_once(self, text):
        """-> (end, verdict): verdict 'ok' | 'unrecognised-tail' | None; end is where
        one recognised copy ends."""
        if self.wrapped:
            m = self.prefix_re.match(text)
            if not m:
                return 0, None
            rest = text[m.end():]
            for tail in self.tails:
                if rest.startswith(tail):
                    return m.end() + len(tail), "ok"
            return m.end(), "unrecognised-tail"
        for t in self.exact_texts:
            if text.startswith(t):
                return len(t), "ok"
        return 0, None

    def match_prompt(self, text):
        """-> (verdict, copies). Two byte-identical copies in one message are still
        the kind (Forge #4, T33); anything else appended is bundled: None."""
        end, v = self._match_once(text)
        if v is None:
            return None, 0
        if v == "unrecognised-tail":
            return v, 0
        if end == len(text):
            return "ok", 1
        rest = text[end:]
        sep = "\n" if rest.startswith("\n") else ""
        one = text[:end]
        if rest == sep + one:
            return "ok", 2
        return "bundled", 0                               # recognised + anything else: kept, never counted

    def unsourced(self, text, preface, open_lead):
        """A wrapped ring from a non-ringer source (web-bridge, sunrise, no wrapper
        at all): counted, never matched."""
        return self.wrapped and text.startswith(preface + open_lead)

    # -- the reply -------------------------------------------------------------
    def reply_ok(self, messages, s, e):
        """-> (True, None) when the group's reply is the kind's junk shape, else
        (False, reason): a found-something reply, a tool, a long reply (§3.5, T32)."""
        n = e - s
        if self.reply_tools == "none":
            if n != 2:
                return False, f"reply used a tool ({n}-message group, expected 2)"
            txt = _reply_text(messages[s + 1])
            if txt is None:
                return False, "reply used a tool"
        elif self.reply_tools == "one-bash-stat":
            all_uses = [b for i in range(s, e) for b in _blocks(messages[i]) if b.get("type") == "tool_use"]
            for u in all_uses:
                if isinstance(u.get("input"), dict) and u["input"].get("run_in_background"):
                    return False, "re-armed (run_in_background): a real event"
            if len(all_uses) > 1:
                return False, f"{len(all_uses)} tool_use blocks: a second tool beyond the one stat"
            if n != 4:
                return False, f"{n}-message group, expected 4"
            uses = [b for b in _blocks(messages[s + 1]) if b.get("type") == "tool_use"]
            others = [b for b in _blocks(messages[s + 1])
                      if b.get("type") not in ("tool_use", "text", "thinking", "redacted_thinking")]
            if len(uses) != 1 or others:
                return False, f"{len(uses)} tool_use blocks, expected one Bash stat"
            u = uses[0]
            cmd = (u.get("input") or {}).get("command") if isinstance(u.get("input"), dict) else None
            if u.get("name") != "Bash" or not isinstance(cmd, str) or not KEEPALIVE_STAT_RE.match(cmd.strip()):
                return False, "tool is not the one stat/echo-age of keepalive.last"
            if (u.get("input") or {}).get("run_in_background"):
                return False, "re-armed (run_in_background)"
            res = _blocks(messages[s + 2])
            if len(res) != 1 or res[0].get("type") != "tool_result" or res[0].get("tool_use_id") != u.get("id"):
                return False, "tool_result message carries more than the one result"
            txt = _reply_text(messages[s + 3])
            if txt is None:
                return False, "final reply used a tool"
        else:
            return False, f"reply_tools {self.reply_tools!r} not a removal shape"
        if len(txt) > self.reply_max_chars:
            return False, f"reply {len(txt)} chars > {self.reply_max_chars}"
        low = txt.lower()
        for mk in self.found_markers:
            if mk in low:
                return False, f"reply mentions {mk!r}"
        return True, None


def build_rules(block_rules, api_form=None, chassis=None):
    """Built-ins from the fixtures + the block's rules[] (overrides and the per-mind
    keepalive prompt). Raises ValueError on a shape ferry_config should have refused."""
    form = api_form or load_api_form()
    ch = chassis or load_chassis()
    preface = form["preface"]
    close = re.escape(form["close_tag"].lstrip("\n"))      # body_pattern consumed the newline
    tails = harness_tails(form)
    tail_version = form["harness_tail_version"]
    ring_source = form.get("source_prefix") or CAPTURED_SOURCE_PREFIX
    ring_prefix = wrapper_regex(form, form["body_pattern"], close, ring_source)
    canary_body = ch["kinds"]["chassis-canary"]["user_body_pattern"]
    canary_source = ch["kinds"]["chassis-canary"].get("source_prefix") or ring_source
    canary_prefix = wrapper_regex(form, canary_body, re.escape(form["close_tag"]), canary_source)
    rules = OrderedDict()
    rules["doorbell-ring"] = Rule("doorbell-ring", wrapped=True, prefix_re=ring_prefix, tails=tails,
                                  source_prefix=ring_source, tail_version=tail_version)
    # The derivation proves itself against the capture it came from: the fixture's
    # own example (preface + open tag + body + close tag + tail) is one recognised
    # copy of the kind, or the fixture and the pattern disagree and no rule is built
    # (the proxy then runs with tags off: never a half-matching ring rule).
    example = preface + form["open_tag_example"] + form["body_example"] + form["close_tag"] + form["harness_tail"]
    if rules["doorbell-ring"].match_prompt(example) != ("ok", 1):
        raise ValueError("doorbell-ring: the derived rule does not match the fixture's own captured example")
    rules["chassis-canary"] = Rule("chassis-canary", wrapped=True, prefix_re=canary_prefix, tails=tails,
                                   source_prefix=canary_source, tail_version=tail_version,
                                   counter_unrecognised=CHASSIS_UNRECOGNISED)
    launch = ch["kinds"]["chassis-launch"]
    if launch.get("wrapped") or launch.get("source_prefix"):
        raise ValueError("chassis-launch is a plain user message: no wrapper, no source_prefix (chassis.py:482)")
    rules["chassis-launch"] = Rule("chassis-launch", exact_texts=launch["user_text_variants"],
                                   reply_tools=launch.get("reply_tools", "none"), source_prefix=None)
    aux = {"canary_body_re": re.compile(canary_body), "launch_texts": list(launch["user_text_variants"]),
           "chassis_version": ch.get("chassis_prompt_version")}
    for r in block_rules or []:
        if not isinstance(r, dict) or not isinstance(r.get("name"), str):
            raise ValueError("rules[] entry without a name")
        name = r["name"]
        if name == "keepalive-check":
            prompt = r.get("prompt")
            if not isinstance(prompt, str) or not prompt.strip():
                raise ValueError("keepalive-check needs the mind's exact `prompt` (Forge C1)")
            if r.get("source_prefix"):
                raise ValueError("keepalive-check is a plain CronCreate prompt: no wrapper, no source_prefix")
            rules[name] = Rule(name, exact_texts=[prompt], reply_tools="one-bash-stat", source_prefix=None,
                               why=r.get("why"), found_markers=r.get("found_markers"),
                               reply_max_chars=r.get("reply_max_chars"))
            continue
        if name in rules:
            rule = rules[name]
            if r.get("why"):
                rule.why = r["why"]
            if r.get("found_markers"):
                rule.found_markers = [m.lower() for m in r["found_markers"]]
            if r.get("reply_max_chars"):
                rule.reply_max_chars = r["reply_max_chars"]
            if r.get("harness_tail") and r["harness_tail"] != tail_version:
                raise ValueError(f"rule {name}: harness_tail {r['harness_tail']!r} is not a fixture version")
            continue
        if r.get("kind") == "builtin":
            raise ValueError(f"unknown builtin kind {name!r}")
        # Non-builtin fixed-marker rules (text_prefix / text_regex) are stage 2+:
        # a minimal or yeet rule decides nothing here. Ignored, not refused -- the
        # proxy never breaks a mind over a rule it does not act on yet.
    return rules, preface, "<cross-session-message ", aux


# ---------------------------------------------------------------------------
# the decision
# ---------------------------------------------------------------------------

class Decision:
    """The classifier's output. `live` False is THE NULL DECISION: nothing acts.
    `hashes` is always present (computed by the caller outside any try)."""
    __slots__ = ("hashes", "live", "reason", "shape", "owner", "f3", "session", "agent", "n",
                 "head", "reset", "rewrite", "last_full_n", "new_idx", "matches", "counted",
                 "kept", "would_match", "messages", "keys", "removed", "ts", "path")

    def __init__(self, hashes, reason="null"):
        self.hashes = hashes
        self.live = False
        self.reason = reason
        self.shape = None
        self.owner = self.f3 = self.session = self.agent = None
        self.n = len(hashes) if hashes is not None else 0
        self.head = None
        self.reset = self.rewrite = False
        self.last_full_n = None
        self.new_idx = []
        self.matches = []        # [{kind, start, end, copies, key}] over closed HISTORY groups
        self.counted = []        # [(counter, key)] unrecognised / unsourced, never removed
        self.kept = []           # [(kind, key, reason)] found-something exclusions
        self.would_match = False
        self.messages = None
        self.keys = None
        self.removed = []
        self.ts = None
        self.path = None


# ---------------------------------------------------------------------------
# the module
# ---------------------------------------------------------------------------

class _NoMetrics:
    def row(self, *a, **k):
        pass


class Tags:
    def __init__(self, block, data_dir, *, log=None, metrics=None, tag_row=None, raise_alarm=None,
                 is_turn_path=None, api_form=None, chassis=None, flush_seconds=None):
        self.block = dict(block or {})
        self.data_dir = data_dir
        self.path = os.path.join(data_dir, "tags.json")
        self.kill_switch = os.path.expanduser(self.block.get("kill_switch") or DEFAULT_KILL_SWITCH)
        self.log = log
        self.metrics = metrics
        self._tag_row = tag_row
        self._alarm = raise_alarm or (lambda why, **d: None)
        self._is_turn_path = is_turn_path or (lambda p: (p or "").split("?")[0].rstrip("/") == "/v1/messages")
        self.flush_seconds = (self.block.get("flush_seconds", 30) if flush_seconds is None else flush_seconds)
        self.alarm_rearm = self.block.get("alarm_rearm_seconds", 300)
        # Discard (§6.2, Lupo a): bytes of declared junk are DROPPED by default; the
        # first instance to leave the wire is archived as an ordinary record (the
        # kind's `example`), later ones only when a steward sets discard_keep_bytes.
        self.keep_bytes = self.block.get("discard_keep_bytes") is True
        self.archive_dir = os.path.join(data_dir, "archive")
        self.lock = threading.Lock()
        self.off = None                                   # "sidecar-corrupt" etc: the null decision
        self.config_hash = hashlib.sha256(
            json.dumps(self.block, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        self.rules, self._preface, self._open_lead, self._aux = build_rules(self.block.get("rules"), api_form, chassis)
        self._dirty = False
        self._last_flush = 0.0
        self._unrec_ts = []                               # ring-tail alarm window
        self.state = self._load()

    # -- logging / rows --------------------------------------------------------
    def _log(self, level, msg):
        if self.log is not None:
            getattr(self.log, level, self.log.info)(msg)

    def _row(self, event, note, session=None):
        try:
            if self.metrics is not None:
                self.metrics.row(event, session=session, note=note)
        except Exception as e:
            self._log("error", f"[TAGS] {event} row failed: {e!r}")

    def tag(self, session, **fields):
        """One `tag` row through metrics.tag_row (stage 0's writer). Never raises."""
        try:
            if self._tag_row is not None and self.metrics is not None:
                self._tag_row(self.metrics, session=session, **fields)
        except Exception as e:
            self._log("error", f"[TAGS] tag row failed: {e!r}")

    def _receipt(self, **r):
        """A receipt in the sidecar (bounded). Caller holds the lock."""
        r.setdefault("ts", _now())
        rc = self.state.setdefault("receipts", [])
        r["id"] = f"r-{self.state.get('next_receipt', 1):05d}"
        self.state["next_receipt"] = self.state.get("next_receipt", 1) + 1
        rc.append(r)
        del rc[:-RECEIPTS_MAX]
        self._dirty = True

    # -- sidecar ---------------------------------------------------------------
    @staticmethod
    def fresh_state(config_hash):
        return {"schema": SCHEMA, "written": None, "config_hash": config_hash,
                "ledger": {}, "elements": {}, "bindings": {}, "sets": {}, "kinds": {},
                "proposals": {}, "receipts": [], "applied_ops": [], "open_minimal": {},
                "quota": {}, "stale": {}, "next_receipt": 1}

    def _load(self):
        if not os.path.exists(self.path):
            return self.fresh_state(self.config_hash)
        try:
            with open(self.path, encoding="utf-8") as f:
                st = json.load(f)
            if not isinstance(st, dict) or st.get("schema") != SCHEMA or not isinstance(st.get("ledger"), dict):
                raise ValueError(f"schema {st.get('schema') if isinstance(st, dict) else type(st).__name__!r}")
            st["config_hash"] = self.config_hash
            return st
        except Exception as e:
            aside = f"{self.path}.corrupt.{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
            try:
                os.replace(self.path, aside)
            except OSError:
                pass
            self.off = "sidecar-corrupt"
            self._alarm("tags: sidecar unusable", kind="tags-sidecar", reason=f"{type(e).__name__}: {e}",
                        set_aside=aside, step="inspect the file, remove it, restart: tags are OFF until then")
            return self.fresh_state(self.config_hash)

    def persist(self, force=False):
        """Atomic replace of tags.json (tmp.<pid>, 0600). Caller holds the lock.
        Ledger-only updates are batched for `flush_seconds`; any state change or
        `force` writes now."""
        if not self._dirty and not force:
            return False
        if not force and self.flush_seconds and time.monotonic() - self._last_flush < self.flush_seconds:
            return False
        self.state["written"] = _now()
        tmp = f"{self.path}.tmp.{os.getpid()}"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False, separators=(",", ":"))
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
            self._dirty = False
            self._last_flush = time.monotonic()
            return True
        except OSError as e:
            self._log("error", f"[TAGS] persist failed: {e}")
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return False

    def flush(self):
        with self.lock:
            return self.persist(force=True)

    @staticmethod
    def batch_digest(records):
        """curation.py's `_batch_digest`, the same bytes: sha256 over role+content
        only (never archived_ts), one 0x1e between records."""
        h = hashlib.sha256()
        for r in records:
            h.update(json.dumps({"role": r["role"], "content": r["content"]},
                                ensure_ascii=False, sort_keys=True).encode("utf-8"))
            h.update(b"\x1e")
        return h.hexdigest()

    def _archive_records(self, msgs, kind=None):
        """Append `msgs` verbatim to today's archive file as ORDINARY records
        ({role, content, archived_ts}, curation.py's shape; a matched group is text
        only, so there is no media to externalise), record the batch in the
        file's `.batches` ledger exactly as curation does (sha256 / first / last /
        batch_chars / ts, plus `by`), and -> 'archive_X.jsonl#La-Lb'. No slug. The
        ledger entry is what keeps tools/reconcile-archive.py clean: a line no
        batch covers is a GAP to it. Discards write nothing here (T34: the ledger
        is unchanged by them); only the example does. Caller holds the lock.
        None on failure (nothing half-written is pointed at)."""
        try:
            os.makedirs(self.archive_dir, mode=0o700, exist_ok=True)
            fname = f"archive_{time.strftime('%Y%m%d', time.gmtime())}.jsonl"
            path = os.path.join(self.archive_dir, fname)
            records = [{"role": m.get("role", "unknown"), "content": m.get("content", "")} for m in msgs]
            first = 1
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    first = sum(1 for _ in f) + 1
            batch_chars = 0
            with open(path, "a", encoding="utf-8") as f:
                for r in records:
                    line = json.dumps({**r, "archived_ts": _now()}, ensure_ascii=False) + "\n"
                    batch_chars += len(line)
                    f.write(line)
                f.flush()
                os.fsync(f.fileno())
            last = first + len(records) - 1
            try:                                          # ledger AFTER the bytes are durable (curation's order)
                with open(path + ".batches", "a", encoding="utf-8") as f:
                    f.write(json.dumps({"sha256": self.batch_digest(records), "first": first, "last": last,
                                        "batch_chars": batch_chars, "ts": _now(),
                                        "by": f"tags-example:{kind or '-'}"}) + "\n")
                    f.flush()
                    os.fsync(f.fileno())
            except OSError as e:
                self._log("error", f"[TAGS] example ledger not written: {e}")
            return f"{fname}#L{first}" + (f"-L{last}" if last > first else "")
        except Exception as e:
            self._log("error", f"[TAGS] example archive failed: {type(e).__name__}: {e}")
            return None

    # -- health ----------------------------------------------------------------
    def kill_switch_on(self):
        try:
            return os.path.exists(self.kill_switch)
        except Exception:
            return True                                   # on any doubt: off

    def health(self):
        if self.off:
            st = f"off:{self.off}"
        elif self.kill_switch_on():
            st = "off:kill-switch"
        else:
            st = "on"
        with self.lock:
            owners = len(self.state.get("ledger", {}))
            kinds = {k: v.get("count", 0) for k, v in self.state.get("kinds", {}).items()}
        detail = {name: {"wrapped": r.wrapped, "source_prefix": r.source_prefix, "reply_tools": r.reply_tools,
                         "tail_version": r.tail_version, "policy": r.policy}
                  for name, r in self.rules.items()}
        return {"state": st, "switch_path": self.kill_switch, "sidecar": self.path,
                "rules": list(self.rules), "rule_detail": detail, "owners": owners, "kinds": kinds}

    # -- owner -----------------------------------------------------------------
    @staticmethod
    def owner_key(session, agent, f3):
        """owner = (session id, agent id or none, F3 shape key) as one string (Crossing F-1)."""
        return f"{session or '-'}|{agent or '-'}|{f3}"

    @staticmethod
    def f3_key(model, n_tools, streaming):
        return f"{model}/{n_tools}t/{'s' if streaming else 'n'}"

    def _owner_rec(self, owner, create):
        """The owner's ledger record; LRU over OWNERS_MAX. Caller holds the lock."""
        led = self.state["ledger"]
        rec = led.get(owner)
        if rec is None:
            if not create:
                return None
            rec = {"head": None, "last_full_n": 0, "next_ord": 1, "counts": {}}
            led[owner] = rec
            while len(led) > OWNERS_MAX:
                for k in list(led):
                    if k != owner:
                        del led[k]
                        break
        else:
            led[owner] = led.pop(owner)                   # most recently used last
        return rec

    # -- H0 + H1 ---------------------------------------------------------------
    def classify(self, messages, hashes, path, headers, payload):
        """READ-ONLY. -> Decision. Null when the kill switch is on, the sidecar is
        off, or anything raised (plus an `error` row). `hashes` was computed by the
        caller and is handed back unchanged on every path."""
        d = Decision(hashes)
        try:
            if self.kill_switch_on():
                d.reason = "off:kill-switch"
                return d
            if self.off:
                d.reason = f"off:{self.off}"
                return d
            return self._classify(d, messages, hashes, path, headers, payload)
        except Exception as e:
            self._log("error", f"[TAGS] classify failed: {type(e).__name__}: {e}")
            self._row("error", f"tags: classify failed: {type(e).__name__}",
                      session=self._hdr(headers, "x-claude-code-session-id"))
            return Decision(hashes, reason=f"error:{type(e).__name__}")

    @staticmethod
    def _shape(n, last_full_n):
        """SHORT below the absolute 6-message floor, else FULL (§3.2). The owner's
        last full count is NOT consulted: a relative rule ("far below last_full")
        reads a post-/compact request as a delta and locks the owner into
        pass-through (T6's planted control is exactly that heuristic)."""
        return "SHORT" if n < SHORT_FLOOR else "FULL"

    @staticmethod
    def page_keys_of(hashes):
        """Page keys <hash16>.<n>, n the ordinal of that hash in this request: two
        byte-identical pages are two keys (occurrence identity, never a set)."""
        seen, keys = {}, []
        for h in hashes:
            seen[h] = seen.get(h, 0) + 1
            keys.append(f"{h}.{seen[h]}")
        return keys

    @staticmethod
    def _hdr(headers, name):
        try:
            return headers.get(name) or ""
        except Exception:
            return ""

    def _classify(self, d, messages, hashes, path, headers, payload):
        d.path = path
        d.messages = messages
        d.ts = _now()
        d.session = self._hdr(headers, "x-claude-code-session-id")
        d.agent = self._hdr(headers, "x-claude-code-agent-id") or None
        d.f3 = self.f3_key(payload.get("model", "unknown"), len(payload.get("tools") or []),
                           bool(payload.get("stream", False)))
        d.owner = self.owner_key(d.session, d.agent, d.f3)
        d.n = len(messages)
        d.live = True
        if not self._is_turn_path(path):
            d.shape = "PROBE"
            d.reason = "probe"
            return d
        with self.lock:
            rec = self._owner_rec(d.owner, create=False)
            counts = dict(rec["counts"]) if rec else {}
            head = rec["head"] if rec else None
            last_full_n = rec["last_full_n"] if rec else 0
        d.shape = self._shape(d.n, last_full_n)
        d.keys = self.page_keys_of(hashes)
        occ = {}
        for i, h in enumerate(hashes):
            occ[h] = occ.get(h, 0) + 1
            if occ[h] > counts.get(h, 0):
                d.new_idx.append(i)
        d.last_full_n = last_full_n
        if d.shape == "FULL" and messages:
            d.head = hashes[0]
            if head is not None and head != d.head:
                if d.n >= 0.5 * last_full_n:
                    d.rewrite = True
                else:
                    d.reset = True
        self._match_rules(d, messages)
        if d.shape == "SHORT":
            self._log("info", f"[TAGS] short n={d.n} last_full={last_full_n}: pass-through")
            if d.matches:
                d.would_match = True
                d.matches = []
                self._row("gate", f"tags: short request passed through (n={d.n}, a rule would have matched)",
                          session=d.session)
        return d

    def _match_rules(self, d, messages):
        """Kind matches over CLOSED HISTORY groups; the trailing group is the event
        and is never matched for removal. Counts unrecognised / unsourced / found."""
        groups = segment(messages)
        if not groups:
            return
        history = groups[:-1]
        for (s, e) in history:
            text = _text_only(messages[s])
            if text is None:                              # tool_result, image: never matches
                continue
            key = d.keys[s] if d.keys else None
            decided = False
            for rule in self.rules.values():
                verdict, copies = rule.match_prompt(text)
                if verdict is None:
                    continue
                decided = True
                if verdict == "bundled":
                    pass                                  # kept, never counted (Forge #4)
                elif verdict == "unrecognised-tail":
                    d.counted.append((rule.counter_unrecognised, key))
                elif not is_closed(messages, s, e):
                    pass                                  # an open or malformed group: FULL, nothing counted
                else:
                    ok, why = rule.reply_ok(messages, s, e)
                    if not ok:
                        if rule.name == "chassis-launch":
                            d.counted.append((CHASSIS_UNRECOGNISED, key))
                        else:
                            d.kept.append((rule.name, key, why))
                    else:
                        mt = {"kind": rule.name, "start": s, "end": e, "copies": copies, "key": key,
                              "chars": sum(page_chars(messages[i]) for i in range(s, e))}
                        if rule.name in RING_KINDS:
                            mt["channel"], mt["from"] = ring_sender(text)
                        d.matches.append(mt)
                break
            if decided:
                continue
            if text.startswith(self._preface + self._open_lead):
                # A wrapped message no wrapped kind recognised: a chassis-launch text
                # inside a wrapper is not the kind (source_prefix is per kind, Forge
                # #4) and is counted as chassis-kind-unrecognised; anything else
                # wrapped (web-bridge, sunrise, an unknown ringer) is unsourced.
                if any(v in text for v in self._aux["launch_texts"]):
                    d.counted.append((CHASSIS_UNRECOGNISED, key))
                else:
                    d.counted.append((UNSOURCED, key))
            elif self._aux["canary_body_re"].match(text):
                d.counted.append((CHASSIS_UNRECOGNISED, key))   # a canary body with no wrapper: not the kind

    # -- the null decision after `disabled` -------------------------------------
    @staticmethod
    def null(decision, reason):
        """Ferry off = tags off: the decision forced null, hashes kept (§4, 1485)."""
        d = Decision(decision.hashes, reason=reason)
        return d

    # -- H2 --------------------------------------------------------------------
    def resolve(self, d, current_messages, validate):
        """-> a WIRE-ONLY shallow copy with recognised history groups removed, or None
        (nothing to do, or the overlay refused). Never mutates a message; the raw
        list and `current_messages` are untouched (the curation key never sees this)."""
        if not d.live or d.shape != "FULL" or not d.matches:
            return None
        try:
            return self._resolve(d, current_messages, validate)
        except Exception as e:
            self._log("error", f"[TAGS] resolve failed: {type(e).__name__}: {e}")
            self._row("error", f"tags: resolve failed: {type(e).__name__}", session=d.session)
            return None

    def _resolve(self, d, current_messages, validate):
        by_kind = {}
        for m in d.matches:
            by_kind.setdefault(m["kind"], []).append(m)
        removed = []
        for kind, ms in by_kind.items():
            ms.sort(key=lambda m: m["start"])
            removed.extend(ms[:-1])                       # the most recent instance stays
        # Belt and braces on the one lossy path: a group leaves the wire only if, on
        # the raw list, it is a CLOSED group whose user page is text only (no
        # tool_result, no image) and its pages are still the ones classified.
        raw0 = d.messages
        removed = [m for m in removed
                   if 0 <= m["start"] < m["end"] <= len(raw0)
                   and _text_only(raw0[m["start"]]) is not None
                   and is_closed(raw0, m["start"], m["end"])]
        if not removed:
            return None
        # Map raw indices onto the wire list by IDENTITY from the end: after an
        # injection current_messages = prefix + messages[match_end:], and the shared
        # tail is exactly the run of pages that `is` the raw ones. A group that fell
        # inside the prefix is not on the wire and nothing is done for it.
        raw, n_raw, n_cur = d.messages, len(d.messages), len(current_messages)
        shared = 0
        while (shared < min(n_raw, n_cur)
               and current_messages[n_cur - 1 - shared] is raw[n_raw - 1 - shared]):
            shared += 1
        drop = set()
        for m in removed:
            for j in range(m["start"], m["end"]):
                if j >= n_raw - shared:
                    drop.add(n_cur - (n_raw - j))
        removed = [m for m in removed if m["start"] >= n_raw - shared]
        if not drop:
            return None
        wire = [m for k, m in enumerate(current_messages) if k not in drop]
        why = None
        if len(wire) == len(current_messages):
            return None
        if len(wire) < 2:
            why = f"{len(wire)} messages would remain"
        elif len(validate(wire)) != len(wire):
            why = "orphaned tool_result"
        elif not alternates(wire):
            why = "roles would not alternate"
        elif wire[-1] is not current_messages[-1]:
            why = "the final turn would change"
        if why:
            self._alarm(f"tags: overlay refused: {why}", kind="tags-overlay", owner=d.owner,
                        removed=len(removed))
            return None
        d.removed = removed
        resident = {k: ms[-1] for k, ms in by_kind.items()}
        with self.lock:
            kinds = self.state.setdefault("kinds", {})
            for m in removed:
                k = kinds.setdefault(m["kind"], self._kind_rec(m["kind"]))
                left = k.setdefault("left", [])
                if m["key"] in left:
                    continue                               # this instance already left the wire
                left.append(m["key"])
                del left[:-LEFT_MAX]
                group = raw[m["start"]:m["end"]]
                if k.get("example") is None:              # the one verbatim example per kind (§6.2)
                    k["example"] = self._archive_records(group, m["kind"])
                elif self.keep_bytes:                     # steward asked for every instance's bytes
                    self._archive_records(group, m["kind"])
                else:
                    k["bytes_discarded"] = k.get("bytes_discarded", 0) + m["chars"]
                k["resident_key"] = resident[m["kind"]]["key"]
                self._dirty = True
                rule = self.rules[m["kind"]]
                self._receipt(op="discard", kind=m["kind"], key=m["key"], chars=m["chars"], owner=d.owner,
                              why=rule.why, outcome="applied", applied_ts=d.ts)
                self.tag(d.session, op="discard", owner=d.owner, applied_ts=d.ts,
                         withheld_est=m["chars"] // 4,
                         outcome=(f"applied kind={m['kind']} key={m['key']} chars={m['chars']} "
                                  + (f"channel={m.get('channel')} from={', '.join(m['from'])} "
                                     if m.get("from") is not None else "")
                                  + f"why={rule.why} example={k.get('example')}"),
                         provenance=f"rule:{m['kind']}")
        self._log("info", f"[TAGS] overlay: removed {len(removed)} group(s), "
                          f"{len(current_messages)} -> {len(wire)} messages (wire-only)")
        return wire

    def _kind_rec(self, kind):
        rule = self.rules.get(kind)
        return {"example": None, "why": rule.why if rule else "", "count": 0, "copies": 0,
                "bytes_discarded": 0, "fired": [], "resident_key": None,
                "tail_version": rule.tail_version if rule else None, "left": [], "counted": [], "kept": [],
                "kept_keys": []}

    # -- H4 --------------------------------------------------------------------
    def mark_seen(self, d, status):
        """Only on a 200 for a FULL turn-path request: ledger += occurrences, head and
        last_full_n re-adopted, kind fires / counted kinds / kept rows each ONCE per
        page key, the history-reset / -rewrite rows. Probes and SHORT requests mark
        nothing."""
        if not d.live or status != 200 or d.shape != "FULL":
            return False
        try:
            with self.lock:
                changed = self._mark(d)
                self.persist(force=changed)
            return True
        except Exception as e:
            self._log("error", f"[TAGS] mark_seen failed: {type(e).__name__}: {e}")
            self._row("error", f"tags: mark_seen failed: {type(e).__name__}", session=d.session)
            return False

    def _mark(self, d):
        """-> True when something other than the ledger changed (persist now)."""
        changed = False
        rec = self._owner_rec(d.owner, create=True)
        if d.reset or d.rewrite:
            what = "history-reset" if d.reset else "history-rewrite"
            self._receipt(op=what, owner=d.owner, n=d.n, old_head=rec["head"], new_head=d.head,
                          outcome="applied")
            self.tag(d.session, op=what, owner=d.owner, applied_ts=d.ts,
                     outcome=f"applied n={d.n} last_full_n={rec['last_full_n']} old_head={rec['head']} new_head={d.head}",
                     provenance="auto")
            changed = True
        counts = dict(rec["counts"])
        occ = {}
        for h in d.hashes:
            occ[h] = occ.get(h, 0) + 1
        for h, k in occ.items():
            if k > counts.get(h, 0):
                counts.pop(h, None)                      # re-insert: most recent last (LRU)
                counts[h] = k
        while len(counts) > LEDGER_MAX_HASHES:
            del counts[next(iter(counts))]
        rec["counts"] = counts
        rec["head"] = d.head
        rec["last_full_n"] = d.n
        rec["next_ord"] = rec.get("next_ord", 1) + len(d.new_idx)
        self._dirty = True
        kinds = self.state.setdefault("kinds", {})
        # Fires, counters and kept rows are each recorded ONCE per instance, by page
        # key, never "when the page is new": a group closes (reply present) one
        # request after its event arrived, when its pages are already seen, so a
        # new-page condition never records a ring that arrived as the event
        # (sequential arrival, the production path: count stayed 0, no alarm, no
        # kept row). Fires had this by key; the two legibility paths now do too.
        for m in d.matches:
            k = kinds.setdefault(m["kind"], self._kind_rec(m["kind"]))
            counted = k.setdefault("counted", [])
            if not m["key"] or m["key"] in counted:
                continue
            counted.append(m["key"])
            del counted[:-LEFT_MAX]
            k["count"] = k.get("count", 0) + 1
            k["copies"] = k.get("copies", 0) + m["copies"]
            fired = k.setdefault("fired", [])
            ts = None if d.reset else d.ts                 # backfilled after a reset: no invented time
            if m["kind"] in RING_KINDS:                    # G2: who the ring named (old plain entries still load)
                fired.append({"ts": ts, "channel": m.get("channel"), "from": m.get("from")})
            else:
                fired.append(ts)
            del fired[:-FIRED_MAX]
            if d.reset:
                k["note"] = "backfilled"
            changed = True
        for counter, key in d.counted:
            if not key:
                continue
            k = kinds.setdefault(counter, {"count": 0, "fired": [], "keys": []})
            keys = k.setdefault("keys", [])
            if key in keys:
                continue
            keys.append(key)
            del keys[:-LEFT_MAX]
            k["count"] = k.get("count", 0) + 1
            k.setdefault("fired", []).append(d.ts)
            del k["fired"][:-FIRED_MAX]
            changed = True
            self.tag(d.session, op="kept", owner=d.owner, applied_ts=d.ts,
                     outcome=f"kept: {counter} key={key} (not recognised, FULL)", provenance="rule")
            if counter in (UNRECOGNISED_TAIL, CHASSIS_UNRECOGNISED):
                self._unrec_ts = [t for t in self._unrec_ts if time.monotonic() - t < self.alarm_rearm]
                self._unrec_ts.append(time.monotonic())
                if len(self._unrec_ts) >= 3:
                    self._alarm(RING_TAIL_ALARM, kind="tags-ring-tail", counter=counter,
                                count=len(self._unrec_ts), window_s=self.alarm_rearm,
                                step="re-capture a forwarded ring body (tools/ring-tee.py) and bump harness_tail")
                    self._unrec_ts = []
        for kind, key, why in d.kept:
            if not key:
                continue
            k = kinds.setdefault(kind, self._kind_rec(kind))
            kept_keys = k.setdefault("kept_keys", [])
            if key in kept_keys:
                continue
            kept_keys.append(key)
            del kept_keys[:-LEFT_MAX]
            kept = k.setdefault("kept", [])
            kept.append(d.ts)
            del kept[:-FIRED_MAX]
            changed = True
            self.tag(d.session, op="kept", owner=d.owner, applied_ts=d.ts,
                     outcome=f"kept: {kind} found something ({why}) key={key}", provenance=f"rule:{kind}")
        return changed
