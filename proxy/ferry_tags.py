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

Stage 2a added the spool (H1b), receipts and pins under a cap. Stage 3 (the block at
the end of the class) adds named sets (open / close / add, ka-thunk / re-thunk with
map-in under a budget, per-member state), yeet as an anonymous set, priority, the
capacity guard, the mind's synopsis, the --last selector, set ops held while a curation
runs, the set-thrash gate, and what curation needs to plan honestly under an overlay
(hidden pages, mapped-in groups released first, page-key dedupe, discard kinds skipped:
`curation_pins` / `after_curation`). It never writes model-side content: every page it
puts on the wire is a raw page of the same request; the synopsis is the mind's page.

stdlib only. server.py imports it the way it imports metrics (try/except),
constructs it only when the block exists and `enabled` is true, and guards every
call site. With no block, `enabled: false`, the flag file present or the sidecar
unusable this module decides NOTHING and the wire is master's (T1, T28, T30).
"""
import hashlib
import json
import os
import re
import stat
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

# ---- stage 2a: the spool, receipts, pins (design §3.7, §5, §6.4, §10) ----------------------
SPOOL_NAME = "tags.ops.jsonl"            # written by proxy/ferry_tag.py, consumed here under the lock
RECEIPTS_NAME = "tags.receipts.jsonl"    # one line per op state change, appended here only
APPLIED_OPS_MAX = 2000
FP_MAX = 64                              # per-group fingerprints in one receipt (the rest counted)
# Reversible, lossless ops only (§3.7). 2a: pin / unpin / add / rm. Stage 3: yeet, the
# named-set verbs (set open / close as `set-open` / `set-close`), ka-thunk, re-thunk.
OP_VERBS = ("pin", "unpin", "add", "rm", "yeet", "set-open", "set-close", "ka-thunk", "re-thunk")
# Set ops that MOVE content on or off the wire or write the archive: queued while a
# curation thread is alive and applied after it ends (design §4 H8, §8; card T18).
SET_MOVE_VERBS = ("yeet", "set-open", "set-close", "ka-thunk", "re-thunk")
# Ops counted by the set-thrash gate (§8: set_op_max_per_window in set_op_window_seconds).
THRASH_VERBS = ("yeet", "ka-thunk", "re-thunk")
SET_THRASH_ALARM = "set_thrash"
# Tags that are not set names (D-15: every other tag IS a set).
RESERVED_TAGS = ("pinned", "private", "priority")
SYNOPSIS_PREFIX = "synopsis-of:"
DEFAULT_PRIORITY_BUDGET = 150000
DEFAULT_SET_OP_MAX = 6
DEFAULT_SET_OP_WINDOW = 600
DEFAULT_OVERLAY_TOLERANCE = 20000
HELD_OPS_MAX = 200
PENDING_SLUGS_MAX = 500
PIN_CAP_FRACTION = 0.25                  # the pin cap defaults to 25% of trigger (Lupo c)
DEFAULT_CAPACITY_MARGIN = 20000
STARVATION_ALARM = "pin_starvation"      # design §6.4: the alarm's name
STARVATION_KIND = "pin-starvation"       # its kind (server.py keeps it until the condition clears)
STARVATION_SUSPENDED = "pin-starvation-suspended"   # the same alarm while the kill switch is on (review S1)
SPOOL_UNTRUSTED = "spool-untrusted"
REJECTED_NAME = "tags.ops.rejected"      # spool lines that are not ops, kept verbatim (review S2)
# Opening the spool never follows a symlink (a link to any same-uid 0600 file had its
# target read and, in v1, truncated) and never blocks on a FIFO. 0 where unsupported.
_O_SAFE = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
TAG_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._@+-]{0,127}$")
# A curated prefix's slug pointer (curation._SLUG_PTR, the same pattern): one per archived
# record, ranges after compaction. Used to find where curation archived a pinned group.
SLUG_PTR_RE = re.compile(r"→\s*(?P<file>archive_[0-9]{8}\.jsonl)#L(?P<first>[0-9]+)(?:-L?(?P<last>[0-9]+))?\s*$")

try:
    import fcntl as _fcntl                 # POSIX: the spool is flocked by the CLI and by the consumer
except ImportError:                        # Windows: no flock; the in-process lock still serialises
    _fcntl = None


def _flock(fd, on):
    if _fcntl is None:
        return
    try:
        _fcntl.flock(fd, _fcntl.LOCK_EX if on else _fcntl.LOCK_UN)
    except OSError:
        pass


def frame_est(payload):
    """system + tools, chars/4: the frame no curation can evict (floor_est, §6.4)."""
    if not isinstance(payload, dict):
        return 0
    chars = 0
    system = payload.get("system")
    if isinstance(system, str):
        chars += len(system)
    elif isinstance(system, list):
        for b in system:
            chars += len(str(b.get("text", ""))) if isinstance(b, dict) else len(str(b))
    for t in payload.get("tools") or []:
        try:
            chars += len(json.dumps(t, ensure_ascii=False))
        except Exception:
            pass
    return chars // 4


def _search_text(msg):
    """What `--grep` searches in one page: text, tool_use input, tool_result text."""
    out = []
    for b in _blocks(msg):
        t = b.get("type")
        if t == "text" and isinstance(b.get("text"), str):
            out.append(b["text"])
        elif t == "tool_use":
            try:
                out.append(json.dumps(b.get("input"), ensure_ascii=False))
            except Exception:
                pass
        elif t == "tool_result":
            c = b.get("content")
            if isinstance(c, str):
                out.append(c)
            elif isinstance(c, list):
                out.extend(x.get("text", "") for x in c if isinstance(x, dict) and isinstance(x.get("text"), str))
    return "\n".join(out)


def _issues_ferry_tag(messages, s, e):
    """A group in which the mind ran ferry_tag.py: never a --grep hit (the command and its
    queued line quote the search text)."""
    for i in range(s, e):
        for b in _blocks(messages[i]):
            if b.get("type") == "tool_use":
                try:
                    if "ferry_tag" in json.dumps(b.get("input"), ensure_ascii=False):
                        return True
                except Exception:
                    pass
    return False


def _only_ferry_tag(messages, s, e):
    """A group whose EVERY tool_use is a ferry_tag.py call (and has at least one): pure
    tag bookkeeping, never counted by --last (review F2). A group that did other work
    beside it is the mind's turn and counts."""
    n = 0
    for i in range(s, e):
        for b in _blocks(messages[i]):
            if b.get("type") == "tool_use":
                n += 1
                try:
                    if "ferry_tag" not in json.dumps(b.get("input"), ensure_ascii=False):
                        return False
                except Exception:
                    return False
    return n > 0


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


def _archive_lock():
    """curation.ARCHIVE_LOCK (one lock over every archive writer, §3.9), or None."""
    try:
        import curation as _cur
        return _cur.ARCHIVE_LOCK
    except Exception:
        return None


def is_private(group):
    """Stage 2b (private, built in parallel on tags-stage2b) owns this answer. Stage 3
    consults it in ONE place -- a ka-thunk / yeet receipt's `private_n` -- and it
    returns False here, so nothing in this stage depends on privacy yet."""
    return False


def parse_budget(v):
    """'120k' -> 120000, '2m' -> 2000000, '5000' -> 5000; None when malformed."""
    if isinstance(v, int) and v > 0:
        return v
    m = re.fullmatch(r"([1-9][0-9]*)([kKmM]?)", str(v or ""))
    if not m:
        return None
    return int(m.group(1)) * {"": 1, "k": 1000, "K": 1000, "m": 1000000, "M": 1000000}[m.group(2)]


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


def pairs_adjacent(messages):
    """Every tool_result answers a tool_use of the IMMEDIATELY preceding message (what
    the API enforces). server._validate_tool_pairs only checks that the tool_use came
    EARLIER, which a re-insertion between an ack's carried tool_use and its result
    would pass; this is the check that catches it (card T14's control)."""
    for i, m in enumerate(messages):
        res = {b.get("tool_use_id") for b in _blocks(m) if b.get("type") == "tool_result"}
        if not res:
            continue
        if i == 0:
            return False
        uses = {b.get("id") for b in _blocks(messages[i - 1]) if b.get("type") == "tool_use"}
        if not res <= uses:
            return False
    return True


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
                 "kept", "would_match", "messages", "keys", "removed", "ts", "path",
                 "withheld_est", "mapped_in_est", "retained_est", "evicted", "thunked_est")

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
        self.withheld_est = self.mapped_in_est = self.retained_est = 0   # the overlay, chars/4 (H5)
        self.evicted = None      # raw pages behind the prefix on this request (None: not resolved)
        self.thunked_est = 0     # est of every thunked (hidden) group in this history, wherever it sits


# ---------------------------------------------------------------------------
# the module
# ---------------------------------------------------------------------------

class _NoMetrics:
    def row(self, *a, **k):
        pass


