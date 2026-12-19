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

Stage 2b adds `private` (design §6.6; card T20, U4): no gist on any copy (the curation
producer writes `[private, N tokens] → ptr` and `"private": true` on the record from
`curation_private`'s decision), size-only receipts and tag rows, private refuses pinned and
wins over an earlier pin, late private by a stated point (next curation, or --now), and
the FAIL-CLOSED store check (`check_store`): unreadable, wrong schema or missing after it
existed -> tags off, nothing persisted over the evidence, no gist for any page that cycle.

stdlib only. server.py imports it the way it imports metrics (try/except),
constructs it only when the block exists and `enabled` is true, and guards every
call site. With no block, `enabled: false`, the flag file present or the sidecar
unusable this module decides NOTHING and the wire is master's (T1, T28, T30).
"""
import base64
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
OP_VERBS = ("pin", "unpin", "add", "rm")  # 2a: reversible, lossless ops only (sets/yeet are stage 3)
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

# ---- stage 2b: `private` (design §6.6, §3.9, §8; card T20, U4) ---------------------------
# A private page has NO GIST anywhere: its index line is `[private, N tokens] → ptr`, its
# archive record carries `"private": true`, receipts and tag rows carry its size only (never
# its page key, which is a hash of its text). FAIL CLOSED: an unreadable or wrong-schema tag
# store, one missing after it demonstrably existed, or any error while deciding privacy ->
# every page of that curation cycle is treated private (no gist written for any of them).
TAG_STORE_UNREADABLE = "tag-store-unreadable"   # design §6.6 / §8: the alarm names
TAG_STORE_MISSING = "tag-store-missing"
STORE_ALARM_KIND = "tags-store"
PRIVATE_SLUG_LEAD = "- [private, "              # curation.PRIVATE_SLUG's lead (the same text)
GIST_NEXT_CURATION = "next-curation; gist still visible in the current prefix until then"
GIST_IN_FLIGHT = ("next-curation: a curation is in flight and may write a gist of these pages; its line "
                  "is rewritten when it lands, before its prefix is used")
GIST_FILES = ("$FERRY_DATA/proxy-state.json: every stored prefix (the current one and every older "
              "one) is rewritten and persisted; the wire prefix: the first request after the rewrite")
# THE PROMOTION GATE (private-ack-scrub; Forge's review of PR #15's stated gap). A curation's
# cut is decided when it starts; a page made private while it runs can sit in its result: a
# tool_use carried VERBATIM into the ack (its INPUT cannot be gist-scrubbed safely) or an index
# line not yet `[private, N tokens]`. Just before a pending result is promoted (stored, used on
# the wire), the CURRENT private set is checked against it; a hit DISCARDS it: never stored,
# never sent, the next cycle curates again. Consecutive discards are counted: DISCARD_STRIKES
# in a row raise DISCARD_ALARM_KIND (curation is starving); a promotion clears it.
PROMOTION_DISCARDED = "applied; the in-flight curation was discarded"
DISCARD_NOTE = "pending curation discarded: carries a page made private while it ran"
DISCARD_ALARM_KIND = "private-discard-starvation"
DISCARD_STRIKES = 3
TRANSCRIPT_NOTE = ("the page is still in Claude Code's local history (its transcript); Ferry never edits "
                   "the transcript")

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

def _ack_tool_ids(prefix):
    """The tool_use ids a curated prefix's ack (prefix[1]) carries verbatim (boundary repair)."""
    ack = prefix[1] if isinstance(prefix, list) and len(prefix) > 1 and isinstance(prefix[1], dict) else {}
    c = ack.get("content")
    return [b.get("id") for b in c if isinstance(b, dict) and b.get("type") == "tool_use"
            and isinstance(b.get("id"), str)] if isinstance(c, list) else []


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


def archived_content(content):
    """A page's content as curation ARCHIVES it, for matching a live page to its archive record
    (review F5): every inline base64 image -> {type: ferry_blob, media_type, sha256 of the
    decoded bytes} (curation._externalize_media's record, computed here WITHOUT writing a blob),
    and no `cache_control` on any block (Claude Code moves it between requests). Applied to
    both sides of a comparison, so a record and the page it came from compare equal."""
    if not isinstance(content, list):
        return content
    out = []
    for b in content:
        if isinstance(b, dict):
            src = b.get("source")
            if b.get("type") == "image" and isinstance(src, dict) and src.get("type") == "base64":
                try:
                    digest = hashlib.sha256(base64.b64decode(src.get("data", ""))).hexdigest()
                except Exception:
                    digest = None
                b = {"type": "ferry_blob", "media_type": src.get("media_type", ""), "sha256": digest}
            elif "cache_control" in b:
                b = {k: v for k, v in b.items() if k != "cache_control"}
        out.append(b)
    return out


def match_key(role, content):
    """The comparison key of a page or an archive record: role + archived_content."""
    return json.dumps({"role": role, "content": archived_content(content)}, sort_keys=True, ensure_ascii=False)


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
                 is_turn_path=None, api_form=None, chassis=None, flush_seconds=None,
                 trigger=None, target=None, clear_alarm=None, alarm_kind=None,
                 prefix_text=None, scrub_prefixes=None, curation_in_flight=None):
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
        # Stage 2b (§6.6). `prefix_text()` -> every stored prefix's text (server.py's
        # CompressionStore, read-only); `scrub_prefixes(ptrs)` -> (lines, entries): the
        # curation-side write that replaces each gisted slug line pointing at a private
        # record with `[private, N tokens] → ptr`, through CompressionStore.persist under
        # the store's lock. ferry_tags never opens proxy-state.json itself (DEC L6).
        self._prefix_text = prefix_text or (lambda: "")
        self._scrub = scrub_prefixes
        # `curation_in_flight()` -> True while a curation is running (it has not landed its
        # prefix): a late-private op applied then cannot see the gist that curation is about
        # to write; reconcile_curation rewrites it when it lands (review F3/F4).
        self._in_flight = curation_in_flight or (lambda: False)
        self._discards = 0                                # consecutive promotion-gate discards
        self.store_bad = None                             # None | ("unreadable"|"missing", reason)
        self._sig = None                                  # stat signature of the tags.json we hold
        self._store_alarm_at = 0.0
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
                "quota": {}, "stale": {}, "next_receipt": 1, "pins": {}}

    def _load(self):
        if not os.path.exists(self.path):
            ev = self._existed_evidence()
            if ev:
                # Missing while it demonstrably existed (§6.6, §8 row 2): `rm tags.json`
                # must not silently lose every late-private binding. Fail closed.
                self.store_bad = ("missing", f"tags.json is absent but {ev} exists beside it")
                self._store_alarm(self.store_bad)
            return self.fresh_state(self.config_hash)
        try:
            with open(self.path, encoding="utf-8") as f:
                st = json.load(f)
            self._check_schema(st)
            st["config_hash"] = self.config_hash
            self._sig = self._stat_sig()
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

    @staticmethod
    def _check_schema(st):
        if not isinstance(st, dict) or st.get("schema") != SCHEMA or not isinstance(st.get("ledger"), dict):
            raise ValueError(f"schema {st.get('schema') if isinstance(st, dict) else type(st).__name__!r}")

    def _existed_evidence(self):
        """-> the name of a file proving a tag store existed here, or None: the module
        function `store_evidence` (shared with the read-only path, tags off)."""
        return store_evidence(self.data_dir)

    def _stat_sig(self):
        st = os.stat(self.path)
        return (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_mode)

    # -- the store check (fail closed, §6.6 / §8) ---------------------------------
    def check_store(self):
        """Every request (H0, before the kill switch): is the tag store we hold still the
        one on disk? Only the proxy writes tags.json, so a changed stat signature means
        someone else touched it: re-read and re-validate. Valid -> adopted (an operator
        restored it). Unreadable / wrong schema / missing after it existed -> FAIL CLOSED:
        `store_bad` is set (the decision is null, no overlay, nothing persisted over the
        evidence, every page of a curation in this state gets no gist) and the alarm is
        raised, re-raised at the next request after a 200 cleared it, and at most once per
        alarm_rearm_seconds while it is still showing. Never raises; -> store_bad."""
        try:
            with self.lock:
                prev = self.store_bad
                bad = self._check_store_locked()
                self.store_bad = bad
        except Exception as e:
            prev, bad = None, ("unreadable", f"store check failed: {type(e).__name__}: {e}")
            self.store_bad = bad
        if bad:
            self._store_alarm(bad)
        elif prev:
            self._log("info", f"[TAGS] tag store readable again ({prev[0]} cleared): {self.path}")
        return bad

    def _check_store_locked(self):
        if self.off:
            return ("unreadable", f"{self.off}: set aside at start (tags.json.corrupt.<ts>)")
        try:
            sig = self._stat_sig()
        except FileNotFoundError:
            ev = "the tags.json this proxy wrote" if self._sig is not None else self._existed_evidence()
            if ev:
                return ("missing", f"tags.json is absent but {ev} existed")
            return None                                   # a fresh mind: nothing written yet
        if sig == self._sig:
            return None
        with open(self.path, encoding="utf-8") as f:      # PermissionError / ValueError -> caller
            try:
                st = json.load(f)
            except ValueError as e:
                return ("unreadable", f"not JSON: {e}")
        try:
            self._check_schema(st)
        except ValueError as e:
            return ("unreadable", str(e))
        st["config_hash"] = self.config_hash
        self.state = st                                   # restored by an operator: authoritative
        self._sig = sig
        self._terminal = None
        return None

    def _store_alarm(self, bad):
        try:
            why = TAG_STORE_MISSING if bad[0] == "missing" else TAG_STORE_UNREADABLE
            held = self._alarm_kind() == STORE_ALARM_KIND
            if not held or not self._store_alarm_at or time.monotonic() - self._store_alarm_at >= self.alarm_rearm:
                self._alarm(why, kind=STORE_ALARM_KIND, reason=bad[1], sidecar=self.path,
                            step=("tags are OFF and no gist is written while this holds: restore the newest "
                                  "parseable tags.json.corrupt.<ts> (or a backup) as tags.json, or fix its mode; "
                                  "to declare a fresh start instead (every binding, private ones included, is "
                                  "forgotten): ferry_tag.py reset --confirm"))
                self._store_alarm_at = time.monotonic()
        except Exception as e:
            self._log("error", f"[TAGS] store alarm failed: {type(e).__name__}: {e}")

    def persist(self, force=False):
        """Atomic replace of tags.json (tmp.<pid>, 0600). Caller holds the lock.
        Ledger-only updates are batched for `flush_seconds`; any state change or
        `force` writes now. Never while the store is bad (§6.6): the file on disk is the
        evidence an operator restores from, and it is never overwritten from memory."""
        if self.store_bad:
            return False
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
            try:
                self._sig = self._stat_sig()
            except OSError:
                self._sig = None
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
        bad = self.store_bad
        if self.off:
            st = f"off:{self.off}"
        elif bad:
            st = "unreadable"                             # design §6.6: /health.tags.state
        elif self.kill_switch_on():
            st = "off:kill-switch"
        else:
            st = "on"
        with self.lock:
            n_private = sum(1 for b in (self.state.get("bindings") or {}).values() if b.get("private"))
            owners = len(self.state.get("ledger", {}))
            kinds = {k: v.get("count", 0) for k, v in self.state.get("kinds", {}).items()}
            pinned = self._pinned_est()
            n_pins = len(self.state.get("pins") or {})
        detail = {name: {"wrapped": r.wrapped, "source_prefix": r.source_prefix, "reply_tools": r.reply_tools,
                         "tail_version": r.tail_version, "policy": r.policy}
                  for name, r in self.rules.items()}
        return {"state": st, "switch_path": self.kill_switch, "sidecar": self.path,
                "rules": list(self.rules), "rule_detail": detail, "owners": owners, "kinds": kinds,
                "pinned_est": pinned, "pin_budget": self.pin_budget, "target": self.target,
                "set_by": self.pin_set_by, "pins": n_pins, "spool": self.spool_path,
                "spool_trust": self.spool_trust(), "private": n_private, "discards": self._discards,
                "store": bad[0] if bad else ("unreadable" if self.off else "ok"),
                "reason": bad[1] if bad else None}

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
            bad = self.check_store()                      # fail closed (§6.6); reads only
            if self.kill_switch_on():
                d.reason = "off:kill-switch"
                return d
            if self.off:
                d.reason = f"off:{self.off}"
                return d
            if bad:
                d.reason = f"off:tag-store-{bad[0]}"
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
        # Pins (§6.4, §3.6; T14): a pinned group curation evicted rides the wire again,
        # the RAW group re-inserted verbatim after the ack. On top of the removal wire,
        # else the un-overlaid list; a refused re-insertion leaves the removal wire.
        try:
            pinned = self._reinsert_pins(d, wire if wire is not None else current_messages,
                                         current_messages, validate)
        except Exception as e:
            self._log("error", f"[TAGS] pin re-insertion failed: {type(e).__name__}: {e}")
            self._row("error", f"tags: pin re-insertion failed: {type(e).__name__}", session=d.session)
            pinned = None
        return pinned if pinned is not None else wire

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
            private_keys = self._private_keys()
            # Private wins over pinned (§6.6 "private refuses pinned"; a stated decision for a
            # pin that predates the private tag): a private page is never re-inserted verbatim.
            pins = {g: dict(p) for g, p in (self.state.get("pins") or {}).items()
                    if not (set(p.get("keys") or []) & private_keys)}
        if not pins or not d.keys:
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
        for gid, p in pins.items():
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
        self._note_reinserted(d, base, chosen, at, raw)
        self._log("info", f"[TAGS] overlay: re-inserted {len(chosen)} pinned group(s) "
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

    def _find_pointers(self, summary, pages):
        """-> ['archive_X.jsonl#Ln', ...] one per page, or None: the archive lines the
        prefix's slugs point at whose {role, content} equal the pages, consecutively.
        Read-only over the archive; bounded by the lines the prefix names."""
        cands = []
        for line in (summary or "").split("\n"):
            m = SLUG_PTR_RE.search(line)
            if m:
                first = int(m.group("first"))
                last = int(m.group("last") or first)
                cands.extend((m.group("file"), n) for n in range(first, last + 1))
        if not cands or not pages:
            return None
        want = [match_key(p.get("role"), p.get("content")) for p in pages]
        cache = {}

        def rec(fname, n):
            if fname not in cache:
                try:
                    with open(os.path.join(self.archive_dir, fname), encoding="utf-8") as f:
                        cache[fname] = f.read().split("\n")  # never splitlines(): U+2028 (F6)
                except OSError:
                    cache[fname] = []
            lines = cache[fname]
            if not 1 <= n <= len(lines):
                return None
            try:
                r = json.loads(lines[n - 1])
                return match_key(r.get("role"), r.get("content"))
            except ValueError:
                return None

        for (fname, n) in cands:
            if rec(fname, n) == want[0] and all(rec(fname, n + j) == want[j] for j in range(1, len(want))):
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
        pinned_keys = self._pinned_keys()
        if pinned_keys:
            removed = [m for m in removed
                       if not any(k in pinned_keys for k in (d.keys or [])[m["start"]:m["end"]])]
        # `private` beats everything (§3.5): a private group is never removed, so it is
        # never a kind's verbatim example either (§6.6).
        private_keys = self._private_keys()
        if private_keys:
            removed = [m for m in removed
                       if not any(k in private_keys for k in (d.keys or [])[m["start"]:m["end"]])]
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
                     outcome=f"kept: {counter} key={self._key_out(key)} (not recognised, FULL)", provenance="rule")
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
                     outcome=f"kept: {kind} found something ({why}) key={self._key_out(key)}", provenance=f"rule:{kind}")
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
        for op in ops:
            oid = op["op_id"]
            if oid in done or oid in self._terminal:
                continue                                  # a replayed line: a no-op (§3.7 order)
            done.add(oid)
            r = self._apply_op(d, op, payload)
            results.append(r)
            if r["outcome"] == "applied":
                applied_ops.append(oid)
                self._receipt(**{k: v for k, v in r.items() if k not in ("id", "ts")})
                r["id"] = self.state["receipts"][-1]["id"]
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
            if r["outcome"] != "applied":
                self._terminal.add(r["op_id"])
            self.tag(d.session, op=r["op"], op_id=r["op_id"], owner=d.owner,
                     applied_ts=r.get("applied_ts"), applied_at_ord=r.get("applied_at_ord"),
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
        for k in ("tag", "target", "groups", "n", "tokens_est", "pinned_est", "pin_budget", "by", "agreed", "via", "why",
                  "private_n", "unpinned", "prefix_changes", "gist_removed_at"):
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
        for k in ("line", "set", "from_find"):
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
        tag = op.get("tag")
        if verb in ("add", "rm"):
            if not isinstance(tag, str) or not TAG_NAME_RE.match(tag):
                r["outcome"] = "failed:bad-tag-name"
                return r
            if tag == "pinned":                            # a pin is a tag + a cap: one code path
                verb = "pin" if verb == "add" else "unpin"
            elif tag == "private":                         # stage 2b: its own code path (§6.6)
                verb = "private" if verb == "add" else "unprivate"
                r["now"] = op.get("now") is True
        if op.get("now") is True and verb != "private":
            r["outcome"] = "failed:--now applies to `add private` only"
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
        handler = getattr(self, f"_op_{verb}", None)
        if handler is None:
            r["outcome"] = f"failed:unknown-op ({verb!r})"
            return r
        r = handler(d, r, groups, tag)
        # The fingerprint AFTER the op: a page private now (or before) is named by its size
        # only, never by its page key (a hash of its text: §6.6, card T20).
        r["fp"] = self._fingerprint(d, groups)
        if len(groups) > FP_MAX:
            r["fp_more"] = len(groups) - FP_MAX
        return r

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

    def _fingerprint(self, d, groups):
        """Per-group fingerprint for the receipt (review M4): the page key at the group's
        start, its first role, page count and chars. No content: enough for the mind (or
        a reviewer) to see WHICH pages an op landed on. A group holding a private page is
        SIZE ONLY (pages, chars, `private: true`): no key, no role (§6.6). Caller holds the lock."""
        raw = d.messages
        priv = self._private_keys()
        out = []
        for (s, e) in groups[:FP_MAX]:
            chars = sum(page_chars(raw[i]) for i in range(s, e))
            if priv & set(d.keys[s:e]):
                out.append({"private": True, "pages": e - s, "chars": chars})
            else:
                out.append({"key": d.keys[s], "role": raw[s].get("role"), "pages": e - s, "chars": chars})
        return out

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
        # `private` refuses `pinned` (§6.6; card T12): refused before any write.
        priv = self._private_keys()
        n_priv = sum(1 for (s, e) in groups if priv & set(d.keys[s:e]))
        if n_priv:
            r["outcome"] = "refused:private"
            r["why"] = (f"{n_priv} of {len(groups)} group(s) private: private refuses pinned (a private page "
                        f"is never re-inserted verbatim by a pin)")
            return r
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
                 # every thunked set whose whole restore would no longer fit (§6.4): sets are stage 3
                 would_not_fit=[])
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

    # -- private (design §6.6; card T20, U4) --------------------------------------------
    def _op_private(self, d, r, groups, tag=None):
        """Tag `private` on whole closed groups. Every page's binding gets `private: true`
        and its size; the archive line of every page whose GIST is in a stored prefix is
        found (by content, read-only) and kept as `pointers`, so the gist can be rewritten
        to `[private, N tokens] → ptr` at the stated point:

          default  the next curation (the curation thread rewrites every stored prefix and
                   persists proxy-state.json; the first request after it carries no gist);
          --now    this very request, before find_match: the stored prefixes are rewritten
                   and persisted now, the wire prefix changes once (prefix_changes 1, one
                   uncached request).

        A pin on any of these pages is RELEASED (private wins: a stated decision, the
        design says only that private refuses pinned). The archive is never rewritten
        (append-only, pointers stable): an archived record's privacy is authoritative in
        the binding. Caller holds the lock."""
        raw, now = d.messages, r.pop("now", False)
        keys = {k for (s, e) in groups for k in d.keys[s:e]}
        pins = self.state.setdefault("pins", {})
        bindings = self.state.setdefault("bindings", {})
        released = [gid for gid, p in pins.items() if set(p.get("keys") or []) & keys]
        for gid in released:
            for k in pins.pop(gid).get("keys", []):
                b = bindings.get(k)
                if b:
                    if "pinned" in b.get("tags", []):
                        b["tags"].remove("pinned")
                    b.pop("pin", None)
        try:
            cands = self._gist_slugs(self._prefix_text())
        except Exception as e:                            # never a reason to apply less privacy
            self._log("error", f"[TAGS] stored prefixes unreadable for late private: {type(e).__name__}: {e}")
            cands = []
        n_new, gisted, cache = 0, [], {}
        for (s, e) in groups:
            for i in range(s, e):
                b = self._binding(d.keys[i])
                if not b.get("private"):
                    n_new += 1
                    b["private_op"] = r["op_id"]          # whose receipt a later rewrite completes
                b["private"] = True
                if "private" not in b["tags"]:
                    b["tags"].append("private")
                b["tokens_est"] = page_chars(raw[i]) // 4
                tids = [x.get("id") for x in _blocks(raw[i])
                        if x.get("type") == "tool_use" and isinstance(x.get("id"), str) and x.get("id")]
                if tids:                                  # a curation's ack may carry these verbatim
                    b["tool_use_ids"] = sorted(set(b.get("tool_use_ids") or []) | set(tids))
                ptrs = self._archive_matches(cands, raw[i], cache)
                b["pointers"] = sorted(set(b.get("pointers") or []) | set(ptrs))
                gisted.extend(ptrs)
        r.update(outcome="applied", groups=len(groups), n=sum(e - s for (s, e) in groups), private_n=n_new,
                 applied_ts=d.ts, applied_at_ord=d.n, gist_lines=len(gisted), unpinned=len(released),
                 transcript_note=TRANSCRIPT_NOTE, files=GIST_FILES)
        if released:
            r["pinned_est"] = self._pinned_est()
        try:
            in_flight = bool(self._in_flight())
        except Exception:
            in_flight = True                              # on doubt: the landing completes the receipt
        pend = self.state.setdefault("private_pending", [])
        if not gisted and not in_flight:
            r["gist_removed_at"] = ("none: no gist of these pages is in any stored prefix (not curated yet: "
                                    "their curation writes `[private, N tokens] → ptr`)")
            r["prefix_changes"] = 0
            return r
        if gisted and now and self._scrub is not None:
            try:
                lines, entries = self._scrub(self._private_ptrs_locked())
                r.update(gist_removed_at=f"now ({d.ts})", prefix_changes=1 if lines else 0,
                         gist_lines_removed=lines, prefixes_rewritten=entries)
                if in_flight:
                    # The stored prefixes are rewritten; the curation in flight is not stored yet.
                    r["gist_removed_at"] += f" in every stored prefix; then {GIST_IN_FLIGHT}"
                    if r["op_id"] not in pend:
                        pend.append(r["op_id"])
                return r
            except Exception as e:                        # fall back to the default point, said so
                self._log("error", f"[TAGS] --now prefix rewrite failed: {type(e).__name__}: {e}")
                r["now_failed"] = f"{type(e).__name__}: the rewrite falls back to the next curation"
        r["gist_removed_at"] = GIST_NEXT_CURATION if gisted else GIST_IN_FLIGHT
        if r["op_id"] not in pend:
            pend.append(r["op_id"])
        return r

    def _op_unprivate(self, d, r, groups, tag=None):
        """`rm private`: future curations gist these pages again. Lines already rewritten
        stay `[private, N tokens]` (nothing is restored)."""
        r.pop("now", None)
        bindings = self.state.setdefault("bindings", {})
        n = 0
        for (s, e) in groups:
            for k in d.keys[s:e]:
                b = bindings.get(k)
                if b and b.get("private"):
                    n += 1
                    b["private"] = False
                    b.pop("pointers", None)
                    if "private" in b.get("tags", []):
                        b["tags"].remove("private")
                    if not b["tags"] and not b.get("pin"):
                        del bindings[k]
        r.update(outcome="applied", groups=len(groups), n=n, applied_ts=d.ts, applied_at_ord=d.n,
                 note="lines already rewritten stay [private, N tokens]; no gist is restored")
        return r

    @staticmethod
    def _gist_slugs(text):
        """-> [(file, line)] for every per-turn slug line that CARRIES A GIST in `text`
        (one pointer, not `[private, ...]`, not an `[archived] N turns` range)."""
        out = []
        for ln in (text or "").split("\n"):
            if not ln.startswith("- [") or ln.startswith(PRIVATE_SLUG_LEAD) or ln.startswith("- [archived]"):
                continue
            m = SLUG_PTR_RE.search(ln)
            if m and not m.group("last"):
                out.append((m.group("file"), int(m.group("first"))))
        return out

    def _archive_matches(self, cands, page, cache):
        """-> every 'archive_X.jsonl#Ln' among `cands` whose record {role, content} equals
        `page`, both sides normalised as archived (inline media, cache_control: review F5).
        Read-only over the archive."""
        want = match_key(page.get("role"), page.get("content"))
        out = []
        for (fname, n) in cands:
            if fname not in cache:
                try:
                    with open(os.path.join(self.archive_dir, fname), encoding="utf-8") as f:
                        cache[fname] = f.read().split("\n")  # never splitlines(): U+2028 (F6)
                except OSError:
                    cache[fname] = []
            lines = cache[fname]
            if not 1 <= n <= len(lines):
                continue
            try:
                rec = json.loads(lines[n - 1])
            except ValueError:
                continue
            if match_key(rec.get("role"), rec.get("content")) == want:
                out.append(f"{fname}#L{n}")
        return out

    def _key_out(self, key):
        """A page key for a tag row: "private" for a private page (size-only, §6.6)."""
        b = (self.state.get("bindings") or {}).get(key)
        return "private" if b and b.get("private") else key

    def _private_keys(self):
        return {k for k, b in (self.state.get("bindings") or {}).items() if b.get("private")}

    def _private_ptrs_locked(self):
        out = {}
        for b in (self.state.get("bindings") or {}).values():
            if b.get("private"):
                for p in b.get("pointers") or []:
                    out[p] = int(b.get("tokens_est") or 0)
        return out

    def private_pointers(self):
        """{'archive_X.jsonl#Ln': tokens_est} for every private page whose gist was found in
        a stored prefix: what the stated-point rewrite replaces. Never raises."""
        try:
            with self.lock:
                return self._private_ptrs_locked()
        except Exception as e:
            self._log("error", f"[TAGS] private pointers unreadable: {type(e).__name__}: {e}")
            return {}

    def curation_private(self, raw, hashes, current_messages):
        """THE PRIVACY DECISION for one curation (§3.9, §6.6). -> None (no private page:
        curation runs exactly as before) or {"all": bool, "idx": [...], "ptrs": {...}}:
        `idx` = indices into `current_messages` (what curation cuts) of private pages, by
        identity with the raw request; `ptrs` = archive lines whose gist must go (late
        private). FAILS CLOSED: a bad tag store or ANY exception here -> {"all": True}: no
        page of this cycle gets a gist. Not gated on the decision being live: the kill
        switch stops overlays and ops, never makes a private gist appear (stated decision)."""
        try:
            return self._curation_private(raw, hashes, current_messages)
        except Exception as e:
            self._log("error", f"[TAGS] privacy decision failed, FAIL CLOSED (no gists this cycle): "
                               f"{type(e).__name__}: {e}")
            self._row("error", f"tags: privacy decision failed: {type(e).__name__}; no gists this cycle")
            return {"all": True, "idx": [], "ptrs": {}, "why": f"privacy decision failed: {type(e).__name__}"}

    def _curation_private(self, raw, hashes, current_messages):
        with self.lock:
            bad = self.store_bad or (("unreadable", self.off) if self.off else None)
            if bad:
                return {"all": True, "idx": [], "ptrs": {}, "why": f"tag store {bad[0]}: {bad[1]}"}
            bindings = {k: dict(b) for k, b in (self.state.get("bindings") or {}).items() if b.get("private")}
        return private_decision(bindings, raw, hashes, current_messages)

    def keys_for(self, raw, hashes, current_messages):
        """Page key of every message of `current_messages` (what curation cuts), by identity
        with the raw request; None for one that is not a raw page (the injected prefix).
        Never raises (-> [] on any doubt: reconcile_curation then fails closed)."""
        try:
            keys = self.page_keys_of(hashes)
            if len(keys) != len(raw):
                return []
            by_id = {id(m): k for m, k in zip(raw, keys)}
            return [by_id.get(id(m)) for m in current_messages]
        except Exception:
            return []

    @staticmethod
    def _batch_ptrs(batch, batch_tokens):
        """Every archive line of `batch` -> tokens: the fail-closed rewrite of one curation."""
        if not batch:
            return {}
        f, first, n = batch["file"], int(batch["first"]), int(batch["n"])
        toks = list(batch_tokens or [])
        return {f"{f}#L{first + k}": int(toks[k]) if k < len(toks) else 0 for k in range(n)}

    def _covered(self, op_id, ptrs):
        """Every page `op_id` made private has its pointers inside `ptrs` (the rewrite that
        just ran covered them). An op with no binding left (rm private) is covered."""
        for b in (self.state.get("bindings") or {}).values():
            if (b.get("private") and b.get("private_op") == op_id
                    and not set(b.get("pointers") or []) <= set(ptrs)):
                return False
        return True

    def reconcile_curation(self, batch, page_keys, batch_tokens, decided, land, ack_ids=None):
        """THE END OF ONE CURATION (review F3/F4; §6.6, U4), before its prefix can be promoted.
        Under the sidecar lock (no op applies meanwhile) the bindings are re-read: every
        evicted page of `batch` ({file, first, start, n}: messages[start+k] archived at
        file#L(first+k)) that is private NOW but was not in the curation's own decision
        (`decided`: the indices it wrote `[private]` for, or "all" for a fail-closed cycle)
        gets that pointer recorded; then `land(ptrs)` rewrites the new prefix and every
        stored prefix with the FRESH pointers, sets the entry's pending prefix and persists
        proxy-state.json; only then are receipts written: one line per pending op the rewrite
        covered (`_covered`). A bad store -> every line of this batch rewritten, no receipt,
        nothing written over the evidence. `land` is called exactly once, even on an
        exception (then fail closed for the batch). -> receipts written. Never raises.
        `ack_ids`: the tool_use ids the landing prefix's ack carries verbatim; an op whose page
        is among them gets no done receipt here (the promotion gate discards that result and
        writes its receipt: PROMOTION_DISCARDED)."""
        landed = []

        def _land(ptrs):
            landed.append(1)
            return land(ptrs)

        try:
            return self._reconcile(batch, page_keys or [], batch_tokens, decided, _land, ack_ids)
        except Exception as e:
            self._log("error", f"[TAGS] end-of-curation reconcile failed, FAIL CLOSED for this batch: "
                               f"{type(e).__name__}: {e}")
            if not landed:
                ptrs = self._batch_ptrs(batch, batch_tokens)
                ptrs.update(self.private_pointers())
                land(ptrs)
            return 0

    def _reconcile(self, batch, page_keys, batch_tokens, decided, land, ack_ids=None):
        with self.lock:
            bad = self.store_bad or (("unreadable", self.off) if self.off else None)
            if bad or (batch and not page_keys):
                land({**self._batch_ptrs(batch, batch_tokens), **({} if bad else self._private_ptrs_locked())})
                return 0
            ops, newly = [], 0
            if batch and decided != "all":
                bindings = self.state.get("bindings") or {}
                f, first, start, n = batch["file"], int(batch["first"]), int(batch["start"]), int(batch["n"])
                for k in range(n):
                    i = start + k
                    if i in decided:
                        continue                          # written `[private]` by this very curation
                    key = page_keys[i] if 0 <= i < len(page_keys) else None
                    b = bindings.get(key) if key else None
                    if b and b.get("private"):
                        p = f"{f}#L{first + k}"
                        if p not in (b.get("pointers") or []):
                            b["pointers"] = sorted(set(b.get("pointers") or []) | {p})
                            newly += 1
                            if b.get("private_op") and b["private_op"] not in ops:
                                ops.append(b["private_op"])
            ptrs = self._private_ptrs_locked()
            lines, entries = land(ptrs)
            pend = list(self.state.get("private_pending") or [])
            pend += [o for o in ops if o not in pend]
            held = self._ack_ops_locked(ack_ids)          # the promotion gate decides these
            covered = [o for o in pend if self._covered(o, ptrs) and o not in held]
            results = []
            if covered:
                ts = _now()
                results = [{"ts": ts, "op_id": oid, "op": "add", "tag": "private", "outcome": "applied",
                            "provenance": "auto", "by": "ferry", "gist_removed_at": f"next-curation (done {ts})",
                            "gist_lines_removed": lines, "prefixes_rewritten": entries,
                            "prefix_changes": 1 if lines else 0, "files": GIST_FILES} for oid in covered]
                if self._append_receipts(results):
                    pend = [o for o in pend if o not in covered]
                else:
                    results = []                          # kept pending: written at the next one
            if newly or pend != list(self.state.get("private_pending") or []):
                self.state["private_pending"] = pend
                self._dirty = True
            if self._dirty:
                self.persist(force=True)
        for r in results:
            self.tag(None, op="private-gist-removed", op_id=r["op_id"], applied_ts=r["ts"], provenance="auto",
                     outcome=f"applied gist_removed_at=next-curation lines={lines} prefixes={entries}")
        if newly:
            self._log("info", f"[TAGS] private: {newly} page(s) made private during the curation; "
                              f"their lines rewritten before the prefix was used")
        return len(results)

    def _ack_ops_locked(self, ack_ids):
        """Op ids of private pages whose tool_use is among `ack_ids`."""
        want, out = set(ack_ids or ()), []
        if not want:
            return out
        for b in (self.state.get("bindings") or {}).values():
            o = b.get("private_op")
            if b.get("private") and o and set(b.get("tool_use_ids") or []) & want and o not in out:
                out.append(o)
        return out

    def promotion_gate(self, prefix, others_text=""):
        """THE PROMOTION GATE. `prefix` = a pending curation result about to be promoted (after
        this request's ops applied); `others_text` = every OTHER stored prefix's text. -> None:
        promote it. -> a reason: DISCARD it (never stored, never sent; the next cycle curates
        again), because it carries a page that is private NOW: a carried tool_use of one in its
        ack, or a gisted index line pointing at one. Each op behind a hit gets a receipt
        (PROMOTION_DISCARDED; plus GIST_NEXT_CURATION when an older stored prefix still holds a
        gist of its pages, which keeps it pending). A gate row and a log line say so; the
        DISCARD_STRIKES-th consecutive discard raises DISCARD_ALARM_KIND, a promotion clears it.
        A bad tag store: a result whose ack carries any tool_use is discarded (privacy unknown).
        An exception: discarded (fail closed). Never raises."""
        try:
            return self._promotion_gate(prefix, others_text or "")
        except Exception as e:
            self._log("error", f"[TAGS] promotion gate failed, the pending curation is DISCARDED (fail closed): "
                               f"{type(e).__name__}: {e}")
            why = f"{DISCARD_NOTE} (the gate failed: {type(e).__name__})"
            try:
                with self.lock:
                    self._discards += 1
                    n = self._discards
                self._after_discard(why, n, 0, 0)
            except Exception:
                pass
            return why

    def _promotion_gate(self, prefix, others_text):
        with self.lock:
            bad = self.store_bad or (("unreadable", self.off) if self.off else None)
            ack = _ack_tool_ids(prefix)
            ops, still, hit_a, hit_p = [], set(), [], []
            if bad:
                if not ack:
                    return self._promoted_locked()
                hit_a = ack
                why = f"{DISCARD_NOTE} (tag store {bad[0]}: privacy unknown and its ack carries a tool_use)"
            else:
                priv = [b for b in (self.state.get("bindings") or {}).values() if b.get("private")]
                ptrs = self._private_ptrs_locked()
                tids = {t for b in priv for t in (b.get("tool_use_ids") or [])}
                text = prefix[0].get("content") if prefix and isinstance(prefix[0], dict) else ""
                hit_p = [f"{f}#L{n}" for (f, n) in self._gist_slugs(text if isinstance(text, str) else "")
                         if f"{f}#L{n}" in ptrs]
                hit_a = [t for t in ack if t in tids]
                if not hit_p and not hit_a:
                    return self._promoted_locked()
                others = {f"{f}#L{n}" for (f, n) in self._gist_slugs(others_text)}
                for b in priv:
                    o = b.get("private_op")
                    if o and (set(b.get("pointers") or []) & set(hit_p)
                              or set(b.get("tool_use_ids") or []) & set(hit_a)):
                        if o not in ops:
                            ops.append(o)
                        if set(b.get("pointers") or []) & others:
                            still.add(o)
                why = DISCARD_NOTE
            results = []
            if ops:
                ts = _now()
                results = [{"ts": ts, "op_id": o, "op": "add", "tag": "private", "outcome": "applied",
                            "provenance": "auto", "by": "ferry",
                            "gist_removed_at": PROMOTION_DISCARDED + (f"; {GIST_NEXT_CURATION}" if o in still else ""),
                            "discarded": why, "ack_blocks": len(hit_a), "gist_lines": len(hit_p),
                            "prefix_changes": 0, "files": GIST_FILES} for o in ops]
                if self._append_receipts(results):
                    pend = list(self.state.get("private_pending") or [])
                    keep = [o for o in pend if o not in ops or o in still]
                    if keep != pend:
                        self.state["private_pending"] = keep
                        self._dirty = True
                else:
                    results = []                          # kept pending: the next landing writes it
            self._discards += 1
            n = self._discards
            if self._dirty:
                self.persist(force=True)
        for r in results:
            self.tag(None, op="private-curation-discarded", op_id=r["op_id"], applied_ts=r["ts"], provenance="auto",
                     outcome=f"applied gist_removed_at=discarded ack_blocks={len(hit_a)} lines={len(hit_p)}")
        self._after_discard(why, n, len(hit_a), len(hit_p))
        return why

    def _after_discard(self, why, n, ack_blocks, lines):
        self._log("warning", f"[TAGS] {why}: never stored, never sent; the next cycle curates again "
                             f"(ack_blocks={ack_blocks} lines={lines}; consecutive discards {n})")
        self._row("gate", f"{DISCARD_NOTE}; consecutive={n}; ack_blocks={ack_blocks}; gist_lines={lines}")
        if n >= DISCARD_STRIKES and self._alarm_kind() != DISCARD_ALARM_KIND:
            self._alarm(f"tags: {n} consecutive curations discarded (private while in flight): curation is starving",
                        kind=DISCARD_ALARM_KIND, consecutive=n, strikes=DISCARD_STRIKES,
                        step="pages are being tagged private while every curation runs; tag them before the "
                             "trigger, or between curations: the next promoted curation clears this")

    def _promoted_locked(self):
        """A promotion: the consecutive-discard count ends, its alarm clears. Caller holds the lock."""
        if self._discards:
            n, self._discards = self._discards, 0
            self._log("info", f"[TAGS] a curation was promoted after {n} consecutive discard(s)")
            if self._alarm_kind() == DISCARD_ALARM_KIND:
                self._clear_alarm()
        return None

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
        """-> {"idx": [...], "extra_chars": N, "pages": n} for curation's plan, or None
        (no pin in this request). `idx` = indices into `current_messages` (what curation
        cuts) of the pinned pages still resident there; `extra_chars` = the pinned pages
        on the WIRE but not in `current_messages` (re-inserted after the ack). Both ride
        the wire after the next curation whichever side of the cut they fall, so the
        plan counts them as unevictable (design §3.9; review M1). By identity: nothing
        is copied. Never raises."""
        try:
            if not d.live or not d.keys or not d.messages:
                return None
            with self.lock:
                keys = self._pinned_keys()
            if not keys:
                return None
            pinned_ids = {id(d.messages[i]) for i, k in enumerate(d.keys) if k in keys}
            if not pinned_ids:
                return None
            idx = [i for i, m in enumerate(current_messages) if id(m) in pinned_ids]
            on_cur = {id(current_messages[i]) for i in idx}
            extra = [m for m in (wire or []) if id(m) in pinned_ids and id(m) not in on_cur]
            if not idx and not extra:
                return None
            return {"idx": idx, "extra_chars": count_chars(extra) if extra else 0,
                    "pages": len(idx) + len(extra)}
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


# ---- stage 2b, tags OFF: privacy survives the toggle (review F1/F2) --------------------------
PRIVATE_RECORD_MARKS = (b'"private": true', b'"private": "unknown"')   # an archive record's key (json.dumps)
_EVIDENCE_SCAN = {}        # archive path -> (bytes scanned, found): the scan reads only what was appended


def _archive_has_private(adir):
    """-> the name of an archive file holding a private record, or None. Incremental: each
    file is read from where the last scan stopped (an archive only grows), so this costs
    the appended bytes, not the archive. Read-only."""
    try:
        names = sorted(f for f in os.listdir(adir) if f.startswith("archive_") and f.endswith(".jsonl"))
    except OSError:
        return None
    keep = max(len(m) for m in PRIVATE_RECORD_MARKS)
    for fn in names:
        path = os.path.join(adir, fn)
        try:
            size = os.path.getsize(path)
            done, found = _EVIDENCE_SCAN.get(path, (0, False))
            if found:
                return fn
            if size < done:                                  # replaced: scan again from the start
                done = 0
            if size > done:
                with open(path, "rb") as f:
                    f.seek(max(0, done - keep))           # a mark split at the old end is still seen
                    tail = b""
                    while True:
                        chunk = f.read(1 << 20)
                        if not chunk:
                            break
                        buf = tail + chunk
                        if any(m in buf for m in PRIVATE_RECORD_MARKS):
                            found = True
                            break
                        tail = buf[-keep:]
                _EVIDENCE_SCAN[path] = (size, found)
            if found:
                return fn
        except OSError:
            continue
    return None