class Tags:
    def __init__(self, block, data_dir, *, log=None, metrics=None, tag_row=None, raise_alarm=None,
                 is_turn_path=None, api_form=None, chassis=None, flush_seconds=None,
                 trigger=None, target=None, clear_alarm=None, alarm_kind=None,
                 curation_busy=None):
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
        # Stage 2a (§3.7, §6.4). The pin cap is the block's pin_budget_tokens, else
        # 25% of trigger; ferry_config refuses a cap above that before we get here.
        self.spool_path = os.path.join(data_dir, SPOOL_NAME)
        self.receipts_path = os.path.join(data_dir, RECEIPTS_NAME)
        self.trigger, self.target = trigger, target
        if isinstance(self.block.get("pin_budget_tokens"), int):
            self.pin_budget, self.pin_set_by = self.block["pin_budget_tokens"], "preferences.json ferry.tags"
        elif trigger:
            self.pin_budget = int(trigger * PIN_CAP_FRACTION)
            self.pin_set_by = f"default: 25% of trigger {trigger}"
        else:
            self.pin_budget, self.pin_set_by = None, "unknown: no trigger (every pin is refused)"
        self.margin = self.block.get("capacity_margin_tokens", DEFAULT_CAPACITY_MARGIN)
        self._clear_alarm = clear_alarm or (lambda: None)
        self._alarm_kind = alarm_kind or (lambda: None)
        self._terminal = None                             # op ids with a refused/failed receipt (lazy)
        self._starve_at = 0.0
        self._starve_detail = {}
        self._receipts_alarm_at = 0.0
        self._untrusted_at = 0.0
        # Stage 3 (§6.1, §6.3, §6.5, §8).
        pb = self.block.get("priority_budget_tokens")
        self.priority_budget = pb if isinstance(pb, int) and pb >= 0 else DEFAULT_PRIORITY_BUDGET
        self.set_op_max = self.block.get("set_op_max_per_window", DEFAULT_SET_OP_MAX)
        self.set_op_window = self.block.get("set_op_window_seconds", DEFAULT_SET_OP_WINDOW)
        self.overlay_tolerance = self.block.get("thrash_overlay_tolerance", DEFAULT_OVERLAY_TOLERANCE)
        self._curation_busy = curation_busy or (lambda: False)
        self._producer = None                             # curation's archiver (one lock, §3.9)
        self._set_thrash_at = 0.0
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
                "quota": {}, "stale": {}, "next_receipt": 1, "pins": {},
                "priority": {}, "held_ops": [], "pending_slugs": []}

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
        None on failure (nothing half-written is pointed at). Under curation's
        ARCHIVE_LOCK when it is importable (one lock over every archive writer, §3.9)."""
        lock = _archive_lock()
        if lock is not None:
            with lock:
                return self._archive_records_locked(msgs, kind)
        return self._archive_records_locked(msgs, kind)

    def _archive_records_locked(self, msgs, kind=None):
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
            pinned = self._pinned_est()
            n_pins = len(self.state.get("pins") or {})
            sets = {n: self._set_counts(st_) for n, st_ in (self.state.get("sets") or {}).items()}
            prio = sum(int(g.get("tokens_est") or 0) for g in (self.state.get("priority") or {}).values())
            held = len(self.state.get("held_ops") or [])
        detail = {name: {"wrapped": r.wrapped, "source_prefix": r.source_prefix, "reply_tools": r.reply_tools,
                         "tail_version": r.tail_version, "policy": r.policy}
                  for name, r in self.rules.items()}
        return {"state": st, "switch_path": self.kill_switch, "sidecar": self.path,
                "rules": list(self.rules), "rule_detail": detail, "owners": owners, "kinds": kinds,
                "pinned_est": pinned, "pin_budget": self.pin_budget, "target": self.target,
                "set_by": self.pin_set_by, "pins": n_pins, "spool": self.spool_path,
                "spool_trust": self.spool_trust(), "sets": sets, "priority_est": prio,
                "priority_budget": self.priority_budget, "held_ops": held}

    @staticmethod
    def spool_trust():
        """What the spool trust check (§3.7) can enforce HERE (review M3). On POSIX the
        spool is ignored whole unless it is owned by the proxy's uid with mode 0600. On
        Windows there are no uid/mode bits to read: `_untrusted` cannot refuse anything,
        and /health says so rather than implying a check that does not run."""
        if os.name == "nt":
            return "unenforced: Windows has no uid/mode bits; the data dir's ACL is the only boundary"
        return "enforced: owner uid + mode 0600"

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
        if not d.live or d.shape != "FULL":
            return None
        wire = None
        if d.matches:
            try:
                wire = self._resolve(d, current_messages, validate)
            except Exception as e:
                self._log("error", f"[TAGS] resolve failed: {type(e).__name__}: {e}")
                self._row("error", f"tags: resolve failed: {type(e).__name__}", session=d.session)
                wire = None
        # Stage 3 (§6.1, §6.5): every ka-thunked / yeeted group still in the raw tail
        # is WITHHELD (removed whole, by identity; archive-first: only a group whose
        # every page holds a pointer). On top of the removal wire; refused -> as before.
        try:
            held = self._withhold(d, wire if wire is not None else current_messages,
                                  current_messages, validate)
        except Exception as e:
            self._log("error", f"[TAGS] withhold failed: {type(e).__name__}: {e}")
            self._row("error", f"tags: withhold failed: {type(e).__name__}", session=d.session)
            held = None
        if held is not None:
            wire = held
        # Pins (§6.4, §3.6; T14): a pinned group curation evicted rides the wire again,
        # the RAW group re-inserted verbatim after the ack. Stage 3 adds the retained
        # priority groups (§6.3) and the mapped-in members of a re-thunked set (§6.5)
        # to the same block. On top of the removal wire, else the un-overlaid list; a
        # refused re-insertion leaves the removal wire.
        try:
            pinned = self._reinsert_pins(d, wire if wire is not None else current_messages,
                                         current_messages, validate)
        except Exception as e:
            self._log("error", f"[TAGS] pin re-insertion failed: {type(e).__name__}: {e}")
            self._row("error", f"tags: pin re-insertion failed: {type(e).__name__}", session=d.session)
            pinned = None
        final = pinned if pinned is not None else wire
        try:
            self._note_overlay(d, current_messages, final if final is not None else current_messages)
        except Exception as e:
            self._log("error", f"[TAGS] overlay accounting failed: {type(e).__name__}: {e}")
        return final

    @staticmethod
    def _legal_at(wire, i):
        """compressor's legal(i) on the wire: a user page with no tool_result whose
        predecessor carries no tool_use (compressor.py _safe_cut)."""
        return (0 < i < len(wire) and wire[i].get("role") == "user"
                and not _has(wire[i], "tool_result") and not _has(wire[i - 1], "tool_use"))

    def _reinsert_pins(self, d, base, current_messages, validate):
        """-> a new wire with every pinned group that curation evicted placed back,
        verbatim, at the first legal() index after the prefix (past the group that
        closes any tool_use the ack carried), or None (nothing to do / refused).

        The groups are the RAW pages of this very request, by identity: nothing is
        composed, copied or rewritten (never synthesise). `current_messages` (the
        curation key) is never touched; `base` is not mutated."""
        with self.lock:
            pins = {g: dict(p) for g, p in (self.state.get("pins") or {}).items()}
            extras = self._extra_groups(d)                # stage 3: priority kept + mapped-in
        if (not pins and not extras) or not d.keys:
            return None
        raw, n_raw, n_cur = d.messages, len(d.messages), len(current_messages)
        shared = 0
        while (shared < min(n_raw, n_cur)
               and current_messages[n_cur - 1 - shared] is raw[n_raw - 1 - shared]):
            shared += 1
        evicted = n_raw - shared                  # raw[:evicted] is behind the prefix (not on the wire)
        if evicted <= 0 or shared == 0:
            return None                           # no prefix: pinned groups are resident in place
        pos = {k: i for i, k in enumerate(d.keys)}
        closed = {s: e for (s, e) in segment(raw)}
        chosen, skipped = [], []
        labels = {}
        for gid, p in list(pins.items()) + [(g, {"keys": ks}) for (g, ks, _lbl) in extras]:
            if gid in labels:
                continue
            labels[gid] = "pin" if gid in pins else next(lbl for (g, _k, lbl) in extras if g == gid)
            keys = p.get("keys") or []
            s = pos.get(gid)
            if s is None or [pos.get(k) for k in keys] != list(range(s, s + len(keys))):
                continue                          # not in this request's history (another stream)
            e = s + len(keys)
            if e > evicted:
                if s < evicted:
                    skipped.append((gid, "straddles the cut: its head is behind the prefix, its tail resident"))
                continue                          # resident: on the wire because Claude Code sent it
            if closed.get(s) != e or not is_closed(raw, s, e):
                skipped.append((gid, "no longer a closed group in this history"))
                continue
            chosen.append((s, e, gid))
        for gid, why in skipped:
            self._log("info", f"[TAGS] pin {gid} not re-inserted: {why}")
        if not chosen:
            return None
        chosen.sort()
        tail_ids = {id(m) for m in raw[evicted:]}
        k0 = next((k for k, m in enumerate(base) if id(m) in tail_ids), None)
        if k0 is None:
            return None
        at = next((i for i in range(max(k0, 1), len(base)) if self._legal_at(base, i)), None)
        if at is None:
            # Inside an unbroken tool run (the ack carried tool_use and no plain user turn
            # has followed yet): there is no legal place, so the pin rides from the first
            # request that has one. Logged, not alarmed: nothing is wrong.
            self._log("info", f"[TAGS] {len(chosen)} pinned group(s) wait for a legal insertion point")
            return None
        insert = [raw[i] for (s, e, _g) in chosen for i in range(s, e)]
        wire = list(base[:at]) + insert + list(base[at:])
        why = None
        uses = [b.get("id") for m in wire for b in _blocks(m) if b.get("type") == "tool_use"]
        if len(validate(wire)) != len(wire) or not pairs_adjacent(wire):
            why = "orphaned tool_result"
        elif not alternates(wire):
            why = "roles would not alternate"
        elif wire[-1] is not current_messages[-1]:
            why = "the final turn would change"
        elif len(uses) != len(set(uses)):
            why = "a tool_use id would appear twice"
        if why:
            self._alarm(f"tags: overlay refused: pin re-insertion: {why}", kind="tags-overlay",
                        owner=d.owner, pins=len(chosen))
            return None
        self._note_reinserted(d, base, [c for c in chosen if labels.get(c[2]) == "pin"], at, raw)
        self._note_extras(d, [(s, e, g, labels.get(g)) for (s, e, g) in chosen if labels.get(g) != "pin"], at)
        self._log("info", f"[TAGS] overlay: re-inserted {len(chosen)} group(s) "
                          f"({len(insert)} pages) after the ack at wire index {at} (wire-only)")
        return wire

    def _note_reinserted(self, d, base, chosen, at, raw):
        """Once per pin per curated prefix: one `tag` row (landed after-ack) and, the
        first time, the pointer where curation archived the group (bindings[key].pointer
        resolves via bin/ferry-fetch to the same content)."""
        try:
            c0 = base[0].get("content") if base and isinstance(base[0], dict) else None
            prefix_id = hashlib.sha256(json.dumps(c0, ensure_ascii=False, sort_keys=True)
                                       .encode("utf-8")).hexdigest()[:16]
            summary = c0 if isinstance(c0, str) else ""
        except Exception:
            prefix_id, summary = None, ""
        with self.lock:
            pins = self.state.get("pins") or {}
            bindings = self.state.setdefault("bindings", {})
            changed = False
            for (s, e, gid) in chosen:
                p = pins.get(gid)
                if p is None or p.get("prefix_seen") == prefix_id:
                    continue
                p["prefix_seen"] = prefix_id
                changed = True
                if not p.get("pointer"):
                    ptrs = self._find_pointers(summary, raw[s:e])
                    if ptrs:
                        for k, ptr in zip(p["keys"], ptrs):
                            bindings.setdefault(k, {"tags": ["pinned"], "pointer": None, "tokens_est": None,
                                                    "private": False, "pin_reason": None})["pointer"] = ptr
                        f0, l0 = ptrs[0].split("#L")
                        l1 = ptrs[-1].split("#L")[1]
                        p["pointer"] = f"{f0}#L{l0}" + (f"-L{l1}" if l1 != l0 else "")
                self.tag(d.session, op="pin-reinsert", owner=d.owner, applied_ts=d.ts,
                         applied_at_ord=d.n, provenance="auto",
                         outcome=f"applied pinned group={gid} pages={e - s} est={p.get('tokens_est')} "
                                 f"landed=after-ack wire_index={at} pointer={p.get('pointer')}")
            if changed:
                self._dirty = True
                self.persist(force=True)

    @staticmethod
    def _canon(rec):
        return json.dumps({"role": rec.get("role"), "content": rec.get("content")}, sort_keys=True,
                          ensure_ascii=False)

    def _pointer_index(self, summary):
        """ONE index per prefix (review F3): the archive lines the prefix's slugs name,
        each named file read once, line by line, only the named lines parsed.
        -> {"by": {canon(role, content): [(file, n), ...] in slug order},
            "at": {(file, n): canon}}. Cached by the prefix text itself (identity
        first, then equality: no hash per lookup); the archive is append-only, so a
        line a prefix names never changes under it."""
        cached = getattr(self, "_ptr_index", None)
        if cached is not None and (cached[0] is summary or cached[0] == summary):
            return cached[1]
        key = summary
        named, order = {}, []
        for line in (summary or "").splitlines():
            m = SLUG_PTR_RE.search(line)
            if not m:
                continue
            fname = m.group("file")
            first = int(m.group("first"))
            last = int(m.group("last") or first)
            seen = named.setdefault(fname, set())
            for n in range(first, last + 1):
                if n not in seen:
                    seen.add(n)
                    order.append((fname, n))
        at = {}
        for fname, ns in named.items():
            lo, top = min(ns), max(ns)
            try:
                with open(os.path.join(self.archive_dir, fname), "rb") as f:
                    # Line n = the n-th b"\n"-terminated record (json.dumps escapes every
                    # control character, so this is the writer's own line count). The lines
                    # before the first named one are COUNTED in bulk, never split or decoded:
                    # the old day's 20 MB costs a memchr, not a parse.
                    n, buf, done = 1, b"", False
                    while not done:
                        chunk = f.read(1 << 20)
                        if not chunk:
                            done = True
                        else:
                            buf += chunk
                            if n < lo:
                                c = buf.count(b"\n")
                                if n + c < lo:
                                    n += c
                                    buf = buf[buf.rfind(b"\n") + 1:] if c else buf
                                    continue
                        lines = buf.split(b"\n")
                        buf = b"" if done else lines.pop()
                        for ln in lines:
                            if n in ns and ln:
                                try:
                                    at[(fname, n)] = self._canon(json.loads(ln.decode("utf-8")))
                                except (ValueError, AttributeError, UnicodeDecodeError):
                                    pass
                            n += 1
                            if n > top:
                                done = True
                                break
            except OSError:
                pass
        by = {}
        for fn in order:
            c = at.get(fn)
            if c is not None:
                by.setdefault(c, []).append(fn)
        idx = {"by": by, "at": at}
        self._ptr_index = (key, idx)
        return idx

    def _find_pointers(self, summary, pages):
        """-> ['archive_X.jsonl#Ln', ...] one per page, or None: the archive lines the
        prefix's slugs point at whose {role, content} equal the pages, consecutively
        (the first such run in slug order). Read-only over the archive; O(pages) per
        call against the prefix's one index (_pointer_index)."""
        if not summary or not pages:
            return None
        idx = self._pointer_index(summary)
        if not idx["at"]:
            return None
        want = [self._canon(p) for p in pages]
        at = idx["at"]
        for (fname, n) in idx["by"].get(want[0], ()):
            if all(at.get((fname, n + j)) == want[j] for j in range(1, len(want))):
                return [f"{fname}#L{n + j}" for j in range(len(want))]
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
        # Precedence (§3.5): `pinned` beats `discard`. A pinned group never leaves the wire.
        pinned_keys = self._pinned_keys() | self._member_keys()   # a member is a member (§3.5)
        if pinned_keys:
            removed = [m for m in removed
                       if not any(k in pinned_keys for k in (d.keys or [])[m["start"]:m["end"]])]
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

    # -- H1b: the spool (design §3.7, §4; card T22) ---------------------------------
    def consume(self, d, payload=None):
        """The locked WRITE step beside H1, after `disabled` is known: rename the spool
        to `.consuming`, apply each op_id once, persist the sidecar, append the receipts,
        THEN remove `.consuming`, all under the sidecar lock (and, on POSIX, the spool's
        flock). A CLI append after the rename goes into a new spool (review M2).
        Never inside classify().

        Only a live FULL request of a main owner (no agent id) consumes: a probe, a
        SHORT request or a subagent's stream leaves every op queued for main's next
        full-history request (§3.7's guard; there is no --owner in 2a). Under the kill
        switch or `disabled` the decision is null and this is never called: the spool
        is not read (T30). Never raises; -> the number of ops decided, or None."""
        if d is None or not d.live or d.shape != "FULL" or d.agent:
            return None
        try:
            out = self._consume(d, payload)
        except Exception as e:
            self._log("error", f"[TAGS] spool consume failed: {type(e).__name__}: {e}")
            self._row("error", f"tags: spool consume failed: {type(e).__name__}", session=d.session)
            out = None
        self._note_view(d)
        self.check_starvation(payload, "pin time (consume step)")
        return out

    def _note_view(self, d):
        """The VIEW (review M4): the page keys of the last live FULL main request, the
        history `--ord` counts in. The CLI reads it at queue time and stamps an --ord op
        with the history count and the page keys at its start and end; the consume step
        refuses to apply the op to a history that no longer carries those pages
        (failed:history-changed). Persisted when it changes, so the CLI reads the
        history the mind was just shown, not one up to flush_seconds old. Never raises."""
        try:
            with self.lock:
                v = self.state.get("view") or {}
                if v.get("n") == d.n and v.get("keys") == d.keys:
                    return
                self.state["view"] = {"owner": d.owner, "n": d.n, "keys": list(d.keys or []), "ts": d.ts}
                self._dirty = True
                self.persist(force=True)
        except Exception as e:
            self._log("error", f"[TAGS] view not recorded: {type(e).__name__}: {e}")

    def _untrusted(self, st):
        """-> why the spool must not be read, or None. Not a regular file (a symlink, a
        FIFO, a directory: review S2), wrong owner or any group/other bit: the spool is
        ignored WHOLE (never partially read) and alarmed (§3.7)."""
        if not stat.S_ISREG(st.st_mode):
            return f"not a regular file (mode {oct(stat.S_IFMT(st.st_mode))})"
        if os.name == "nt":
            return None
        getuid = getattr(os, "getuid", None)
        if getuid is not None and st.st_uid != getuid():
            return f"owner uid {st.st_uid} is not this proxy's uid {getuid()}"
        if st.st_mode & 0o077:
            return f"mode {oct(st.st_mode & 0o777)} is not 0600"
        return None

    def _load_terminal(self):
        """op ids whose receipt is terminal and left no trace in the sidecar (refused,
        failed): a replayed spool line for one of them is a no-op, like applied_ops."""
        out = set()
        try:
            with open(self.receipts_path, encoding="utf-8") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(r, dict) and str(r.get("outcome", "")).startswith(("refused", "failed")):
                        out.add(r.get("op_id"))
        except OSError:
            pass
        return out

    def _untrusted_alarm(self, why, path):
        if time.monotonic() - self._untrusted_at >= self.alarm_rearm or not self._untrusted_at:
            self._alarm(SPOOL_UNTRUSTED, kind="tags-spool", spool=path, reason=why,
                        step="the spool is ignored whole: chmod 600 it as the mind's user, or remove it")
            self._untrusted_at = time.monotonic()

    def _consume(self, d, payload):
        """Consume by RENAME (review M2). Under the sidecar lock the spool is renamed to
        `tags.ops.jsonl.consuming` and only that file is read and decided; a CLI append
        after the rename creates a NEW spool, consumed at the next request. v1 read the
        spool and then `ftruncate`d it: on Windows there is no flock, and a CLI append
        that landed between the consumer's last read and the truncate was cut away (no
        receipt, not in the spool: status 2, unknown op). On POSIX the flock is kept:
        the consumer takes it on the spool before renaming, so a CLI mid-append finishes
        first, and the CLI re-checks after its own flock that the path is still the
        file it opened (else it reopens: the rename happened while it waited).

        Durability order unchanged: persist the sidecar and append the receipts FIRST,
        then remove `.consuming`. A kill before the removal leaves `.consuming`; the next
        consume decides it first (applied_ops / the terminal receipts make each a no-op)."""
        consuming = self.spool_path + ".consuming"
        self._stage3_pre(d, payload)                      # auto-tag open sets; ops held for a curation
        with self.lock:
            if os.path.lexists(consuming):                # a previous consume did not finish
                return self._consume_path(d, payload, consuming)
            if not os.path.lexists(self.spool_path):
                return 0
            if _fcntl is not None:
                try:
                    fd = os.open(self.spool_path, os.O_RDWR | _O_SAFE)
                except OSError as e:
                    if os.path.islink(self.spool_path):   # O_NOFOLLOW refused a symlink (ELOOP)
                        self._untrusted_alarm("a symlink, not a regular file", self.spool_path)
                    else:
                        self._log("error", f"[TAGS] spool not openable: {e}")
                    return None
                try:
                    why = self._untrusted(os.fstat(fd))
                    if why:
                        self._untrusted_alarm(why, self.spool_path)
                        return None
                    _flock(fd, True)                      # a CLI mid-append finishes first
                    os.replace(self.spool_path, consuming)
                    return self._consume_fd(d, payload, fd, consuming)
                finally:
                    _flock(fd, False)
                    os.close(fd)
            try:                                          # no flock (Windows): the rename IS the cut
                why = self._untrusted(os.lstat(self.spool_path))
                if why:
                    self._untrusted_alarm(why, self.spool_path)
                    return None
                os.replace(self.spool_path, consuming)
            except OSError as e:
                # Windows refuses to rename a file another process holds open (a CLI
                # mid-append): nothing was read, the ops stay queued for the next request.
                self._log("info", f"[TAGS] spool busy, left queued: {e}")
                return None
            return self._consume_path(d, payload, consuming)

    def _consume_path(self, d, payload, path):
        try:
            fd = os.open(path, os.O_RDONLY | _O_SAFE)
        except OSError as e:
            if os.path.islink(path):
                self._untrusted_alarm("a symlink, not a regular file", path)
            else:
                self._log("error", f"[TAGS] spool not openable: {e}")
            return None
        try:
            why = self._untrusted(os.fstat(fd))
            if why:
                self._untrusted_alarm(why, path)
                return None
            return self._consume_fd(d, payload, fd, path)
        finally:
            os.close(fd)

    def _consume_fd(self, d, payload, fd, consuming):
        """Read the renamed spool from `fd`, decide each op once, persist, receipts,
        THEN remove `consuming`. Caller holds the lock."""
        chunks = []
        while True:
            b = os.read(fd, 65536)
            if not b:
                break
            chunks.append(b)
        data = b"".join(chunks)
        if not data.strip():
            os.unlink(consuming)
            return 0
        ops, rejected = [], []
        for ln in data.split(b"\n"):
            if not ln.strip():
                continue
            try:
                op = json.loads(ln.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                op = None
            if not isinstance(op, dict) or not isinstance(op.get("op_id"), str):
                rejected.append(ln)
                continue
            ops.append(op)
        # Lines that are not ops are MOVED to tags.ops.rejected (0600, verbatim), never
        # cut away with the spool (review S2): before any op is applied, so a failure
        # here leaves `.consuming` whole and nothing decided.
        if rejected and not self._reject_lines(rejected, d):
            return None
        if self._terminal is None:
            self._terminal = self._load_terminal()
        snapshot = json.dumps(self.state)
        applied_ops = self.state.setdefault("applied_ops", [])
        done = set(applied_ops)
        results, changed = [], False
        held_ids = {h.get("op_id") for h in (self.state.get("held_ops") or [])}
        for op in ops:
            oid = op["op_id"]
            if oid in done or oid in self._terminal:
                continue                                  # a replayed line: a no-op (§3.7 order)
            if oid in held_ids:
                continue                                  # already held for a curation (a replay)
            done.add(oid)
            r = self._apply_op(d, op, payload)
            results.append(r)
            if r["outcome"] == "applied":
                applied_ops.append(oid)
                self._receipt(**{k: v for k, v in r.items() if k not in ("id", "ts")})
                r["id"] = self.state["receipts"][-1]["id"]
                changed = True
            elif r["outcome"] == "queued":                # held for a live curation (§8): kept in the sidecar
                held = self.state.setdefault("held_ops", [])
                held.append(op)
                del held[:-HELD_OPS_MAX]
                changed = True
        del applied_ops[:-APPLIED_OPS_MAX]
        # A refusal or a failure writes NOTHING to tags.json (refused before any
        # write, §6.4): its record is the receipts line and the tag row.
        if changed:
            self._quota()
            if not self.persist(force=True):
                self.state = json.loads(snapshot)         # nothing applied; `.consuming` stays
                return None
        written = self._append_receipts(results)
        for r in results:
            if r["outcome"] != "applied" and not written:
                continue                                  # not decided for the record: re-decided next time
            if r["outcome"] not in ("applied", "queued"):
                self._terminal.add(r["op_id"])
            self.tag(d.session, op=r["op"], op_id=r["op_id"], owner=d.owner,
                     applied_ts=r.get("applied_ts"), applied_at_ord=r.get("applied_at_ord"),
                     withheld_est=r.get("withheld_est"), mapped_in_est=r.get("mapped_in_est"),
                     outcome=self._outcome_note(r), provenance=r["provenance"])
        if not written:
            # Review S3: a refusal or a failure lives ONLY in the receipts file (it writes
            # nothing to tags.json). With that file unwritable, removing the spool would
            # lose the decision: `status` answered 2 (unknown op) for a refused pin. So the
            # ops stay (`.consuming`, read by `status` as queued: exit 1) and are decided
            # again at the next request; the applied ones are no-ops then (applied_ops)
            # and their receipts are in the sidecar's ring, which `status` also reads.
            return None
        os.unlink(consuming)                              # ONLY after persist + receipts
        if results:
            self._log("info", f"[TAGS] spool: {len(results)} op(s) decided: "
                              + ", ".join(f"{r['op_id']}={r['outcome']}" for r in results))
        return len(results)

    def _reject_lines(self, lines, d):
        """Append unparseable spool lines to tags.ops.rejected (0600, O_APPEND, never
        through a symlink, fsync). -> True when they are durable. Caller holds the lock."""
        path = os.path.join(self.data_dir, REJECTED_NAME)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise OSError(f"{path} is not a regular file")
                os.write(fd, b"".join(ln + b"\n" for ln in lines))
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError as e:
            self._log("error", f"[TAGS] rejected spool lines not written: {e}")
            self._alarm("tags: rejected spool lines not written", kind="tags-spool", reason=str(e),
                        step="the spool stays as it is (tags.ops.jsonl.consuming); fix the data dir")
            return False
        self._log("error", f"[TAGS] spool: {len(lines)} line(s) that are not ops moved to {path}")
        self._row("error", f"tags: {len(lines)} spool line(s) are not ops; moved to {REJECTED_NAME}",
                  session=d.session)
        return True

    @staticmethod
    def _outcome_note(r):
        bits = [r["outcome"]]
        for k in ("tag", "set", "target", "groups", "n", "tokens_est", "pinned_est", "pin_budget",
                  "restore_headroom_est", "would_not_fit", "pinned_left_resident", "skipped", "note",
                  "by", "agreed", "via", "why"):
            v = r.get(k)
            if v is not None and v != []:
                bits.append(f"{k}={v}")
        return " ".join(str(b) for b in bits)

    def _append_receipts(self, results):
        """tags.receipts.jsonl: 0600, append, fsync. Never raises (a failure is logged
        and alarmed; the applied ones are also in the sidecar's receipt ring)."""
        if not results:
            return True
        try:
            fd = os.open(self.receipts_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, b"".join((json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
                                      for r in results))
                os.fsync(fd)
            finally:
                os.close(fd)
            return True
        except OSError as e:
            self._log("error", f"[TAGS] receipts not written: {e}")
            if time.monotonic() - self._receipts_alarm_at >= self.alarm_rearm or not self._receipts_alarm_at:
                self._alarm("tags: receipts not written", kind="tags-receipts", reason=str(e),
                            step="the ops stay queued and are decided again at each request until "
                                 "tags.receipts.jsonl is writable")
                self._receipts_alarm_at = time.monotonic()
            return False

    # -- ops ------------------------------------------------------------------------
    @staticmethod
    def _target_str(sel):
        """The receipt's target, never the --grep text itself (no content: §5)."""
        sel = sel or {}
        if "ord" in sel:
            return f"ords:{sel['ord']}"
        if "grep" in sel:
            return f"grep:{len(str(sel['grep']))} chars"
        if "last" in sel:
            return f"last:{sel['last']}"
        for k in ("line", "set", "from_find"):
            if k in sel:
                return f"{k}:{sel[k]}"
        return "none"

    def _select(self, d, sel):
        """-> (indices into the raw history, None) or (None, why). Resolved by the proxy
        against the RAW history of the consuming request (§3.7). --ord is the 1-based
        position in that history (2a has no element table; see the stage notes)."""
        raw = d.messages or []
        n = len(raw)
        if not isinstance(sel, dict) or len(sel) != 1:
            return None, "malformed-selector"
        if "ord" in sel:
            m = re.fullmatch(r"([1-9][0-9]*)(?:-([1-9][0-9]*))?", str(sel["ord"]))
            if not m:
                return None, "malformed-selector"
            a = int(m.group(1))
            b = int(m.group(2) or a)
            if b < a:
                return None, "malformed-selector"
            if b > n:
                return None, f"no-such-ord (this history has {n} pages)"
            return list(range(a - 1, b)), None
        if "grep" in sel:
            text = sel["grep"]
            if not isinstance(text, str) or not text:
                return None, "malformed-selector"
            groups = segment(raw)
            skip = set()
            if groups:
                skip.update(range(groups[-1][0], groups[-1][1]))        # the trailing group: the event
                for (s, e) in groups:
                    if _issues_ferry_tag(raw, s, e):
                        skip.update(range(s, e))
            hits = [i for i in range(n) if i not in skip and text in _search_text(raw[i])]
            return (hits, None) if hits else (None, "no-match")
        if "last" in sel:
            return self._select_last(d, sel)
        if "set" in sel:
            return self._select_set(d, sel["set"])
        for k in ("line", "from_find"):
            if k in sel:
                return None, f"unsupported-selector:{k}"
        return None, "malformed-selector"

    @staticmethod
    def _whole_groups(raw, idxs):
        """The CLOSED history groups holding `idxs` (the unit is the group: §6.4)."""
        groups = segment(raw)
        if not groups:
            return None, "no-group"
        hit = [(s, e) for (s, e) in groups[:-1] if any(s <= i < e for i in idxs)]
        if not hit:
            if any(i >= groups[-1][0] for i in idxs):
                return None, "open-group (the trailing group closes first)"
            return None, "no-group"
        for (s, e) in hit:
            if not is_closed(raw, s, e):
                return None, f"not-closed-group:{s + 1}-{e}"
        return hit, None

    def _apply_op(self, d, op, payload):
        """Decide ONE op. Caller holds the lock. -> a receipt dict. Provenance is
        DECLARED, never verified (§5, T38): who the CLI was told proposed / agreed."""
        oid, verb = op.get("op_id"), op.get("op")
        self._cur_op = op
        who = op.get("proposed_by") or None
        via = op.get("via") or "cli"
        agreed_with = op.get("agreed_with") or None
        # Provenance is one TOKEN per field (review S4): `--proposed-by "lupo
        # agreed=verified:human:lupo"` wrote a forged `verified:` field into the receipt
        # note and the tag row. A value with a space, an '=' or anything outside the tag
        # alphabet is refused whole, before any field built from it is recorded.
        bad = [k for k, v in (("proposed_by", who), ("agreed_with", agreed_with), ("via", via))
               if v is not None and not (isinstance(v, str) and TAG_NAME_RE.match(v))]
        if bad:
            return {"ts": _now(), "op_id": oid, "op": verb if isinstance(verb, str) else None,
                    "by": "declared:mind", "agreed": None, "via": None, "provenance": "declared:invalid",
                    "owner": d.owner, "target": self._target_str(op.get("selector")),
                    "outcome": f"failed:bad-provenance ({', '.join(bad)}: one token of [A-Za-z0-9:._@+-], "
                               f"no spaces, no '=')"}
        r = {"ts": _now(), "op_id": oid, "op": verb, "tag": op.get("tag"),
             "by": f"declared:human:{who}" if who and who != "mind" else "declared:mind",
             "agreed": f"declared:{via}:{agreed_with}" if agreed_with else None, "via": via,
             "provenance": f"declared:{via}:{who or 'mind'}", "owner": d.owner,
             "target": self._target_str(op.get("selector"))}
        if verb not in OP_VERBS:
            r["outcome"] = f"failed:unknown-op ({verb!r}; this stage knows {', '.join(OP_VERBS)})"
            return r
        self._frame_now = frame_est(payload)
        if verb in SET_MOVE_VERBS and self._busy():
            # A curation thread is alive (§4 H8, §8; card T18): the op waits in the
            # sidecar (held_ops) and is decided at the first request after it ends.
            r.update(outcome="queued", note="curation in flight: applied after it ends")
            return r
        if verb in ("set-open", "set-close", "ka-thunk", "re-thunk"):
            return self._set_verb(d, r, op, payload)
        tag = op.get("tag")
        if verb in ("add", "rm"):
            if not isinstance(tag, str) or not TAG_NAME_RE.match(tag):
                r["outcome"] = "failed:bad-tag-name"
                return r
            if tag == "pinned":                            # a pin is a tag + a cap: one code path
                verb = "pin" if verb == "add" else "unpin"
            elif tag == "private":
                r["outcome"] = "failed:private-not-in-this-stage (stage 2b)"
                return r
        why = self._history_changed(d, op)
        if why:
            r["outcome"] = f"failed:history-changed ({why})"
            return r
        idxs, why = self._select(d, op.get("selector"))
        if why:
            r["outcome"] = f"failed:{why}"
            return r
        groups, why = self._whole_groups(d.messages, idxs)
        if why:
            r["outcome"] = f"failed:{why}"
            return r
        r["fp"] = self._fingerprint(d, groups)
        if len(groups) > FP_MAX:
            r["fp_more"] = len(groups) - FP_MAX
        if verb == "yeet":
            return self._op_yeet(d, r, groups, op, payload)
        if verb in ("add", "rm") and tag not in RESERVED_TAGS:
            return self._op_set_member(d, r, groups, tag, verb, payload)
        if verb in ("add", "rm") and tag == "priority":
            return self._op_priority(d, r, groups, verb)
        handler = getattr(self, f"_op_{verb}", None)
        if handler is None:
            r["outcome"] = f"failed:unknown-op ({verb!r})"
            return r
        return handler(d, r, groups, tag)

    @staticmethod
    def _history_changed(d, op):
        """-> why an --ord op must not be applied to this history, or None (review M4).
        `--ord` is a position, and a position names a page only in the history it was
        counted in: after a /compact rewrite (or on whatever request happens to consume)
        `--ord 1-2` named the summary and "ok", not the diary read the mind meant. The
        CLI stamps the op with `expect` = the recorded view's page count and the page
        keys at its start and end; this history must still be at least that long and
        carry those keys at those positions. An --ord op with no stamp is never
        applied (it could not have been checked)."""
        sel = op.get("selector") or {}
        if "last" in sel:
            return Tags._last_changed(d, op)
        if "ord" not in sel:
            return None
        ex = op.get("expect")
        if not isinstance(ex, dict) or not isinstance(ex.get("n"), int) or not ex.get("key"):
            return "unverified: the op carries no history stamp (queue it with ferry_tag.py after a full-history request)"
        m = re.fullmatch(r"([1-9][0-9]*)(?:-([1-9][0-9]*))?", str(sel["ord"]))
        if not m:
            return None                                   # malformed: _select fails it
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        keys = d.keys or []
        if len(keys) < ex["n"] or b > len(keys):
            return f"history has {len(keys)} pages, the op was counted in {ex['n']}"
        if keys[a - 1] != ex["key"]:
            return f"ord {a} is page {keys[a - 1]}, the op was counted on {ex['key']}"
        if ex.get("end_key") and keys[b - 1] != ex["end_key"]:
            return f"ord {b} is page {keys[b - 1]}, the op was counted on {ex['end_key']}"
        return None

    @staticmethod
    def _fingerprint(d, groups):
        """Per-group fingerprint for the receipt (review M4): the page key at the group's
        start, its first role, page count and chars. No content: enough for the mind (or
        a reviewer) to see WHICH pages an op landed on."""
        raw = d.messages
        return [{"key": d.keys[s], "role": raw[s].get("role"), "pages": e - s,
                 "chars": sum(page_chars(raw[i]) for i in range(s, e))} for (s, e) in groups[:FP_MAX]]

    def _binding(self, key):
        return self.state.setdefault("bindings", {}).setdefault(
            key, {"tags": [], "pointer": None, "tokens_est": None, "private": False, "pin_reason": None})

    def _op_add(self, d, r, groups, tag):
        n = 0
        for (s, e) in groups:
            for k in d.keys[s:e]:
                b = self._binding(k)
                if tag not in b["tags"]:
                    b["tags"].append(tag)
                    n += 1
        r.update(outcome="applied", groups=len(groups), n=n, applied_ts=d.ts, applied_at_ord=d.n)
        return r

    def _op_rm(self, d, r, groups, tag):
        n = 0
        bindings = self.state.setdefault("bindings", {})
        for (s, e) in groups:
            for k in d.keys[s:e]:
                b = bindings.get(k)
                if b and tag in b.get("tags", []):
                    b["tags"].remove(tag)
                    n += 1
                    if not b["tags"] and not b.get("pin"):
                        del bindings[k]
        r.update(outcome="applied", groups=len(groups), n=n, applied_ts=d.ts, applied_at_ord=d.n)
        return r

    # -- pin + quota (design §6.4; card T12, T13) -----------------------------------------
    def _op_pin(self, d, r, groups, tag=None):
        """Tag `pinned` on whole closed groups under the cap. REFUSED BEFORE ANY WRITE
        when pinned_est + new_est > budget: nothing in the sidecar changes, the receipt
        and the tag row say refused:budget, and an alarm row is written."""
        pins = self.state.setdefault("pins", {})
        raw = d.messages
        new = [(s, e) for (s, e) in groups if d.keys[s] not in pins]
        est = {(s, e): sum(page_chars(raw[i]) for i in range(s, e)) // 4 for (s, e) in new}
        new_est = sum(est.values())
        pinned_est = self._pinned_est()
        r.update(groups=len(new), n=sum(e - s for (s, e) in new), tokens_est=new_est,
                 pinned_est=pinned_est, pin_budget=self.pin_budget)
        if new and (self.pin_budget is None or pinned_est + new_est > self.pin_budget):
            r["outcome"] = "refused:budget"
            r["why"] = (f"pinned {pinned_est} + new {new_est} > cap {self.pin_budget} est "
                        f"({self.pin_set_by})")
            self._alarm("tags: pin refused: budget", kind="tags-pin-budget", op_id=r["op_id"],
                        pinned_est=pinned_est, new_est=new_est, pin_budget=self.pin_budget,
                        step="unpin something (ferry_tag.py ls; ferry_tag.py unpin --ord A-B) or pin less")
            return r
        for (s, e) in new:
            gid = d.keys[s]
            pins[gid] = {"keys": list(d.keys[s:e]), "chars": sum(page_chars(raw[i]) for i in range(s, e)),
                         "tokens_est": est[(s, e)], "pointer": None, "op_id": r["op_id"], "pinned_ts": d.ts,
                         "by": r["by"], "agreed": r["agreed"], "via": r["via"], "pin_reason": None,
                         "tool_use_ids": [b.get("id") for i in range(s, e) for b in _blocks(raw[i])
                                          if b.get("type") == "tool_use"]}
            for i in range(s, e):
                b = self._binding(d.keys[i])
                if "pinned" not in b["tags"]:
                    b["tags"].append("pinned")
                b["pin"] = gid
                b["tokens_est"] = page_chars(raw[i]) // 4
        r.update(outcome="applied", pinned_est=self._pinned_est(), already=len(groups) - len(new),
                 applied_ts=d.ts, applied_at_ord=d.n, landed="in-place",
                 # every thunked set whose whole restore would no longer fit (§6.4)
                 would_not_fit=self._would_not_fit(payload_frame=self._frame_now, exclude=None, spend=0))
        return r

    def _op_unpin(self, d, r, groups, tag=None):
        pins = self.state.setdefault("pins", {})
        bindings = self.state.setdefault("bindings", {})
        gone = 0
        for (s, e) in groups:
            gid = d.keys[s]
            p = pins.pop(gid, None)
            if p is None:
                continue
            gone += 1
            for k in p.get("keys", []):
                b = bindings.get(k)
                if not b:
                    continue
                if "pinned" in b.get("tags", []):
                    b["tags"].remove("pinned")
                b.pop("pin", None)
                if not b["tags"]:
                    del bindings[k]
        r.update(outcome="applied", groups=gone, pinned_est=self._pinned_est(), pin_budget=self.pin_budget,
                 applied_ts=d.ts, applied_at_ord=d.n)
        return r

    def suspend_alarms(self, d):
        """Under the kill switch (review S1). The decision is null, so no pin rides the
        wire and curation plans without them: a pin-starvation alarm no longer describes
        this proxy, and its remedy (unpin) cannot run (the op stays queued until the
        switch lifts). Left as it was it kept the canary at exit 1 with nothing anyone
        could do. It is RE-LABELLED `pin-starvation-suspended` ("suspended: kill switch",
        the numbers kept; the canary does not fail on it) and restored by
        check_starvation at the first live request after the switch lifts if the
        condition still holds, cleared if it does not. Never raises."""
        try:
            if d is None or d.live or d.reason != "off:kill-switch":
                return False
            if self._alarm_kind() != STARVATION_KIND:
                return False
            self._alarm(f"{STARVATION_ALARM} (suspended: kill switch)", kind=STARVATION_SUSPENDED,
                        suspended="kill switch", switch_path=self.kill_switch, **self._starve_detail,
                        step="nothing to do while the kill switch is on; re-checked at the first request "
                             "after it is removed")
            return True
        except Exception as e:
            self._log("error", f"[TAGS] starvation suspend failed: {type(e).__name__}: {e}")
            return False

    def curation_pins(self, d, current_messages, wire, count_chars):
        """-> the overlay curation must plan with (design §3.9), or None (nothing to say).
          idx          indices into `current_messages` (what curation cuts) of pages that
                       ride the wire after this curation whichever side of the cut they
                       fall: pins, retained priority groups, mapped-in members;
          extra_chars  those pages on the WIRE but not in `current_messages` (re-inserted
                       after the ack): unevictable, and in the usage total;
          hidden_idx   pages of `current_messages` the wire does not carry (withheld set
                       members, removed discard instances): they cost nothing;
          mapped_in    [(label, chars)] the mapped-in groups, oldest first (released first);
          pointer_of   {id(page): pointer | ("discard", kind, key, chars)}: page-key dedupe
                       for the archive (T18) and the discard kinds curation must skip (T34b);
          pending_slugs the set lines ka-thunk / yeet left for the index.
        By identity: nothing is copied. Never raises. (Kept under its 2a name: the 2a
        suites plant on this call site.)"""
        try:
            if not d.live or not d.keys or not d.messages:
                return None
            raw = d.messages
            with self.lock:
                keys = set(self._pinned_keys())
                pos = self._pos(d)
                prio = self.state.get("priority") or {}
                for gid in self._priority_kept(d, pos):
                    keys.update(prio[gid]["keys"])
                mapped, ptr_of_key = [], {}
                for name, st in (self.state.get("sets") or {}).items():
                    for gid, g in (st.get("groups") or {}).items():
                        if g.get("mapped_in"):
                            keys.update(g["keys"])
                            loc = self._locate(pos, g["keys"])
                            if loc:
                                mapped.append((loc[0], f"{name}|{gid}", loc))
                        for k, ptr in zip(g.get("keys") or [], g.get("pointers") or []):
                            if ptr:
                                ptr_of_key[k] = ptr
                pending = list(self.state.get("pending_slugs") or [])
            ids = {id(raw[i]) for i, k in enumerate(d.keys) if k in keys}
            idx = [i for i, m in enumerate(current_messages) if id(m) in ids]
            on_cur = {id(current_messages[i]) for i in idx}
            wl = wire if wire is not None else current_messages
            extra = [m for m in wl if id(m) in ids and id(m) not in on_cur]
            extra_ids = {id(m) for m in extra}
            hidden_idx = []
            if wire is not None and wire is not current_messages:
                wire_ids = {id(m) for m in wire}
                hidden_idx = [i for i, m in enumerate(current_messages) if id(m) not in wire_ids]
            mapped.sort()
            mapped_in = [(lbl, count_chars([raw[i] for i in range(*loc)])) for (_s, lbl, loc) in mapped
                         if id(raw[loc[0]]) in extra_ids]
            pmap, kind_pages = {}, {}
            for i, k in enumerate(d.keys):
                if k in ptr_of_key:
                    pmap[id(raw[i])] = ptr_of_key[k]
            for m in d.matches or []:
                for i in range(m["start"], m["end"]):
                    pmap[id(raw[i])] = ("discard", m["kind"], m["key"], m["chars"])
                kind_pages[m["key"]] = raw[m["start"]:m["end"]]
            if not idx and not extra and not hidden_idx and not pmap and not pending:
                return None
            return {"idx": idx, "extra_chars": count_chars(extra) if extra else 0,
                    "pages": len(idx) + len(extra), "hidden_idx": hidden_idx, "mapped_in": mapped_in,
                    "pointer_of": pmap, "pending_slugs": pending, "_kind_pages": kind_pages,
                    "owner": d.owner, "session": d.session}
        except Exception as e:
            self._log("error", f"[TAGS] curation pins failed: {type(e).__name__}: {e}")
            return None

    def check_starvation(self, payload, where):
        """pinned_est + floor_est >= target - margin raises `pin_starvation` (§6.4, T13):
        at pin time (every consume step) and at every curation plan. floor_est is the
        frame (system + tools, chars/4). Re-raised at most once per alarm_rearm_seconds
        while it holds; cleared when it no longer does. Never raises. -> True if starved."""
        try:
            with self.lock:
                pinned = self._pinned_est()
            kind = self._alarm_kind()
            held = kind in (STARVATION_KIND, STARVATION_SUSPENDED)
            if not pinned or not self.target:
                if held:
                    self._clear_alarm()
                return False
            floor = frame_est(payload)
            line = self.target - self.margin
            if pinned + floor >= line:
                # A suspended alarm (the kill switch was on) is RESTORED here, at the first
                # live check after the switch lifts, if the condition still holds (review S1).
                if kind != STARVATION_KIND or time.monotonic() - self._starve_at >= self.alarm_rearm:
                    self._starve_detail = dict(pinned_est=pinned, floor_est=floor, target=self.target,
                                               margin=self.margin, pin_budget=self.pin_budget)
                    self._alarm(STARVATION_ALARM, kind=STARVATION_KIND, where=where, **self._starve_detail,
                                step="unpin (ferry_tag.py ls, then unpin) or raise target: with these pins "
                                     "curation cannot land below target")
                    self._starve_at = time.monotonic()
                return True
            if held:
                self._clear_alarm()
            return False
        except Exception as e:
            self._log("error", f"[TAGS] starvation check failed: {type(e).__name__}: {e}")
            return False

    # -- quota ------------------------------------------------------------------------
    def _pinned_est(self):
        return sum(int(p.get("tokens_est") or 0) for p in (self.state.get("pins") or {}).values())

    def _pinned_keys(self):
        return {k for p in (self.state.get("pins") or {}).values() for k in p.get("keys", [])}

    def _quota(self):
        q = self.state.setdefault("quota", {})
        q.update(pin_budget_tokens=self.pin_budget, pinned_est=self._pinned_est(), set_by=self.pin_set_by)

    # =====================================================================================
    # STAGE 3 (design §3.9, §6.1, §6.3, §6.5, §8; card T15-T19, T36, T37, U2, T34b)
    #
    # A named set (a tag = a set, D-15) is a list of CLOSED GROUPS, each recorded by its
    # page keys (content-derived, so a relaunch re-binds), its chars, and once archived
    # one pointer per page. Two flags say what the overlay does with it:
    #   hidden    ka-thunked / yeeted: withheld from the wire while it is in the raw tail
    #             (only once every page holds a pointer: ARCHIVE-FIRST);
    #   mapped_in re-thunked while behind the prefix: the RAW group re-inserted verbatim
    #             after the ack (never from the archive, never composed).
    # Per-member state (resident | withheld | archived | mapped-in, §3.4) is what the
    # last request's overlay did, recorded at H2. Ferry writes no model-side content:
    # every element of the wire is an element of the raw list; the synopsis is a page
    # the MIND wrote.
    # =====================================================================================
    _frame_now = 0
    _cur_op = None

    def _busy(self):
        try:
            return bool(self._curation_busy())
        except Exception:
            return False

    @staticmethod
    def _new_set(anon=False):
        return {"state": "closed", "anon": anon, "session": 1, "groups": {}, "members": {}, "pointers": [],
                "synopsis": [], "synopsis_session": None, "opened": None, "closed": None,
                "last_ka_thunk": None, "last_re_thunk": None, "restore_headroom_est": None,
                "open_from": None, "budget": None}

    @staticmethod
    def _set_counts(st):
        c = {"resident": 0, "withheld": 0, "archived": 0, "mapped-in": 0}
        for v in (st.get("members") or {}).values():
            c[v] = c.get(v, 0) + 1
        n = sum(c.values())
        return {"state": st.get("state"), "members": n, "groups": len(st.get("groups") or {}),
                "counts": c, "readout": f"{c.get('mapped-in', 0)} of {n} mapped in",
                "synopsis": len(st.get("synopsis") or []), "session": st.get("session")}

    def _member_keys(self):
        return {k for st in (self.state.get("sets") or {}).values()
                for g in (st.get("groups") or {}).values() for k in g.get("keys", [])}

    @staticmethod
    def _pos(d):
        return {k: i for i, k in enumerate(d.keys or [])}

    @staticmethod
    def _locate(pos, keys):
        """-> (start, end) of a recorded group in this request's raw history, or None."""
        if not keys:
            return None
        s = pos.get(keys[0])
        if s is None or [pos.get(k) for k in keys] != list(range(s, s + len(keys))):
            return None
        return s, s + len(keys)

    @staticmethod
    def _evicted(d, current_messages):
        """Raw pages behind the prefix on this request (0: no prefix): the run of raw
        pages that `is` the tail of current_messages, counted from the end."""
        raw, n_raw, n_cur = d.messages or [], len(d.messages or []), len(current_messages or [])
        shared = 0
        while (shared < min(n_raw, n_cur)
               and current_messages[n_cur - 1 - shared] is raw[n_raw - 1 - shared]):
            shared += 1
        return n_raw - shared if shared else 0

    def _kind_starts(self, d):
        return {m["start"] for m in (d.matches or [])}

    def _producer_(self):
        if self._producer is None:
            import curation as _cur                       # proxy/ is on the path (server, tests)
            self._producer = _cur.FerryCurationProducer(data_dir=self.data_dir)
        return self._producer

    # -- H2: withhold --------------------------------------------------------------------
    def _withhold(self, d, base, current_messages, validate):
        with self.lock:
            hid = [(n, gid, dict(g)) for n, st in (self.state.get("sets") or {}).items()
                   for gid, g in (st.get("groups") or {}).items() if g.get("hidden") and not g.get("mapped_in")]
            pinned = self._pinned_keys()
        if not hid or not d.keys:
            return None
        raw = d.messages
        evicted = self._evicted(d, current_messages)
        pos = self._pos(d)
        segs = segment(raw)
        closed = {s: e for (s, e) in segs}
        trailing = segs[-1][0] if segs else len(raw)
        drop, est, left_pinned, missing, names = set(), 0, 0, 0, set()
        for (name, gid, g) in hid:
            loc = self._locate(pos, g.get("keys"))
            if loc is None:
                continue
            s, e = loc
            if s < evicted or s >= trailing:              # behind the prefix, or the event
                continue
            if closed.get(s) != e or not is_closed(raw, s, e):
                continue
            if any(k in pinned for k in g["keys"]):       # pinned beats the set: stays resident
                left_pinned += 1
                continue
            ptrs = g.get("pointers") or []
            if len(ptrs) != len(g["keys"]) or not all(ptrs):
                missing += 1                              # ARCHIVE-FIRST: no pointer, never hidden
                continue
            drop.update(id(raw[i]) for i in range(s, e))
            est += int(g.get("chars") or 0) // 4
            names.add(name)
        if missing:
            self._log("error", f"[TAGS] {missing} thunked group(s) have no archive pointer: kept on the wire")
        if not drop:
            return None
        wire = [m for m in base if id(m) not in drop]
        why = None
        if len(wire) < 2:
            why = f"{len(wire)} messages would remain"
        elif len(validate(wire)) != len(wire) or not pairs_adjacent(wire):
            why = "orphaned tool_result"
        elif not alternates(wire):
            why = "roles would not alternate"
        elif wire[-1] is not current_messages[-1]:
            why = "the final turn would change"
        if why:
            self._alarm(f"tags: overlay refused: withhold: {why}", kind="tags-overlay", owner=d.owner,
                        sets=",".join(sorted(names)))
            return None
        d.withheld_est += est
        self._log("info", f"[TAGS] overlay: withheld {len(base) - len(wire)} page(s) of {len(names)} set(s) "
                          f"(~{est:,} est; wire-only, every page archived)")
        return wire

    # -- H2: what rides after the ack besides the pins ------------------------------------
    def _priority_kept(self, d, pos=None):
        """gids of the priority groups retained: newest first within priority_budget_tokens
        (§6.3). Caller holds the lock."""
        prio = self.state.get("priority") or {}
        if not prio or not d.keys:
            return []
        pos = pos or self._pos(d)
        located = []
        for gid, g in prio.items():
            loc = self._locate(pos, g.get("keys"))
            if loc is not None:
                located.append((loc[0], gid, int(g.get("tokens_est") or 0)))
        located.sort(reverse=True)
        kept, spent = [], 0
        for (_s, gid, t) in located:
            if spent + t > self.priority_budget:
                break                                     # the oldest overflow is released (§6.3)
            spent += t
            kept.append(gid)
        return kept

    def _extra_groups(self, d):
        """[(gid, keys, label)]: retained priority groups and mapped-in set members.
        Only those behind the prefix are re-inserted (the caller checks). A withheld
        member of a thunked set is never retained by priority (the set wins). Caller
        holds the lock."""
        sets = self.state.get("sets") or {}
        hidden = {gid for st in sets.values() for gid, g in (st.get("groups") or {}).items()
                  if g.get("hidden") and not g.get("mapped_in")}
        out = []
        prio = self.state.get("priority") or {}
        for gid in self._priority_kept(d):
            if gid not in hidden:
                out.append((gid, list(prio[gid]["keys"]), "priority"))
        for name, st in sets.items():
            for gid, g in (st.get("groups") or {}).items():
                if g.get("mapped_in"):
                    out.append((gid, list(g["keys"]), f"map-in:{name}"))
        return out

    def _note_extras(self, d, chosen, at):
        """Retained / mapped-in groups re-inserted: the est deltas (H5, U2) and one tag row
        whenever the inserted set changes."""
        raw = d.messages
        sig = []
        for (s, e, gid, label) in chosen:
            est = sum(page_chars(raw[i]) for i in range(s, e)) // 4
            if label == "priority":
                d.retained_est += est
            else:
                d.mapped_in_est += est
            sig.append((gid, label))
        sig = tuple(sorted(sig))
        if sig and sig != getattr(self, "_extras_sig", None):
            self._extras_sig = sig
            by = {}
            for (_g, label) in sig:
                by[label] = by.get(label, 0) + 1
            self.tag(d.session, op="reinsert", owner=d.owner, applied_ts=d.ts, applied_at_ord=d.n,
                     mapped_in_est=d.mapped_in_est or None, provenance="auto",
                     outcome="applied " + " ".join(f"{k}={v}" for k, v in sorted(by.items()))
                             + f" retained_est={d.retained_est} landed=after-ack wire_index={at}")

    def _note_overlay(self, d, current_messages, final):
        """Per-member state (§3.4/§6.5: resident | withheld | archived | mapped-in) as THIS
        request's overlay left it, the overlay view the next consume reads (raw pages
        behind the prefix, the wire's est), and, once per prefix, the archive pointers of
        set / priority groups curation archived (read from the prefix's slugs; no content
        is stored)."""
        with self.lock:
            sets = self.state.get("sets") or {}
            prio = self.state.get("priority") or {}
            if not sets and not prio:
                return                                    # no set, no priority: nothing to account (no cost)
        d.evicted = self._evicted(d, current_messages)
        with self.lock:
            pos = self._pos(d)
            wire_ids = {id(m) for m in final}
            raw = d.messages
            changed = False
            summary = ""
            c0 = current_messages[0].get("content") if current_messages and d.evicted else None
            if isinstance(c0, str) and "→ archive_" in c0:
                summary = c0
            prefix_id = hashlib.sha256(summary.encode("utf-8")).hexdigest()[:16] if summary else None
            for st in sets.values():
                mem = st.setdefault("members", {})
                for gid, g in (st.get("groups") or {}).items():
                    loc = self._locate(pos, g.get("keys"))
                    if loc is None:
                        continue
                    s, e = loc
                    on = id(raw[s]) in wire_ids
                    if g.get("hidden") and not g.get("mapped_in"):
                        d.thunked_est += int(g.get("chars") or 0) // 4
                    if s < d.evicted:
                        state = "mapped-in" if (g.get("mapped_in") and on) else "archived"
                        if summary and not g.get("pointers") and g.get("prefix_seen") != prefix_id:
                            g["prefix_seen"] = prefix_id
                            ptrs = self._find_pointers(summary, raw[s:e])
                            if ptrs:
                                g["pointers"] = ptrs
                            changed = True
                    else:
                        state = "resident" if on else "withheld"
                    for k in g["keys"]:
                        if mem.get(k) != state:
                            mem[k] = state
                            changed = True
            ov = {"evicted": d.evicted, "wire_est": sum(page_chars(m) for m in final) // 4, "ts": d.ts}
            old = self.state.get("overlay_view") or {}
            if (old.get("evicted"), old.get("wire_est")) != (ov["evicted"], ov["wire_est"]):
                self.state["overlay_view"] = ov
                changed = True
            if changed:
                self._dirty = True
                self.persist(force=True)

    def overlay_est(self, d):
        """The overlay's net change of the wire, est (H6): mapped-in + retained - thunked.
        `thunked` is every hidden group of this history WHEREVER it sits (in the raw tail,
        withheld; or already behind the prefix): a curation that sweeps withheld pages
        into the prefix does not change the overlay, a re-thunk or the kill switch does."""
        if d is None or not d.live:
            return 0
        return int(d.mapped_in_est + d.retained_est - d.thunked_est)

    def request_marks(self, d):
        """H5: the request row's overlay marks, only when non-zero (design §4 H5)."""
        if d is None or not d.live:
            return []
        out = []
        for k in ("withheld_est", "mapped_in_est", "retained_est"):
            v = getattr(d, k, 0)
            if v:
                out.append(f"{k}={v}")
        return out

    # -- H1b: the pre-step -------------------------------------------------------------
    def _stage3_pre(self, d, payload):
        """Before the spool: auto-tag every open set from this history (§6.5), then, when
        no curation is in flight, decide the ops held for one (§8: queued -> applied).
        Persist + receipts + rows, like the spool step. Caller does NOT hold the lock."""
        try:
            with self.lock:
                if not (self.state.get("sets") or self.state.get("held_ops")):
                    return
                snapshot = json.dumps(self.state)
                changed = self._autotag(d)
                results = []
                held = list(self.state.get("held_ops") or [])
                if held and not self._busy():
                    self.state["held_ops"] = []
                    applied_ops = self.state.setdefault("applied_ops", [])
                    for op in held:
                        r = self._apply_op(d, op, payload)
                        results.append(r)
                        if r["outcome"] == "applied":
                            applied_ops.append(op["op_id"])
                            self._receipt(**{k: v for k, v in r.items() if k not in ("id", "ts")})
                        elif r["outcome"] == "queued":
                            self.state["held_ops"].append(op)
                    changed = True
                if not changed:
                    return
                self._quota()
                self._dirty = True
                if not self.persist(force=True):
                    self.state = json.loads(snapshot)
                    return
                written = self._append_receipts([r for r in results if r["outcome"] != "queued"])
                if self._terminal is None:
                    self._terminal = self._load_terminal()
                for r in results:
                    if r["outcome"] == "queued":
                        continue
                    if r["outcome"] != "applied" and written:
                        self._terminal.add(r["op_id"])
                    self.tag(d.session, op=r["op"], op_id=r["op_id"], owner=d.owner,
                             applied_ts=r.get("applied_ts"), applied_at_ord=r.get("applied_at_ord"),
                             withheld_est=r.get("withheld_est"), mapped_in_est=r.get("mapped_in_est"),
                             outcome=self._outcome_note(r), provenance=r["provenance"])
        except Exception as e:
            self._log("error", f"[TAGS] stage-3 pre-step failed: {type(e).__name__}: {e}")
            self._row("error", f"tags: stage-3 pre-step failed: {type(e).__name__}", session=d.session)

    def _autotag(self, d):
        """Every CLOSED history group from an open set's start on joins it, except groups
        a declared kind matched (kinds and sets never meet, §3.5). Caller holds the lock."""
        sets = self.state.get("sets") or {}
        opened = [(n, st) for n, st in sets.items() if st.get("state") == "open" and st.get("open_from")]
        if not opened or not d.keys:
            return False
        raw = d.messages
        pos = self._pos(d)
        segs = segment(raw)[:-1]
        kinds = self._kind_starts(d)
        changed = False
        for name, st in opened:
            p0 = pos.get(st["open_from"])
            if p0 is None:
                continue                                  # the history moved: nothing auto-tagged
            for (s, e) in segs:
                if s < p0 or s in kinds or not is_closed(raw, s, e):
                    continue
                if d.keys[s] in st["groups"]:
                    continue
                self._add_group(d, st, s, e)
                changed = True
        return changed

    def _add_group(self, d, st, s, e):
        raw = d.messages
        gid = d.keys[s]
        st["groups"][gid] = {"keys": list(d.keys[s:e]), "chars": sum(page_chars(raw[i]) for i in range(s, e)),
                             "pointers": None, "hidden": False, "mapped_in": False, "added": d.ts}
        mem = st.setdefault("members", {})
        for k in d.keys[s:e]:
            mem.setdefault(k, "resident")
        return gid

    # -- selectors: --last, --set ----------------------------------------------------------
    def _select_last(self, d, sel):
        """--last N: the last N COMPLETED turns before the current one: closed groups of
        the consuming history that lie inside the view the CLI stamped (that view ends
        mid-turn, so the turn that ran the CLI is never counted, and never one that
        arrived after it queued the op). Not counted: groups a declared kind matched,
        groups whose every tool_use is a ferry_tag.py call (pure bookkeeping, not the
        mind's work; a turn that read a file AND ran ferry_tag.py IS counted, review F2),
        and groups already withheld by a thunked set (yeeting them again would land on
        nothing new)."""
        v = str(sel.get("last"))
        if not re.fullmatch(r"[1-9][0-9]*", v):
            return None, "malformed-selector"
        n_want = int(v)
        ex = (self._cur_op or {}).get("expect") or {}
        bound = ex.get("n") if isinstance(ex.get("n"), int) else len(d.messages or [])
        raw = d.messages or []
        segs = segment(raw)[:-1]
        kinds = self._kind_starts(d)
        keys = d.keys or []
        withheld = {gid for st in (self.state.get("sets") or {}).values()
                    for gid, g in (st.get("groups") or {}).items() if g.get("hidden") and not g.get("mapped_in")}
        cands = [(s, e) for (s, e) in segs if e <= bound and s not in kinds
                 and not _only_ferry_tag(raw, s, e) and is_closed(raw, s, e)
                 and not (s < len(keys) and keys[s] in withheld)]
        if len(cands) < n_want:
            return None, f"no-such-last (this history has {len(cands)} countable closed groups)"
        return [i for (s, e) in cands[-n_want:] for i in range(s, e)], None

    @staticmethod
    def _last_changed(d, op):
        """--last is stamped like --ord (review M4): the view's page count and the keys at
        its first and last page. A history that no longer carries them there fails closed."""
        ex = op.get("expect")
        if not isinstance(ex, dict) or not isinstance(ex.get("n"), int) or not ex.get("key") or not ex.get("end_key"):
            return "unverified: the op carries no history stamp (queue it with ferry_tag.py after a full-history request)"
        keys = d.keys or []
        n = ex["n"]
        if len(keys) < n:
            return f"history has {len(keys)} pages, the op was counted in {n}"
        if keys[0] != ex["key"]:
            return f"page 1 is {keys[0]}, the op was counted on {ex['key']}"
        if keys[n - 1] != ex["end_key"]:
            return f"page {n} is {keys[n - 1]}, the op was counted on {ex['end_key']}"
        return None

    def _near(self, name):
        import difflib
        return difflib.get_close_matches(name, list((self.state.get("sets") or {}).keys()), n=3, cutoff=0.5)

    def _select_set(self, d, name):
        st = (self.state.get("sets") or {}).get(name)
        if st is None:
            return None, f"unknown-set {name!r} (near: {', '.join(self._near(name)) or 'none'})"
        pos = self._pos(d)
        idxs = []
        for g in (st.get("groups") or {}).values():
            loc = self._locate(pos, g.get("keys"))
            if loc:
                idxs.extend(range(*loc))
        return (sorted(idxs), None) if idxs else (None, "no-member-in-this-history")

    # -- the set verbs --------------------------------------------------------------------
    def _set_name(self, r, name):
        if not isinstance(name, str) or not TAG_NAME_RE.match(name) or name in RESERVED_TAGS \
                or name.startswith(SYNOPSIS_PREFIX):
            r["outcome"] = f"failed:bad-set-name ({name!r})"
            return None
        r["set"] = name
        return name

    def _set_verb(self, d, r, op, payload):
        verb = op.get("op")
        r["target"] = f"set:{op.get('set')}"
        name = self._set_name(r, op.get("set"))
        if name is None:
            return r
        sets = self.state.setdefault("sets", {})
        st = sets.get(name)
        if verb == "set-open":
            if st is not None and st.get("state") == "open":
                r.update(outcome="applied", note="already-open (no new set-session)",
                         applied_ts=d.ts, applied_at_ord=d.n)
                return r
            released = 0
            if st is None:
                st = sets[name] = self._new_set()
            else:
                st["session"] = int(st.get("session") or 1) + 1
                released = self._release_synopsis(st)
            segs = segment(d.messages or [])
            st["state"] = "open"
            st["opened"] = d.ts
            st["closed"] = None
            st["open_from"] = d.keys[segs[-1][0]] if segs and d.keys else None
            r.update(outcome="applied", applied_ts=d.ts, applied_at_ord=d.n,
                     note=(f"set-session {st['session']}" + (f"; synopsis unpinned ({released} group(s))"
                                                            if released else "")))
            return r
        if st is None:
            r["outcome"] = f"failed:unknown-set {name!r} (near: {', '.join(self._near(name)) or 'none'})"
            return r
        if verb == "set-close":
            if st.get("state") != "open":
                r.update(outcome="applied", note=f"not open ({st.get('state')}): nothing to close",
                         applied_ts=d.ts, applied_at_ord=d.n)
                return r
            self._autotag(d)
            st["state"] = "closed"
            st["closed"] = d.ts
            st["open_from"] = None
            r.update(outcome="applied", groups=len(st["groups"]), applied_ts=d.ts, applied_at_ord=d.n)
            return r
        if verb == "ka-thunk":
            if st.get("state") == "open":
                self._autotag(d)                          # ka-thunk closes the auto-tagging itself
            return self._ka_thunk(d, r, name, st, payload, guard=True)
        return self._re_thunk(d, r, name, st, op, payload)

    def _release_synopsis(self, st):
        """A new set-session releases the previous synopsis's AUTO-pin (§6.5, T37): the
        page stays a member. -> groups released."""
        pins = self.state.setdefault("pins", {})
        bindings = self.state.setdefault("bindings", {})
        n = 0
        for gid in st.get("synopsis") or []:
            p = pins.get(gid)
            if p is None or p.get("pin_reason") != "synopsis":
                continue
            pins.pop(gid)
            n += 1
            for k in p.get("keys", []):
                b = bindings.get(k)
                if not b:
                    continue
                if "pinned" in b.get("tags", []):
                    b["tags"].remove("pinned")
                b.pop("pin", None)
                b["pin_reason"] = None
        st["synopsis"] = []
        return n

    def _thrash_refused(self, d, r):
        """The set-op thrash gate (§8): more than set_op_max_per_window moving ops in
        set_op_window_seconds are refused (nothing written) and alarm `set_thrash`."""
        now = time.time()
        ts = [t for t in (self.state.get("set_op_ts") or []) if now - t < self.set_op_window]
        if len(ts) >= self.set_op_max:
            r["outcome"] = "refused:set-thrash"
            r["why"] = f"{len(ts)} set ops in the last {self.set_op_window}s (max {self.set_op_max})"
            if time.monotonic() - self._set_thrash_at >= self.alarm_rearm or not self._set_thrash_at:
                self._alarm(SET_THRASH_ALARM, kind="tags-set-thrash", op_id=r["op_id"], n=len(ts),
                            window_s=self.set_op_window, step="wait for the window to pass, then re-issue")
                self._set_thrash_at = time.monotonic()
            return True
        ts.append(now)
        self.state["set_op_ts"] = ts
        return False

    def _thunk_est(self, st):
        """est(set): the members a ka-thunk withholds (pinned members are pinned_est's)."""
        pinned = self._pinned_keys()
        return sum(int(g.get("chars") or 0) // 4 for g in (st.get("groups") or {}).values()
                   if not any(k in pinned for k in g.get("keys", [])))

    def _would_not_fit(self, payload_frame=0, exclude=None, spend=0):
        """For every thunked set but `exclude`: would its whole restore still fit beside
        `spend` (§6.4, §6.5)? -> ["name: est vs headroom", ...]."""
        if not self.target:
            return []
        headroom = self.target - self.margin - int(payload_frame or 0) - self._pinned_est() - int(spend or 0)
        out = []
        for name, st in sorted((self.state.get("sets") or {}).items()):
            if name == exclude or st.get("state") != "thunked":
                continue
            est = self._thunk_est(st)
            if est > headroom:
                out.append(f"{name}: {est} vs {headroom}")
        return out

    def _known_pointers(self):
        """{page key: archive pointer} over EVERY set's groups and every pinned binding
        (review F7): a page key is its content, so a pointer one set (or a pin) already
        holds names the very bytes another set's ka-thunk would write again. Caller holds
        the lock."""
        out = {}
        for b_key, b in (self.state.get("bindings") or {}).items():
            if isinstance(b, dict) and b.get("pointer") and "#L" in str(b["pointer"]) \
                    and "-L" not in str(b["pointer"]).split("#L", 1)[1]:
                out[b_key] = b["pointer"]
        for st in (self.state.get("sets") or {}).values():
            for g in (st.get("groups") or {}).values():
                for k, ptr in zip(g.get("keys") or [], g.get("pointers") or []):
                    if ptr:
                        out[k] = ptr
        return out

    def _archive_groups(self, d, todo):
        """Archive-first (§6.1, §6.5): the RAW pages of `todo` [(s, e, g)] in ONE batch
        through curation's archiver (one lock, media externalised, trailing-batch
        idempotency heals a replay), then one pointer per page into each group.
        -> the batch pointer 'archive_X#La-Lb' or None when nothing needed writing.
        Raises on failure (the caller fails the op; nothing else has changed)."""
        if not todo:
            return None
        todo = sorted(todo, key=lambda t: t[0])
        pages = [d.messages[i] for (s, e, _g) in todo for i in range(s, e)]
        fname, first, last, _chars = self._producer_()._archive_turns(pages)
        if os.environ.get("FERRY_TEST_HOOKS") == "1" and os.environ.get("FERRY_TEST_CRASH_AFTER") == "archive":
            import signal                                 # card T16's kill test: archive written, sidecar not
            os.kill(os.getpid(), getattr(signal, "SIGKILL", signal.SIGTERM))
        k = first
        for (s, e, g) in todo:
            g["pointers"] = [f"{fname}#L{k + j}" for j in range(e - s)]
            k += e - s
        return f"{fname}#L{first}" + (f"-L{last}" if last > first else "")

    def _ka_thunk(self, d, r, name, st, payload, guard=True):
        """Capacity guard FIRST (§6.5, T36), then archive every member not yet archived,
        then hide them all (the overlay withholds them from THIS request on: the
        pointers are durable before the sidecar names them and before the wire drops
        them). No --force in v1."""
        groups = st.get("groups") or {}
        if not groups:
            r["outcome"] = "refused:empty-set"
            return r
        if self._thrash_refused(d, r):
            return r
        frame = frame_est(payload)
        pinned_est = self._pinned_est()
        pinned = self._pinned_keys()
        est_set = self._thunk_est(st)
        syn_est = sum(int(groups[g].get("chars") or 0) // 4 for g in (st.get("synopsis") or [])
                      if g in groups and not any(k in pinned for k in groups[g]["keys"]))
        line = (self.target - self.margin) if self.target else None
        r.update(tokens_est=est_set, frame_est=frame, pinned_est=pinned_est, synopsis_est=syn_est, line=line)
        if guard and (line is None or est_set + frame + pinned_est + syn_est > line):
            r["outcome"] = "refused:capacity"
            r["why"] = (f"est(set) {est_set} + frame {frame} + pinned {pinned_est} + synopsis {syn_est} "
                        f"= {est_set + frame + pinned_est + syn_est} > target {self.target} - margin {self.margin}"
                        f" = {line}: the set could not come back whole")
            # ONE refusal per state change, no write: nothing archived, nothing hidden.
            self.state["set_op_ts"] = (self.state.get("set_op_ts") or [])[:-1]
            return r
        pos = self._pos(d)
        ov = self.state.get("overlay_view") or {}
        known = self._known_pointers()
        todo, unplaced, again, reused = [], 0, 0, 0
        for gid, g in groups.items():
            if g.get("pointers") and len(g["pointers"]) == len(g["keys"]) and all(g["pointers"]):
                continue
            have = [known.get(k) for k in g.get("keys") or []]
            if have and all(have):
                g["pointers"] = have                      # another set (or a pin) archived these pages
                reused += 1
                continue
            loc = self._locate(pos, g.get("keys"))
            if loc is None:
                unplaced += 1                             # not in this history: cannot be archived now
                continue
            if loc[0] < int(ov.get("evicted") or 0):
                again += 1                                # curation archived it; its slug was not found
            todo.append((loc[0], loc[1], g))
        try:
            batch = self._archive_groups(d, todo)
        except Exception as e:
            r["outcome"] = f"failed:archive ({type(e).__name__}: {e}); nothing hidden"
            for (_s, _e, g) in todo:
                g["pointers"] = None
            self.state["set_op_ts"] = (self.state.get("set_op_ts") or [])[:-1]
            return r
        if batch:
            st.setdefault("pointers", []).append(batch)
            f0, rng = batch.split("#L")
            a, _, b = rng.partition("-L")
            n_rec = (int(b) - int(a) + 1) if b else 1
            slugs = self.state.setdefault("pending_slugs", [])
            slugs.append(f"- [set:{name}] {n_rec} turn{'s' if n_rec != 1 else ''} → {batch}")
            del slugs[:-PENDING_SLUGS_MAX]
        withheld, left_pinned, private_n = 0, 0, 0
        for gid, g in groups.items():
            g["mapped_in"] = False
            g["hidden"] = True
            if any(k in pinned for k in g["keys"]):
                left_pinned += 1
            else:
                withheld += int(g.get("chars") or 0) // 4
            private_n += 1 if is_private(g) else 0
        st["state"] = "thunked"
        st["open_from"] = None
        st["last_ka_thunk"] = d.ts
        headroom = (line - frame - pinned_est) if line is not None else None
        st["restore_headroom_est"] = headroom
        r.update(outcome="applied", groups=len(groups), n=sum(len(g["keys"]) for g in groups.values()),
                 withheld_est=withheld, restore_headroom_est=headroom,
                 would_not_fit=self._would_not_fit(frame, exclude=name, spend=est_set),
                 pinned_left_resident=left_pinned, pointers=st.get("pointers", [])[-FP_MAX:],
                 batch=batch, private_n=private_n, landed="withheld (wire-only)",
                 note=("; ".join(x for x in (f"{unplaced} group(s) not in this history" if unplaced else "",
                                             f"{again} archived again (curation's slug not found)" if again else "",
                                             f"{reused} group(s) reuse pointers another set holds" if reused else "")
                                 if x) or None),
                 transcript_note=f"wire-only; Claude Code still holds {d.n} messages",
                 applied_ts=d.ts, applied_at_ord=d.n)
        return r

    def _re_thunk(self, d, r, name, st, op, payload):
        """Members in the raw tail: the hide is lifted (in place, byte-identical).
        Members behind the prefix: MAPPED IN after the ack, newest first until the budget
        is spent, as their RAW groups (§6.5, T17). The budget always exists: --budget
        clamped to, else equal to, the restore headroom recomputed now:
        trigger - margin - frame - pinned - resident (the last wire's est): the room
        before the NEXT curation, not the room under target (review F5a: against target
        it is ~0 all session long, curation lands the wire there). Safe because the plan
        releases mapped-in groups first when it cannot reach target (§3.9; lossless,
        they are archived). Groups this history does not carry (a previous Claude Code
        conversation) are reported unplaced with their pointers, never skipped silently."""
        groups = st.get("groups") or {}
        if not groups:
            r["outcome"] = "refused:empty-set"
            return r
        asked = op.get("budget")
        want = parse_budget(asked) if asked is not None else None
        if asked is not None and want is None:
            r["outcome"] = f"failed:malformed-budget ({asked!r})"
            return r
        if self._thrash_refused(d, r):
            return r
        ov = self.state.get("overlay_view") or {}
        evicted = int(ov.get("evicted") or 0)
        frame = frame_est(payload)
        pinned_est = self._pinned_est()
        mine = sum(int(g.get("chars") or 0) // 4 for g in groups.values() if g.get("mapped_in"))
        resident = max(0, int(ov.get("wire_est") or 0) - mine)
        room = self.trigger or self.target
        headroom = max(0, (room - self.margin - frame - pinned_est - resident) if room else 0)
        note = None
        if want is None:
            budget = headroom
        elif want > headroom:
            budget, note = headroom, f"budget clamped to headroom {headroom}"
        else:
            budget = want
        pos = self._pos(d)
        in_place, behind, unplaced, unplaced_ptrs = 0, [], 0, []
        for gid, g in groups.items():
            loc = self._locate(pos, g.get("keys"))
            g["hidden"] = False
            g["mapped_in"] = False
            if loc is None:
                unplaced += 1                             # not in this history: its pointers, reported
                unplaced_ptrs.extend(p for p in (g.get("pointers") or []) if p)
                continue
            if loc[0] >= evicted:
                in_place += 1
            else:
                behind.append((loc[0], gid, g))
        behind.sort(reverse=True)                         # newest first
        spent, mapped, rest, full, next_est, rest_est = 0, 0, [], False, None, 0
        for (_s, gid, g) in behind:
            est = int(g.get("chars") or 0) // 4
            if not full and spent + est <= budget:
                g["mapped_in"] = True
                spent += est
                mapped += 1
            else:
                if not full:
                    next_est = est                        # the group that did not fit
                full = True                               # newest first UNTIL the budget is spent: one block
                rest_est += est
                rest.extend(p for p in (g.get("pointers") or []) if p)
        st["state"] = "closed"
        st["last_re_thunk"] = d.ts
        st["budget"] = budget
        landed = "+".join(x for x, n in (("in-place", in_place), ("after-ack", mapped)) if n) or "nothing"
        r.update(outcome="applied", groups=len(groups), in_place=in_place, mapped_in=mapped,
                 mapped_in_est=spent or None, remainder=len(behind) - mapped, remainder_pointers=rest[:FP_MAX],
                 remainder_est=rest_est or None, next_group_est=next_est,
                 shortfall_est=(next_est - (budget - spent)) if next_est is not None else None,
                 unplaced=unplaced or None, unplaced_pointers=unplaced_ptrs[:FP_MAX] or None,
                 budget=budget, restore_headroom_est=headroom, headroom_against="trigger", landed=landed,
                 note=(note or "") + ("; " if note and unplaced else "")
                      + (f"{unplaced} group(s) not in this history (a previous conversation?): "
                         "pointers only" if unplaced else "") or None,
                 applied_ts=d.ts, applied_at_ord=d.n,
                 transcript_note="wire-only; nothing is fetched into the transcript")
        return r

    def _op_yeet(self, d, r, groups, op, payload):
        """yeet = an anonymous named set, ka-thunked at once (§6.1): archive-first, then
        withheld from this request on; its pointers enter the index at the next
        curation; nothing is inserted where the groups were. No capacity guard: a yeet
        is "gone as soon as handled" (Lupo's class 3); its receipt still lists every
        thunked set whose restore would no longer fit."""
        kinds = self._kind_starts(d)
        keep = [(s, e) for (s, e) in groups if s not in kinds]
        skipped = len(groups) - len(keep)
        if not keep:
            r["outcome"] = "failed:no-group (only kind groups were selected; kinds are never set members)"
            return r
        name = f"yeet-{str(r['op_id'])[-8:]}"
        sets = self.state.setdefault("sets", {})
        if name in sets:
            name = f"yeet-{os.urandom(4).hex()}"
        st = self._new_set(anon=True)
        for (s, e) in keep:
            self._add_group(d, st, s, e)
        sets[name] = st
        self._ka_thunk(d, r, name, st, payload, guard=False)
        r["set"] = name
        if r["outcome"] != "applied":
            sets.pop(name, None)
        elif skipped:
            r["skipped"] = f"{skipped} kind group(s)"
        return r

    def _op_set_member(self, d, r, groups, tag, verb, payload):
        """add / rm NAME <selector> (D-15: a tag is a set). The binding tag as in 2a, and
        set membership by whole closed group; groups a declared kind matched are skipped
        (§3.5). `synopsis-of:NAME` is the mind's synopsis (§6.5, T37)."""
        kinds = self._kind_starts(d)
        keep = [(s, e) for (s, e) in groups if s not in kinds]
        skipped = len(groups) - len(keep)
        if tag.startswith(SYNOPSIS_PREFIX):
            return self._op_synopsis(d, r, keep, tag, verb, skipped)
        if not keep:
            r["outcome"] = "failed:no-group (only kind groups were selected; kinds are never set members)"
            return r
        sets = self.state.setdefault("sets", {})
        if verb == "add":
            self._op_add(d, r, keep, tag)
            st = sets.get(tag)
            if st is None:
                st = sets[tag] = self._new_set()
            added = 0
            for (s, e) in keep:
                if d.keys[s] not in st["groups"]:
                    self._add_group(d, st, s, e)
                    added += 1
            r.update(set=tag, groups=added)
        else:
            self._op_rm(d, r, keep, tag)
            st = sets.get(tag)
            gone = 0
            if st is not None:
                for (s, e) in keep:
                    g = st["groups"].pop(d.keys[s], None)
                    if g is not None:
                        gone += 1
                        for k in g["keys"]:
                            st.get("members", {}).pop(k, None)
                r.update(set=tag, groups=gone)
        if skipped:
            r["skipped"] = f"{skipped} kind group(s)"
        return r

    def _op_synopsis(self, d, r, keep, tag, verb, skipped):
        name = tag[len(SYNOPSIS_PREFIX):]
        sets = self.state.setdefault("sets", {})
        st = sets.get(name)
        r["set"] = name
        if st is None:
            r["outcome"] = f"failed:unknown-set {name!r} (near: {', '.join(self._near(name)) or 'none'})"
            return r
        if not keep:
            r["outcome"] = "failed:no-group (the synopsis must be a closed group the mind wrote)"
            return r
        pins = self.state.setdefault("pins", {})
        if verb == "rm":
            n = self._release_synopsis(st)
            r.update(outcome="applied", groups=n, applied_ts=d.ts, applied_at_ord=d.n)
            return r
        if st.get("synopsis_session") == st.get("session"):
            r["outcome"] = "refused:one-synopsis-per-session"
            r["why"] = (f"set {name} already has a synopsis in set-session {st.get('session')}; "
                        "the next `set open` starts a new one")
            return r
        raw = d.messages
        new = [(s, e) for (s, e) in keep if d.keys[s] not in pins]
        new_est = sum(sum(page_chars(raw[i]) for i in range(s, e)) // 4 for (s, e) in new)
        pinned_est = self._pinned_est()
        r.update(tokens_est=new_est, pinned_est=pinned_est, pin_budget=self.pin_budget)
        if new and (self.pin_budget is None or new_est + pinned_est > self.pin_budget):   # synopsis auto-pin
            r["outcome"] = "refused:budget"
            r["why"] = f"synopsis auto-pin: pinned {pinned_est} + new {new_est} > cap {self.pin_budget} est"
            self._alarm("tags: pin refused: budget", kind="tags-pin-budget", op_id=r["op_id"],
                        pinned_est=pinned_est, new_est=new_est, pin_budget=self.pin_budget,
                        step="unpin something, or write a shorter synopsis")
            return r
        gids = []
        for (s, e) in keep:
            gid = d.keys[s]
            if gid not in st["groups"]:
                self._add_group(d, st, s, e)
            gids.append(gid)
            if gid not in pins:
                pins[gid] = {"keys": list(d.keys[s:e]), "chars": sum(page_chars(raw[i]) for i in range(s, e)),
                             "tokens_est": sum(page_chars(raw[i]) for i in range(s, e)) // 4, "pointer": None,
                             "op_id": r["op_id"], "pinned_ts": d.ts, "by": r["by"], "agreed": r["agreed"],
                             "via": r["via"], "pin_reason": "synopsis", "tool_use_ids": []}
                for i in range(s, e):
                    b = self._binding(d.keys[i])
                    for t in ("pinned", tag):
                        if t not in b["tags"]:
                            b["tags"].append(t)
                    b["pin"] = gid
                    b["pin_reason"] = "synopsis"
                    b["tokens_est"] = page_chars(raw[i]) // 4
        st["synopsis"] = gids
        st["synopsis_session"] = st.get("session")
        r.update(outcome="applied", groups=len(gids), pinned_est=self._pinned_est(), applied_ts=d.ts,
                 applied_at_ord=d.n, note=f"synopsis of set-session {st.get('session')}; auto-pinned "
                                          f"(pin_reason synopsis) until the next `set open {name}`")
        if skipped:
            r["skipped"] = f"{skipped} kind group(s)"
        return r

    def _op_priority(self, d, r, groups, verb):
        """`priority` (§6.3): retained after the ack when curation evicts it, newest first
        within priority_budget_tokens; the overflow becomes ordinary pointers. Decided at
        each curation and each request, so the tag itself is never refused."""
        prio = self.state.setdefault("priority", {})
        raw = d.messages
        n = 0
        for (s, e) in groups:
            gid = d.keys[s]
            if verb == "add":
                if gid in prio:
                    continue
                chars = sum(page_chars(raw[i]) for i in range(s, e))
                prio[gid] = {"keys": list(d.keys[s:e]), "chars": chars, "tokens_est": chars // 4, "ts": d.ts}
                for k in d.keys[s:e]:
                    b = self._binding(k)
                    if "priority" not in b["tags"]:
                        b["tags"].append("priority")
            else:
                g = prio.pop(gid, None)
                if g is None:
                    continue
                for k in g["keys"]:
                    b = (self.state.get("bindings") or {}).get(k)
                    if b and "priority" in b.get("tags", []):
                        b["tags"].remove("priority")
            n += 1
        r.update(outcome="applied", groups=n, applied_ts=d.ts, applied_at_ord=d.n,
                 tokens_est=sum(int(g.get("tokens_est") or 0) for g in prio.values()))
        r["note"] = f"priority_est {r['tokens_est']} / budget {self.priority_budget} (retained newest first)"
        return r

    # -- curation's side (§3.9; card T15, T18, T19, T34b) -----------------------------------
    def after_curation(self, arg, released=None, dedupe=None):
        """Called by the curation thread once compress() returned a prefix. Drops the
        pending set lines that entered the index, releases the mapped-in groups the plan
        released (lossless: they are archived), and records the kind instances curation
        SKIPPED (T34b): the resident one swept now gets its discard row; the archive keeps
        the kind's bytes once, in the example. Never raises."""
        if not arg:
            return
        try:
            with self.lock:
                changed = False
                done = set((dedupe or {}).get("pending_slugs") or [])
                if done:
                    self.state["pending_slugs"] = [x for x in (self.state.get("pending_slugs") or [])
                                                   if x not in done]
                    changed = True
                rel = {}
                for lbl in released or []:
                    name, _, gid = str(lbl).partition("|")
                    g = ((self.state.get("sets") or {}).get(name) or {}).get("groups", {}).get(gid)
                    if g is not None and g.get("mapped_in"):
                        g["mapped_in"] = False
                        rel[name] = rel.get(name, 0) + len(g.get("keys", []))
                        changed = True
                for name, n in rel.items():
                    self.tag(arg.get("session"), op="map-in-release", owner=arg.get("owner"), provenance="auto",
                             outcome=f"applied map_in released: {name} {n} pages (back to pointers; the plan "
                                     f"could not reach target with them)")
                seen = set()
                kinds = self.state.setdefault("kinds", {})
                for v in (dedupe or {}).get("discarded") or []:
                    try:
                        _tagd, kind, key, chars = v
                    except (TypeError, ValueError):
                        continue
                    if key in seen:
                        continue
                    seen.add(key)
                    k = kinds.setdefault(kind, self._kind_rec(kind))
                    left = k.setdefault("left", [])
                    if key in left:
                        continue                          # already discarded at H2: no second row
                    left.append(key)
                    del left[:-LEFT_MAX]
                    if self.keep_bytes and (arg.get("_kind_pages") or {}).get(key):
                        self._archive_records(arg["_kind_pages"][key], kind)
                    else:
                        k["bytes_discarded"] = k.get("bytes_discarded", 0) + int(chars or 0)
                    if k.get("resident_key") == key or k.get("resident_key") is None:
                        k["resident_key"] = None          # the wire carries no instance until the next fire
                    rule = self.rules.get(kind)
                    why = rule.why if rule else k.get("why")
                    self._receipt(op="discard", kind=kind, key=key, chars=chars, owner=arg.get("owner"),
                                  why=why, outcome="applied", swept="curation")
                    self.tag(arg.get("session"), op="discard", owner=arg.get("owner"),
                             withheld_est=int(chars or 0) // 4, provenance=f"rule:{kind}",
                             outcome=(f"applied kind={kind} key={key} chars={chars} swept=curation "
                                      f"why={why} example={k.get('example')}"))
                    changed = True
                if changed:
                    self._dirty = True
                    self.persist(force=True)
        except Exception as e:
            self._log("error", f"[TAGS] after-curation failed: {type(e).__name__}: {e}")