def store_evidence(data_dir):
    """-> the name of a file proving a tag store existed in `data_dir`, or None (a fresh
    mind has none of them: §8 row 1). Any of:
      tags.receipts.jsonl            written only by the proxy, after its first store;
      tags.json.corrupt.<ts>         set aside by an earlier start;
      tags.json.tmp.<pid>            a persist the proxy began (review F8);
      `- [private, ` in proxy-state.json   a private index line a curation wrote (review F8);
      a `"private": true` (or "unknown") archive record   the same, in the archive (review F8).
    NOT the spool (a deviation from §6.6's text, stated): the CLI creates tags.ops.jsonl,
    so a fresh mind that queues an op before its first full-history request has a spool
    and no store; counting it locked every such mind out of tags. Read-only; never raises."""
    if os.path.lexists(os.path.join(data_dir, RECEIPTS_NAME)):
        return RECEIPTS_NAME
    try:
        for f in os.listdir(data_dir):
            if f.startswith(("tags.json.corrupt.", "tags.json.tmp.")):
                return f
    except OSError:
        pass
    try:
        with open(os.path.join(data_dir, "proxy-state.json"), "rb") as f:
            if PRIVATE_SLUG_LEAD.encode("utf-8") in f.read():
                return "proxy-state.json (a `[private, N tokens]` index line)"
    except OSError:
        pass
    fn = _archive_has_private(os.path.join(data_dir, "archive"))
    if fn:
        return f"archive/{fn} (a private record)"
    return None


def private_decision(bindings, raw, hashes, current_messages):
    """THE privacy decision from a set of bindings (Tags._curation_private and the read-only
    path share it, so tags on and tags off decide alike). `bindings`: {page key: binding};
    only those with `private` count. -> None (no private page in this request and no
    pointer to rewrite) or {"all": False, "idx": [...], "ptrs": {...}}. Raises on a hash
    count that does not match the request (the caller fails closed)."""
    priv = {k for k, b in bindings.items() if isinstance(b, dict) and b.get("private")}
    if not priv:
        return None
    ptrs = {}
    for k in priv:
        b = bindings[k]
        for p in b.get("pointers") or []:
            ptrs[p] = int(b.get("tokens_est") or 0)
    keys = Tags.page_keys_of(hashes)
    if len(keys) != len(raw):
        raise ValueError(f"{len(keys)} hashes for {len(raw)} pages")
    ids = {id(raw[i]) for i, k in enumerate(keys) if k in priv}
    idx = [i for i, m in enumerate(current_messages) if id(m) in ids]
    if not idx and not ptrs:
        return None
    return {"all": False, "idx": idx, "ptrs": ptrs}


def _read_store_readonly(data_dir):
    """-> ("absent", None) | ("missing", why) | ("ok", state) | ("unreadable", why). Reads only."""
    p = os.path.join(data_dir, "tags.json")
    if not os.path.lexists(p):
        ev = store_evidence(data_dir)
        return ("missing", f"tags.json is absent but {ev} exists beside it") if ev else ("absent", None)
    try:
        with open(p, encoding="utf-8") as f:
            st = json.load(f)
        Tags._check_schema(st)
        return ("ok", st)
    except Exception as e:
        return ("unreadable", f"{type(e).__name__}: {e}")


def readonly_private(data_dir, raw, hashes, current_messages):
    """The privacy decision when tags are OFF in ferry mode (no block, `enabled: false`, a
    config error, the module failing to start): a mind's privacy intent outlives the toggle
    (review F1/F2). The tag store is READ ONLY here (nothing is written, no alarm):
      no tags.json and no evidence one existed -> None (master's curation, byte-identical);
      tags.json with no private binding         -> None;
      private bindings                          -> the decision `_curation_private` makes;
      unreadable, wrong schema, or missing after it existed -> FAIL CLOSED: {"all": True}.
    Never raises."""
    try:
        how, st = _read_store_readonly(data_dir)
        if how == "absent":
            return None
        if how != "ok":
            return {"all": True, "idx": [], "ptrs": {}, "why": f"tags off; tag store {how}: {st}"}
        return private_decision(st.get("bindings") or {}, raw, hashes, current_messages)
    except Exception as e:
        return {"all": True, "idx": [], "ptrs": {}, "why": f"tags off; privacy decision failed: {type(e).__name__}"}


def readonly_private_count(data_dir):
    """For /health.tags with tags off: the number of private bindings the read-only path
    honours (an int), "unreadable"/"missing" (it fails closed), or None (no store, none
    expected: the key is not reported). Never raises."""
    try:
        how, st = _read_store_readonly(data_dir)
        if how == "absent":
            return None
        if how != "ok":
            return how
        return sum(1 for b in (st.get("bindings") or {}).values() if isinstance(b, dict) and b.get("private"))
    except Exception:
        return "unreadable"
