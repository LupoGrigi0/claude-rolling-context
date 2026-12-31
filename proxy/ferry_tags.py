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
  * the sidecar: $FERRY_DATA/tags.json, schema ferry-tags/1, atomic replace of
    tags.json.tmp.<pid>, mode 0600, one in-process threading.Lock, never
    proxy-state.json, never message content (hashes and counts only). Every decision
    is written at once; the seen-ledger alone waits up to `flush_seconds`. What
    changes on every request (the views) is in tags.view.json (VIEW_NAME);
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
`curation_private`'s decision), size-only receipts and tag rows, a page that is
private AND pinned (docs/PRIVATE-PINS.md), late private by a stated point (next curation, or --now), and
the FAIL-CLOSED store check (`check_store`): unreadable, wrong schema or missing after it
existed -> tags off, nothing persisted over the evidence, no gist for any page that cycle.

Stage 2a added the spool (H1b), receipts and pins under a cap. Stage 3 (the block at
the end of the class) adds named sets (open / close / add, ka-thunk / re-thunk with
map-in under a budget, per-member state), yeet as an anonymous set, priority, the
capacity guard, the mind's synopsis, the --last selector, set ops held while a curation
runs, the set-thrash gate, and what curation needs to plan honestly under an overlay
(hidden pages, mapped-in groups released first, page-key dedupe, discard kinds skipped:
`curation_pins` / `after_curation`). It never writes model-side content: every page it
puts on the wire is a raw page of the same request; the synopsis is the mind's page.

Stage 4 (design §3.8; card T9, T10, T11, T24, U3, T39) adds `minimal`: a `policy: minimal`
rule answers its EVENT (a lone new text-only user page whose whole text is the rule's
pattern, on a `main` owner) with a body that is a SELECTION of this request's raw pages:
system and tools unchanged + the working set (the closed groups of the sets its `context`
names, in ord order, private groups excluded, a partial working set never sent) + the event
group. Nothing is composed. The stretch stays minimal through the tool loop while every
tool_use matches `loop_tools` (a tool name plus a command predicate) and every tool_result
message carries only tool_result blocks; anything else breaks out to FULL until the group
closes (receipt `minimal: broke out on <what>`). The reply produced on minimal context is
labelled `produced-on:minimal:<rule>` and keeps it. A minimal request's row is its own
stream (`main:minimal:<rule>`, `<F3 key>|minimal:<rule>`); a 400/413 on a minimal body is
retried once RAW (server.py H3). `route` on a rule is recorded, never acted on (G3).

stdlib only. server.py imports it the way it imports metrics (try/except),
constructs it only when the block exists and `enabled` is true, and guards every
call site. With no block, `enabled: false`, the flag file present or the sidecar
unusable this module decides NOTHING and the wire is master's (T1, T28, T30).
"""
import base64
import calendar
import hashlib
import json
import os
import re
import stat
import threading
import time
from collections import OrderedDict

try:
    import lead_context
    import tagnames
    import tmpfiles
    from pagekey import (PAGE_KEY_VERSION, THINKING_TYPES, has_thinking, hash_message, hash_messages,
                         legacy_hashes, strip_volatile_tags, v2_hashes)
except ImportError:                                   # imported from outside proxy/
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import lead_context
    import tagnames
    import tmpfiles
    from pagekey import (PAGE_KEY_VERSION, THINKING_TYPES, has_thinking, hash_message, hash_messages,
                         legacy_hashes, strip_volatile_tags, v2_hashes)

SCHEMA = "ferry-tags/1"
SHORT_FLOOR = 6                      # len(messages) < 6 is SHORT: deltas live here (§3.2)
LEDGER_MAX_HASHES = 20000            # per owner, LRU (§3.3)
OWNERS_MAX = 8
RECEIPTS_MAX = 500
FIRED_MAX = 1000
LEFT_MAX = 5000                      # page keys per kind: discard row written, counted as a fire, counted, kept
KILL_SWITCH_NAME = "tags-kill-switch"      # the default kill switch lives in THIS mind's data dir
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
# THE VIEW FILE (card T26, 2026-12-25): what changes on EVERY request and is not a decision: the
# page keys of the last full history per owner (the CLI's --ord / --last count in them), what the
# last overlay left behind the prefix per owner, and the quota line. It used to live in tags.json,
# which was therefore rewritten whole on every request that grew the history. Same rules as
# tags.json: written by the proxy only, atomic replace, 0600, page keys and counts, no content.
VIEW_NAME = "tags.view.json"
# What became of each pin on the last request of this mind's main stream (`note_wire`), for `ferry_tag.py ls`.
# Any state but "riding" means: not, or not wholly, on the wire. The CLI looks "kill-switch" and "tags-off" up itself, too.
PINS_NAME, PINS_SCHEMA = "tags.pins.json", "ferry-tags-pins/1"
PIN_RIDING, PIN_CUT, PIN_WAITS, PIN_NOT_HERE, PIN_RETRY, PIN_OFF, PIN_REWORDED, PIN_REFUSED, PIN_SWITCH, PIN_UNKNOWN = (
    "riding", "cut-inside-group", "waiting-for-place", "not-in-this-history", "retry-without-pins", "tags-off", "reworded",
    "overlay-refused", "kill-switch", "unknown")
VIEW_SCHEMA = "ferry-tags-view/1"
APPLIED_OPS_MAX = 2000
FP_MAX = 64                              # per-group fingerprints in one receipt (the rest counted)
# Reversible, lossless ops only (§3.7). 2a: pin / unpin / add / rm. Stage 3: yeet, the
# named-set verbs (set open / close as `set-open` / `set-close`), ka-thunk, re-thunk.
OP_VERBS = ("pin", "unpin", "name", "withdraw", "add", "rm", "yeet", "set-open", "set-close", "ka-thunk", "re-thunk")
# Set ops that MOVE content on or off the wire or write the archive: queued while a
# curation thread is alive or its result has not landed, and applied after that (design §4 H8, §8; card T18).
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
VIEWS_MAX = 16                           # recorded views, one per owner (LRU; pin-rollout fix 1)
FULL_PER_OP = 3                           # heartbeats that go FULL for one waiting op (_full_for_op)
FULL_MAX, FULL_WINDOW = 9, 3600.0         # ... and for all of them together, in so many seconds
HOLDS_MAX = 3                             # requests a re-thunk waits for a record of its conversation (_re_thunk)
PRIVATE_MATCH = 1                         # how a private page was looked for in the archive (binding["match"]): by page hash
PENDING_SLUGS_MAX = 500
PIN_CAP_FRACTION = 0.25                  # the pin cap defaults to 25% of trigger (Lupo c)
DEFAULT_CAPACITY_MARGIN = 20000
STARVATION_ALARM = "pin_starvation"      # design §6.4: the alarm's name
STARVATION_KIND = "pin-starvation"       # its kind (server.py keeps it until the condition clears)
STARVATION_SUSPENDED = "pin-starvation-suspended"   # the same alarm while the kill switch is on (review S1)
SPOOL_UNTRUSTED = "spool-untrusted"
SPOOL_ALARM_KIND = "tags-spool"
# WHO ASKED (2026-12-27). A subagent's Bash has the very environment of the mind's, session id included (measured, Claude Code 2.1.285
# and 2.1.353). But the command prints a random op id, and that answer comes to Ferry in the next request of whoever ran it: a
# subagent's carries its agent id. So a request decides an op only if its own history holds the command's answer (_asker).
# A PRIVATE MARK THAT WAS NOT PUT (`tags-private-undone`): the alarm stands until that is not so any more (_undone_check). What it is about
# stands in tags.json `private_undone`, {op id: when, why, whose, page keys if known}: no words. At most so many, the oldest go.
# A CONTRACT (the Observatory reads it, docs/PRIVATE-PINS.md section 7): helper, keys ([]: no page known), session, why, ts, seen, asked. Names and meanings
# stay; fields may be added. The keys are HERE (0600) and not in the alarm: /health answers every login of the machine, and a key is a hash of the page's text.
# A HELPER'S refusal has an alarm of its own, low and for an hour: nothing of the mind's is open that she believes private, and the helper was told.
UNDONE_KIND, UNDONE_MAX = "tags-private-undone", 50
UNDONE_HELPER_KIND, UNDONE_SHOWN, UNDONE_KEYS = "tags-helper-undone", 10, 1000
UNDONE_DAYS, UNDONE_HELPER_DAYS = 7.0, 1 / 24   # after so long without its conversation (or, no page known, at all) it is about nobody any more
ASKER_WAIT = 900.0                        # s; the longest foreground command of Claude Code is 600 s. Then the op fails, and says so
ASKER_UNKNOWN = ("failed:asker-unknown (15 minutes, and the answer of this command is in no request of the conversation it was typed in: was its "
                 "output hidden, or cut away? Run it again and let it print; or say whose turn is meant with --session ID)")
PAGE_KEY_RE = re.compile(r"[0-9a-f]{16}\.[1-9][0-9]*")
COMMAND_TOOLS = ("Bash", "PowerShell")
BANG_IN = re.compile(r"\s*<bash-input>(.*?)</bash-input>\s*", re.S)
BANG_OUT = re.compile(r"\s*<bash-stdout>(.*)</bash-stdout>\s*(?:<bash-stderr>.*</bash-stderr>\s*)?", re.S)
OWN_TURN = "the words are in the turn this was asked in: applied when that turn is over, at the next message to the mind"
SUBAGENT_WHY = ("a helper (subagent) asked for this. A helper cannot mark a page: its own conversation is one turn that is not finished, and "
                "Ferry does not take the mind's turn for it. What the helper was told and said gets an index line like any other")
REJECTED_NAME = "tags.ops.rejected"      # spool lines that are not ops, kept verbatim (review S2)
# Opening the spool never follows a symlink (a link to any same-uid 0600 file had its
# target read and, in v1, truncated) and never blocks on a FIFO. 0 where unsupported.
_O_SAFE = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
PAGE_KEY_RE = re.compile(r"[0-9a-f]{16}\.[0-9]+")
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
# LATE PRIVATE AFTER PROMOTION (private-recurate; Crossing + Forge + Hark, 2026-12-19). A page
# made private AFTER a curation was promoted, whose tool_use that curation carried VERBATIM into
# its stored ack: the index lines are scrubbed, but a stored ack is NEVER edited (editing breaks
# tool pairing or thinking signatures). Instead:
#   1. it FORCES A RE-CURATION of the raw history (the existing curation machinery, marked
#      `private["recurate"]`): its cut is normal planning's, walked back by the private cut so the
#      new ack carries no private tool_use (no cap of its own; review F3);
#   2. while that is pending, a request whose matched prefix carries such an ack ships the RAW
#      history (the prefix is dropped), unless the raw body would exceed the provider window
#      (raw chars/4 > the ruler: min(trigger x RECURATE_GUARD_FACTOR, window x
#      RECURATE_WINDOW_FACTOR) when FERRY_WINDOW is known, else trigger x 1.2; or the raw-size
#      alarm is up): then the prefix is KEPT and the receipt states that window honestly
#      (RECURATE_KEPT); every such receipt names the ruler (`guard_ruler`);
#   3. a re-curation for which no legal cut carries no private tool_use raises
#      RECURATE_IMPOSSIBLE_KIND once and is never retried in a loop;
#   4. every forced re-curation counts toward DISCARD_ALARM_KIND's counter (a forced one's own
#      promotion does not reset it), and none is forced at DISCARD_STRIKES: a stream of late
#      privates cannot loop curation.
# WHAT "PENDING" IS (review F7: the description said per matched prefix; the code is, and
# stays, ONE GLOBAL window): `state["recurate"]` is a single record for the whole proxy --
# `ids` the UNION of the private tool_use ids seen in any matched ack, `ops` every op that
# opened or fed it, `mode` the window the LAST such request got, `attempts` the forced
# re-curations. It closes (RECURATE_LANDED) only when NO stored prefix's ack carries any private
# tool_use. What is decided per request is the drop/keep itself: that request's matched prefix
# (server.py: its ack against the current private ids) and the guard on its own raw body.
RECURATE_SCOPE = ("global: one window for the proxy; ids = the union of the private tool_use ids seen in "
                  "matched acks; drop/keep is decided per request on its matched prefix; closes when no "
                  "stored prefix carries any private tool_use")
RECURATE_DROPPED = "private from {ts}; prefix dropped until the re-curation lands"
RECURATE_KEPT = ("pending re-curation; the stored ack still carries it until the next curation lands "
                 "(at most one cycle + landing timeout)")
RECURATE_LANDED = "re-curation landed (done {ts}): no stored prefix carries it"
# Review F5: the op's receipt says what THIS request actually sends when its matched prefix
# carries none of it (no window opens, no re-curation is forced; a dead older prefix whose ack
# carries it is removed, never edited).
RECURATE_CLEAN = ("the matched prefix was clean (its ack carries no private tool_use): it is sent; no "
                  "re-curation forced")
RECURATE_NOMATCH = "no stored prefix matched: the raw history is sent; no re-curation forced"
RECURATE_IMPOSSIBLE_KIND = "private-recurate-impossible"
RECURATE_GUARD_FACTOR = 1.2
# Review F2: the guard's ruler is the PROVIDER window when Ferry knows it (FERRY_WINDOW):
# min(trigger x RECURATE_GUARD_FACTOR, window x RECURATE_WINDOW_FACTOR); else trigger x 1.2.
RECURATE_WINDOW_FACTOR = 0.9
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


def _read_all(fd):
    chunks = []
    while True:
        b = os.read(fd, 65536)
        if not b:
            return b"".join(chunks)
        chunks.append(b)


def frame_est(payload):
    """system + tools, chars/4: the frame no curation can evict (floor_est, §6.4). With the carry on, the latest
    copy of each CLAUDE.md file in the messages too: evicted, then put back on every request
    (lead_context.py). With it off they are pages like any other, and the first curation takes them away."""
    if not isinstance(payload, dict):
        return 0
    chars = lead_context.newest_chars(payload.get("messages")) if lead_context.CARRYING else 0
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


def json_text(obj, separators=(",", ":"), **kw):
    """`obj` as JSON text that UTF-8 can always hold. A page is whatever JSON Claude Code sent, and JSON can
    carry half of a surrogate pair (a sender's name cut inside an emoji): Python keeps it as a lone
    surrogate, and writing it out as UTF-8 raises. Then, and only then, everything is escaped
    (`\\ud83d`), which every JSON reader turns back into the same string."""
    s = json.dumps(obj, ensure_ascii=False, separators=separators, **kw)
    try:
        s.encode("utf-8")
    except UnicodeEncodeError:
        s = json.dumps(obj, ensure_ascii=True, separators=separators, **kw)
    return s


def utf8(text):
    """The bytes to HASH a text by: UTF-8, a lone surrogate encoded instead of raising."""
    return text.encode("utf-8", "surrogatepass")


ABSENT = object()                        # merge3: there is no such record


def _same(x, y):
    return x is y or (x is not ABSENT and y is not ABSENT and json.dumps(x, sort_keys=True) == json.dumps(y, sort_keys=True))


def merge3(base, mine, theirs):
    """Two versions of one JSON value that began as `base`: whoever changed it wins; objects field by field; both
    changed the same thing: mine. ABSENT for a value that is not there, on either side of the call."""
    if _same(mine, base):
        return theirs
    if _same(theirs, base) or _same(theirs, mine) or not (isinstance(mine, dict) and isinstance(theirs, dict)):
        return mine
    base, out = base if isinstance(base, dict) else {}, {}
    for k in dict.fromkeys([*mine, *theirs]):
        v = merge3(base.get(k, ABSENT), mine.get(k, ABSENT), theirs.get(k, ABSENT))
        if v is not ABSENT:
            out[k] = v
    return out


class EveryPointer(dict):
    """The pointers of the private pages when nobody can tell which they are: every one there is. (Their sizes are not known: 0.)"""

    def __bool__(self):
        return True

    def __contains__(self, _ptr):
        return True

    def __missing__(self, _ptr):
        return 0


def _archive_lock():
    """curation.ARCHIVE_LOCK (one lock over every archive writer, §3.9), or None."""
    try:
        import curation as _cur
        return _cur.ARCHIVE_LOCK
    except Exception:
        return None


def _ledger_run():
    """{"run": this process} for a ledger entry, as curation writes it; {} without that module."""
    try:
        import curation as _cur
        return {"run": _cur.RUN_ID}
    except Exception:
        return {}


def is_private(group, private_keys):
    """A set group holds a private page: any of its page keys is bound `private` (stage
    2b, Tags._private_here()). Stage 3 counts it in a ka-thunk / yeet receipt's
    `private_n`; the archive flags and the curation slugs read the same keys."""
    return bool(private_keys) and any(k in private_keys for k in (group.get("keys") or []))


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
    """any(b["type"] == btype for b in _blocks(msg)), without building the list: this is asked of every
    page of the history several times per request."""
    c = msg.get("content", "")
    if isinstance(c, str):
        return btype == "text"
    if isinstance(c, list):
        for b in c:
            if isinstance(b, dict) and b.get("type") == btype:
                return True
    return False


def _text_only(msg):
    """The page's text after `strip_volatile_tags`, or None when any block is not
    text (tool_result, tool_use, image): the `only_content` definition (§3.5)."""
    out = []
    for b in _blocks(msg):
        if b.get("type") != "text" or not isinstance(b.get("text"), str):
            return None
        out.append(strip_volatile_tags(b["text"]))
    return "".join(out)


# Claude Code's injected blocks (pagekey.VOLATILE_TAGS_RE's names), matched by their OPENING
# tag alone: an unclosed one counts too. Minimal (stage 4) never strips them: a reminder
# beside the keepalive prompt can carry a human's words (review B1, 2026-12-19).
VOLATILE_OPEN_RE = re.compile(r"<(system-reminder|local-command-caveat|local-command-stdout|"
                              r"available-deferred-tools)\b")


def volatile_page(msg):
    """Does this page carry one of the blocks a page key ignores (pagekey.normalize_content's own places: string
    content, any block's `text`, any block's nested `content`)? Then its key does not say what it says: a page
    that is nothing but a <system-reminder> has the key of every other such page with its ordinal.

    Two ways a key can stand for another text. By construction: another conversation holds the same words with
    another reminder. A PRECAUTION: Claude Code drops or changes a reminder in an old message; that is
    UNOBSERVED (as of 2026-12-25: 10 sessions, about 640 request pairs, 2.1.353 and 2.1.285)."""
    return _volatile(msg.get("content", ""))


def _volatile(c):
    """(Not inside volatile_page: a function in a function that calls itself is a cycle, one more for each page.)"""
    if isinstance(c, str):
        return VOLATILE_OPEN_RE.search(c) is not None
    if not isinstance(c, list):
        return False
    for b in c:
        if isinstance(b, dict):
            t = b.get("text")
            if (isinstance(t, str) and VOLATILE_OPEN_RE.search(t)) or _volatile(b.get("content")):
                return True
    return False


def _raw_blocks(msg):
    """-> (texts, others): the RAW text of every text block (nothing stripped, order kept)
    and the type of every block that is not a text block with a string text."""
    c = msg.get("content", "")
    if isinstance(c, str):
        return [c], []
    texts, others = [], []
    for b in (c if isinstance(c, list) else [c]):
        if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str):
            texts.append(b["text"])
        else:
            others.append(str(b.get("type")) if isinstance(b, dict) else type(b).__name__)
    return texts, others


def _result_carries_more(block):
    """A tool_result whose content could carry more than the tool's own output (review M1):
    more than one block, a block that is not text, or any Claude Code injected block
    (a <system-reminder> riding inside the result can carry a human's words). -> True."""
    c = block.get("content")
    if c is None:
        return False
    if isinstance(c, str):
        return VOLATILE_OPEN_RE.search(c) is not None
    if not isinstance(c, list):
        return True
    if len(c) > 1:
        return True
    for x in c:
        if not (isinstance(x, dict) and x.get("type") == "text" and isinstance(x.get("text"), str)):
            return True
        if VOLATILE_OPEN_RE.search(x["text"]):
            return True
    return False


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


# SYSTEM PAGES INSIDE A TURN (2026-12-26). Claude Code puts `role: system` messages into turns itself: task reminders,
# hooks that add text, notes about the budget or the environment. In one mind's archive 603 of 917 turns had one, and
# none of those could be tagged: the roles were taken to alternate strictly. Counted there, 1,464 system pages:
#   after a tool_result, before the next assistant page  1,353     OBSERVED
#   after the opening user page                            111     OBSERVED
#   at the very end of a request, as the newest page               OBSERVED (recorded requests, 2.1.285 and 2.1.353)
#   after the last assistant page (REPLY, system, USER)      0     the API refuses one with content there; one that only
#                                                                  sets the effort (empty content) may stand anywhere
#   between a tool_use and its tool_result                   0     the API refuses it
#   two in a row                                             0     the API takes it
# All are accepted. One after the last reply belongs to THAT turn: a turn ends at the next user message (segment).


def is_closed(messages, s, e):
    """A closed group: user and assistant pages alternate, the last of them is an assistant turn with no tool_use,
    every tool_use has its tool_result inside the group. `system` pages may stand anywhere behind the first page and
    are part of it: they are pinned, private, hidden and put back with it, where they stood."""
    last = e - 1
    while last > s and messages[last].get("role") == "system":
        last -= 1
    if last <= s or messages[last].get("role") != "assistant" or _has(messages[last], "tool_use"):
        return False
    uses, results, turn = set(), set(), "user"
    for i in range(s, last + 1):
        m = messages[i]
        if m.get("role") == "system" and i > s:
            continue
        if m.get("role") != turn:
            return False
        turn = "assistant" if turn == "user" else "user"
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
    would pass; this is the check that catches it (card T14's control). A `system` page between the two is passed
    over: an overlay moves whole groups, so it can only be there because Claude Code put it there."""
    for i, m in enumerate(messages):
        if not _has(m, "tool_result"):
            continue
        res = {b.get("tool_use_id") for b in _blocks(m) if b.get("type") == "tool_result"}
        k = i - 1
        while k >= 0 and messages[k].get("role") == "system":
            k -= 1
        if k < 0:
            return False
        uses = {b.get("id") for b in _blocks(messages[k]) if b.get("type") == "tool_use"}
        if not res <= uses:
            return False
    return True


def alternates(messages, raw=None):
    """May this body be sent as far as its roles go: user and assistant pages take turns (`system` pages between them do
    not count) and a `system` page is not first. `raw`: the history as Claude Code sent it. Two pages of one role are no
    fault of the overlay where they stand there, too, one right after the other: an interrupted turn and the next
    message. Without that, one such pair in the kept tail refused every pin until a curation took it away."""
    prev, at = None, None
    for i, m in enumerate(messages):
        if m.get("role") == "system":
            if prev is None and not (raw and m is raw[i]):
                return False
            continue
        if prev is not None and m.get("role") == messages[prev].get("role"):
            if at is None:
                at = {id(x): k for k, x in enumerate(raw or ())}
            run = [at.get(id(messages[k])) for k in range(prev, i + 1)]
            if None in run or run != list(range(run[0], run[0] + len(run))):
                return False
        prev = i
    return True


def archived_content(content):
    """A page's content as curation ARCHIVES it, for matching a live page to its archive record
    (review F5): every inline base64 image -> {type: ferry_blob, media_type, sha256 of the
    decoded bytes} (curation._externalize_media's record, computed here WITHOUT writing a blob),
    and no `cache_control` on any block (Claude Code moves it between requests), and no thinking
    block (Claude Code strips them from the live page at a model change; the record keeps them:
    a late `private` must still find the gist line of a page archived under the other model).
    Applied to both sides of a comparison, so a record and the page it came from compare equal."""
    if not isinstance(content, list):
        return content
    out = []
    for b in content:
        if isinstance(b, dict):
            if b.get("type") in THINKING_TYPES:
                continue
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


def thinking_of(content):
    """The thinking blocks of a page as one string ("" when none): only to tell apart two archive
    records that match_key calls equal."""
    t = [b for b in content if isinstance(b, dict) and b.get("type") in THINKING_TYPES] \
        if isinstance(content, list) else []
    return json.dumps(t, sort_keys=True) if t else ""


def match_key(role, content):
    """The comparison key of a page or an archive record: role + archived_content."""
    return json.dumps({"role": role, "content": archived_content(content)}, sort_keys=True, ensure_ascii=False)


def page_chars(msg):
    try:
        return len(json.dumps(msg.get("content", ""), ensure_ascii=False))
    except Exception:
        return 0


def pages_chars(msgs):
    """sum(page_chars(m) for m in msgs), the same number, in ONE dump of the list minus its brackets
    and its ", " separators: a dump per page was most of what `resolve` cost on a long history
    (every page of the wire, every request). Any page that does not serialise: page by page."""
    msgs = list(msgs)
    if not msgs:
        return 0
    try:
        return len(json.dumps([m.get("content", "") for m in msgs], ensure_ascii=False)) - 2 * len(msgs)
    except Exception:
        return sum(page_chars(m) for m in msgs)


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
        (False, reason): a found-something reply, a tool, a long reply (§3.5, T32). A junk group that holds a
        `system` page is not junk whole (SYSTEM_IN_KIND): that page can say something, and a discard keeps no copy."""
        if any(messages[i].get("role") == "system" for i in range(s, e)):
            pages = [messages[i] for i in range(s, e) if messages[i].get("role") != "system"]
            ok, why = self.reply_ok(pages, 0, len(pages))
            return (False, SYSTEM_IN_KIND) if ok else (False, why)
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
        # Non-builtin fixed-marker rules (text_prefix / text_regex): a `minimal` rule is
        # built by build_minimal_rules (stage 4; it answers the EVENT, it never removes
        # history, so it is not a kind here); a yeet rule decides nothing. Ignored, not
        # refused -- the proxy never breaks a mind over a rule it does not act on yet.
        # hooks/ferry_config.py REFUSES the yeet and non-builtin discard ones ("not
        # implemented in this Ferry", card T34a/T31), so a block that reaches here does
        # not carry them.
    return rules, preface, "<cross-session-message ", aux


# ---------------------------------------------------------------------------
# stage 4: minimal rules (design §3.5, §3.8; card T9, T10)
# ---------------------------------------------------------------------------

# A command a minimal loop's command_regex can never admit (review M3): a second command
# (newline, ; & |), a substitution ($( ), backticks) or a redirection (< >). Such a command stays
# minimal only when it is listed verbatim in `command_exact`.
UNSAFE_COMMAND_RE = re.compile(r"[\n\r`<>;&|]|\$\(")
# Tools that read a subject (review S7): tool -> (input field, predicate key). A loop_tools entry
# for one carries `<key>_exact: [...]` and/or `<key>_regex`, never a bare name.
LOOP_SUBJECTS = {"Read": ("file_path", "path"), "Grep": ("path", "path"), "WebFetch": ("url", "url"),
                 "WebSearch": ("query", "query")}
MINIMAL_LABEL = "produced-on:minimal:"     # the label a reply produced on minimal context keeps (Crossing F-5)
DEFAULT_MINIMAL_MAX_TOKENS = 60000
DEFAULT_MINIMAL_MAX_STEPS = 8
DEFAULT_MINIMAL_LABEL_MAX = 200           # produced-on:minimal labels kept per owner (review S3)
OFF_WIRE_NOTE = ("these pins are not (or not wholly) in your context for the reason given with each. Nothing is lost: `ferry_tag.py "
                 "ls` shows the pointer, ferry-fetch brings the page. A group the cut fell into rides again after the next "
                 "curation; one whose pages were reworded must be pinned again")
SYSTEM_IN_KIND = "a system message stands in the turn"
RETURNED_NOTE = "their text is not the archived text any more (another reminder, command output or `system` message in them)"
WS_OVERSIZE_ALARM_AFTER = 3               # consecutive ws_oversize fall-backs before the alarm (§8)


class MinimalRule:
    """One `policy: minimal` rule. It matches the trailing EVENT (a lone, new, text-only user
    page whose whole text is the rule's pattern, §3.5 only_content) and says which tool uses
    keep its loop minimal (§3.8: a tool name plus a command predicate). It reads; it never
    composes anything. `route` is the room left for a per-class upstream/model override
    (40-CLASSES §2 `route-cheap`, G3): recorded, never acted on in this stage."""

    def __init__(self, name, *, exact_texts=None, regex=None, context=None, loop_tools=None, route=None):
        self.name = name
        self.exact_texts = list(exact_texts or [])
        self.regex = regex
        self.context = list(context or [])
        self.loop = []                                   # (tool, compiled regex | None, [exact commands])
        for t in loop_tools or []:
            if isinstance(t, str):
                self.loop.append((t, None, []))
            else:
                key = LOOP_SUBJECTS.get(t["tool"], ("command", "command"))[1]
                cr = t.get(f"{key}_regex")
                cx = [c for c in (t.get(f"{key}_exact") or []) if isinstance(c, str)]
                self.loop.append((t["tool"], re.compile(cr) if isinstance(cr, str) else None, cx))
        self.route = route
        self._kind = Rule(name, exact_texts=self.exact_texts) if self.exact_texts else None

    @property
    def inert(self):
        """No fixed body to match in full: the rule can never fire (logged at start)."""
        return self.regex is None and not self.exact_texts

    def match_event(self, text):
        """-> True when the event's whole RAW text is this rule's pattern. A text_prefix rule
        matches only a KNOWN fixed body (a declared kind's exact prompt, or the rule's own
        `prompt`), once or as two byte-identical copies; anything appended is bundled and
        never matches (§3.5). The caller passes the raw text: nothing is stripped (B1)."""
        if not isinstance(text, str):
            return False
        if self.regex is not None:
            return self.regex.fullmatch(text) is not None
        if self._kind is not None:
            v, _copies = self._kind.match_prompt(text)
            return v == "ok"
        return False

    def carries(self, text):
        """-> True when `text` carries this rule's fixed body anywhere, or matches it once
        Claude Code's injected blocks are stripped: the page looks like the event but may
        not be only the event (it is then FULL, with a row saying why)."""
        if not isinstance(text, str):
            return False
        if any(t in text for t in self.exact_texts):
            return True
        return self.match_event(strip_volatile_tags(text))

    def loop_ok(self, block):
        """-> (True, None) when this tool_use keeps the loop minimal, else (False, label):
        the tool name, or `<tool>:command` when the name is listed but the command is not.
        A run_in_background use is never part of the loop (a re-arm is work)."""
        name = block.get("name") if isinstance(block.get("name"), str) else "?"
        inp = block.get("input") if isinstance(block.get("input"), dict) else {}
        listed = [(rx, cx) for (tool, rx, cx) in self.loop if tool == name]
        if not listed:
            return False, name
        if inp.get("run_in_background"):
            return False, f"{name}:run_in_background"
        if name in LOOP_SUBJECTS:
            # Review S7: a tool that READS (a file, a URL, a search) is in the loop only for the
            # subjects its predicate names: `Read` on a mail file must never stay minimal.
            field, key = LOOP_SUBJECTS[name]
            v = inp.get(field)
            if isinstance(v, str):
                for rx, cx in listed:
                    if v in cx or (rx is not None and rx.fullmatch(v)):
                        return True, None
            return False, f"{name}:{key}"
        cmd = inp.get("command")
        if isinstance(cmd, str):
            c = cmd.strip()
            # Review M3: an exact form is the command verbatim; a regex never admits a second
            # command, a substitution or a redirection, whatever the pattern says.
            if any(c == x.strip() for (_rx, cx) in listed for x in cx):
                return True, None
            if UNSAFE_COMMAND_RE.search(c):
                return False, f"{name}:command"
        for rx, cx in listed:
            if rx is None:
                if "command" not in inp and not cx:
                    return True, None
                continue
            if isinstance(cmd, str) and rx.fullmatch(cmd.strip()):
                return True, None
        return False, f"{name}:command"


def build_minimal_rules(block_rules, rules):
    """-> OrderedDict name -> MinimalRule from the block's `policy: minimal` rules.
    `text_regex` is anchored at both ends; `text_prefix` names the prefix of a known fixed
    body: the exact prompt of a declared plain kind that starts with it (the per-mind
    keepalive-check prompt for `[keepalive check]`), or the rule's own `prompt`. Raises
    ValueError on a shape ferry_config should have refused (the proxy then runs tags off)."""
    out = OrderedDict()
    known = [t for r in (rules or {}).values() for t in (r.exact_texts or [])]
    for r in block_rules or []:
        if not isinstance(r, dict) or r.get("policy") != "minimal":
            continue
        name = r.get("name")
        m = r.get("match") or {}
        lt = r.get("loop_tools")
        if not isinstance(lt, list) or not lt:
            raise ValueError(f"minimal rule {name!r}: loop_tools is required (§3.8)")
        for t in lt:
            subj = t if isinstance(t, str) else (t.get("tool") if isinstance(t, dict) else None)
            if subj in LOOP_SUBJECTS:
                key = LOOP_SUBJECTS[subj][1]
                if isinstance(t, str) or not (isinstance(t.get(f"{key}_regex"), str) or t.get(f"{key}_exact")):
                    raise ValueError(f"minimal rule {name!r}: {subj} needs {key}_exact or {key}_regex")
            if isinstance(t, dict) and t.get("tool") in ("Bash", "PowerShell", "Shell") \
                    and not isinstance(t.get("command_regex"), str) and not t.get("command_exact"):
                raise ValueError(f"minimal rule {name!r}: {t.get('tool')} needs command_exact or a command_regex")
        if m.get("text_regex") is not None:
            # Review S5 (ferry_config refuses it first): a minimal rule matches only a KNOWN fixed body.
            raise ValueError(f"minimal rule {name!r}: text_regex is not allowed (use text_prefix)")
        regex = None
        exact = []
        if regex is None:
            prefixes = [p for p in (m.get("text_prefix") or []) if isinstance(p, str) and p]
            own = r.get("prompt")
            cands = known + ([own] if isinstance(own, str) and own else [])
            for t in cands:
                if any(t.startswith(p) for p in prefixes) and t not in exact:
                    exact.append(t)
        out[name] = MinimalRule(name, exact_texts=exact, regex=regex, context=r.get("context"),
                                loop_tools=lt, route=r.get("route") or r.get("upstream") or r.get("model"))
    return out


# ---------------------------------------------------------------------------
# the decision
# ---------------------------------------------------------------------------

class Pos(dict):
    """{page key: index} of one request's raw history, which can also find a group by its user and assistant pages.

    A key is a text and how often it came before. Claude Code repeats its notes (`system` pages) word for word, so when
    one EARLIER copy is gone every later one has another number: a pinned turn with such a note was not found any more,
    and nothing said so (review of 8963768).

    It holds the lists it needs, NEVER the decision, which holds it: that was a cycle, and every request's whole history (some MB)
    stayed until Python's collector came by. Several stood at once: +290 to +345 MB under load, now as before it (2026-12-27, card T26)."""
    __slots__ = ("raw", "own", "segs", "ends", "notes")

    def __init__(self, messages, keys, segs):
        super().__init__((k, i) for i, k in enumerate(keys))
        self.raw, self.own, self.segs, self.ends, self.notes = messages, keys, segs, None, None

    def find(self, keys, notes=None):
        """-> (start, end) of the turn here whose user and assistant pages are exactly those of `keys`, or None. `notes`:
        which of `keys` were system pages when recorded (a pin's `sys`): then any system pages may stand in it now, for
        the pages of this request are what is put back. None (a set: pointers go by position): the same texts in the
        same places, only their numbers may differ."""
        raw, own = self.raw, self.own
        if len(raw) != len(own):
            return None
        if self.ends is None:
            self.ends = dict(self.segs)
            self.notes = {k.partition(".")[0] for k, m in zip(own, raw) if m.get("role") == "system"}
        want = [k for k in keys if k not in (notes or ()) and k.partition(".")[0] not in self.notes]
        s = self.get(want[0]) if want else None
        e = self.ends.get(s)
        if e is None or [own[i] for i in range(s, e) if raw[i].get("role") != "system"] != want:
            return None
        if notes is None and [k.partition(".")[0] for k in keys] != [k.partition(".")[0] for k in own[s:e]]:
            return None
        return s, e


class Decision:
    """The classifier's output. `live` False is THE NULL DECISION: nothing acts.
    `hashes` is always present (computed by the caller outside any try)."""
    __slots__ = ("hashes", "live", "reason", "shape", "owner", "f3", "session", "agent", "n",
                 "head", "reset", "rewrite", "last_full_n", "new_idx", "matches", "counted",
                 "kept", "noted", "pin_why", "would_match", "messages", "keys", "removed", "ts", "path",
                 "withheld_est", "mapped_in_est", "retained_est", "evicted", "thunked_est",
                 "main", "minimal", "breakout", "raw_bytes", "segs", "pos", "older_keys")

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
        self.noted = []          # starts of groups of a declared kind that stay only for a system page in them
        self.pin_why = {}        # {gid: PIN_*} why a pin was not put back on this request's wire
        self.would_match = False
        self.messages = None
        self.keys = None
        self.older_keys = []     # [(version, keys)] older Ferrys gave these pages; only lists that differ
        self.removed = []
        self.ts = None
        self.path = None
        self.withheld_est = self.mapped_in_est = self.retained_est = 0   # the overlay, chars/4 (H5)
        self.evicted = None      # raw pages behind the prefix on this request (None: not resolved)
        self.thunked_est = 0     # est of every thunked (hidden) group in this history, wherever it sits
        self.main = False        # the owner's F3 key says `main` (minimal is main only, §3.8)
        self.minimal = None      # stage 4: {rule, ...} when THIS request ships a minimal body
        self.breakout = None     # stage 4: what this request broke out of minimal on, if it did
        self.raw_bytes = None    # private-recurate: the client's request body size (the guard)
        self.segs = self.pos = None   # segment(messages) and {page key: index}: computed once per request

    def key_lists(self):
        """Every page's key, one list per key version: today's first."""
        return [self.keys] + [ks for _v, ks in self.older_keys]


# ---------------------------------------------------------------------------
# the module
# ---------------------------------------------------------------------------

def _days_since(ts):
    """Days since a time as _now() writes it; 0 when it cannot be read."""
    try:
        return (time.time() - calendar.timegm(time.strptime(str(ts), "%Y-%m-%dT%H:%M:%SZ"))) / 86400
    except ValueError:
        return 0.0


class _NoMetrics:
    def row(self, *a, **k):
        pass


class Tags:
    def __init__(self, block, data_dir, *, log=None, metrics=None, tag_row=None, raise_alarm=None,
                 is_turn_path=None, api_form=None, chassis=None, flush_seconds=None,
                 trigger=None, target=None, end_alarm=None, alarm_stands=None,
                 curation_busy=None, prefix_text=None, scrub_prefixes=None, upstream=None,
                 curation_in_flight=None, is_main=None, stored_acks=None, window=None,
                 recurate_prune=None):
        self.block = dict(block or {})
        self.data_dir = data_dir
        self.path = os.path.join(data_dir, "tags.json")
        self.kill_switch = os.path.expanduser(self.block.get("kill_switch")
                                           or os.path.join(data_dir, KILL_SWITCH_NAME))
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
        # Stage 4 (§3.8): minimal rules answer the EVENT; they are not kinds (self.rules
        # removes history and must never see them).
        self.minimal_rules = build_minimal_rules(self.block.get("rules"), self.rules)
        mt = self.block.get("minimal_max_tokens")
        self.minimal_max_tokens = mt if isinstance(mt, int) and mt > 0 else DEFAULT_MINIMAL_MAX_TOKENS
        ml = self.block.get("minimal_label_max")
        self.minimal_label_max = ml if isinstance(ml, int) and ml > 0 else DEFAULT_MINIMAL_LABEL_MAX
        ms = self.block.get("minimal_max_tool_steps")
        self.minimal_max_steps = ms if isinstance(ms, int) and ms > 0 else DEFAULT_MINIMAL_MAX_STEPS
        # `is_main(path, agent, n_tools, streaming, session)`: server.py hands F3's own
        # read-only rule (_is_main_request); the default is its shape without the per-session
        # tool window (no agent id, the turn path, tools present, streaming).
        self._is_main = is_main or (lambda path, agent, n_tools, streaming, session:
                                    not agent and self._is_turn_path(path) and bool(n_tools) and bool(streaming))
        self._ws_oversize_run = 0
        for name, r in self.minimal_rules.items():
            if r.inert:
                self._log("warning", f"[TAGS] minimal rule {name}: text_prefix names no known fixed body "
                                     f"(no kind prompt starts with it, no `prompt`): it can never fire")
            if not r.inert and not r.context:
                # Review nit: no working set means every event body is the event alone, refused as
                # "an empty working set" (FULL): say so at start-up, not at the first heartbeat.
                self._log("warning", f"[TAGS] minimal rule {name}: its context names no set: the working set "
                                     f"is always empty, so every event goes out FULL")
            if r.route:
                self._log("info", f"[TAGS] minimal rule {name}: route {r.route!r} recorded, not acted on "
                                  f"(route-cheap is its own card)")
        self._dirty = False
        self._last_flush = 0.0
        self._unrec_ts = []                               # ring-tail alarm window
        # Stage 2a (§3.7, §6.4). The pin cap is the block's pin_budget_tokens, else
        # 25% of trigger; ferry_config refuses a cap above that before we get here.
        self.spool_path = os.path.join(data_dir, SPOOL_NAME)
        self.receipts_path = os.path.join(data_dir, RECEIPTS_NAME)
        self.trigger, self.target = trigger, target
        # The provider's context window in tokens, when Ferry knows it (FERRY_WINDOW; review F2):
        # private-recurate's raw-body guard measures against it, not only against the trigger.
        self.window = window if isinstance(window, int) and window > 0 else None
        if isinstance(self.block.get("pin_budget_tokens"), int):
            self.pin_budget, self.pin_set_by = self.block["pin_budget_tokens"], "preferences.json ferry.tags"
        elif trigger:
            self.pin_budget = int(trigger * PIN_CAP_FRACTION)
            self.pin_set_by = f"default: 25% of trigger {trigger}"
        else:
            self.pin_budget, self.pin_set_by = None, "unknown: no trigger (every pin is refused)"
        self.margin = self.block.get("capacity_margin_tokens", DEFAULT_CAPACITY_MARGIN)
        # by kind, wherever it stands: a worse one may have the slot (server.py _ALARM_RANKS)
        self._end_alarm = end_alarm or (lambda kind: None)
        self._stands = alarm_stands or (lambda kind: False)
        self._terminal = None                             # op ids with a refused/failed receipt (lazy)
        self._starve_at = 0.0
        self._starve_detail = {}
        self._receipts_alarm_at = 0.0
        self._persist_alarm_at = self._two_alarm_at = 0.0
        self._rec_sha = {}                                # archive pointer -> sha of what that line holds ("": unreadable)
        self._rec_seen, self._rec_said = {}, set()        # file -> (size, mtime) when last read; files complained about
        self._full_at = []                                # when heartbeats went FULL for an op (monotonic)
        self._full_for = {}                               # waiting op -> heartbeats sent FULL for it (_full_for_op)
        self._save_owed = False                           # a write of tags.json failed: owed at the next request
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
        # T16's cache clause: the last main request row's cache_read per session, and the applied set ops
        # waiting for the first main row after them (process memory: a restart leaves their receipts null).
        self._cache_seen = OrderedDict()
        self._cache_wait = []
        self._switch_on = None                            # the kill switch as the last main request found it
        # Stage 2b (§6.6). `prefix_text()` -> every stored prefix's text (server.py's
        # CompressionStore, read-only); `scrub_prefixes(ptrs)` -> (lines, entries): the
        # curation-side write that replaces each gisted slug line pointing at a private
        # record with `[private, N tokens] → ptr`, through CompressionStore.persist under
        # the store's lock. ferry_tags never opens proxy-state.json itself (DEC L6).
        self._prefix_text = prefix_text or (lambda: "")
        self.upstream = upstream                          # the provider's host name, for _sent_to; None: not known
        self._scrub = scrub_prefixes
        # `curation_in_flight()` -> True while a curation is running (it has not landed its
        # prefix): a late-private op applied then cannot see the gist that curation is about
        # to write; reconcile_curation rewrites it when it lands (review F3/F4).
        self._in_flight = curation_in_flight or (lambda: False)
        # `_discards` (consecutive promotion-gate discards + forced re-curations) lives in tags.json
        # (`state["discards"]`, review F6): a crash-restart loop must not reset the strikes.
        # private-recurate: `stored_acks()` -> the UNION of the tool_use ids every PROMOTED stored
        # prefix's ack carries verbatim (server.py's store, read-only; the fallback when no
        # recurate_prune is given). The pending window is ONE global record (RECURATE_SCOPE). A
        # forced re-curation in flight is process state only (a restart never leaves one "in
        # flight" forever).
        self._stored_acks = stored_acks or (lambda: set())
        # review F5: `recurate_prune(hashes, messages, private_ids)` -> (the private ids the
        # prefix THIS request matches carries, how many OTHER stored prefixes carrying private
        # ids it removed (never edited), whether any prefix matched). None (an in-process
        # harness): the matched prefix is approximated by every stored ack, nothing is removed.
        self._recurate_prune = recurate_prune
        self._recurate_flight = False
        self.view_path = os.path.join(data_dir, VIEW_NAME)
        self.pins_path = os.path.join(data_dir, PINS_NAME)
        self._views = {}                                  # owner -> its last full history (most recent last)
        self._view_txt = {}                               # owner -> that record's JSON (one owner changes per write)
        self._overlays = {}                               # owner -> {evicted, wire_est, main, ts} (most recent last)
        self._view_quota = None                           # the quota as last written to the view file
        self._view_on_disk = False                        # False: write the file at the next _note_view
        self._drop_views = False                          # tags.json still carries the old keys: rewrite it once
        self._view_disowned = False                       # state["view_gen"] already says the file is stale
        self.on_fault = None                              # server.py's: (name, exception) of a fault caught in here that takes something off the wire
        self.store_bad = None                             # None | ("unreadable"|"missing", reason)
        self._sig = None                                  # stat signature of the tags.json we hold
        self._store_alarm_at = 0.0
        self._synced = None                               # tags.json's text when we last read or wrote it
        self.state = self._load()
        self._load_views()
        self._start_pin_states()
        self._undone_said = {}
        self._undone_alarm()                              # a restart does not end it

    @property
    def _discards(self):
        """The starvation counter, PERSISTED in tags.json (`discards`; review F6): consecutive
        promotion-gate discards plus forced re-curations. Survives a restart, so a crash-restart
        loop cannot reset the strikes. Never raises."""
        st = getattr(self, "state", None)
        try:
            return int((st or {}).get("discards") or 0)
        except (TypeError, ValueError):
            return 0

    @_discards.setter
    def _discards(self, n):
        st = getattr(self, "state", None)
        if isinstance(st, dict):
            st["discards"] = int(n)
            self._dirty = True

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

    def _min_receipt(self, **r):
        """A minimal decision's receipt (review S4): in the sidecar's ring AND appended to
        tags.receipts.jsonl, so `ferry_tag.py receipts` shows it beside the ops' (the file is
        the one record the CLI reads). A failed append is logged and alarmed by
        _append_receipts; the ring still holds it. Caller holds the lock."""
        self._receipt(**r)
        self._append_receipts([self.state["receipts"][-1]])

    # -- sidecar ---------------------------------------------------------------
    @staticmethod
    def fresh_state(config_hash):
        return {"schema": SCHEMA, "written": None, "config_hash": config_hash,
                "ledger": {}, "elements": {}, "bindings": {}, "sets": {}, "kinds": {},
                "proposals": {}, "receipts": [], "applied_ops": [], "open_minimal": {},
                "quota": {}, "stale": {}, "next_receipt": 1, "pins": {},
                "priority": {}, "held_ops": [], "pending_slugs": [], "page_keys": PAGE_KEY_VERSION}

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
                text = f.read()
            st = json.loads(text)
            self._check_schema(st)
            st["config_hash"] = self.config_hash
            if self._take_reset(st, ())[0]:               # nothing in memory to forget; noted as seen, and owed:
                self._dirty = self._save_owed = True      # the first write drops the marker and keeps the note
            self._note_older_keys(st)
            self._sig, self._synced = self._stat_sig(), text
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
        raised; it stands until the store reads again, and is said anew at most once per
        alarm_rearm_seconds. Never raises; -> store_bad."""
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
            self._end_alarm(STORE_ALARM_KIND)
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
                text = f.read()
                st = json.loads(text)
            except ValueError as e:
                return ("unreadable", f"not JSON: {e}")
        try:
            self._check_schema(st)
        except ValueError as e:
            return ("unreadable", str(e))
        st["config_hash"] = self.config_hash
        self._note_older_keys(st)
        # The views held in memory are of histories this proxy just saw; a restored store's own (one
        # written before the view file existed) are older. `reset` removed the file: write it again.
        if any([st.pop(k, None) is not None for k in ("views", "view", "overlay_view")]):
            self._drop_views = True                       # still on disk there: the next request rewrites it
        self._view_on_disk = self._view_disowned = False
        # Authoritative, a backup an operator restored or another proxy's: except that it does not take a private
        # mark away. Only `ferry_tag.py reset --confirm`, which says so, does.
        ours = self.state.get("reset_seen") or ()
        lacks = not set(ours) <= set(st.get("reset_seen") or ())
        marker, new = self._take_reset(st, ours)
        kept = 0 if new else self._keep_private(st)
        forgot = sum(1 for b in (self.state.get("bindings") or {}).values()
                     if b.get("private") and not b.get("alias_of")) if new else 0
        self.state = st
        self._sig = sig
        self._synced = text
        self._terminal = None
        if kept or marker or lacks:                       # owed: this request writes them back, and the ids: a file
            # that lacks one would let that reset act again after a restart, when nothing else knows it
            self._last_flush, self._dirty, self._save_owed = 0.0, True, True
        if forgot:
            self._alarm("tags: a reset forgot private pages", kind="tags-reset-private", private=forgot,
                        reason="ferry_tag.py reset --confirm wrote an empty tag store: these pages get gists again at the "
                               "next curation",
                        step="meant: nothing to do. Not meant: mark them again (add private) before the next curation; the "
                             "old store, if there was one, is tags.json.reset.<ts>")
        if kept:
            self._two_writers(f"nothing; {kept} private page(s) the file lacked were kept")
        return None

    @staticmethod
    def _take_reset(st, seen):
        """`ferry_tag.py reset --confirm` marks the empty store it writes with an id (`reset`). -> (there was a
        marker, it is a NEW one). ONCE PER ID: a marker comes back, with a copy of the file, or from an older
        Ferry, which keeps a field it does not know and writes it for ever, and each time it would drop the
        private marks made since, in silence. So the marker leaves the state here and its id goes on
        `reset_seen`, saved by the same write that drops it. `seen`: the ids this process knows; the file's own
        are added, and none is ever dropped. Ids are only compared for equality: two resets in one second
        differ, and a clock set back changes nothing."""
        mark = st.pop("reset", None)
        ids = dict.fromkeys([*seen, *(st.get("reset_seen") or [])])
        new = mark is not None and str(mark) not in ids
        if new:
            ids[str(mark)] = None
        if ids:
            st["reset_seen"] = list(ids)
        return mark is not None, new

    def _keep_private(self, st):
        """An adopted tags.json `st` that lacks private marks this process holds gets them (review 4, S2): an older
        Ferry finishing its last request writes its memory over the file, and the marks made since were gone at
        our next request. -> pages kept. Not a key the other one moved to today's name (`unkeyed`): the mark
        moved with it. Caller holds the lock."""
        mine, there = self.state.get("bindings") or {}, st.setdefault("bindings", {})
        last = (self.state.get("applied_ops") or [None])[-1]
        k1, k2 = (set((x.get("unkeyed") or {}).get("keys") or ()) for x in (self.state, st))
        moved = k1 - k2 if last is None or last in (st.get("applied_ops") or []) else set()
        lost = {k: b for k, b in mine.items()
                if b.get("private") and k not in moved and not (there.get(k) or {}).get("private")}
        for k, b in lost.items():
            there[k] = self._merged_binding(there[k], b) if k in there else b
        ops = {b.get("private_op") for b in lost.values()}
        pend = st.setdefault("private_pending", [])
        pend.extend(o for o in self.state.get("private_pending") or [] if o in ops and o not in pend)
        return sum(1 for b in lost.values() if not b.get("alias_of"))

    def _store_alarm(self, bad):
        try:
            why = TAG_STORE_MISSING if bad[0] == "missing" else TAG_STORE_UNREADABLE
            held = self._stands(STORE_ALARM_KIND)
            if not held or not self._store_alarm_at or time.monotonic() - self._store_alarm_at >= self.alarm_rearm:
                self._alarm(why, kind=STORE_ALARM_KIND, reason=bad[1], sidecar=self.path,
                            step=("tags are OFF and no gist is written while this holds: restore the newest "
                                  "parseable tags.json.corrupt.<ts> (or a backup) as tags.json, or fix its mode; "
                                  "to declare a fresh start instead (every binding, private ones included, is "
                                  "forgotten): ferry_tag.py reset --confirm"))
                self._store_alarm_at = time.monotonic()
        except Exception as e:
            self._log("error", f"[TAGS] store alarm failed: {type(e).__name__}: {e}")

    @staticmethod
    def _open_tmp(tmp):
        """A store's temp file, 0600 FROM ITS FIRST BYTE: made with the umask's bits and closed only after the write, one
        that a kill left behind could be read by others. A leftover of this name goes first: opening it would
        keep the mode it has."""
        try:
            os.unlink(tmp)
        except OSError:
            pass
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        return os.fdopen(fd, "w", encoding="utf-8")

    def persist(self, force=False):
        """Atomic replace of tags.json (tmp.<pid>, 0600). Caller holds the lock.
        Ledger-only updates are batched for `flush_seconds` (a crash loses at most those
        seen marks: a page then reads as new, never as seen); any state change or
        `force` writes now. Never while the store is bad (§6.6): the file on disk is the
        evidence an operator restores from, and it is never overwritten from memory."""
        if self.store_bad:
            return False
        if not self._dirty and not force:
            return False
        if not force and self.flush_seconds and time.monotonic() - self._last_flush < self.flush_seconds:
            return False
        if self._drop_views and not self._view_on_disk:
            # VIEWS FIRST: this write is the one that takes an older proxy's `views` out of tags.json.
            # A kill between it and the view file would leave them in neither, whichever request or
            # thread got here first.
            self._write_views()
        tmp = f"{self.path}.tmp.{os.getpid()}"
        try:
            self._merge_other_writer()                    # raises: refused, the file stays as it is
            self.state["written"] = _now()
            with self._open_tmp(tmp) as f:
                text = json_text(self.state)
                f.write(text)                             # one string, one write: json.dump() is the slow path
                if force:                                 # a decision: its bytes on the disk before its name is
                    f.flush()                             # (a power cut after the rename left an empty tags.json)
                    os.fsync(f.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
            self._dirty = False
            self._save_owed = self._drop_views = False
            self._last_flush = time.monotonic()
            try:
                self._sig = self._stat_sig()
            except OSError:
                self._sig = None
            self._synced = text
            return True
        except Exception as e:                            # ANY failure: False and an alarm, never an escape
            self._not_written("tags.json", e)
            # `_dirty` stays set and the 30 s do not start: the next request writes it, before it is
            # forwarded (_note_view) or when it is marked seen, whichever kind of request it is.
            self._last_flush, self._save_owed = 0.0, True
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return False

    def _merge_other_writer(self):
        """ONE WRITER is the rule, and a restart breaks it: the old proxy finishes its last request while the new
        one already decides ops. If tags.json is not the file this process last read or wrote, writing
        over it would undo what the other one decided, a private mark included. So the two are merged on what
        both started from (`_synced`, the text we last read or wrote), record by record and field by field
        (merge3): where ours is unchanged since then, theirs is taken, a removal too; where both changed one
        thing, ours stays. Pins, sets, priority groups, kinds, bindings; decided and held ops and
        waiting index lines are added. PRIVATE IS NEVER TAKEN AWAY: a mark either side holds stays, unless
        this process itself removed it.

        A writer that never saw our last decided op (an older Ferry, which writes its memory over whatever is
        there) did not change what it lacks, it does not know it: then only what it ADDED is taken.

        Said in an alarm. A file that cannot be read is never written over: this raises and the write is
        refused. Caller holds the lock."""
        try:
            sig = self._stat_sig()
        except FileNotFoundError:
            return                                        # none there: check_store's business
        if sig == self._sig:
            return
        with open(self.path, encoding="utf-8") as f:
            st = json.load(f)
        self._check_schema(st)
        base, mine, n = json.loads(self._synced or "{}"), self.state, {}
        for x in (base, st):                              # as loading them does: ours was
            self._note_older_keys(x)
        last = (base.get("applied_ops") or [None])[-1]
        knows_us = last is None or last in (st.get("applied_ops") or [])
        # The keys still waiting to be placed (`unkeyed`): one that either side placed is placed, and a mark that
        # moved with its key was not taken away. A key our store had already is ours to judge; only those of
        # records the other brought in are added.
        k0, k1, k2 = (set((x.get("unkeyed") or {}).get("keys") or ()) for x in (base, mine, st))
        placed = k0 - k2 if knows_us else set()
        wait = (k1 - placed) | (k2 - k0 - self._page_keys_in(base))
        frm = max(int((x.get("unkeyed") or {}).get("from") or 0) for x in (mine, st))
        mine.pop("unkeyed", None)
        if wait:
            mine["unkeyed"] = {"from": frm or 1, "keys": sorted(wait)}
        for kind in ("pins", "sets", "priority", "kinds", "bindings", "private_undone"):
            b0, here, there, out = base.get(kind) or {}, mine.get(kind) or {}, st.get(kind) or {}, {}
            for k in dict.fromkeys([*here, *there]):
                b, m, t = (x.get(k, ABSENT) for x in (b0, here, there))
                got = merge3(b, m, t) if knows_us or (b is ABSENT and m is ABSENT) else m
                if kind == "bindings":
                    was, us, them = (x is not ABSENT and bool(x.get("private")) for x in (b, m, t))
                    holder = m if us else t if them and not was else None
                    if holder is not None and k not in placed and (got is ABSENT or not got.get("private")):
                        got = holder if got is ABSENT else self._merged_binding(got, holder)
                if got is not ABSENT:
                    out[k] = got
                if not _same(got, m):
                    n[kind] = n.get(kind, 0) + 1
            mine[kind] = out
        done0 = {str(x) for x in base.get("applied_ops") or []} | {str(h.get("op_id")) for h in base.get("held_ops") or []}
        ops = mine.setdefault("applied_ops", [])
        new = [x for x in st.get("applied_ops") or [] if x not in done0 and x not in ops]
        ops[:0] = new
        held = mine.setdefault("held_ops", [])
        known = {h.get("op_id") for h in held} | set(ops) | done0
        held[:0] = [h for h in st.get("held_ops") or [] if h.get("op_id") not in known]
        for kind in ("private_pending", "pending_slugs"):
            have = mine.setdefault(kind, [])
            have.extend(x for x in st.get(kind) or [] if x not in (base.get(kind) or []) and x not in have)
        if mine.get("pending_slugs"):
            owners = {**(st.get("pending_owner") or {}), **(mine.get("pending_owner") or {})}
            mine["pending_owner"] = {k: v for k, v in owners.items() if k in mine["pending_slugs"]}
        # `reset_seen`: every id either side knows. A marker still in the file is a reset made while this request
        # was in flight: this very write undoes it (the CLI says so), and it must not come back later.
        self._take_reset(st, mine.get("reset_seen") or ())
        if st.get("reset_seen"):
            mine["reset_seen"] = st["reset_seen"]
        self._terminal = None                             # its refusals are in the receipts file
        if new:
            n["ops"] = len(new)
        said = ", ".join(f"{v} {k}" for k, v in sorted(n.items())) or "nothing new in it"
        self._log("warning", f"[TAGS] tags.json was written by another process since we last did; taken in: {said}")
        if n:
            self._two_writers(said)

    def _two_writers(self, said):
        """The alarm for a tags.json another process wrote, at most once per rearm window."""
        if not self._two_alarm_at or time.monotonic() - self._two_alarm_at >= self.alarm_rearm:
            self._two_alarm_at = time.monotonic()
            self._alarm("tags: two writers", kind="tags-two-writers", taken_in=said,
                        step="two proxies use this data dir. Right after a restart it is the old one finishing; if it "
                             "comes back, stop one of them (docs/RUNBOOK.md)")

    def _not_written(self, name, e):
        """One of the proxy's own state files could not be written. Said out loud: what it holds (a private
        mark, a pin) is then only in this process, and lost with it. At most once per alarm_rearm_seconds.
        Caller holds the lock."""
        self._log("error", f"[TAGS] {name} not written: {type(e).__name__}: {e}")
        if time.monotonic() - self._persist_alarm_at >= self.alarm_rearm or not self._persist_alarm_at:
            self._persist_alarm_at = time.monotonic()
            try:
                self._alarm("tags: state not written", kind="tags-persist", file=name,
                            reason=f"{type(e).__name__}: {e}",
                            step="free space or fix the data dir's permissions: until a write succeeds, what the "
                                 "tags layer decided is only in this process, and an op whose decision could "
                                 "not be written stays queued")
            except Exception as e2:
                self._log("error", f"[TAGS] and its alarm failed: {type(e2).__name__}: {e2}")

    def flush(self):
        with self.lock:
            return self.persist(force=True)

    # -- the view file (tags.view.json) -------------------------------------------
    def _load_views(self):
        """At start: the recorded views and overlays. A tags.json that still carries `views` /
        `view` was written last by a proxy from before the view file: THOSE are the current ones
        (a view file beside it is from before a rollback) and move here; tags.json loses them at
        the first request, after the view file is on disk. An unreadable view file is an empty
        one: it is rebuilt by the next full request and nothing durable lives in it. Never raises."""
        try:
            old = {k: self.state.pop(k, None) for k in ("views", "view", "overlay_view")}
            views, overlays = {}, {}
            if isinstance(old["views"], dict) or isinstance(old["view"], dict):
                views = old["views"] if isinstance(old["views"], dict) else {}
                g = old["view"] if isinstance(old["view"], dict) else {}
                if not views and g.get("owner"):
                    views = {g["owner"]: g}
                if isinstance(old["overlay_view"], dict) and g.get("owner"):
                    # The old record was global (whoever wrote last); the last main view is the best owner for it.
                    overlays = {g["owner"]: dict(old["overlay_view"], main=True)}
                self._drop_views = True
            else:
                try:
                    with open(self.view_path, encoding="utf-8") as f:
                        vf = json.load(f)
                    if isinstance(vf, dict) and vf.get("schema") == VIEW_SCHEMA:
                        if int(vf.get("gen") or 0) == int(self.state.get("view_gen") or 0):
                            views, overlays = vf.get("views") or {}, vf.get("overlays") or {}
                        else:                             # a file that could be neither rewritten nor removed
                            self._view_disowned = True
                            self._log("warning", f"[TAGS] {VIEW_NAME} is stale (disowned by tags.json): not used")
                except FileNotFoundError:
                    pass
                except (OSError, ValueError) as e:
                    self._log("warning", f"[TAGS] {VIEW_NAME} unreadable, rebuilt at the next request: "
                                         f"{type(e).__name__}: {e}")
            self._views = {o: v for o, v in views.items() if isinstance(v, dict) and isinstance(v.get("keys"), list)}
            self._overlays = {o: v for o, v in overlays.items() if isinstance(v, dict)}
            self._view_txt = {o: self._view_json(v) for o, v in self._views.items()}
        except Exception as e:
            self._views, self._view_txt, self._overlays = {}, {}, {}
            self._log("error", f"[TAGS] recorded views not loaded: {type(e).__name__}: {e}")

    @staticmethod
    def _view_json(v):
        return json_text(v)

    def _write_views(self):
        """Atomic replace of tags.view.json (tmp.<pid>, 0600), now: called before the request it
        describes is forwarded, so the mind that reads the reply finds its own history recorded.
        Only the changed owner's record is serialised again. Caller holds the lock. -> written."""
        if self.store_bad:                                # like tags.json: nothing is written then
            return False
        tmp = f"{self.view_path}.tmp.{os.getpid()}"
        try:
            head = self._view_json({"schema": VIEW_SCHEMA, "written": _now(),
                                    "gen": int(self.state.get("view_gen") or 0), "quota": self._view_quota,
                                    "overlays": self._overlays})
            body = ",".join(f"{json_text(o)}:{self._view_txt[o]}" for o in self._views)
            with self._open_tmp(tmp) as f:
                f.write(head[:-1] + ',"views":{' + body + "}}\n")
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.view_path)
            self._view_on_disk, self._view_disowned = True, False
            return True
        except Exception as e:
            self._view_on_disk = False                    # tried again at the next request
            self._not_written(VIEW_NAME, e)
            try:
                os.unlink(tmp)
            except OSError:
                pass
            self._withdraw_view()
            return False

    def _withdraw_view(self):
        """The view file could not be rewritten, so it holds an EARLIER history: `add private --last 1`
        counted in it marks the wrong turn, and every check passes (those pages are still there). No file is
        better: the CLI then refuses --ord / --last. When it cannot be removed either (Windows: another
        process has it open), tags.json disowns it: `view_gen` moves past the file's `gen`, and the CLI and
        the next proxy start refuse a file of another generation. Caller holds the lock."""
        try:
            os.unlink(self.view_path)
            return
        except FileNotFoundError:
            return
        except OSError as e:
            self._log("error", f"[TAGS] and the stale {VIEW_NAME} could not be removed: {e}")
        if not self._view_disowned:
            self.state["view_gen"] = int(self.state.get("view_gen") or 0) + 1
            self._view_disowned = self._dirty = self._save_owed = True   # saved by the caller, at this request

    def _restore(self, snapshot):
        """The state as it was before the ops of this step. `view_gen` is not an op's: it stays."""
        gen = self.state.get("view_gen")
        self.state = json.loads(snapshot)
        if gen:
            self.state["view_gen"] = gen

    def _overlay_of(self, d):
        """What the last overlay of THIS request's owner left: {evicted, wire_est, ...}, or {}.
        One record per owner (2026-12-25): there used to be one for the whole proxy, so a
        subagent's request between two of main's made main's re-thunk read `evicted: 0`, take
        the groups behind the prefix for resident ones and never map them back in. The owner
        key ends in model / tool count / streaming, and a live conversation changes it: a main
        request takes the latest MAIN record of its session and agent (they are one history),
        any other its own, else that same latest one. Caller holds the lock."""
        mine = self._overlays.get(d.owner)
        if d.session and (mine is None or d.main):
            who = f"{d.session}|{d.agent or '-'}|"
            for o, v in reversed(self._overlays.items()):       # most recently noted first
                if o.startswith(who) and v.get("main"):
                    return v
        return mine or {}

    @staticmethod
    def batch_digest(records):
        """curation.py's `_batch_digest`, the same bytes: sha256 over role+content
        only (never archived_ts), one 0x1e between records."""
        h = hashlib.sha256()
        for r in records:
            h.update(json_text({"role": r["role"], "content": r["content"]}, separators=None,
                               sort_keys=True).encode("utf-8"))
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
            # Every line made before the first is written: a record that cannot be written must not leave the
            # one before it in the file, named by no ledger entry.
            lines = [json_text({**r, "archived_ts": _now()}, separators=None) + "\n" for r in records]
            batch_chars = sum(len(line) for line in lines)
            with open(path, "a", encoding="utf-8") as f:
                f.write("".join(lines))
                f.flush()
                os.fsync(f.fileno())
            last = first + len(records) - 1
            try:                                          # ledger AFTER the bytes are durable (curation's order)
                with open(path + ".batches", "a", encoding="utf-8") as f:
                    f.write(json.dumps({"sha256": self.batch_digest(records), "first": first, "last": last,
                                        "batch_chars": batch_chars, "ts": _now(), **_ledger_run(),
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
            n_private = sum(1 for b in (self.state.get("bindings") or {}).values()
                            if b.get("private") and not b.get("alias_of"))
            owners = len(self.state.get("ledger", {}))
            kinds = {k: v.get("count", 0) for k, v in self.state.get("kinds", {}).items()}
            pinned = self._pinned_est()                   # the live session's (fix 2)
            pinned_total = self._pinned_total()           # every pin, across sessions
            n_pins = len(self.state.get("pins") or {})
            marks = self._private_keys()
            n_quiet = sum(1 for p in (self.state.get("pins") or {}).values() if not marks.isdisjoint(p.get("keys") or []))
            n_live = len(self._pins_live())
            sets = {n: self._set_counts(st_) for n, st_ in (self.state.get("sets") or {}).items()}
            prio = sum(int(g.get("tokens_est") or 0) for g in (self.state.get("priority") or {}).values())
            held = len(self.state.get("held_ops") or [])
            open_min = len(self.state.get("open_minimal") or {})
            last_op, last_fire = self._last_times()
        detail = {name: {"wrapped": r.wrapped, "source_prefix": r.source_prefix, "reply_tools": r.reply_tools,
                         "tail_version": r.tail_version, "policy": r.policy}
                  for name, r in self.rules.items()}
        try:
            sw_dir = os.path.isdir(os.path.dirname(self.kill_switch))
        except Exception:
            sw_dir = False
        return {"state": st, "schema": SCHEMA, "last_op_at": last_op, "last_rule_fire_at": last_fire,
                "switch_path": self.kill_switch, "switch_dir_exists": sw_dir, "sidecar": self.path,
                "rules": list(self.rules), "rule_detail": detail, "owners": owners, "kinds": kinds,
                "pinned_est": pinned, "pin_budget": self.pin_budget, "target": self.target,
                "set_by": self.pin_set_by, "pins": n_pins, "pins_private": n_quiet, "pinned_total": pinned_total,
                "pins_live": n_live, "spool": self.spool_path,
                "spool_trust": self.spool_trust(), "sets": sets, "priority_est": prio,
                "priority_budget": self.priority_budget, "held_ops": held, "private": n_private,
                "discards": self._discards, "recurate": self._recurate_health(),
                "minimal_rules": {n: {"context": r.context, "loop_tools": len(r.loop), "inert": r.inert,
                                      "route": r.route} for n, r in self.minimal_rules.items()},
                "open_minimal": open_min,
                "store": bad[0] if bad else ("unreadable" if self.off else "ok"),
                "reason": bad[1] if bad else None}

    def _last_times(self):
        """(last_op_at, last_rule_fire_at) for /health.tags (card T29): the applied_ts of the last APPLIED
        op, and the newest known time a rule fired: a kind's own fire (never an unrecognised one, never
        one backfilled after a reset, whose time is not known) or a minimal rule answering its event.
        None: none yet. Stored, not looked up in the receipt ring, which discards can push an op out
        of; the ring is the fallback for a store from before the field. Caller holds the lock."""
        op = self.state.get("last_op_at") or next(
            (r.get("applied_ts") for r in reversed(self.state.get("receipts") or [])
             if r.get("op_id") and r.get("outcome") == "applied"), None)
        fires = [self.state.get("last_minimal_at")]
        for name in self.rules:
            fired = ((self.state.get("kinds") or {}).get(name) or {}).get("fired") or []
            fires.append(next((ts for ts in map(fire_ts, reversed(fired)) if ts), None))
        return op, max((ts for ts in fires if ts), default=None)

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
            if self._switch_on is not True and self.kill_switch_on():
                self._switch_moved(d, True, messages, path, headers, payload)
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

    def _switch_moved(self, d, on, messages, path, headers, payload):
        """The kill switch moves the main chain like any op (U2): every overlay goes at the first request
        that finds it on, and is back at the first that finds it gone. Each leaves ONE `tag` row,
        `kill-switch-on` / `kill-switch-off`, naming the first MAIN full request that saw it (its
        applied_ts is that request row's ts_iso): a side call or a subagent in between is not the
        request whose size moved. A proxy that starts with the switch on writes the `on` row at its
        first main request. THE GAP: a switch lifted while the proxy is DOWN leaves no `off` row (the
        next process never saw it on; under the switch the sidecar is not written, so it could not have
        been told): the last `kill-switch-on` row and the proxy_start row after it say when.
        Only a metrics row: the decision stays null, nothing else is written. Never raises."""
        try:
            if on == self._switch_on:
                return
            session = self._hdr(headers, "x-claude-code-session-id")
            agent = self._hdr(headers, "x-claude-code-agent-id") or None
            tools, stream = len(payload.get("tools") or []), bool(payload.get("stream", False))
            if len(messages) < SHORT_FLOOR or not self._is_main(path, agent, tools, stream, session):
                return
            with self.lock:
                if on == self._switch_on:
                    return
                was, self._switch_on = self._switch_on, on
            if not on and was is None:
                return                                    # never on in this process: nothing moved
            if d.ts is None:
                d.ts = _now()                             # server.py gives the request row this ts_iso
            self.tag(session, op="kill-switch-on" if on else "kill-switch-off", applied_ts=d.ts,
                     owner=self.owner_key(session, agent, self.f3_key(payload.get("model", "unknown"), tools, stream)),
                     applied_at_ord=len(messages), provenance="auto",
                     outcome=("applied every overlay off, the spool unread" if on else "applied overlays back")
                             + (" (already on when this proxy started)" if on and was is None else "")
                             + f" switch={self.kill_switch}")
        except Exception as e:
            self._log("error", f"[TAGS] kill-switch row failed: {type(e).__name__}: {e}")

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
    def older_keys_of(messages, hashes):
        """[(version, page keys)] as older Ferrys computed them, newest first; a version whose
        keys are today's is left out."""
        out = []
        for version, of in ((2, v2_hashes), (1, legacy_hashes)):
            hs = of(messages, hashes)
            if hs is not hashes:
                out.append((version, Tags.page_keys_of(hs)))
        return out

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
        try:
            d.main = bool(self._is_main(path, d.agent, len(payload.get("tools") or []),
                                        bool(payload.get("stream", False)), d.session))
        except Exception:
            d.main = False                                # on any doubt: not main, never minimal
        if not self._is_turn_path(path):
            d.shape = "PROBE"
            d.reason = "probe"
            return d
        if self._switch_on is not False:
            self._switch_moved(d, False, messages, path, headers, payload)
        with self.lock:
            rec = self._owner_rec(d.owner, create=False)
            counts = dict(rec["counts"]) if rec else {}
            head = rec["head"] if rec else None
            last_full_n = rec["last_full_n"] if rec else 0
        d.shape = self._shape(d.n, last_full_n)
        d.keys = self.page_keys_of(hashes)
        d.older_keys = self.older_keys_of(messages, hashes)
        lists = d.key_lists()
        if d.shape == "FULL" and messages:
            d.head = hashes[0]
            if head is not None and head not in {ks[0].partition(".")[0] for ks in lists}:
                if d.n >= 0.5 * last_full_n:
                    d.rewrite = True
                else:
                    d.reset = True
                    # T8: the counts are of the history BEFORE the /compact. Read against them, a
                    # keepalive identical to one of those was "already seen", and went out FULL with
                    # no row until the new history held more copies than the old one. `_mark` forgets
                    # them too. Nothing old is acted on twice for it: minimal acts only on a lone new
                    # page at the very END of the request, and a kind's fires, discards and kept rows
                    # are recorded once per page key in `kinds`, which a reset does not clear.
                    counts = {}
        for i in range(len(hashes)):                      # new: seen under none of its keys
            if all(int(ks[i].partition(".")[2]) > counts.get(ks[i].partition(".")[0], 0) for ks in lists):
                d.new_idx.append(i)
        d.last_full_n = last_full_n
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
        groups = self._segs(d)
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
                        if why == SYSTEM_IN_KIND:         # kept on the wire, but no work of the mind's: --last passes it
                            d.noted.append(s)
                        if rule.name == "chassis-launch" and why != SYSTEM_IN_KIND:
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
        if d.live and d.shape == "SHORT" and self.minimal_rules:
            self._note_delta_passthrough(d)
        if not d.live or d.shape != "FULL":
            return None
        # Stage 4 (§3.8): a minimal body REPLACES the overlay for this request; anything that
        # is not minimal (no rule, a break-out, a fall-back) goes on to the ordinary overlay.
        if self.minimal_rules:
            try:
                mw = self._minimal(d, current_messages, validate)
            except Exception as e:
                self._log("error", f"[TAGS] minimal failed: {type(e).__name__}: {e}")
                self._row("error", f"tags: minimal failed: {type(e).__name__}", session=d.session)
                self._say_fault("minimal", e)
                d.minimal, mw = None, None
            if mw is not None:
                return mw
        wire = None
        if d.matches:
            try:
                wire = self._resolve(d, current_messages, validate)
            except Exception as e:
                self._log("error", f"[TAGS] resolve failed: {type(e).__name__}: {e}")
                self._row("error", f"tags: resolve failed: {type(e).__name__}", session=d.session)
                self._say_fault("resolve", e)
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
            self._say_fault("withhold", e)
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
            self._say_fault("pin re-insertion", e)
            pinned = None
        final = pinned if pinned is not None else wire
        try:
            self._note_overlay(d, current_messages, final if final is not None else current_messages)
        except Exception as e:
            self._log("error", f"[TAGS] overlay accounting failed: {type(e).__name__}: {e}")
        return final

    # -- where each pin is (docs/PRIVATE-PINS.md §7) ---------------------------------------------------
    def note_wire(self, d, wire):
        """server.py, right before EVERY body of the mind's own that goes to the provider (`_note_pins`: the one list of them): write
        down for `ferry_tag.py ls` what it carries of each pin. "riding" is SEEN, never concluded: every page of the pin is on `wire`. A
        request that Ferry left alone (kill switch, Ferry off, no usable store, an error in here) carries none of its doing, so none
        may go on reading "riding" from the request before. Never raises."""
        try:
            with self.lock:
                all_pins = self.state.get("pins") or {}
                if d is None or not d.live:
                    why = {"off:kill-switch": PIN_SWITCH, "disabled": PIN_OFF}.get(getattr(d, "reason", None))
                    self._write_pin_states(dict.fromkeys(all_pins, why) if why else None)
                    return
                on, pos, states = {id(m) for m in wire}, self._pos(d), {}
                for gid, p in all_pins.items():
                    loc = self._locate(pos, p.get("keys"), p.get("sys") or [])
                    if loc and all(id(d.messages[i]) in on for i in range(*loc)):
                        states[gid] = PIN_RIDING
                    else:
                        states[gid] = d.pin_why.get(gid) or (PIN_UNKNOWN if loc else PIN_NOT_HERE)
                self._write_pin_states(states)
        except Exception as e:
            self._log("error", f"[TAGS] pin states not noted: {type(e).__name__}: {e}")
            self._forget_pin_states()

    def _write_pin_states(self, states):
        """tags.pins.json (0600, atomic). `states` None: nothing is known, and `at` stays the time when something last was. `pid`, `proc`: a
        state counts only while the proxy that wrote it runs. Written with an unusable tags.json too: this is no store, and what it
        said before is not so any more. Caller holds the lock."""
        if not states and not os.path.lexists(self.pins_path):
            return
        at = self._pins_at if states is None else _now()
        tmp = f"{self.pins_path}.tmp.{os.getpid()}"
        with self._open_tmp(tmp) as f:
            f.write(json_text({"schema": PINS_SCHEMA, "pid": os.getpid(), "proc": tmpfiles.process_id(os.getpid()), "at": at, "upstream": self.upstream,
                               "switch": self.kill_switch, "pins": states or {}}) + "\n")
        os.replace(tmp, self.pins_path)
        self._pins_at = at

    def _forget_pin_states(self):
        """A file that could not be written anew must not go on saying "riding": it goes, or at least what it says."""
        for p in (f"{self.pins_path}.tmp.{os.getpid()}", self.pins_path):
            try:
                os.unlink(p)
            except FileNotFoundError:
                pass
            except OSError:
                try:
                    os.truncate(p, 0)
                except OSError as e:
                    self._log("error", f"[TAGS] {os.path.basename(p)} is out of date and could not be removed: {e}")

    def _start_pin_states(self):
        """A new process has seen nothing yet: the states of the last one go, their time stays."""
        self._pins_at = None
        try:
            with open(self.pins_path, encoding="utf-8") as f:
                at = json.load(f).get("at")
            self._pins_at = at if isinstance(at, str) else None
            self._write_pin_states(None)
        except FileNotFoundError:
            pass
        except Exception:
            self._forget_pin_states()

    @staticmethod
    def _legal_at(wire, i):
        """May whole groups be put in front of wire[i]? It is a user page with no tool_result, and what stands before
        it, `system` pages passed over, is an assistant page with no tool_use. (compressor.py's legal(i) asks less:
        behind an unanswered user page a group's own first page would be the second user page in a row.)"""
        if not (0 < i < len(wire)) or wire[i].get("role") != "user" or _has(wire[i], "tool_result"):
            return False
        k = i - 1
        while k > 0 and wire[k].get("role") == "system":
            k -= 1
        return wire[k].get("role") == "assistant" and not _has(wire[k], "tool_use")

    def _say_fault(self, name, e):
        """A fault caught in here is one for the alarm all the same (`tags-fault`): a pin, a hidden set or the minimal context is off the wire."""
        try:
            if self.on_fault is not None:
                self.on_fault(name, e)
        except Exception as e2:
            self._log("error", f"[TAGS] saying a fault failed: {type(e2).__name__}")

    def _reinsert_pins(self, d, base, current_messages, validate):
        """-> a new wire with every pinned group that curation evicted placed back,
        verbatim, at the first legal() index after the prefix (past the group that
        closes any tool_use the ack carried), or None (nothing to do / refused).

        The groups are the RAW pages of this very request, by identity: nothing is
        composed, copied or rewritten (never synthesise). `current_messages` (the
        curation key) is never touched; `base` is not mutated."""
        with self.lock:
            # DECISION (Hark, 2026-12-19; pins since 2026-12-25, docs/PRIVATE-PINS.md): a private page may
            # come back, by a pin, by priority or mapped in by a re-thunk. That is the mind's own content
            # returning, verbatim, to the upstream that already saw it; privacy (§6.6) governs what Ferry
            # writes, and future routing, not this. The mind's OWN wire, though: never a subagent's.
            private_keys = self._private_here(d)
            off = self._not_for_agents(d, private_keys)
            pins = {g: dict(p) for g, p in (self.state.get("pins") or {}).items() if off.isdisjoint(p.get("keys") or [])}
            extras = [x for x in self._extra_groups(d) if off.isdisjoint(x[1])]   # stage 3: priority kept + mapped-in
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
        pos = self._pos(d)
        closed = {s: e for (s, e) in self._segs(d)}
        chosen, skipped = [], []
        labels = {}
        for gid, p in list(pins.items()) + [(g, {"keys": ks}) for (g, ks, _lbl) in extras]:
            if gid in labels:
                continue
            labels[gid] = "pin" if gid in pins else next(lbl for (g, _k, lbl) in extras if g == gid)
            loc = self._locate(pos, p.get("keys"), (p.get("sys") or []) if gid in pins else None)
            if loc is None:
                near = self._reworded_at(d, p, pos) if gid in pins else None
                if near is not None and near[0] < evicted:
                    skipped.append((gid, "some of its pages are no longer the ones that were pinned (reworded, or gone)",
                                    "wholly" if near[1] <= evicted else "partly", PIN_REWORDED))
                continue                          # not in this request's history (another stream)
            s, e = loc
            if e > evicted:
                if s < evicted:
                    skipped.append((gid, "straddles the cut: its head is behind the prefix, its tail resident", "partly", PIN_CUT))
                continue                          # resident: on the wire because Claude Code sent it
            if closed.get(s) != e or not is_closed(raw, s, e):
                skipped.append((gid, "no longer a closed group in this history", "wholly", PIN_REWORDED))
                continue
            chosen.append((s, e, gid))
        d.pin_why.update({x[0]: x[3] for x in skipped})
        for gid, why, _off, _state in skipped:
            who = "a private pin" if gid in private_keys else f"pin {gid}"
            self._log("info", f"[TAGS] {who} not re-inserted: {why}")
        self._note_off_wire(d, base, [x for x in skipped if x[0] in pins])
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
            # request that has one. A receipt, no alarm: nothing is wrong, but the mind cannot see it.
            self._log("info", f"[TAGS] {len(chosen)} pinned group(s) wait for a legal insertion point")
            d.pin_why.update(dict.fromkeys((g for (_s, _e, g) in chosen), PIN_WAITS))
            self._note_off_wire(d, base, [(g, "waits for a place: everything after the prefix is one run of tool calls; it rides again "
                                              "after the next message that is not a tool result", "wholly", PIN_WAITS)
                                          for (_s, _e, g) in chosen if g in pins])
            return None
        insert = [raw[i] for (s, e, _g) in chosen for i in range(s, e)]
        wire = list(base[:at]) + insert + list(base[at:])
        why = None
        uses = [b.get("id") for m in wire for b in _blocks(m) if b.get("type") == "tool_use"]
        if len(validate(wire)) != len(wire) or not pairs_adjacent(wire):
            why = "orphaned tool_result"
        elif not alternates(wire, d.messages):
            why = "roles would not alternate"
        elif wire[-1] is not current_messages[-1]:
            why = "the final turn would change"
        elif len(uses) != len(set(uses)):
            why = "a tool_use id would appear twice"
        if why:
            d.pin_why.update(dict.fromkeys((g for (_s, _e, g) in chosen), PIN_REFUSED))
            self._alarm(f"tags: overlay refused: pin re-insertion: {why}", kind="tags-overlay",
                        owner=d.owner, pins=len(chosen))
            return None
        self._note_reinserted(d, base, [c for c in chosen if labels.get(c[2]) == "pin"], at, raw)
        self._note_extras(d, [(s, e, g, labels.get(g)) for (s, e, g) in chosen if labels.get(g) != "pin"], at)
        self._log("info", f"[TAGS] overlay: re-inserted {len(chosen)} group(s) "
                          f"({len(insert)} pages) after the ack at wire index {at} (wire-only)")
        return wire

    @staticmethod
    def _not_for_agents(d, private_keys):
        """The page keys Ferry must not add to this request's wire: every private one, on a subagent's. (One
        started with the parent's whole history carries the parent's pages, and would get its pins.)"""
        return private_keys if d.agent else frozenset()

    @staticmethod
    def _reworded_at(d, p, pos):
        """(start, end) of the turn that holds a pin's group when only SOME of its pages are the ones that were pinned, or
        None: it is not here. Claude Code rewrites old pages for some models, and one can be gone. Its user and
        assistant pages speak, never a note of Claude Code's (it repeats them). More than half of them in ONE turn and
        in order are proof; fewer may be anybody's (`ok`), so then the page after the turn must be the one that stood
        there when it was pinned (`next`, a hash; pins from before have none)."""
        notes = set(p.get("sys") or [])
        want = [k for k in p.get("keys") or [] if k not in notes]
        best = None
        for (s, e) in Tags._segs(d):
            at = [pos[k] for k in want if s <= pos.get(k, -1) < e]
            if at and at == sorted(at) and (best is None or len(at) > best[2]):
                best = (s, e, len(at))
        if best is None:
            return None
        s, e, n = best
        follows = e < len(d.keys) and p.get("next") == d.keys[e].partition(".")[0]
        return (s, e) if 2 * n > len(want) or follows else None

    @staticmethod
    def _prefix_of(base):
        """-> (an id of the prefix this wire begins with, its text)."""
        try:
            c0 = base[0].get("content") if base and isinstance(base[0], dict) else None
            return (hashlib.sha256(utf8(json.dumps(c0, ensure_ascii=False, sort_keys=True))).hexdigest()[:16],
                    c0 if isinstance(c0, str) else "")
        except Exception:
            return None, ""

    def _note_off_wire(self, d, base, skipped, once=True):
        """Pins that are not, or not wholly, on this mind's wire [(gid, why, "wholly" | "partly", PIN_*)]: one receipt per
        curated prefix and reason, so that a mind which pinned a page learns when it cannot see it. Size only for a
        private one. Nothing on a subagent's wire is this mind's to know. once=False: an event, said each time."""
        if d.agent or not skipped:
            return
        prefix_id, summary = self._prefix_of(base)
        pos = self._pos(d)
        with self.lock:
            pins, private_keys, out = self.state.get("pins") or {}, self._private_here(d), []
            for gid, why, off, state in skipped:
                p = pins.get(gid)
                if p is None:
                    continue
                seen = p.get("off_seen") if isinstance(p.get("off_seen"), list) else []
                seen = seen if seen[:1] == [prefix_id] else [prefix_id]
                if once and why in seen:
                    continue
                p["off_seen"] = seen if why in seen else [*seen, why]
                loc = self._locate(pos, p.get("keys"), p.get("sys") or [])
                if loc and off == "wholly":               # so that `ferry_tag.py ls` says where the archive has it
                    self._point(p, summary, d.messages[loc[0]:loc[1]])
                who = {"private": True} if not private_keys.isdisjoint(p.get("keys") or []) else {"key": gid}
                out.append({**who, "pages": len(p.get("keys") or []), "est": int(p.get("tokens_est") or 0), "off": off,
                            "state": state, "why": why})
            if not out:
                return
            self._dirty = True
            self._min_receipt(op="pin-off-wire", owner=d.owner, outcome="applied", applied_ts=d.ts, provenance="auto",
                              by="ferry", groups=len(out), pins=out[:FP_MAX], note=OFF_WIRE_NOTE)
            self.tag(d.session, op="pin-off-wire", owner=d.owner, applied_ts=d.ts, provenance="auto",
                     outcome=f"applied pins={len(out)} est={sum(x['est'] for x in out)} "
                             f"partly={sum(x['off'] == 'partly' for x in out)}")
            self.persist(force=True)

    def _point(self, p, summary, pages):
        """The archive lines of a pinned group, found once through the prefix's own pointers. Caller holds the lock."""
        ptrs = self._find_pointers(summary, pages) if not p.get("pointer") else None
        if ptrs:
            bindings = self.state.setdefault("bindings", {})
            for k, ptr in zip(p["keys"], ptrs) if len(p["keys"]) == len(ptrs) else ():
                bindings.setdefault(k, {"tags": ["pinned"], "pointer": None, "tokens_est": None,
                                        "private": False, "pin_reason": None})["pointer"] = ptr
            f0, l0 = ptrs[0].split("#L")
            l1 = ptrs[-1].split("#L")[1]
            p["pointer"] = f"{f0}#L{l0}" + (f"-L{l1}" if l1 != l0 else "")

    def note_retry(self, d, sent, status):
        """server.py, after a refused (400/413) request: `sent`, the body of the one retry, is built without the overlay.
        The pins that are not on it get a receipt: this reply was written without them. Never raises."""
        try:
            if d is None or not d.live or d.agent or not d.keys or not sent:
                return
            on, pos, off = {id(m) for m in sent}, self._pos(d), []
            with self.lock:
                pins = {g: (list(p.get("keys") or []), list(p.get("sys") or [])) for g, p in (self.state.get("pins") or {}).items()}
            for gid, (keys, notes) in pins.items():
                loc = self._locate(pos, keys, notes)
                n = sum(id(d.messages[i]) in on for i in range(*loc)) if loc else 0
                if loc and n < loc[1] - loc[0]:
                    off.append((gid, f"the provider refused this request ({int(status)}) and it was sent again without pins: only "
                                     f"this one reply was written without them", "partly" if n else "wholly", PIN_RETRY))
            d.pin_why.update({x[0]: PIN_RETRY for x in off})
            self._note_off_wire(d, sent, off, once=False)
        except Exception as e:
            self._log("error", f"[TAGS] a retry without pins, not said: {type(e).__name__}: {e}")

    def _note_reinserted(self, d, base, chosen, at, raw):
        """Once per pin per curated prefix: one `tag` row (landed after-ack) and, the
        first time, the pointer where curation archived the group (bindings[key].pointer
        resolves via bin/ferry-fetch to the same content)."""
        prefix_id, summary = self._prefix_of(base)
        with self.lock:
            pins = self.state.get("pins") or {}
            changed, private_keys, elsewhere, untold = False, self._private_here(d), 0, 0
            for (s, e, gid) in chosen:
                p = pins.get(gid)
                private = p is not None and not private_keys.isdisjoint(p.get("keys") or [])
                if private and p.get("sent_to") != self.upstream:
                    if p.get("sent_to"):                  # another provider than the mind was told of
                        elsewhere += 1
                        p["sent_was"] = p["sent_to"]
                    else:                                 # none was recorded (a synopsis, an older store): not "another"
                        untold += 1
                    p["sent_to"], changed = self.upstream, True
                if p is None or p.get("prefix_seen") == prefix_id:
                    continue
                p["prefix_seen"] = prefix_id
                changed = True
                self._point(p, summary, raw[s:e])
                self.tag(d.session, op="pin-reinsert", owner=d.owner, applied_ts=d.ts,
                         applied_at_ord=d.n, provenance="auto",
                         outcome=f"applied pinned group={'private' if private else gid} pages={e - s} "
                                 f"est={p.get('tokens_est')} landed=after-ack "
                                 + ("" if private else f"wire_index={at} ") + f"pointer={p.get('pointer')}")
            if elsewhere or untold:
                self._min_receipt(op="private-pin-provider", owner=d.owner, outcome="applied", applied_ts=d.ts,
                                  provenance="auto", by="ferry", groups=elsewhere + untold, sent_to=self._sent_to())
                self._alarm("tags: private pins go to another provider" if elsewhere else
                            f"tags: a private pin now rides to {self.upstream}", kind="tags-private-provider",
                            groups=elsewhere + untold, provider=self.upstream or "unknown",
                            step="`ferry_tag.py unpin` what this provider must not see")
            if changed:
                self._dirty = True
                self.persist(force=True)

    @staticmethod
    def _canon(rec):
        # 2b review F5: both sides normalised as curation archives them (inline media ->
        # ferry_blob ref, cache_control dropped), so a page carrying an image matches.
        return match_key(rec.get("role"), rec.get("content"))

    def _names_page(self, pairs):
        """[(page, pointer)] -> [bool]: may the pointer stand for the page (its text left out of the wire, out of
        the archive, or indexed there)? Yes when the page's key says all it says. A page with a volatile
        block (volatile_page) is the same as the archived one only if the RECORD says so, whole (match_key,
        as archived); a record that cannot be read is a no. No is always safe: the page stays on the wire,
        or gets a line of its own, a duplicate at worst. A page with no pointer at all is a no."""
        out = [bool(p) for (_m, p) in pairs]
        need = [i for i, (m, p) in enumerate(pairs) if p and volatile_page(m)]
        if need:
            self._load_records({pairs[i][1] for i in need})
            for i in need:
                m, p = pairs[i]
                out[i] = self._rec_sha.get(p) == self._record_sha(m)
        return out

    def _load_records(self, ptrs):
        """The sha of every archive line in `ptrs` not read yet (the archive is append-only: a line never
        changes). ONE PASS PER FILE, only the named lines parsed: give it every pointer a request needs at
        once. A line that could not be read is "" and is not looked for again until its file's size or mtime
        changes: a missing or torn file must not cost a full read on every request. Said once per file.
        Never raises."""
        files = {}
        for p in ptrs:
            m = re.fullmatch(r"(archive_[0-9]{8}\.jsonl)#L([0-9]+)", str(p))
            if m and not self._rec_sha.get(p):
                files.setdefault(m.group(1), {})[int(m.group(2))] = p
        if len(self._rec_sha) > 20000:                    # what this request needs stays, the rest goes
            self._rec_sha = {p: x for p, x in ((p, self._rec_sha.get(p)) for p in ptrs) if x is not None}
        for fname, want in files.items():
            path, why = os.path.join(self.archive_dir, fname), None
            try:
                st = os.stat(path)
                sig = (st.st_size, st.st_mtime_ns)
            except OSError as e:
                sig, why = None, f"{type(e).__name__}: {e}"
            if fname in self._rec_seen and self._rec_seen[fname] == sig and all(p in self._rec_sha for p in want.values()):
                continue                                  # looked for before, and the file is still the same
            got, top = {}, max(want)
            try:
                if why is None:
                    with open(path, "rb") as f:
                        for n, ln in enumerate(f, 1):
                            if n in want:
                                try:
                                    got[want[n]] = self._record_sha(json.loads(ln.decode("utf-8")))
                                except (ValueError, AttributeError):
                                    pass
                            if n >= top:
                                break
            except OSError as e:
                why = f"{type(e).__name__}: {e}"
            self._rec_seen[fname] = sig
            self._rec_sha.update({p: got.get(p, "") for p in want.values()})
            bad = len(want) - len(got)
            if bad and fname not in self._rec_said:
                self._rec_said.add(fname)
                self._log("error", f"[TAGS] {fname}: {bad} of {len(want)} archived page(s) cannot be read back"
                                   + (f" ({why})" if why else "") + ": those pages are not taken for archived")
            elif not bad:
                self._rec_said.discard(fname)

    @staticmethod
    def _record_sha(m):
        """The whole of a page or of its record, as archived. A lone text is the same as a list or as a string:
        Claude Code sends the newest message as a list and the same one as a string on the next request (pagekey)."""
        role, c = m.get("role"), archived_content(m.get("content", ""))
        if role != "assistant" and isinstance(c, list) and len(c) == 1 and isinstance(c[0], dict) and set(c[0]) == {"type", "text"}:
            c = c[0]["text"]
        return hashlib.sha256(utf8(match_key(role, c))).hexdigest()

    def _warm_records(self, d):
        """The records this request's pages will be compared with, read BEFORE the consume step takes the
        lock: a big archive's first read must not make every other request wait. Never raises."""
        try:
            with self.lock:
                known = self._known_pointers()
            if known:
                self._load_records({known[k] for m, k in zip(d.messages or [], d.keys or [])
                                    if k in known and volatile_page(m)})
        except Exception as e:
            self._log("error", f"[TAGS] archived records not read ahead: {type(e).__name__}: {e}")

    def _pointer_index(self, summary):
        """ONE index per prefix (review F3): the archive lines the prefix's slugs name,
        each named file read once, line by line, only the named lines parsed.
        -> {"by": {canon(role, content): [(file, n), ...] in slug order},
            "at": {(file, n): canon}, "thinking": {(file, n): thinking_of}}. Cached by the prefix text itself (identity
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
        at, thinking = {}, {}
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
                                    rec = json.loads(ln.decode("utf-8"))
                                    at[(fname, n)] = self._canon(rec)
                                    if b'thinking"' in ln:
                                        thinking[(fname, n)] = thinking_of(rec.get("content"))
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
        idx = {"by": by, "at": at, "thinking": thinking}
        self._ptr_index = (key, idx)
        return idx

    def _find_pointers(self, summary, pages):
        """-> ['archive_X.jsonl#Ln', ...] one per page, or None: the archive lines the
        prefix's slugs point at whose {role, content} equal the pages, consecutively
        (the first such run in slug order, one whose thinking is the pages' own before any
        other: Claude Code may have stripped the pages' thinking). Read-only over the archive; O(pages) per
        call against the prefix's one index (_pointer_index)."""
        if not summary or not pages:
            return None
        idx = self._pointer_index(summary)
        if not idx["at"]:
            return None
        want = [self._canon(p) for p in pages]
        at = idx["at"]
        runs = [(fname, n) for (fname, n) in idx["by"].get(want[0], ())
                if all(at.get((fname, n + j)) == want[j] for j in range(1, len(want)))]
        if not runs:
            return None
        if len(runs) > 1:
            th = [thinking_of(p.get("content")) for p in pages]
            runs = [(f, n) for (f, n) in runs
                    if all(idx["thinking"].get((f, n + j), "") == th[j] for j in range(len(th)))] or runs
        fname, n = runs[0]
        return [f"{fname}#L{n + j}" for j in range(len(want))]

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
        # `private` beats everything (§3.5): a private group is never removed, so it is
        # never a kind's verbatim example either (§6.6).
        private_keys = self._private_here(d)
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
        elif not alternates(wire, d.messages):
            why = "roles would not alternate"
        elif wire[-1] is not current_messages[-1]:
            why = "the final turn would change"
        if why:
            self._alarm(f"tags: overlay refused: {why}", kind="tags-overlay", owner=d.owner,
                        removed=len(removed))
            return None
        d.removed = removed
        resident = {k: ms[-1] for k, ms in by_kind.items()}
        noted = False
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
                self._dirty = noted = True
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
            if noted:
                # Durable before the forward: the discard's receipt, and the example's pointer (lost in a
                # crash, the next instance would be archived as a second example). Until 2026-12-25 only
                # the NEXT request's view write happened to save them.
                self.persist(force=True)
        self._log("info", f"[TAGS] overlay: removed {len(removed)} group(s), "
                          f"{len(current_messages)} -> {len(wire)} messages (wire-only)")
        return wire

    def _kind_rec(self, kind):
        rule = self.rules.get(kind)
        return {"example": None, "why": rule.why if rule else "", "count": 0, "copies": 0,
                "bytes_discarded": 0, "fired": [], "resident_key": None,
                "tail_version": rule.tail_version if rule else None, "left": [], "counted": [], "kept": [],
                "kept_keys": []}

    # -- H2, stage 4: minimal (design §3.8; card T9, T10, T11(b), U3) -------------------
    def _min_row(self, d, rule, outcome, **kw):
        """One `tag` row for a minimal decision, on the minimal stream (U3)."""
        self.tag(d.session, stream=f"main:minimal:{rule or 'unknown'}", op="minimal", owner=d.owner, applied_ts=d.ts,
                 applied_at_ord=d.n, outcome=outcome, provenance=f"rule:{rule}", **kw)

    def _minimal(self, d, current_messages, validate):
        """-> the minimal body (a list of RAW pages of this request, by identity) or None.

        Fresh event: the trailing group is ONE new, text-only user page whose whole text is
        a minimal rule's pattern, on a `main` owner. Continuation: the owner's open_minimal
        names the trailing group's event, the group grew by exactly one assistant turn and
        its tool_result since the last minimal 200, every tool_use in the group is in the
        rule's loop_tools and every user page after the event carries only tool_result
        blocks; otherwise the request BREAKS OUT (None: FULL, ordinary overlays) and the
        rest of that group stays FULL. Body = the working set's closed groups in order +
        the event group. Nothing composed, nothing rewritten (Forge part 1)."""
        raw, keys = d.messages or [], d.keys or []
        segs = self._segs(d)
        if not segs or not keys:
            return None
        gs, ge = segs[-1]
        with self.lock:
            om = self.state.setdefault("open_minimal", {})
            op_ = om.get(d.owner)
            pos = self._pos(d)
            changed = False
            if op_ is not None:
                ev = pos.get(op_.get("event_key"))
                if ev is not None:
                    changed |= self._label_produced(d, op_, ev)
                if ev is None or ev != gs:
                    # The stretch is over: the event's group closed (a new user turn) or the
                    # history no longer carries it. This request is decided afresh below; the
                    # minimal turns are in Claude Code's own history, which it just sent.
                    del om[d.owner]
                    op_ = None
                    changed = True
            if changed:
                self._dirty = True
                self.persist(force=True)
            if op_ is not None:
                if (not op_.get("broke_out") and self.minimal_rules.get(op_.get("rule")) is not None
                        and self._full_for_op(d, op_.get("rule"))):
                    self._break_out(d, op_, "a waiting op")
                    return None
                return self._minimal_continue(d, op_, gs, ge, current_messages, validate)
            if ge - gs != 1 and gs in set(d.new_idx) and all(raw[i].get("role") == "system" for i in range(gs + 1, ge)):
                # That page can say anything, a human's words too: never on small context.
                rule, _why = self._classify_event(raw[gs])
                if rule is not None:
                    self._min_row(d, rule.name, "not minimal: Claude Code put a system message after the event; FULL")
            if ge - gs != 1 or gs not in set(d.new_idx):
                return None
            rule, why = self._classify_event(raw[gs])
            if rule is None:
                return None
            if why:
                self._min_row(d, rule.name, f"not minimal: the event page carries more than the fixed body "
                                            f"({why}); FULL")
                return None
            if not self._closes_before(raw, segs):
                # Review M2: an unanswered user page just before the event (a human's message
                # Claude Code sent, then the keepalive) must never be dropped by a minimal body.
                self._min_row(d, rule.name, "not minimal: the page before the event is not the reply that "
                                            "closes a closed group (an unanswered user page?); FULL")
                return None
            if not d.main:
                self._min_row(d, rule.name, f"not minimal: owner is not main ({d.f3}); FULL")
                return None
            if keys[gs] in self._private_here(d):
                self._min_row(d, rule.name, "not minimal: the event is private; FULL")
                return None
            if self._full_for_op(d, rule.name):
                self._min_row(d, rule.name, "not minimal: an op is waiting; FULL")
                return None
            return self._minimal_body(d, rule, gs, ge, current_messages, validate, cont=False, op_=None)

    def _op_waits(self, d):
        """The ops still waiting after this request's consume step that this owner can decide -> [an id for each: a held
        op's own, the file and size of a spool]. NOT what FULL cannot help: a spool that must not be read (alarmed), a
        write of tags.json that is owed (alarmed), another owner's op. Caller holds the lock."""
        if self._save_owed:
            return []
        out = [f"op {h.get('op_id')}" for h in self.state.get("held_ops") or [] if self._owner_matches(d, h) and not h.get("own_turn")]
        elsewhere = self._not_ours(d, self._spool_ops(self.spool_path))
        for p in (self.spool_path, self.spool_path + ".consuming"):
            try:
                st = os.lstat(p)
                if self._untrusted(st) is None and not (elsewhere and p == self.spool_path):
                    out.append(f"spool {st.st_ino}:{st.st_size}")
            except OSError:
                continue
        return out

    def _full_for_op(self, d, rule):
        """Must this request, which would be minimal, go FULL because an op waits? A held op may need what only an
        ordinary request leaves (a record of what is behind the prefix, for a re-thunk), and a mind that sends
        nothing but heartbeats would never make one. FULL_PER_OP times per op, then minimal again: what still waits
        then waits for something else (a spool that cannot be opened, receipts that cannot be written, a curation
        that never ends), and every heartbeat would be full for as long as that lasts. Said once per op. FULL_MAX in
        FULL_WINDOW for all ops together: while the fault lasts each NEW op would buy three more. An op that finds
        that spent keeps its tries for later. The counts are in memory: a restart gives them again. Caller holds
        the lock."""
        waits = self._op_waits(d)
        now = time.monotonic()
        self._full_at = [t for t in self._full_at if now - t < FULL_WINDOW]
        if any(self._full_for.get(k, 0) < FULL_PER_OP for k in waits):
            if len(self._full_at) >= FULL_MAX:
                self._min_row(d, rule, f"minimal although an op waits: {FULL_MAX} heartbeats went FULL for ops within the hour")
                return False
            self._full_at.append(now)
            for k in waits:
                self._full_for[k] = self._full_for.pop(k, 0) + 1
            while len(self._full_for) > 500:
                del self._full_for[next(iter(self._full_for))]
            return True
        new = [k for k in waits if self._full_for[k] < 1000]
        if new:
            self._full_for.update(dict.fromkeys(new, 1000))    # said
            self._min_row(d, rule, f"minimal again although an op waits ({FULL_PER_OP} FULL requests did not help)")
            self._alarm("tags: an op is still waiting", kind="tags-op-waiting", waiting=", ".join(new)[:300],
                        reason=f"{FULL_PER_OP} heartbeats went FULL for it and it was not decided",
                        step="`ferry_tag.py status <op_id>`; see the other tags alarms, the modes of tags.ops.jsonl and "
                             "tags.receipts.jsonl (0600, this mind's own), and whether a curation is stuck")
        return False

    @staticmethod
    def _closes_before(raw, segs):
        """-> True when a CLOSED group ends exactly at gs, the event's index and the last group's start (review M2)."""
        if len(segs) < 2:
            return False
        ps, pe = segs[-2]
        gs = segs[-1][0]
        return pe == gs and is_closed(raw, ps, pe)

    def _classify_event(self, msg):
        """-> (rule, None) when the page is exactly a minimal rule's event: EVERY block is a
        text block and their RAW text, nothing stripped (review B1: a system-reminder or a
        local-command block beside the prompt can carry a human's words), is the fixed body,
        once or as two byte-identical copies; empty text blocks are allowed. -> (rule, why)
        when the page carries a rule's fixed body but something else too (FULL, with a row
        naming what, never the text); (None, None) when it is no rule's event."""
        texts, others = _raw_blocks(msg)
        whole = "".join(texts)
        if not others:
            for r in self.minimal_rules.values():
                if r.match_event(whole):
                    return r, None
        for r in self.minimal_rules.values():
            if r.carries(whole) or any(r.carries(t) for t in texts):
                why = []
                tags = sorted(set(VOLATILE_OPEN_RE.findall(whole)))
                if tags:
                    why.append("Claude Code block(s) " + " ".join(f"<{t}>" for t in tags))
                if others:
                    why.append("non-text block(s) " + " ".join(sorted(set(others))))
                if not why:
                    why.append(f"other text beside it ({len([t for t in texts if t])} non-empty text block(s))")
                return r, "; ".join(why)
        return None, None

    def _minimal_continue(self, d, op_, gs, ge, current_messages, validate):
        """A request inside an open minimal stretch. Caller holds the lock."""
        rule = self.minimal_rules.get(op_.get("rule"))
        if op_.get("broke_out"):
            return None                                   # FULL until the group closes (§3.8)
        if rule is None:
            self._break_out(d, op_, "rule-removed")
            return None
        raw = d.messages
        if any(raw[i].get("role") == "system" for i in range(gs, ge)):
            self._break_out(d, op_, "system-message")     # as above
            return None
        if ge - gs != int(op_.get("sent_n") or 0) + 2:
            # Not the direct continuation of the last minimal 200 (a delta, the kill switch,
            # an off path or a failed request answered part of the loop): never re-enter
            # minimal mid-loop on a history Ferry did not shape. FULL.
            self._break_out(d, op_, "gap")
            return None
        what = None
        r_ev, why_ev = self._classify_event(raw[gs])
        if r_ev is not rule or why_ev:
            # The event page itself no longer reads as only the event (a page's key ignores
            # Claude Code's injected blocks, so it can still be "the same page"): FULL (B1).
            what = "message-content"
        for i in range(gs + 1, ge):
            if what:
                break
            m = raw[i]
            if m.get("role") == "assistant":
                for b in _blocks(m):
                    if b.get("type") == "tool_use":
                        ok, lbl = rule.loop_ok(b)
                        if not ok:
                            what = lbl
                            break
            else:
                if (any(b.get("type") != "tool_result" for b in _blocks(m)) or not _blocks(m)
                        or any(_result_carries_more(b) for b in _blocks(m))):
                    what = "message-content"
            if what:
                break
        if what:
            self._break_out(d, op_, what)
            return None
        steps = sum(1 for i in range(gs + 1, ge) if raw[i].get("role") == "assistant" and _has(raw[i], "tool_use"))
        if steps > self.minimal_max_steps and not op_.get("exceeded"):
            op_["exceeded"] = True
            self._dirty = True
            self._min_row(d, rule.name, f"minimal: tool loop exceeded ({steps} > {self.minimal_max_steps}); "
                                        f"stays minimal")
            self._min_receipt(op="minimal", owner=d.owner, rule=rule.name, outcome="minimal: tool loop exceeded",
                          steps=steps, applied_ts=d.ts)
            self.persist(force=True)
        return self._minimal_body(d, rule, gs, ge, current_messages, validate, cont=True, op_=op_, steps=steps)

    def _working_set(self, d, rule, gs):
        """-> ([(s, e)] closed groups in ord order, n_private_excluded, None) or (None, 0, why).
        The groups of the sets the rule's `context` names, located in THIS request's raw
        history by page key; a private group is excluded (§6.6); a member the history does
        not carry fails the whole attempt (a partial working set is never sent). Caller
        holds the lock."""
        raw, keys = d.messages, d.keys
        sets = self.state.get("sets") or {}
        pos = self._pos(d)
        closed = {s: e for (s, e) in self._segs(d)}
        private = self._private_here(d)
        found, n_priv = {}, 0
        for ctx in rule.context:
            st = sets.get(ctx)
            if not st:
                continue
            for gid, g in (st.get("groups") or {}).items():
                loc = self._locate(pos, g.get("keys"))
                if loc is None:
                    return None, 0, f"ws: page unavailable {self._key_out(gid)}"
                s, e = loc
                if s >= gs:
                    continue
                if closed.get(s) != e or not is_closed(raw, s, e):
                    return None, 0, f"ws: not a closed group {self._key_out(gid)}"
                if private & set(keys[s:e]):
                    n_priv += 1
                    continue
                found[s] = (s, e)
        return [found[s] for s in sorted(found)], n_priv, None

    def _minimal_body(self, d, rule, gs, ge, current_messages, validate, cont, op_, steps=0):
        """Assemble and validate the minimal body. Caller holds the lock."""
        raw = d.messages
        ws, n_priv, why = self._working_set(d, rule, gs)
        if why:
            self._min_row(d, rule.name, f"not minimal: {why}; FULL")
            if cont:
                self._break_out(d, op_, "working-set")
            return None
        ws_chars = sum(page_chars(raw[i]) for (s, e) in ws for i in range(s, e))
        ws_est = ws_chars // 4
        if ws_est > self.minimal_max_tokens:
            self._ws_oversize_run += 1
            self._min_row(d, rule.name, f"ws_oversize: working set {ws_est} est > minimal_max_tokens "
                                        f"{self.minimal_max_tokens}; FULL")
            if self._ws_oversize_run >= WS_OVERSIZE_ALARM_AFTER:
                self._alarm("tags: minimal working set oversize", kind="tags-minimal", rule=rule.name,
                            ws_est=ws_est, minimal_max_tokens=self.minimal_max_tokens,
                            consecutive=self._ws_oversize_run, step="retag the working set smaller")
            if cont:
                self._break_out(d, op_, "ws_oversize")
            return None
        self._ws_oversize_run = 0
        wire = [raw[i] for (s, e) in ws for i in range(s, e)] + [raw[i] for i in range(gs, ge)]
        bad = None
        uses = [b.get("id") for m in wire for b in _blocks(m) if b.get("type") == "tool_use"]
        if len(wire) < 2:
            bad = f"{len(wire)} message(s): an empty working set"
        elif wire[0].get("role") != "user":
            bad = "the body would not start with a user turn"
        elif len(validate(wire)) != len(wire) or not pairs_adjacent(wire):
            bad = "orphaned tool_result"
        elif not alternates(wire, raw):
            bad = "roles would not alternate"
        elif not current_messages or wire[-1] is not current_messages[-1]:
            bad = "the final turn would change"
        elif len(uses) != len(set(uses)):
            bad = "a tool_use id would appear twice"
        if bad:
            if not bad.endswith("empty working set"):
                self._alarm(f"tags: overlay refused: minimal: {bad}", kind="tags-overlay", owner=d.owner,
                            rule=rule.name)
            self._min_row(d, rule.name, f"not minimal: {bad}; FULL")
            if cont:
                self._break_out(d, op_, "refused")
            return None
        body_sha = hashlib.sha256(utf8(json.dumps(wire, ensure_ascii=False, sort_keys=True))).hexdigest()
        d.minimal = {"rule": rule.name, "event_key": d.keys[gs], "group_n": ge - gs, "continuation": cont,
                     "ws_groups": len(ws), "ws_pages": sum(e - s for (s, e) in ws), "ws_est": ws_est,
                     "private_excluded": n_priv, "body_n": len(wire), "body_sha": body_sha[:16],
                     "steps": steps, "route": rule.route}
        out = (f"applied minimal rule={rule.name} event={self._key_out(d.keys[gs])} "
               f"{'continuation steps=' + str(steps) if cont else 'event'} ws_groups={len(ws)} "
               f"ws_pages={d.minimal['ws_pages']} ws_est={ws_est} body={len(wire)} of {len(raw)} "
               f"private_excluded={n_priv} body_sha={body_sha[:16]}")
        self._min_row(d, rule.name, out)
        if not cont:
            self._min_receipt(op="minimal", owner=d.owner, rule=rule.name, key=self._key_out(d.keys[gs]),
                          outcome="attempted: minimal context", ws_groups=len(ws), ws_est=ws_est,
                          body_n=len(wire), private_excluded=n_priv, applied_ts=d.ts)
            self._dirty = True
            self.persist(force=True)
        self._log("info", f"[TAGS] minimal ({rule.name}): {len(raw)} -> {len(wire)} messages "
                          f"(ws {len(ws)} group(s), {ws_est:,} est; {'continuation' if cont else 'event'})")
        return wire

    def _break_out(self, d, op_, what):
        """From this request on the owner is FULL until the group closes (§3.8). The receipt
        spelling is the card's: `minimal: broke out on <tool>` / `... on message-content`.
        Caller holds the lock."""
        op_["broke_out"] = what
        op_["broke_ts"] = d.ts
        d.breakout = what
        self._min_receipt(op="minimal", owner=d.owner, rule=op_.get("rule"), outcome=f"minimal: broke out on {what}",
                      key=self._key_out(op_.get("event_key")), applied_ts=d.ts)
        self._min_row(d, op_.get("rule"), f"minimal: broke out on {what}; FULL (raw history + the open group, "
                                          f"ordinary overlays)")
        self._dirty = True
        self.persist(force=True)
        self._log("info", f"[TAGS] minimal ({op_.get('rule')}): broke out on {what}: FULL")

    def _label_produced(self, d, op_, ev):
        """The reply page the last minimal request produced is labelled
        `produced-on:minimal:<rule>` the first time a request carries it; the label is never
        removed, a break-out included (Crossing F-5). -> True when something changed. Caller
        holds the lock."""
        if not op_.get("label_pending"):
            return False
        i = ev + int(op_.get("sent_n") or 0)
        raw = d.messages
        if i >= len(raw) or raw[i].get("role") != "assistant":
            return False
        b = self._binding(d.keys[i])
        lbl = MINIMAL_LABEL + str(op_.get("rule"))
        if lbl not in b["tags"]:
            b["tags"].append(lbl)
        op_["label_pending"] = False
        op_.setdefault("labelled", []).append(d.keys[i])
        del op_["labelled"][:-64]
        self._label_gc(d.owner, d.keys[i])
        return True

    def _label_gc(self, owner, key):
        """Review S3: the produced-on:minimal labels are bounded, the last `minimal_label_max`
        (default 200) per owner, and owners at OWNERS_MAX. The oldest label is removed from its
        binding (an empty binding with no pin, private flag or pointer goes too). The record's
        promise holds for the window kept: a labelled page is never unlabelled while newer
        than the N-th last. Caller holds the lock."""
        ml = self.state.setdefault("minimal_labels", {})
        keys = ml.pop(owner, [])
        if key in keys:
            keys.remove(key)
        keys.append(key)
        ml[owner] = keys                                  # most recently labelled owner last
        drop = keys[:-self.minimal_label_max]
        del keys[:-self.minimal_label_max]
        while len(ml) > OWNERS_MAX:
            drop.extend(ml.pop(next(iter(ml))))
        bindings = self.state.setdefault("bindings", {})
        for k in drop:
            b = bindings.get(k)
            if not b:
                continue
            b["tags"] = [t for t in b.get("tags", []) if not t.startswith(MINIMAL_LABEL)]
            if not b["tags"] and not b.get("pin") and not b.get("private") and not b.get("pointer"):
                del bindings[k]

    def _note_delta_passthrough(self, d):
        """A SHORT request is never minimal (DEC L9): receipted `delta-passthrough` when a
        minimal stretch is open for the owner or a minimal rule would match its last page."""
        try:
            with self.lock:
                op_ = (self.state.get("open_minimal") or {}).get(d.owner)
            rule = op_.get("rule") if op_ else None
            if rule is None and d.messages and d.messages[-1].get("role") == "user":
                r, why = self._classify_event(d.messages[-1])
                rule = r.name if r is not None and not why else None
            if rule is not None:
                self._min_row(d, rule, f"delta-passthrough: a {d.n}-message request is never minimal")
        except Exception as e:
            self._log("error", f"[TAGS] delta-passthrough note failed: {type(e).__name__}: {e}")

    def minimal_failed(self, d, status):
        """H3 (§4; card T11(b)): the upstream answered the minimal body `status` (400/413).
        The caller retries ONCE with the raw body (no overlay, no minimal) and F13 handles
        whatever that answers; never a second minimal attempt. The decision stops being
        minimal (its row is an ordinary main-chain row, nothing opens) and an open stretch
        breaks out."""
        try:
            m = d.minimal or {}
            rule = m.get("rule")
            d.minimal = None
            with self.lock:
                om = self.state.setdefault("open_minimal", {})
                op_ = om.get(d.owner)
                what = f"upstream {status} on the minimal body"
                if op_ is not None:
                    op_["broke_out"] = f"upstream {status}"
                    op_["broke_ts"] = d.ts
                d.breakout = f"upstream {status}"
                self._min_receipt(op="minimal", owner=d.owner, rule=rule, outcome=f"minimal: {what}; raw via F13",
                              applied_ts=d.ts)
                self._min_row(d, rule, f"minimal: {what}; raw via F13 (no overlay, never a second minimal attempt)")
                self._dirty = True
                self.persist(force=True)
        except Exception as e:
            self._log("error", f"[TAGS] minimal_failed failed: {type(e).__name__}: {e}")

    def breakout_f13(self, d, status):
        """H3: the break-out continuation itself answered 400/413 (Forge #6): T11's path,
        receipted in the card's one spelling `minimal: broke out on <tool>; raw via F13`."""
        try:
            with self.lock:
                op_ = (self.state.get("open_minimal") or {}).get(d.owner) or {}
                self._min_receipt(op="minimal", owner=d.owner, rule=op_.get("rule"), status=status,
                              outcome=f"minimal: broke out on {d.breakout}; raw via F13", applied_ts=d.ts)
                self._min_row(d, op_.get("rule"), f"minimal: broke out on {d.breakout}; raw via F13 "
                                                  f"(upstream {status})")
                self._dirty = True
                self.persist(force=True)
        except Exception as e:
            self._log("error", f"[TAGS] breakout_f13 failed: {type(e).__name__}: {e}")

    def minimal_stream(self, d, stream, stream_key):
        """U3: a minimal request's (stream, stream_key) are `main:minimal:<rule>` and
        `<F3 key>|minimal:<rule>`, so metrics' delta chain (keyed session|stream_key) never
        reads it as a main-chain turn. Anything else passes through unchanged."""
        if d is None or not d.live or not d.minimal or stream != "main":
            return stream, stream_key
        r = d.minimal["rule"]
        return f"main:minimal:{r}", f"{stream_key}|minimal:{r}"

    # -- H4 --------------------------------------------------------------------
    def mark_seen(self, d, status):
        """Only on a 200 for a FULL turn-path request: ledger += occurrences, head and
        last_full_n re-adopted, kind fires / counted kinds / kept rows each ONCE per
        page key, the history-reset / -rewrite rows. Probes and SHORT requests mark
        nothing."""
        if d.live and status == "incomplete" and d.shape == "FULL" and d.minimal and not d.minimal.get("continuation"):
            self._minimal_outcome(d, "not completed: relay incomplete (no message_stop, or an event: error)")
        if not d.live or status != 200 or d.shape != "FULL":
            return False
        try:
            with self.lock:
                if d.minimal and not d.minimal.get("continuation"):
                    self._minimal_outcome(d, "applied: answered on minimal context", locked=True)
                changed = self._mark(d)
                self.persist(force=changed)
            return True
        except Exception as e:
            self._log("error", f"[TAGS] mark_seen failed: {type(e).__name__}: {e}")
            self._row("error", f"tags: mark_seen failed: {type(e).__name__}", session=d.session)
            return False

    def _minimal_outcome(self, d, outcome, locked=False):
        """The truth about a minimal event request's receipt, written once the relay is known
        (the decision-time receipt only says `attempted: minimal context`). Never raises."""
        try:
            m = d.minimal
            def go():
                self._min_receipt(op="minimal", owner=d.owner, rule=m["rule"], key=self._key_out(m["event_key"]),
                                  outcome=outcome, ws_groups=m["ws_groups"], ws_est=m["ws_est"],
                                  body_n=m["body_n"], private_excluded=m["private_excluded"], applied_ts=d.ts)
                self._dirty = True
            if locked:
                go()
            else:
                with self.lock:
                    go()
                    self.persist(force=True)
        except Exception as e:
            self._log("error", f"[TAGS] minimal receipt failed: {type(e).__name__}: {e}")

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
        # T8: a /compact's history starts its own count. (Once: a second request classified before the
        # first one's 200 landed finds the new head already here, and adds to its counts.)
        counts = {} if d.reset and rec["head"] != d.head else dict(rec["counts"])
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
        if d.minimal:
            # Stage 4 (§3.8): the stretch opens (or advances) only on a 200 for the minimal
            # body: the reply it produced is the page the next request labels.
            om = self.state.setdefault("open_minimal", {})
            if not d.minimal.get("continuation"):
                self.state["last_minimal_at"] = d.ts      # a minimal rule fired: /health.last_rule_fire_at
            prev = om.get(d.owner) or {}
            om[d.owner] = {"rule": d.minimal["rule"], "event_key": d.minimal["event_key"],
                           "sent_n": d.minimal["group_n"], "steps": d.minimal.get("steps", 0),
                           "label_pending": True, "broke_out": None, "ts": d.ts,
                           "exceeded": bool(prev.get("exceeded")) if d.minimal.get("continuation") else False,
                           "labelled": list(prev.get("labelled") or []) if d.minimal.get("continuation") else []}
            while len(om) > OWNERS_MAX:
                del om[next(k for k in om if k != d.owner)]
            changed = True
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
        if d is not None and d.live and d.agent and d.shape != "PROBE":
            self._refuse_for_agent(d)
        if d is None or not d.live or d.shape != "FULL" or d.agent:
            return None
        self._warm_records(d)
        try:
            out = self._consume(d, payload)
            self._undone_check(d)
        except Exception as e:
            self._log("error", f"[TAGS] spool consume failed: {type(e).__name__}: {e}")
            self._row("error", f"tags: spool consume failed: {type(e).__name__}", session=d.session)
            out = None
        self._finish_private(d)
        self._note_view(d)
        self.check_starvation(payload, "pin time (consume step)", d)
        return out

    # -- page keys an older Ferry wrote (pagekey VERSIONS) -------------------------------
    # The first three are read at every request; the rest only when an `unkeyed` key was placed.
    KEYED = ("pins", "priority", "sets", "open_minimal", "minimal_labels", "kinds")

    @classmethod
    def _strings(cls, x):
        """Every string in a section, dict keys included: the page keys are among them."""
        if isinstance(x, str):
            yield x
        elif isinstance(x, dict):
            for k, v in x.items():
                yield k
                yield from cls._strings(v)
        elif isinstance(x, list):
            for v in x:
                yield from cls._strings(v)

    @classmethod
    def _page_keys_in(cls, st):
        """Every page key a store holds (an alias's is another Ferry's business)."""
        found = {k for k, b in (st.get("bindings") or {}).items() if not b.get("alias_of")}
        for sec in cls.KEYED:
            found.update(x for x in cls._strings(st.get(sec)) if PAGE_KEY_RE.fullmatch(x))
        return found

    @classmethod
    def _note_older_keys(cls, st):
        """A store an older Ferry wrote (last): every page key it holds goes on a list, `unkeyed`,
        until a request shows which page it is. PER KEY, not one flag for the store: `<hash>.<n>`
        cannot tell which numbering it is from, and the conversation that speaks first after an
        upgrade is not the one the other keys belong to (their pins then vanished)."""
        frm = int(st.get("page_keys") or 1)
        if frm == PAGE_KEY_VERSION:
            return
        found = cls._page_keys_in(st)
        st.pop("unkeyed", None)
        if found:
            st["unkeyed"] = {"from": frm, "keys": sorted(found)}
        st["page_keys"] = PAGE_KEY_VERSION

    def _rekey(self, d):
        """Move the keys an older Ferry recorded to today's, at a request that proves which pages
        they are. Runs before the spool, so an op sees only today's keys.

        A reply that carries thinking: its version 1 key is unlike any other page's, so it is moved
        whenever it is met. Every other key on the `unkeyed` list is moved only with its evidence
        from THIS conversation: all pages of its group stand together here under the older keys, or
        the record itself names this session (an open set's start and a kind's instances have only
        their own key to go by). Then it leaves the list, moved or found to be today's.
        A private page keeps its older keys as well (_alias_private).

        THE VIEWS (tags.view.json) are not renamed: this owner's is noted again, with today's keys, at the
        end of this same step; another owner's keeps the keys it was noted with until its own next
        request. Dropping it would make that session's CLI count in someone else's history, while an op
        stamped with an older key is checked page by page under every version (_is_key). Never raises."""
        try:
            with self.lock:
                moved, seen = {}, set()
                for version, ks in d.older_keys:
                    if version == 1:
                        moved = {o: k for m, o, k in zip(d.messages, ks, d.keys) if o != k and has_thinking(m)}
                pend = self.state.get("unkeyed") or {}
                if pend.get("keys"):
                    old = set(pend["keys"])
                    by_thinking = old & set(moved)
                    self._place_unkeyed(d, old, int(pend.get("from") or 1), moved, seen)
                    seen |= by_thinking
                self._place_after_rollback(d, set(pend.get("keys") or ()), moved)
                moved = {o: k for o, k in moved.items() if o != k}
                n = self._rekey_state(moved, self.KEYED if seen else self.KEYED[:3]) if moved else 0
                if seen:
                    pend["keys"] = sorted(set(pend["keys"]) - seen)
                    if not pend["keys"]:
                        self.state.pop("unkeyed", None)
                kept = self._alias_private(d, range(len(d.keys)))
                if n or kept or seen:
                    self._dirty = True
                    self.persist(force=True)
            if n:
                self._log("info", f"[TAGS] {n} page key(s) from an older Ferry moved to today's")
        except Exception as e:
            self._log("error", f"[TAGS] re-key failed: {type(e).__name__}: {e}")
            self._row("error", f"tags: re-key failed: {type(e).__name__}", session=d.session)

    def _keyed_groups(self):
        """The key list of every recorded group: pins, priority, set members."""
        st = self.state
        groups = list((st.get("pins") or {}).values()) + list((st.get("priority") or {}).values())
        for x in (st.get("sets") or {}).values():
            groups.extend((x.get("groups") or {}).values())
        return [g.get("keys") or [] for g in groups]

    def _place_after_rollback(self, d, unkeyed, moved):
        """A Ferry of version 1 leaves `page_keys: 3` in the store, so a pin or set made under it
        after a rollback is on no list at the next upgrade. It shows itself: a key whose HASH is
        this page's older one and not today's. Its group is moved when it stands here whole. Not
        when only the ordinal of another page of it differs: that key also names a page of today,
        and moving it would take that page's marks along. Caller holds the lock."""
        differ = {o for _v, ks in d.older_keys for o, k in zip(ks, d.keys)
                  if o.partition(".")[0] != k.partition(".")[0]}
        for ks in self._keyed_groups() if differ else ():
            if differ.isdisjoint(ks) or not unkeyed.isdisjoint(ks):
                continue
            for _v, older in d.older_keys:
                loc = self._locate({k: i for i, k in enumerate(older)}, ks)
                now = d.keys[loc[0]:loc[1]] if loc else []
                if now and all(o == k or o in differ for o, k in zip(ks, now)):
                    moved.update(zip(ks, now))
                    break

    def _place_unkeyed(self, d, old, frm, moved, seen):
        """Fill `moved` (old key -> today's) and `seen` for the keys in `old` this request places.
        `frm`: the version that wrote the store. Caller holds the lock."""
        st, raw = self.state, d.messages
        older, lists = dict(d.older_keys), []
        for v in (2, 1, PAGE_KEY_VERSION):                # today's last: written before a rollback
            ks = older.get(v, d.keys)
            if (v <= frm or v == PAGE_KEY_VERSION) and ks not in lists:
                lists.append(ks)
        at = [(ks, {k: i for i, k in enumerate(ks)}) for ks in lists]

        def put(keys, now):
            for o, k in zip(keys, now):
                if o in old and o not in seen:
                    seen.add(o)
                    moved.setdefault(o, k)

        for ks in self._keyed_groups():
            if ks and old.issuperset(ks) and seen.isdisjoint(ks):
                loc = next((p for p in (self._locate(pos, ks) for _l, pos in at) if p), None)
                if loc:
                    put(ks, d.keys[loc[0]:loc[1]])
        bound = old & set(st.get("bindings") or {})       # tags and `private` go on whole groups
        for (s, e) in segment(raw) if bound else ():
            for ks, _pos in at:
                if bound.issuperset(ks[s:e]):
                    put(ks[s:e], d.keys[s:e])
                    break
        # Records that name this session, and the kinds this very request matched.
        me, single = f"{d.session or '-'}|", set()
        for sec in ("open_minimal", "minimal_labels"):
            for owner, x in (st.get(sec) or {}).items():
                if owner.startswith(me):
                    single.update(self._strings(x))
        single.update(x.get("open_from") for x in (st.get("sets") or {}).values() if x.get("open_from"))
        now = {k: i for i, k in enumerate(d.keys)}
        kinds = set(self._strings(st.get("kinds")))
        for k in [m["key"] for m in d.matches] + [c[1] for c in d.counted] + [c[1] for c in d.kept]:
            if k in now:
                single.update(x for x in (ks[now[k]] for ks in lists) if x in kinds)
        for k in (single & old) - seen:
            i = next((pos[k] for _l, pos in at if k in pos), None)
            if i is not None:
                put([k], [d.keys[i]])

    def _rekey_state(self, moved, sections):
        """-> how many recorded keys were renamed by `moved` (old -> new, all at once) in the
        bindings and `sections`. Caller holds the lock."""
        st, bindings = self.state, self.state.get("bindings") or {}
        go = {k for k, b in bindings.items() if k in moved and not self._is_alias(b)}
        hit = {sec for sec in sections if any(x in moved for x in self._strings(st.get(sec)))}
        if not go and not hit:
            return 0
        n = len(go)

        def renamed(x):
            nonlocal n
            if isinstance(x, str):
                n += x in moved
                return moved.get(x, x)
            if isinstance(x, list):
                return [renamed(v) for v in x]
            if isinstance(x, dict):
                return {moved.get(k, k): renamed(v) for k, v in x.items()}
            return x

        moved_secs, out = {sec: renamed(st[sec]) for sec in hit}, {}
        for k, b in bindings.items():
            for ref in ("pin", "alias_of"):               # these name a page too
                if b.get(ref) in moved:
                    b = {**b, ref: moved[b[ref]]}
            if k in go:
                k, b = moved[k], {x: v for x, v in b.items() if x != "alias_of"}
            out[k] = self._merged_binding(out[k], b) if k in out else b
        st.update(moved_secs, bindings=out)               # all at once: an exception above leaves every key as it was
        return n

    @staticmethod
    def _is_alias(b):
        """A binding that only repeats another page key's `private` under the key an older Ferry
        computes (_alias_private). One an older Ferry has since put another tag on is not."""
        return bool(b.get("alias_of")) and set(b.get("tags") or ()) <= {"private"}

    def _alias_private(self, d, idxs):
        """ROLLBACK (bin/ferry-restart rolls back by itself): an older Ferry looks a page up under
        the key it computes, and would write the gist of a private page it does not find. So a
        private page is bound under every older key as well; those bindings say nothing but
        `private`. Where only the ORDINAL differs the old key names another page of today, one in
        the same words, so there is none. -> how many were added: an alias already there changes
        nothing. Caller holds the lock."""
        bindings, n = self.state.get("bindings") or {}, 0
        for i in idxs if d.older_keys else ():
            key = d.keys[i]
            b = bindings.get(key)
            if not b or not b.get("private"):
                continue
            for _version, ks in d.older_keys:
                old = ks[i]
                if old.partition(".")[0] == key.partition(".")[0] or old in bindings:
                    continue
                bindings[old] = {"tags": ["private"], "pointer": None, "tokens_est": b.get("tokens_est"),
                                 "private": True, "pin_reason": None, "alias_of": key}
                n += 1
        return n

    @staticmethod
    def _merged_binding(a, b):
        out = {**b, **{k: v for k, v in a.items() if v is not None}}
        out["private"] = bool(a.get("private") or b.get("private"))
        for k in ("tags", "pointers", "tool_use_ids", "private_ops"):
            if a.get(k) or b.get(k):
                out[k] = list(dict.fromkeys((a.get(k) or []) + (b.get(k) or [])))
        return out

    @staticmethod
    def _is_key(d, i, key):
        """Page i of this history is the page `key` named, by today's key or by an older
        Ferry's (an op queued just before the upgrade)."""
        return d.keys[i] == key or any(ks[i] == key for _v, ks in d.older_keys)

    def _note_view(self, d):
        """The VIEW (review M4): the page keys of a live FULL request of a non-agent owner,
        the history `--ord` / `--last` count in. The CLI reads it at queue time and stamps
        the op with the history count, the page keys at its start and end AND the owner
        the view belongs to; the consume step refuses to apply the op to a history that
        no longer carries those pages (failed:history-changed) and applies it only at a
        request of THAT owner (pin-rollout fix 1). Written at once when it changes, before the
        request is forwarded, so the CLI reads the history the mind was just shown.

        ONE VIEW PER OWNER (keyed by the ledger's owner key session|agent|f3, LRU over
        VIEWS_MAX, most recently noted last): with one global view a CLI in a second session
        stamped its op from the first session's history ("history has 7 pages, the op was
        counted in 9", T23(b) shape 2). It goes to its own small file, tags.view.json
        (VIEW_NAME), with the quota line `ferry_tag.py quota` prints: tags.json is not
        rewritten for it (T26). Never raises."""
        try:
            with self.lock:
                v = self._views.get(d.owner) or {}
                self._quota()                             # `ferry_tag.py quota` reads THIS history's number
                quota = dict(self.state.get("quota") or {})
                same = (v.get("n") == d.n and v.get("keys") == d.keys
                        and next(reversed(self._views), None) == d.owner)
                if not same:
                    rec = {"owner": d.owner, "session": d.session or None, "main": bool(d.main),
                           "n": d.n, "keys": list(d.keys or []), "page_keys": PAGE_KEY_VERSION, "ts": d.ts}
                    self._views.pop(d.owner, None)
                    self._views[d.owner] = rec            # most recently noted last
                    self._view_txt[d.owner] = self._view_json(rec)
                    while len(self._views) > VIEWS_MAX:
                        o = next(iter(self._views))
                        del self._views[o]
                        self._view_txt.pop(o, None)
                if not same or quota != self._view_quota or not self._view_on_disk:
                    self._view_quota = quota
                    self._dirty = True
                    self._write_views()
                    # tags.json is written here only when there is none yet (a mind's first request)
                    # or when it still carries the old keys.
                    if self._sig is None or self._drop_views:
                        self.persist(force=True)
                if self._save_owed:                       # an earlier write failed: this request saves it
                    self.persist(force=True)
        except Exception as e:
            self._log("error", f"[TAGS] view not recorded: {type(e).__name__}: {e}")

    @staticmethod
    def _stamped_owner(op):
        """The owner whose recorded view the CLI stamped this op from, or None (an
        unstamped op, or one stamped by a CLI older than per-owner views)."""
        ex = op.get("expect") if isinstance(op, dict) else None
        o = ex.get("owner") if isinstance(ex, dict) else None
        return o if isinstance(o, str) and o else None

    @staticmethod
    def _owner_matches(d, op):
        """May this request decide `op`? Yes when the op is unstamped, or stamped from this
        very owner. The owner key ends in the F3 shape (model / tool count / streaming), and a
        live conversation changes it (a tool loaded, an MCP server up, /model): the SAME
        session and agent under another shape decides it too, if its history still carries the
        stamped pages, or if it is the main stream (so a /compact there still fails closed as
        history-changed). Any other session, or a side call of this one with another
        history, leaves it queued."""
        sess = op.get("session")
        if isinstance(sess, str) and sess and (d.agent or d.session and d.session != sess):
            return False
        so = Tags._stamped_owner(op)
        if not so or so == d.owner:
            return True
        if not d.session or not so.startswith(f"{d.session}|{d.agent or '-'}|"):
            return False
        return bool(d.main) or Tags._history_changed(d, op) is None

    @staticmethod
    def _answer_at(d, op):
        """The index of the page in this request's history that holds the answer of the very command that queued `op`, or None.

        ONLY from where that command stands beside it (review of 958b048): the result of a Bash call, paired by its id, whose own command
        runs ferry_tag with this verb; or what a human's own `!` command printed (Claude Code 2.1.285 and 2.1.353 send that as two text
        blocks, the input and then the output). A helper's answer can come to the mind by any other tool (TaskOutput, SendMessage, a
        transcript it reads, a web page), and it is not the mind's. Nor is the answer to a command that named the id itself (`status`)."""
        oid, verb = op["op_id"], str(op.get("op") or "")
        said, need = (f"queued {oid}:", f"status {oid}"), ["ferry_tag", *(verb.split("-") if verb.startswith("set-") else [verb])]

        def runs(command):
            return isinstance(command, str) and oid not in command and all(
                re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])" if w != "ferry_tag" else w, command) for w in need)
        uses = None
        for i in range(len(d.messages or []) - 1, -1, -1):
            m = d.messages[i]
            if m.get("role") != "user":
                continue
            blocks = _blocks(m)
            for k, b in enumerate(blocks):
                if b.get("type") == "tool_result":
                    if not any(x in _search_text({"content": [b]}) for x in said):
                        continue
                    if uses is None:
                        uses = {u.get("id"): u for p in d.messages if p.get("role") == "assistant" for u in _blocks(p) if u.get("type") == "tool_use"}
                    u = uses.get(b.get("tool_use_id")) or {}
                    if u.get("name") in COMMAND_TOOLS and isinstance(u.get("input"), dict) and runs(u["input"].get("command")):
                        return i
                elif b.get("type") == "text" and k and blocks[k - 1].get("type") == "text":
                    out, inp = BANG_OUT.fullmatch(str(b.get("text"))), BANG_IN.fullmatch(str(blocks[k - 1].get("text")))
                    if out and inp and runs(inp[1]) and any(x in out[1] for x in said):
                        return i
        return None

    def _own_turn(self, d, op):
        """The start of the turn in which `op` was typed, when its --grep words stand in THAT turn beside the command itself; or None. A mind
        that marks "this page" while it is still writing it means that one, and a --grep never looks at a turn that ran ferry_tag."""
        at, text = self._answer_at(d, op), (op.get("selector") or {}).get("grep")
        turn = next(((s, e) for (s, e) in self._segs(d) if at is not None and s <= at < e), None)
        if turn is None or not isinstance(text, str) or not text:
            return None
        tag_calls = set()
        for i in range(*turn):
            rest = []
            for b in _blocks(d.messages[i]):
                if b.get("type") == "tool_use" and "ferry_tag" in json.dumps(b.get("input"), ensure_ascii=False):
                    tag_calls.add(b.get("id"))
                elif not (b.get("type") == "tool_result" and b.get("tool_use_id") in tag_calls
                          or b.get("type") == "text" and str(b.get("text")).startswith(("<bash-input>", "<bash-stdout>"))):
                    rest.append(b)
            if text in _search_text({"content": rest}):
                return turn[0]
        return None

    def _asker(self, d, op):
        """May this request decide `op`? None: yes. "wait": another conversation's, or not proven yet. "unknown": nobody can be found who
        asked. An op without `session` (an older CLI) has only the owner's stamp to go by. `named`: the command said whose turn it means."""
        sess = op.get("session")
        if not isinstance(sess, str) or not sess or op.get("proven") is True:
            return None if self._owner_matches(d, op) or not sess else "wait"
        if d.agent or d.session and d.session != sess:
            return "wait"
        if op.get("named") is True:
            return None if d.main else "wait"
        if self._answer_at(d, op) is not None:
            return None
        return "unknown" if _days_since(op.get("ts")) * 86400 > ASKER_WAIT else "wait"

    def _spool_ops(self, path):
        """The ops in the spool as it stands, read only: [] when it is not there, None when it cannot be read or holds a line that is no op."""
        try:
            fd = os.open(path, os.O_RDONLY | _O_SAFE)
        except FileNotFoundError:
            return []
        except OSError:
            return None
        try:
            if self._untrusted(os.fstat(fd)):
                return None
            with os.fdopen(os.dup(fd), "rb") as f:
                ops = [json.loads(ln) for ln in f.read().split(b"\n") if ln.strip()]
            return ops if all(isinstance(o, dict) and isinstance(o.get("op_id"), str) for o in ops) else None
        except (OSError, ValueError):
            return None
        finally:
            os.close(fd)

    def _not_ours(self, d, ops):
        """Is there nothing in `ops` that this request can decide or clear away?"""
        done = set(self.state.get("applied_ops") or [])
        if self._terminal is None:
            self._terminal = self._load_terminal()
        return bool(ops) and all(o["op_id"] not in done and o["op_id"] not in self._terminal and self._asker(d, o) == "wait" for o in ops)

    def _spool_again(self, ops):
        """Ops of other conversations go back into the spool, where they came from: their --grep words may stand in no other file."""
        have = {o["op_id"] for o in self._spool_ops(self.spool_path) or []}
        data = "".join(json_text(o) + "\n" for o in ops if o["op_id"] not in have).encode("utf-8")
        if not data:
            return
        fd = os.open(self.spool_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | _O_SAFE, 0o600)
        try:
            _flock(fd, True)
            os.write(fd, data)
            os.fsync(fd)
        finally:
            _flock(fd, False)
            os.close(fd)

    def _refuse_for_agent(self, d):
        """A subagent's request: an op that ITS command queued is refused, at once, so that its next `status` says so. The line stays
        in the spool; the mind's next request finds the op decided and clears it away. Never raises."""
        try:
            with self.lock:
                if not os.path.lexists(self.spool_path):
                    return
                ops = [o for o in self._spool_ops(self.spool_path) or [] if o.get("session") and o.get("named") is not True
                       and (not d.session or o["session"] == d.session)]
                if self._terminal is None:
                    self._terminal = self._load_terminal()
                results = [{"ts": _now(), "op_id": o["op_id"], "op": o.get("op"), "tag": o.get("tag"), "by": "declared:subagent", "agreed": None,
                            "via": "cli", "provenance": "declared:cli:subagent", "owner": d.owner, "target": self._target_str(o.get("selector")),
                            "outcome": "refused:subagent", "why": SUBAGENT_WHY}
                           for o in ops if o["op_id"] not in self._terminal and self._answer_at(d, o) is not None]
                if not results or not self._append_receipts(results):
                    return
                self._terminal.update(r["op_id"] for r in results)
                self._say_undone(results)
                by_id = {o["op_id"]: o for o in ops}
                if any([self._note_undone(d, by_id[r["op_id"]], r, None) for r in results]):
                    self._dirty = True
                    self.persist(force=True)
                    self._undone_alarm()
                for r in results:
                    self.tag(d.session, op=r["op"], op_id=r["op_id"], owner=d.owner, outcome=r["outcome"], provenance=r["provenance"])
        except Exception as e:
            self._log("error", f"[TAGS] a subagent's op was not refused: {type(e).__name__}: {e}")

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
        if time.monotonic() - self._untrusted_at >= self.alarm_rearm or not self._untrusted_at or not self._stands(SPOOL_ALARM_KIND):
            self._alarm(SPOOL_UNTRUSTED, kind=SPOOL_ALARM_KIND, spool=path, reason=why,
                        step="the spool is ignored whole: chmod 600 it as the mind's user, or remove it")
            self._untrusted_at = time.monotonic()

    def _spool_fine(self):
        """The alarm about the queue stands until it can be read again (server.py keeps it over good turns)."""
        self._end_alarm(SPOOL_ALARM_KIND)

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
        self._cur_keys = list(d.keys or [])              # what pinned_est counts in (fix 2)
        consuming = self.spool_path + ".consuming"
        with self.lock:
            if self._save_owed and not self.persist(force=True):
                # NOTHING IS DECIDED WHILE A WRITE IS OWED (review 4, S3). A decision that cannot be saved is taken
                # back and made again at the next request, and a ka-thunk or yeet archives its pages each time:
                # two of them grew the archive on every request of a full disk. The ops stay where they are, in
                # the spool or held; the first request that can write decides them.
                return None
        self._rekey(d)                                    # an older Ferry's page keys, before any op
        self._stage3_pre(d, payload)                      # auto-tag open sets; ops held for a curation
        with self.lock:
            if os.path.lexists(consuming):                # a previous consume did not finish
                return self._consume_path(d, payload, consuming)
            if not os.path.lexists(self.spool_path):
                self._spool_fine()
                return 0
            if self._not_ours(d, self._spool_ops(self.spool_path)):
                self._spool_fine()
                return 0                                  # it waits where it is, for the conversation that asked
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
                    return self._consume_data(d, payload, _read_all(fd), consuming)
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
            data = _read_all(fd)
        finally:
            os.close(fd)
        # Closed BEFORE it is decided: the end of that removes the file, and Windows removes none that is open. It failed after
        # the first op; `.consuming` then stood before the spool for ever, and no later op was read (Lodestone, 2026-12-31).
        return self._consume_data(d, payload, data, path)

    def _consume_data(self, d, payload, data, consuming):
        """`data` is what the renamed spool holds: decide each op once, persist, receipts,
        THEN remove `consuming`. Caller holds the lock."""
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
            op.pop("holds", None)                         # ours to count (_re_thunk), never the spool's
            for k in ("proven", "own_turn", "asked"):     # ours too
                op.pop(k, None)
            ops.append(op)
        # Lines that are not ops are MOVED to tags.ops.rejected (0600, verbatim), never
        # cut away with the spool (review S2): before any op is applied, so a failure
        # here leaves `.consuming` whole and nothing decided.
        if rejected and not self._reject_lines(rejected, d):
            return None
        if self._terminal is None:
            self._terminal = self._load_terminal()
        later = [o for o in ops if self._not_ours(d, [o])]
        if later:                                         # first: a crash after it leaves them twice, and decided once
            try:
                self._spool_again(later)
            except OSError as e:
                self._log("error", f"[TAGS] ops of another conversation not put back, nothing decided: {type(e).__name__}: {e}")
                return None
            ops = [o for o in ops if o not in later]
        # ALL OR NOTHING: whatever stops this before tags.json is on disk (a write that fails, an exception
        # anywhere below) puts the state back as it was, so `.consuming` is decided again at the next
        # request. Without that an op stayed "applied" in memory only: its replay read as done, the spool
        # was removed, and a restart had never heard of it.
        snapshot = json.dumps(self.state)
        try:
            results = self._decide(d, payload, ops)
        except BaseException:
            self._restore(snapshot)
            raise
        if results is None:
            self._restore(snapshot)                       # nothing applied; `.consuming` stays
            return None
        return self._decided(d, results, consuming)

    def _decide(self, d, payload, ops):
        """Apply each op once to the state and save it. -> the receipts, or None: tags.json was not
        written (the caller restores the state). Caller holds the lock."""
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
            asked = self._asked(d, op)
            r = self._apply_op(d, op, payload)
            results.append(r)
            changed = self._note_undone(d, op, r, asked) or changed
            if r["outcome"] == "applied":
                applied_ops.append(oid)
                self.state["last_op_at"] = r.get("applied_ts")
                if r["op"] in THRASH_VERBS:
                    r.update(cache_read_before=None, cache_read_after=None)   # not known yet: note_main_row
                self._receipt(**{k: v for k, v in r.items() if k not in ("id", "ts")})
                r["id"] = self.state["receipts"][-1]["id"]
                changed = True
            elif r["outcome"] == "queued":                # held for a live curation (§8): kept in the sidecar
                held = self.state.setdefault("held_ops", [])
                if op.get("own_turn") and asked:
                    op["asked"] = asked
                held.append(op)
                del held[:-HELD_OPS_MAX]
                changed = True
        del applied_ops[:-APPLIED_OPS_MAX]
        # A refusal or a failure writes NOTHING to tags.json (refused before any
        # write, §6.4): its record is the receipts line and the tag row.
        if changed:
            self._quota()
            if not self.persist(force=True):
                return None
        return results

    def _decided(self, d, results, consuming):
        """The state is on disk: receipts and rows, THEN remove `consuming`. Caller holds the lock."""
        written = self._append_receipts(results)
        if written:                                       # (else: decided again, and that has an alarm of its own)
            self._say_undone(results)
        for r in results:
            if r["outcome"] != "applied" and not written:
                continue                                  # not decided for the record: re-decided next time
            if r["outcome"] not in ("applied", "queued"):
                self._terminal.add(r["op_id"])
            if written:
                self._await_cache(d, r)
            self.tag(d.session, op=r["op"], op_id=r["op_id"], owner=d.owner,
                     applied_ts=r.get("applied_ts"), applied_at_ord=r.get("applied_at_ord"),
                     withheld_est=r.get("withheld_est"), mapped_in_est=self._back_est(r),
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
        self._spool_fine()
        if results:
            self._log("info", f"[TAGS] spool: {len(results)} op(s) decided: "
                              + ", ".join(f"{r['op_id']}={r['outcome']}" for r in results))
        return len(results)

    def _say_undone(self, results):
        """NEVER SILENT: an `add private`, a pin or a synopsis that was not applied is an alarm, naming the op and why, no
        text; so are a tag that only looks like a reserved word and an op this Ferry does not know. The mind that typed
        it saw `queued`, and may believe that a page is private when it is not. (What is refused for the budget has its
        own alarm.)"""
        def what(r):
            verb, tag = r.get("op"), r.get("tag") if isinstance(r.get("tag"), str) else ""
            if verb not in OP_VERBS:
                return "an unknown op"
            if verb == "pin":
                return "pin"
            if verb == "add" and (tag in RESERVED_TAGS[:2] or tagnames.meant(tag)):
                word = tagnames.meant(tag) or tag
                return f"add {word}" + ("" if word == tag else " (misspelt)")
            return "synopsis" if verb == "add" and tag.startswith(SYNOPSIS_PREFIX) else None
        bad = [(what(r), r) for r in results if str(r["outcome"]).startswith(("failed", "refused")) and r["outcome"] != "refused:budget"]
        bad = [(w, r) for w, r in bad if w]
        if not bad:
            return
        # A kind of its own for private, and it stands (_undone_alarm): a pin that is refused later must not take its place.
        these = [(w, r) for w, r in bad if not w.startswith("add private")]
        if these:
            self._alarm("tags: a page is NOT pinned: the pin was not applied" if any("pin" in w for w, _r in these) else "tags: an op was NOT applied",
                        kind="tags-op-undone",
                        ops="; ".join(f"{r['op_id']} {w}: {str(r['outcome']).split(' ')[0]}" for w, r in these)[:400],
                        step="`ferry_tag.py status <op id>` says why; ask for it again")

    # -- a private mark that was not put stands as an alarm until that is not so any more --------------------------------
    @staticmethod
    def _asked(d, op):
        """What an `add private` was asked for, as a fingerprint: the same words, or the same page (--key), in the same conversation. Not for a
        place (--last, --ord): the next time that is another page."""
        sel = op.get("selector") if isinstance(op.get("selector"), dict) else {}
        what = sel.get("grep") or sel.get("key")
        if not isinstance(what, str):
            return op.get("asked")                        # (held: _own_turn)
        return hashlib.sha256(utf8(f"{op.get('session') or d.session}\0{what}")).hexdigest()[:16]

    def _note_undone(self, d, op, r, asked):
        """After each decided op: an `add private` that failed is written down, one that was applied ends those that asked for the same.
        Caller holds the lock and saves. -> was anything changed."""
        tag, out = r.get("tag") if isinstance(r.get("tag"), str) else "", str(r.get("outcome"))
        if r.get("op") != "add" or "private" not in (tag, tagnames.meant(tag)):
            return False
        und = self.state.setdefault("private_undone", {})
        if out == "applied":
            ended = [o for o, x in und.items() if asked and x.get("asked") == asked]
            for o in ended:
                del und[o]
            return bool(ended)
        if not out.startswith(("failed", "refused")) or op["op_id"] in und:
            return False
        keys, sel = [], op.get("selector") if isinstance(op.get("selector"), dict) else {}
        if not d.agent and ("grep" in sel or "key" in sel or op.get("own_turn")) and not out.startswith("failed:asker-unknown"):
            idxs, why = self._select(d, sel)              # a turn that is not finished, say: which pages it was about is known
            # The WHOLE turns, not only the pages with the words: that is what would have been private, and what a viewer withholds.
            turns = [] if why else [(s, e) for (s, e) in self._segs(d) if any(s <= i < e for i in idxs)]
            keys = [k for (s, e) in turns for k in d.keys[s:e]] or ([] if why else [d.keys[i] for i in idxs])
        und[op["op_id"]] = {"ts": _now(), "seen": _now(), "why": out.split(" ")[0], "session": op.get("session") or d.session or None,
                            "helper": bool(d.agent), "asked": asked, "keys": keys[:UNDONE_KEYS], **({"more": len(keys) - UNDONE_KEYS} if len(keys) > UNDONE_KEYS else {})}
        for o in list(und)[:-UNDONE_MAX]:
            del und[o]
        return True

    def _undone_check(self, d):
        """At every request of the mind's own: is what the alarm says still so? It ends when the pages it was about are private; when they are
        gone from their conversation (a /compact, a rewind); when the conversation, or for want of a known page the op, is
        UNDONE_DAYS old (a helper's: UNDONE_HELPER_DAYS); and by a repeated mark or a `withdraw` (_note_undone, _op_withdraw)."""
        with self.lock:
            und = self.state.get("private_undone") or {}
            if und:
                priv, here, end = None, None, []
                for o, x in und.items():
                    keys = x.get("keys") or []
                    if keys and d.main and d.session and x.get("session") == d.session:
                        if priv is None:
                            priv = {k.partition(".")[0] for k in self._private_here(d)}
                            here = {k.partition(".")[0] for ks in d.key_lists() for k in ks}
                        left = {k.partition(".")[0] for k in keys} & here
                        if left <= priv:                  # (none left: gone from the history)
                            end.append(o)
                            continue
                        if _days_since(x.get("seen")) > 0.01:
                            x["seen"], self._dirty = _now(), True
                    if _days_since(x.get("seen")) > (UNDONE_HELPER_DAYS if x.get("helper") else UNDONE_DAYS):
                        end.append(o)
                for o in end:
                    del und[o]
                if end:
                    self._dirty = True
                    self.persist(force=True)
                    self._log("info", f"[TAGS] a private mark that was not put is no longer open: {', '.join(end)}")
            self._undone_alarm()

    def _undone_alarm(self):
        """The alarms say what `private_undone` holds: raised when that changes, ended when it is empty. Never raises."""
        try:
            und = list((self.state.get("private_undone") or {}).items())[::-1]           # the newest first
            for kind, helper, what, step in (
                    (UNDONE_KIND, False, "tags: a page is NOT private: `add private` was not applied",
                     "`ferry_tag.py status <op id>` says why. Ask for it again; or, if it is not needed any more, `ferry_tag.py withdraw <op id>`"),
                    (UNDONE_HELPER_KIND, True, "tags: a helper (subagent) asked for a page to be private, and was refused; nothing of the mind's was asked for",
                     "none for Ferry: a helper cannot mark a page. If the mind had told it to, the mind must mark the page itself. Ends an hour after the refusal")):
                mine = [(o, x) for o, x in und if bool(x.get("helper")) is helper]
                if not mine:
                    self._undone_said.pop(kind, None)
                    self._end_alarm(kind)
                    continue
                # `pages`: how many are known, null for none. WHICH: tags.json, by the op id. Nobody knows who asked when the answer was seen nowhere.
                shown = [{"op_id": o, "whose": "helper" if helper else "unknown" if str(x.get("why")).startswith("failed:asker-unknown") else "mind",
                          "why": x.get("why"), "pages": len(x.get("keys") or []) or None, "ts": x.get("ts")} for o, x in mine]
                if shown != self._undone_said.get(kind) or not self._stands(kind):
                    self._undone_said[kind] = shown
                    said = "; ".join(f"{x['op_id']} {'(a helper) ' if helper else ''}add private: {x['why']}" for x in shown[:5])
                    self._alarm(what, kind=kind, ops=said + (f"; and {len(mine) - 5} more" if len(mine) > 5 else ""), open=shown[:UNDONE_SHOWN], open_total=len(mine),
                                since=mine[-1][1].get("ts"), step=step)
        except Exception as e:
            self._log("error", f"[TAGS] the alarm about private marks was not brought up to date: {type(e).__name__}: {e}")

    def _op_withdraw(self, d, r, op):
        """`withdraw <op id>`: the mind, or a human for it, says that a private mark that was not put is not needed any more."""
        und, which = self.state.get("private_undone") or {}, op.get("which")
        if not isinstance(which, str) or which not in und:
            r["outcome"] = "failed:nothing-to-withdraw (no private mark that failed is open under that id: it was put meanwhile, it has ended, or it still waits)"
            return r
        del und[which]
        r.update(outcome="applied", applied_ts=d.ts, note=f"withdrawn: {which}. The page is NOT private", target=f"op:{which}")
        return r

    def _reject_lines(self, lines, d):
        """Append unparseable spool lines to tags.ops.rejected (0600, O_APPEND, never
        through a symlink, fsync). -> True when they are durable. Caller holds the lock."""
        path = os.path.join(self.data_dir, REJECTED_NAME)
        try:
            # O_BINARY: "verbatim" on Windows too, where a write is given CR LF otherwise (Lantern, 2026-12-31)
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0), 0o600)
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
    def _back_est(r):
        """A tag row's mapped_in_est: the est of everything the op put BACK on the wire (U2): the groups
        mapped in after the ack plus those whose hide was lifted in place. The receipt keeps the two
        apart (mapped_in_est, which the budget is spent on, and in_place_est)."""
        return (int(r.get("mapped_in_est") or 0) + int(r.get("in_place_est") or 0)) or None

    @staticmethod
    def _outcome_note(r):
        bits = [r["outcome"]]
        for k in ("tag", "set", "target", "groups", "n", "tokens_est", "pinned_est", "pin_budget",
                  "restore_headroom_est", "would_not_fit", "pinned_left_resident", "skipped", "note",
                  "by", "agreed", "via", "why", "private_n", "unpinned", "prefix_changes", "gist_removed_at",
                  "stamped_from", "decided_from"):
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
                os.write(fd, "".join(json_text(r) + "\n" for r in results).encode("utf-8"))
                os.fsync(fd)
            finally:
                os.close(fd)
            return True
        except Exception as e:
            self._log("error", f"[TAGS] receipts not written: {type(e).__name__}: {e}")
            if time.monotonic() - self._receipts_alarm_at >= self.alarm_rearm or not self._receipts_alarm_at:
                self._alarm("tags: receipts not written", kind="tags-receipts", reason=str(e),
                            step="the ops stay queued and are decided again at each request until "
                                 "tags.receipts.jsonl is writable")
                self._receipts_alarm_at = time.monotonic()
            return False

    # -- what a set op did to the prompt cache (card T16; Lupo e: measured, not assumed) -----------
    def _await_cache(self, d, r):
        """An applied op that moved pages on or off the wire waits for its main row. Lock held."""
        if r.get("outcome") == "applied" and r.get("op") in THRASH_VERBS:
            self._cache_wait.append((d.session, dict(r)))
            del self._cache_wait[:-HELD_OPS_MAX]

    def note_main_row(self, d, session, cache_read):
        """Called once per MAIN request row (server.py, a 200, after its usage is known) with the
        cache_read_input_tokens the upstream reported, or None when it did not. The first such row at
        or after an op's request completes its receipt: a FOLLOW-UP LINE in tags.receipts.jsonl, the
        receipt again with `follow_up: cache-read`, `cache_read_before` (the main row just before
        this one) and `cache_read_after` (this one), so `status` prints one whole receipt and a
        reader that counts state changes skips the line. Never guessed: a side of it nobody reported
        (or lost with a restart) is null, and when neither is known no line is written. Never raises."""
        try:
            with self.lock:
                before = self._cache_seen.pop(session, None)
                self._cache_seen[session] = cache_read
                while len(self._cache_seen) > 64:
                    self._cache_seen.popitem(last=False)
                if d is None or not d.live or not d.ts or not self._cache_wait:
                    return
                due = [r for s, r in self._cache_wait if s == session and (r.get("applied_ts") or "") <= d.ts]
                if not due:
                    return
                self._cache_wait = [(s, r) for s, r in self._cache_wait if not any(r is x for x in due)]
                if before is None and cache_read is None:
                    return
                out = [dict(r, ts=_now(), follow_up="cache-read", cache_read_before=before,
                            cache_read_after=cache_read) for r in due]
                self._append_receipts(out)
                by = {r["op_id"]: r for r in out}
                for x in self.state.get("receipts") or []:       # the ring `status` falls back to
                    if x.get("op_id") in by:
                        x.update(cache_read_before=before, cache_read_after=cache_read)
                        self._dirty = True
        except Exception as e:
            self._log("error", f"[TAGS] cache_read not recorded on a receipt: {type(e).__name__}: {e}")

    # -- ops ------------------------------------------------------------------------
    @staticmethod
    def _target_str(sel):
        """The receipt's target, never the --grep text itself (no content: §5)."""
        sel = sel or {}
        if "key" in sel:
            return f"key:{sel['key']}"                    # (_no_position takes it out for a private page)
        if "ord" in sel:
            return f"ords:{sel['ord']}"
        if "grep" in sel:
            return f"grep:{len(str(sel['grep']))} chars"
        if "last" in sel:
            return f"last:{sel['last']}"
        if "pin" in sel:
            return "pin"                                  # its key is a page key
        if "page_keys" in sel:
            return f"pages:{len(sel['page_keys'])} group(s)"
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
        if "page_keys" in sel:                            # a held op's (_by_key)
            want = set(sel["page_keys"]) if isinstance(sel["page_keys"], list) else set()
            hits = [i for i in range(n) if any(ks[i] in want for ks in d.key_lists())]
            return (hits, None) if hits else (None, "no-match (the pages it was asked for are not in this history)")
        if "last" in sel:
            return self._select_last(d, sel)
        if "key" in sel:
            return self._select_key(d, sel["key"])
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
        quiet = self._about_private(d, op)
        target = self._target_str(op.get("selector"))
        target = self._no_position(target) if quiet else target
        bad = [k for k, v in (("proposed_by", who), ("agreed_with", agreed_with), ("via", via))
               if v is not None and not (isinstance(v, str) and TAG_NAME_RE.match(v))]
        if bad:
            return {"ts": _now(), "op_id": oid, "op": verb if isinstance(verb, str) else None, "tag": op.get("tag"),
                    "by": "declared:mind", "agreed": None, "via": None, "provenance": "declared:invalid",
                    "owner": d.owner, "target": target,
                    "outcome": f"failed:bad-provenance ({', '.join(bad)}: one token of [A-Za-z0-9:._@+-], "
                               f"no spaces, no '=')"}
        r = {"ts": _now(), "op_id": oid, "op": verb, "tag": op.get("tag"),
             "by": f"declared:human:{who}" if who and who != "mind" else "declared:mind",
             "agreed": f"declared:{via}:{agreed_with}" if agreed_with else None, "via": via,
             "provenance": f"declared:{via}:{who or 'mind'}", "owner": d.owner,
             "target": target}
        if self._asker(d, op) == "unknown":
            r["outcome"] = ASKER_UNKNOWN
            return r
        if op.get("session"):
            op["proven"] = True                           # (if it is held now, the proof may be gone when it is decided)
        if verb not in OP_VERBS:
            r["outcome"] = f"failed:unknown-op ({verb!r}; this stage knows {', '.join(OP_VERBS)})"
            return r
        stamped = self._stamped_owner(op)
        if stamped:
            how = (op.get("expect") or {}).get("owner_from")
            r["stamped_from"] = f"{stamped}" + (f" ({how})" if how else "")
            if not self._owner_matches(d, op):
                # Pin-rollout fix 1: an op counted in one owner's history is applied only at
                # a request of THAT owner, never against whichever stream consumes first.
                # Held in the sidecar (held_ops) and decided at that owner's next request.
                r.update(outcome="queued", note=f"pending-owner: counted in {stamped}'s history; "
                                                f"applies at that owner's next full-history request")
                return r
        self._frame_now = frame_est(payload)
        if verb in SET_MOVE_VERBS and self._busy():
            # A curation thread is alive, or its result lands on this very request (§4 H8, §8;
            # card T18; review M2): the op waits in the sidecar (held_ops) and is decided at
            # the first request after the landing.
            r.update(outcome="queued", note="curation in flight: applied after it lands")
            return self._by_key(d, r, op)
        about = self._set_of(op)
        if about and any(self._set_of(h) == about and self._owner_matches(d, h) for h in self.state.get("held_ops") or []):
            # IN THE ORDER THEY WERE ASKED (review S2): "re-thunk, then ka-thunk" ended with the set on the wire
            # when only the re-thunk had to wait; "ka-thunk, then add a group" hid the group added after (round
            # 3, S5). held_ops holds what is still waiting before this op.
            r.update(outcome="queued", note=f"an earlier op on set {about} is held: applied after it")
            return self._by_key(d, r, op)
        if verb in ("set-open", "set-close", "ka-thunk", "re-thunk"):
            return self._set_verb(d, r, op, payload)
        tag = op.get("tag")
        if verb in ("add", "rm"):
            if not isinstance(tag, str) or not TAG_NAME_RE.match(tag):
                r["outcome"] = "failed:bad-tag-name"
                return r
            if tag.startswith(MINIMAL_LABEL):
                # Ferry's own record that a reply was produced on minimal context (Crossing
                # F-5): never added or removed by an op, so the record cannot be made to lie.
                r["outcome"] = "failed:reserved-label (produced-on:minimal:* is Ferry's record)"
                return r
            word = tagnames.meant(tag)
            if word and not (verb == "rm" and tag in (self.state.get("sets") or {})):
                r["outcome"] = f"failed:near-reserved-tag ({tagnames.refusal(tag, word)})"
                return r
            if tag == "pinned":                            # a pin is a tag + a cap: one code path
                verb = "pin" if verb == "add" else "unpin"
            elif tag == "private":                         # stage 2b: its own code path (§6.6)
                verb = "private" if verb == "add" else "unprivate"
                r["now"] = op.get("now") is True
        if op.get("now") is True and verb != "private":
            r["outcome"] = "failed:--now applies to `add private` only"
            return r
        if verb == "name":
            return self._op_name(d, r, op)
        if verb == "withdraw":
            return self._op_withdraw(d, r, op)
        why = self._history_changed(d, op)
        if why:
            r["outcome"] = f"failed:history-changed ({self._no_position(why) if quiet else why})"
            return r
        if verb == "unpin" and self._unpin_by_record(d, r, op.get("selector")):
            return r
        idxs, why = self._select(d, op.get("selector"))
        if why == "no-match" and verb in ("pin", "private"):
            s = self._own_turn(d, op)
            if s is not None:                             # by its key: the words may stand in no other file than the spool
                op.update(selector={"page_keys": [d.keys[s]]}, own_turn=True)
                idxs, why = self._select(d, op["selector"])
        if op.get("own_turn"):
            r["own_turn"] = True
            if not why and idxs[0] >= self._segs(d)[-1][0]:
                r.update(outcome="queued", note=OWN_TURN)
                return r
        if why:
            r["outcome"] = why if why.startswith("refused:") else f"failed:{why}"
            return r
        groups, why = self._whole_groups(d.messages, idxs)
        if why:
            quiet = quiet or not self._private_here(d).isdisjoint(d.keys[i] for i in idxs)
            r["outcome"] = f"failed:{self._no_position(why) if quiet else why}"
            r["target"] = self._no_position(r["target"]) if quiet else r["target"]
            return r
        if verb == "yeet":
            r = self._op_yeet(d, r, groups, op, payload)
        elif verb in ("add", "rm") and tag not in RESERVED_TAGS:
            r = self._op_set_member(d, r, groups, tag, verb, payload)
        elif verb in ("add", "rm") and tag == "priority":
            r = self._op_priority(d, r, groups, verb)
        else:
            handler = getattr(self, f"_op_{verb}", None)
            if handler is None:
                r["outcome"] = f"failed:unknown-op ({verb!r})"
                return r
            r = handler(d, r, groups, tag)
        # The fingerprint AFTER the op: a page private now (or before) is named by its size
        # only, never by its page key (a hash of its text: §6.6, card T20).
        r["fp"] = self._fingerprint(d, groups)
        if not self._private_here(d).isdisjoint(k for (s, e) in groups for k in d.keys[s:e]):
            r["target"] = self._no_position(r["target"])
        if len(groups) > FP_MAX:
            r["fp_more"] = len(groups) - FP_MAX
        return r

    def _about_private(self, d, op):
        """Is this op about a private page, as far as the op itself says (its tag, the pages it was stamped
        with)? Then no receipt of it, a refusal included, names a page key or a position."""
        ex = op.get("expect") if isinstance(op.get("expect"), dict) else {}
        named = {ex.get("key"), ex.get("end_key")}
        sel = op.get("selector") if isinstance(op.get("selector"), dict) else {}
        if isinstance(sel.get("key"), str):               # every copy of that page: the number in the key may have moved
            named |= {k for k in d.keys or [] if k.partition(".")[0] == sel["key"].partition(".")[0]} | {sel["key"]}
        m = re.fullmatch(r"([1-9][0-9]*)(?:-([1-9][0-9]*))?", str(sel.get("ord", "")))
        if m:
            named.update((d.keys or [])[int(m.group(1)) - 1:int(m.group(2) or m.group(1))])
        return op.get("tag") == "private" or not self._private_here(d).isdisjoint(named)

    @staticmethod
    def _no_position(text):
        """A receipt's text without ordinals and page keys."""
        text = re.sub(r"\b[0-9a-f]{16}\.[0-9]+\b", "(private)", str(text))
        text = re.sub(r"\b(ords|last|line|not-closed-group):[0-9][0-9-]*", r"\1:(private)", text)
        return re.sub(r"\b(ord|page) [0-9]+\b", r"\1 (private)", text)

    def _by_key(self, d, r, op):
        """An op that is about to be HELD goes into tags.json, where no words of a page may be: what its --grep
        matches now is stored as page keys instead of the text the mind typed. (It also pins down which
        pages were meant when it was asked.) -> r."""
        sel = op.get("selector")
        if isinstance(sel, dict) and "grep" in sel:
            idxs, why = self._select(d, sel)
            groups, why = self._whole_groups(d.messages, idxs) if not why else (None, why)
            if why:                                       # it never matches later turns: decided now
                r.update(outcome=f"failed:{why}", note=None)
                return r
            op["selector"] = {"page_keys": [d.keys[s] for (s, _e) in groups]}
        return r

    @staticmethod
    def _set_of(op):
        """The named set an op is about, or None: a move op's set, the set `add` / `rm NAME` puts groups in or
        takes them out of, the set a synopsis belongs to. A yeet makes a set of its own; pinned, private and
        priority are no sets."""
        if op.get("op") in SET_MOVE_VERBS:
            name = op.get("set")
        elif op.get("op") in ("add", "rm") and op.get("tag") not in RESERVED_TAGS:
            name = op.get("tag")
            if isinstance(name, str) and name.startswith(SYNOPSIS_PREFIX):
                name = name[len(SYNOPSIS_PREFIX):]
        else:
            name = None
        return name if isinstance(name, str) and name else None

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
        if not Tags._is_key(d, a - 1, ex["key"]):
            return f"ord {a} is page {keys[a - 1]}, the op was counted on {ex['key']}"
        if ex.get("end_key") and not Tags._is_key(d, b - 1, ex["end_key"]):
            return f"ord {b} is page {keys[b - 1]}, the op was counted on {ex['end_key']}"
        return None

    def _fingerprint(self, d, groups):
        """Per-group fingerprint for the receipt (review M4): the page key at the group's
        start, its first role, page count and chars. No content: enough for the mind (or
        a reviewer) to see WHICH pages an op landed on. A group holding a private page is
        SIZE ONLY (pages, chars, `private: true`): no key, no role (§6.6). Caller holds the lock."""
        raw = d.messages
        priv = self._private_here(d)
        out = []
        for (s, e) in groups[:FP_MAX]:
            chars = sum(page_chars(raw[i]) for i in range(s, e))
            if priv & set(d.keys[s:e]):
                out.append({"private": True, "pages": e - s, "chars": chars})
            else:
                role = raw[s].get("role")               # as sent: a known one or "other", never its text
                out.append({"key": d.keys[s], "role": role if role in ("user", "assistant", "system") else "other",
                            "pages": e - s, "chars": chars})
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
        and the tag row say refused:budget, and an alarm row is written.
        A PRIVATE group may be pinned (docs/PRIVATE-PINS.md, Lupo 2026-12-25): it rides this mind's own wire
        verbatim, and stays size-only in everything Ferry writes. Every page of it is bound private here,
        so nothing that reads one page's binding can take it for a public one."""
        pins = self.state.setdefault("pins", {})
        raw = d.messages
        priv = self._private_here(d)
        quiet = {s for (s, e) in groups if priv & set(d.keys[s:e])}
        new = [(s, e) for (s, e) in groups if d.keys[s] not in pins]
        est = {(s, e): sum(page_chars(raw[i]) for i in range(s, e)) // 4 for (s, e) in new}
        new_est = sum(est.values())
        pinned_est = self._pinned_est()
        # pinned_est counts the pins resolving in THIS history (pin-rollout fix 2): a pin from
        # another conversation cannot ride this request, so it does not spend its budget.
        r.update(groups=len(new), n=sum(e - s for (s, e) in new), tokens_est=new_est,
                 pinned_est=pinned_est, pinned_total=self._pinned_total(), pin_budget=self.pin_budget)
        if new and (self.pin_budget is None or pinned_est + new_est > self.pin_budget):
            r["outcome"] = "refused:budget"
            r["why"] = (f"pinned {pinned_est} (resolving in this history) + new {new_est} > cap "
                        f"{self.pin_budget} est ({self.pin_set_by})")
            self._alarm("tags: pin refused: budget", kind="tags-pin-budget", op_id=r["op_id"],
                        pinned_est=pinned_est, new_est=new_est, pin_budget=self.pin_budget,
                        step="unpin something (ferry_tag.py ls; ferry_tag.py unpin --ord A-B) or pin less")
            return r
        for (s, e) in new:
            gid = d.keys[s]
            pins[gid] = {"keys": list(d.keys[s:e]), "chars": sum(page_chars(raw[i]) for i in range(s, e)),
                         "tokens_est": est[(s, e)], "pointer": None, "op_id": r["op_id"], "pinned_ts": d.ts,
                         "by": r["by"], "agreed": r["agreed"], "via": r["via"], "pin_reason": None,
                         "sys": [d.keys[i] for i in range(s, e) if raw[i].get("role") == "system"],
                         "next": d.keys[e].partition(".")[0] if e < len(d.keys) else None,   # _reworded_at
                         "tool_use_ids": [b.get("id") for i in range(s, e) for b in _blocks(raw[i])
                                          if b.get("type") == "tool_use"]}
            for i in range(s, e):
                b = self._binding(d.keys[i])
                if "pinned" not in b["tags"]:
                    b["tags"].append("pinned")
                b["pin"] = gid
                b["tokens_est"] = page_chars(raw[i]) // 4
        for (s, e) in groups:
            if s not in quiet:
                continue
            pins[d.keys[s]]["sent_to"] = self.upstream    # what the receipt below tells the mind
            pins[d.keys[s]]["told_ops"] = [*(pins[d.keys[s]].get("told_ops") or []), r["op_id"]][-20:]
            for i in range(s, e):
                b = self._binding(d.keys[i])
                b["private"] = True
                b["tags"] = list(dict.fromkeys([*b["tags"], "private"]))
                tids = [x.get("id") for x in _blocks(raw[i]) if x.get("type") == "tool_use" and x.get("id")]
                if tids:                                  # never carried into a curation's ack (promotion gate)
                    b["tool_use_ids"] = sorted(set(b.get("tool_use_ids") or []) | set(tids))
            self._alias_private(d, range(s, e))
        if quiet:
            r.update(private_n=len(quiet), sent_to=self._sent_to())
        r.update(outcome="applied", pinned_est=self._pinned_est(), already=len(groups) - len(new),
                 applied_ts=d.ts, applied_at_ord=d.n, landed="in-place",
                 # every thunked set whose whole restore would no longer fit (§6.4)
                 would_not_fit=self._would_not_fit(payload_frame=self._frame_now, exclude=None, spend=0))
        return r

    def _op_name(self, d, r, op):
        """`name`: the mind's own label for ONE pin, for people who look at its pins. Ferry never makes one up. It stands in
        the pin's record alone (tags.json, and what `ferry_tag.py ls` reads from there), so `unpin` takes it away and a new
        pin has none. No receipt, row, log or index line repeats it, and it is never on the wire."""
        sel, pins, name = op.get("selector") or {}, self.state.setdefault("pins", {}), op.get("name")
        fault = None if op.get("clear") is True else tagnames.name_fault(name)
        if fault:
            r["outcome"] = f"failed:bad-name ({fault})"
            return r
        if "pin" in sel:
            gids = [sel["pin"]] if isinstance(sel["pin"], str) and sel["pin"] in pins else []
        else:
            idxs, why = self._select(d, sel)
            groups, why = self._whole_groups(d.messages, idxs) if not why else (None, why)
            if why:
                r["outcome"] = f"failed:{why}"
                return r
            gids = [d.keys[s] for (s, _e) in groups if d.keys[s] in pins]
        if len(gids) != 1:
            r["outcome"] = f"failed:{'no-such-pin' if not gids else 'more-than-one-pin'} ({len(gids)} pinned turns match; a name is for one)"
            return r
        p = pins[gids[0]]
        if op.get("clear") is True:
            p.pop("name", None)
        else:
            p["name"] = name
        who = {"private": True} if not self._private_here(d).isdisjoint(p.get("keys") or []) else {"key": gids[0]}
        r.update(outcome="applied", groups=1, applied_ts=d.ts, applied_at_ord=d.n, note="name cleared" if op.get("clear") is True else "name set",
                 fp=[{**who, "pages": len(p.get("keys") or []), "chars": int(p.get("chars") or 0)}])
        return r

    def _sent_to(self):
        """What the mind is told about a private pin and its provider."""
        return (f"{self.upstream or 'the model provider this mind uses'}: verbatim, on every full request, as any pin. "
                f"private covers what Ferry writes, not what the provider sees")

    def _op_unpin(self, d, r, groups, tag=None):
        pins, pos, gone = self.state.setdefault("pins", {}), self._pos(d), 0
        for (s, e) in groups:                             # by its key, or where it is found now (a copy before it went: another number)
            for gid in [g for g, p in pins.items() if g == d.keys[s] or self._locate(pos, p.get("keys"), p.get("sys") or []) == (s, e)]:
                self._forget_pin(gid)
                gone += 1
        r.update(outcome="applied", groups=gone, pinned_est=self._pinned_est(), pin_budget=self.pin_budget,
                 applied_ts=d.ts, applied_at_ord=d.n)
        return r

    def _unpin_by_record(self, d, r, sel):
        """`unpin --key` of a recorded pin whose turn is not found here (gone, or its numbers moved): the record itself is what is meant, and
        it can be let go. -> True: decided. A pin that is here goes the ordinary way, with its size in the receipt."""
        gids = self._pins_of(sel["key"]) if isinstance(sel, dict) and isinstance(sel.get("key"), str) else []
        if len(gids) != 1:
            return False
        p = self.state["pins"][gids[0]]
        if self._locate(self._pos(d), p.get("keys"), p.get("sys") or []):
            return False
        if not self._private_here(d).isdisjoint(p.get("keys") or []):
            r["target"] = self._no_position(r["target"])
        self._forget_pin(gids[0])
        r.update(outcome="applied", groups=1, pinned_est=self._pinned_est(), pin_budget=self.pin_budget, applied_ts=d.ts, applied_at_ord=d.n,
                 note="that pin's turn was not found in this conversation; the pin is gone")
        return True

    def _forget_pin(self, gid):
        bindings = self.state.setdefault("bindings", {})
        for k in self.state["pins"].pop(gid).get("keys", []):
            b = bindings.get(k)
            if not b:
                continue
            if "pinned" in b.get("tags", []):
                b["tags"].remove("pinned")
            b.pop("pin", None)
            if not b["tags"] and not b.get("private"):    # unpinned, never un-privated
                del bindings[k]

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

        A pin on any of these pages STAYS (`pinned_kept`; until 2026-12-25 it was released): the page keeps
        riding this mind's own wire, and nothing Ferry writes says a word of it. The archive is never rewritten
        (append-only, pointers stable): an archived record's privacy is authoritative in
        the binding. Caller holds the lock."""
        raw, now = d.messages, r.pop("now", False)
        keys = {k for (s, e) in groups for k in d.keys[s:e]}
        pins = self.state.setdefault("pins", {})
        bindings = self.state.setdefault("bindings", {})
        kept = [p for p in pins.values() if set(p.get("keys") or []) & keys]
        for p in kept:
            p["sent_to"] = self.upstream                  # told by this receipt
            p["told_ops"] = [*(p.get("told_ops") or []), r["op_id"]][-20:]
        try:
            cands = self._gist_slugs(self._prefix_text())
        except Exception as e:                            # never a reason to apply less privacy
            self._log("error", f"[TAGS] stored prefixes unreadable for late private: {type(e).__name__}: {e}")
            cands = []
        n_new, gisted, cache, op_tids = 0, [], {}, set()
        for (s, e) in groups:
            lines = self._lines_of(cands, raw, range(s, e), cache)
            for i in range(s, e):
                b = self._binding(d.keys[i])
                if not b.get("private"):
                    n_new += 1
                    b["private_op"] = r["op_id"]          # whose receipt a later rewrite completes
                b["private"] = True
                b["private_ops"] = [*(b.get("private_ops") or []), r["op_id"]][-20:]      # each op's pages (ferry_tag.py status)
                if "private" not in b["tags"]:
                    b["tags"].append("private")
                b["tokens_est"] = page_chars(raw[i]) // 4
                tids = [x.get("id") for x in _blocks(raw[i])
                        if x.get("type") == "tool_use" and isinstance(x.get("id"), str) and x.get("id")]
                if tids:                                  # a curation's ack may carry these verbatim
                    b["tool_use_ids"] = sorted(set(b.get("tool_use_ids") or []) | set(tids))
                    op_tids.update(tids)
                ptrs = lines[i]
                b["pointers"] = sorted(set(b.get("pointers") or []) | set(ptrs))
                b["match"] = PRIVATE_MATCH
                gisted.extend(ptrs)
            self._alias_private(d, range(s, e))
        r.update(outcome="applied", groups=len(groups), n=sum(e - s for (s, e) in groups), private_n=n_new, pages_known=True,
                 applied_ts=d.ts, applied_at_ord=d.n, gist_lines=len(gisted), pinned_kept=len(kept),
                 transcript_note=TRANSCRIPT_NOTE, files=GIST_FILES, already_sent=self.upstream or "the provider")
        if kept:
            r.update(pinned_est=self._pinned_est(), sent_to=self._sent_to())
        self._recurate_on_op(d, r, op_tids)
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
        # ... and the copies kept for an older Ferry, or a rollback would find them private still
        # (found by the page they repeat: this history may no longer carry the thinking).
        pages = {k for (s, e) in groups for k in d.keys[s:e]}
        for k in [k for k, b in bindings.items() if b.get("alias_of") in pages]:
            if self._is_alias(bindings[k]):
                del bindings[k]
            else:
                bindings[k].update(private=False, tags=[t for t in bindings[k]["tags"] if t != "private"])
                del bindings[k]["alias_of"]
        note = "lines already rewritten stay [private, N tokens]; no gist is restored"
        # A reply tagged on another model, under a key made from thinking this history does not carry,
        # is not reachable from here: say so instead of a bare `applied`. (It may also belong to an
        # older conversation: the store cannot tell.)
        here = {k for ks in d.key_lists() for k in ks or ()}
        left = sum(1 for k, b in bindings.items() if b.get("private") and not b.get("alias_of") and k not in here)
        if left:
            r["unmatched_private"] = left
            note += (f"; NOT ALL MAY BE DONE: {left} private page(s) in the store match no page of this request. "
                     f"If this group was tagged on another model, run it again on the model it was tagged on")
        r.update(outcome="applied", groups=len(groups), n=n, applied_ts=d.ts, applied_at_ord=d.n, note=note)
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

    def _finish_private(self, d):
        """A `private` op looks its pages up in the archive once, to have their gists taken out of the stored
        prefixes. An older Ferry compared whole pages: thinking stripped by a model change (observed), a list
        that became a string (observed), a reminder gone since (UNOBSERVED, see volatile_page), and the line
        was not found, the receipt said "none", and the gist stays for good (round 3, S6). So each private page is
        looked for ONCE more by what it says, at the first request that carries it: per page, not per store,
        since other sessions' pages are not in this history. What is found is rewritten at the stated point,
        the next curation, which writes the op's receipt. The archive is read outside the lock. Never raises."""
        try:
            with self.lock:
                marked = self.state.get("bindings") or {}
                if not any(b.get("private") and b.get("match") != PRIVATE_MATCH and not b.get("alias_of") for b in marked.values()):
                    return
                hit = private_indices(marked, d.messages, d.key_lists(), self._segs(d))
                todo = []                                 # (index, op): a marked page's op speaks for its group
                for (s, e) in self._segs(d):
                    own = [marked[d.keys[i]] for i in range(s, e) if (marked.get(d.keys[i]) or {}).get("private")]
                    if any(b.get("match") != PRIVATE_MATCH for b in own):
                        op = next((b["private_op"] for b in own if b.get("private_op")), None)
                        todo += [(i, op) for i in range(s, e) if i in hit]
            if not todo:
                return
            cands, cache = self._gist_slugs(self._prefix_text()), {}
            lines = self._lines_of(cands, d.messages, [i for i, _op in todo], cache)
            found = [(i, op, lines[i]) for i, op in todo]
            n = 0
            with self.lock:
                bindings = self.state.setdefault("bindings", {})
                pend = self.state.setdefault("private_pending", [])
                for i, op, ptrs in found:
                    b = bindings.get(d.keys[i])
                    if not b or not b.get("private"):
                        if not ptrs or not any((bindings.get(d.keys[j]) or {}).get("private")
                                               for (s, e) in self._segs(d) if s <= i < e for j in range(s, e)):
                            continue                      # a page with no gist anywhere, or rm private meanwhile
                        b = self._binding(d.keys[i])      # private by its group: bound, to carry its pointer
                        b.update(private=True, tokens_est=page_chars(d.messages[i]) // 4, private_op=op)
                        b["tags"] = list(dict.fromkeys([*(b.get("tags") or []), "private"]))
                    new = set(ptrs) - set(b.get("pointers") or [])
                    b["match"] = PRIVATE_MATCH
                    self._dirty = True
                    if new:
                        n += len(new)
                        b["pointers"] = sorted(set(b.get("pointers") or []) | new)
                        if op and op not in pend:
                            pend.append(op)
                if n:
                    self.persist(force=True)
            if n:
                self._log("info", f"[TAGS] private: {n} index line(s) of pages marked earlier found by what they say; "
                                  f"their gists go at the next curation")
        except Exception as e:
            self._log("error", f"[TAGS] private pages marked earlier not looked for: {type(e).__name__}: {e}")

    def _lines_of(self, cands, raw, idxs, cache):
        """{i: its archive lines} for pages of whole groups. The lines of a `system` page are those that stand beside its
        own group's: Claude Code repeats its notes, and every turn with one lost its line to a turn it has nothing to do
        with. When no other page of the group has a line, all of them: too much is the safe side here."""
        out = {i: self._archive_matches(cands, raw[i], cache) for i in idxs}
        mine = [i for i in out if raw[i].get("role") != "system"]
        for i in [i for i in out if raw[i].get("role") == "system" and len(out[i]) > 1]:
            beside = {f"{f}#L{int(n) + i - j}" for j in mine if abs(i - j) < 200 for f, n in (p.split("#L") for p in out[j])}
            out[i] = [p for p in out[i] if p in beside] or out[i]
        return out

    def _archive_matches(self, cands, page, cache):
        """-> every 'archive_X.jsonl#Ln' among `cands` whose record is `page`: the same page hash,
        with inline media as archived (review F5). The hash, not the bytes: the record may hold
        thinking that Claude Code has stripped from the page since, or have another form (a list, a
        string; a reminder block, should one ever be dropped), and its gist line must go all the same.
        Outer blanks do not count either: a reminder inside a text leaves the line break beside it behind.
        Matching too much is the safe side here: a gist less. Read-only over the archive."""
        def bare(c):
            """The texts without volatile tags and outer blanks; a block with nothing left is left out."""
            if isinstance(c, str):
                return strip_volatile_tags(c).strip()
            if not isinstance(c, list):
                return c
            out = [{**b, "text": bare(b["text"])} if isinstance(b, dict) and isinstance(b.get("text"), str) else b for b in c]
            return [b for b in out if not (isinstance(b, dict) and b.get("type") == "text" and b.get("text") == "")]

        def of(m):
            return hash_message({"role": m.get("role", ""), "content": bare(archived_content(m.get("content", "")))})
        want = of(page)
        out = []
        for (fname, n) in cands:
            if (fname, n) not in cache:                   # each line parsed once per op, not once per page
                if fname not in cache:
                    try:
                        with open(os.path.join(self.archive_dir, fname), encoding="utf-8") as f:
                            cache[fname] = f.read().split("\n")  # never splitlines(): U+2028 (F6)
                    except OSError:
                        cache[fname] = []
                lines, got = cache[fname], None
                if 1 <= n <= len(lines):
                    try:
                        got = of(json.loads(lines[n - 1]))
                    except (ValueError, AttributeError):
                        pass
                cache[(fname, n)] = got
            if cache[(fname, n)] == want:
                out.append(f"{fname}#L{n}")
        return out

    def _key_out(self, key):
        """A page key for a tag row: "private" for a private page (size-only, §6.6)."""
        b = (self.state.get("bindings") or {}).get(key)
        return "private" if b and b.get("private") else key

    def _private_keys(self):
        return {k for k, b in (self.state.get("bindings") or {}).items() if b.get("private")}

    def _private_here(self, d):
        """The private page keys as THIS request must read them: the marked ones, and every page of this
        history private_indices adds to them (a group is private whole). Caller holds the lock."""
        priv = self._private_keys()
        if not priv or not d.keys or not d.messages or len(d.keys) != len(d.messages):
            return priv
        hit = private_indices(self.state.get("bindings") or {}, d.messages, d.key_lists(), self._segs(d))
        alone = lone_system(d.messages, hit, self._segs(d))
        return (priv - {d.keys[i] for i in alone}) | {d.keys[i] for i in hit - alone}

    def _private_ptrs_locked(self):
        out = {}
        for b in (self.state.get("bindings") or {}).values():
            if b.get("private"):
                for p in b.get("pointers") or []:
                    out[p] = int(b.get("tokens_est") or 0)
        return out

    def private_pointers(self):
        """{'archive_X.jsonl#Ln': tokens_est} for every private page whose gist was found in
        a stored prefix: what the stated-point rewrite replaces. RAISES when it cannot tell: "none" would be a lie (2026-12-27)."""
        with self.lock:
            return self._private_ptrs_locked()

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
        toks = list(batch_tokens or [])
        out = {}
        for k in range(int(batch["n"])):
            p = Tags._batch_ptr(batch, k)
            if p:
                out[p] = int(toks[k]) if k < len(toks) else 0
        return out

    @staticmethod
    def _batch_ptr(batch, k):
        """Evicted turn k's archive pointer: `ptrs[k]` when curation deduped by page key
        (stage 3: fresh, reused, or None for a discarded page), else file#L(first + k)."""
        if batch.get("ptrs") is not None:
            ptrs = batch["ptrs"]
            return ptrs[k] if 0 <= k < len(ptrs) else None
        return f"{batch['file']}#L{int(batch['first']) + k}"

    def _covered(self, op_id, ptrs):
        """Every page `op_id` made private has its pointers inside `ptrs` (the rewrite that
        just ran covered them). An op with no binding left (rm private) is covered."""
        for b in (self.state.get("bindings") or {}).values():
            if (b.get("private") and b.get("private_op") == op_id
                    and not set(b.get("pointers") or []) <= set(ptrs)):
                return False
        return True

    def reconcile_curation(self, batch, page_keys, batch_tokens, decided, land, ack_ids=None, raw=None):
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
        writes its receipt: PROMOTION_DISCARDED).
        `raw`: the messages `page_keys` are of. A page whose GROUP became private meanwhile, under a key of
        its own that nobody marked (private_indices), is bound private here, with its pointer."""
        landed = []

        def _land(ptrs):
            landed.append(1)
            return land(ptrs)

        try:
            return self._reconcile(batch, page_keys or [], batch_tokens, decided, _land, ack_ids, raw)
        except Exception as e:
            self._log("error", f"[TAGS] end-of-curation reconcile failed, FAIL CLOSED for this batch: "
                               f"{type(e).__name__}: {e}")
            if not landed:
                self._alarm("tags: Ferry could not check a finished curation for private pages; its lines are without words", kind="tags-private-unknown",
                            reason=f"end-of-curation reconcile failed: {type(e).__name__}", step="docs/RUNBOOK.md section 6, tags-private-unknown")
                try:
                    ptrs = {**self._batch_ptrs(batch, batch_tokens), **self.private_pointers()}
                except Exception as e2:                   # nor which older lines: then every line there is
                    self._log("error", f"[TAGS] private pointers unreadable, every index line loses its words: {type(e2).__name__}: {e2}")
                    ptrs = EveryPointer()
                land(ptrs)
            return 0

    def _reconcile(self, batch, page_keys, batch_tokens, decided, land, ack_ids=None, raw=None):
        with self.lock:
            bad = self.store_bad or (("unreadable", self.off) if self.off else None)
            if bad or (batch and not page_keys):
                land({**self._batch_ptrs(batch, batch_tokens), **({} if bad else self._private_ptrs_locked())})
                return 0
            ops, newly = [], 0
            if batch and decided != "all":
                bindings = self.state.get("bindings") or {}
                start, n = int(batch["start"]), int(batch["n"])
                here = (private_indices(bindings, raw, [page_keys])
                        if raw is not None and len(raw) == len(page_keys) else set())
                for k in range(n):
                    i = start + k
                    if i in decided:
                        continue                          # written `[private]` by this very curation
                    key = page_keys[i] if 0 <= i < len(page_keys) else None
                    b = bindings.get(key) if key else None
                    if key and i in here and not (b and b.get("private")):
                        b = self._binding(key)
                        b.update(private=True, tokens_est=int((batch_tokens or [])[k]) if k < len(batch_tokens or []) else 0)
                        b["tags"] = list(dict.fromkeys([*(b.get("tags") or []), "private"]))
                    if b and b.get("private"):
                        p = self._batch_ptr(batch, k)
                        if p and p not in (b.get("pointers") or []):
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

    def promotion_gate(self, prefix, others_text="", forced=False):
        """THE PROMOTION GATE. `prefix` = a pending curation result about to be promoted (after
        this request's ops applied); `others_text` = every OTHER stored prefix's text. -> None:
        promote it. -> a reason: DISCARD it (never stored, never sent; the next cycle curates
        again), because it carries a page that is private NOW: a carried tool_use of one in its
        ack, or a gisted index line pointing at one. Each op behind a hit gets a receipt
        (PROMOTION_DISCARDED; plus GIST_NEXT_CURATION when an older stored prefix still holds a
        gist of its pages, which keeps it pending). A gate row and a log line say so; the
        DISCARD_STRIKES-th consecutive discard raises DISCARD_ALARM_KIND, a promotion clears it.
        A bad tag store: a result whose ack carries any tool_use is discarded (privacy unknown).
        RAISES when it cannot tell: server.py then lets it land without a word in its index (until 2026-12-28 it was discarded, each time: a
        fault that stayed meant that the mind was never curated again)."""
        return self._promotion_gate(prefix, others_text or "", forced)

    def _promotion_gate(self, prefix, others_text, forced=False):
        with self.lock:
            bad = self.store_bad or (("unreadable", self.off) if self.off else None)
            ack = _ack_tool_ids(prefix)
            ops, still, hit_a, hit_p = [], set(), [], []
            if bad:
                if not ack:
                    return self._promoted_locked(forced)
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
                    return self._promoted_locked(forced)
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
        if n >= DISCARD_STRIKES and not self._stands(DISCARD_ALARM_KIND):
            self._alarm(f"tags: {n} consecutive curations discarded (private while in flight): curation is starving",
                        kind=DISCARD_ALARM_KIND, consecutive=n, strikes=DISCARD_STRIKES,
                        step="pages are being tagged private while every curation runs; tag them before the "
                             "trigger, or between curations: the next promoted curation clears this")

    def _promoted_locked(self, forced=False):
        """A promotion: the consecutive-discard count ends, its alarm clears. A FORCED
        re-curation's own promotion (private-recurate) does not end it: those re-curations are
        what the counter limits. Caller holds the lock."""
        if self._overlays:
            # The prefix is about to change, whoever's request this is (a subagent's promotes main's curation
            # too): the records of what is behind it are of the old one. Forgotten, on disk as well; the
            # next request of each conversation leaves a new one, and a re-thunk waits for it.
            self._overlays.clear()
            self._write_views()
        if forced:
            return None
        if self._discards:
            n, self._discards = self._discards, 0
            self.persist(force=True)                      # the counter is durable (F6)
            self._log("info", f"[TAGS] a curation was promoted after {n} consecutive discard(s)")
            self._end_alarm(DISCARD_ALARM_KIND)
        return None

    # -- private-recurate: a late private after promotion (see RECURATE_* above) ----------------
    def private_tool_ids(self):
        """The tool_use ids of every private page (its binding's `tool_use_ids`). RAISES when it cannot tell: the callers in server.py then
        read a prefix that carries any tool call as carrying a private one, and forget nothing."""
        with self.lock:
            return {t for b in (self.state.get("bindings") or {}).values() if b.get("private")
                    for t in (b.get("tool_use_ids") or [])}

    def recurate_ruler(self):
        """The guard's ruler (review F2) -> (tokens or None, how it was set). The provider window
        when Ferry knows it (FERRY_WINDOW): min(trigger x 1.2, window x 0.9); else trigger x 1.2."""
        cands = []
        if self.trigger:
            cands.append((int(self.trigger * RECURATE_GUARD_FACTOR),
                          f"trigger {self.trigger} x {RECURATE_GUARD_FACTOR}"))
        if self.window:
            cands.append((int(self.window * RECURATE_WINDOW_FACTOR),
                          f"window {self.window} x {RECURATE_WINDOW_FACTOR} (FERRY_WINDOW)"))
        if not cands:
            return None, "no ruler: neither a trigger nor a window is known"
        tok, how = min(cands)
        if len(cands) > 1:
            how = f"min({cands[0][1]}, {cands[1][1]}) = {tok} tokens: {how}"
        else:
            how = f"{how} = {tok} tokens (the provider window is not known: FERRY_WINDOW unset)"
        return tok, how

    def recurate_guard(self, raw_bytes):
        """Hark's guard. -> None: drop the prefix (ship the raw history); else WHY the prefix is
        kept: the raw-size alarm is up, or the raw body (chars/4, the client's whole request:
        system, tools and messages) exceeds the ruler (recurate_ruler: the provider window when
        known, review F2)."""
        try:
            up = self._stands("raw-size")
        except Exception:
            up = False
        if up:
            return "the raw-size alarm is up"
        tok, how = self.recurate_ruler()
        if tok and isinstance(raw_bytes, int) and raw_bytes // 4 > tok:
            return (f"raw ~{raw_bytes // 4} tokens (chars/4) > {how}: "
                    f"the raw body would exceed the provider window")
        return None

    @staticmethod
    def _recurate_wording(st):
        return RECURATE_KEPT if st.get("mode") == "kept" else RECURATE_DROPPED.format(ts=st.get("from"))

    def _recurate_on_op(self, d, r, op_tids):
        """In `_op_private` (lock held), review F5. Every stored prefix this request does NOT
        match whose ack carries a private tool_use is REMOVED (never edited: it is dead, or a
        prefix of another history that would resend it). Only the MATCHED prefix opens the
        window: its ack carries a private tool_use -> the ONE global window (RECURATE_SCOPE) is
        pending from now, these ids joining its union; else
        no re-curation is forced. The op's receipt says what this request actually sends
        (`recurate`: the dropped raw history, the kept prefix, the clean matched prefix, or the
        raw history when nothing matched). A stored-prefix read failure is logged, never fatal:
        the per-request check (recurate_seen) sees the same ack and opens the state then."""
        if not op_tids:
            return
        priv = {t for b in (self.state.get("bindings") or {}).values() if b.get("private")
                for t in (b.get("tool_use_ids") or [])} | set(op_tids)
        try:
            if self._recurate_prune is not None:
                matched, removed, had = self._recurate_prune(d.hashes, d.messages, priv)
            else:
                matched, removed, had = set(op_tids) & set(self._stored_acks() or ()), 0, True
        except Exception as e:
            self._log("error", f"[TAGS] stored prefixes unreadable for late private: {type(e).__name__}: {e}")
            return
        if removed:
            r["stored_prefixes_removed"] = removed
            self._log("warning", f"[TAGS] private: {removed} stored prefix(es) this request does not match, "
                                 f"whose ack carries a private tool_use, removed (never edited)")
        carried = sorted(set(matched or ()))
        if not carried:
            if removed:
                r["recurate"] = RECURATE_CLEAN if had else RECURATE_NOMATCH
                self._dirty = True
            return
        raw_bytes = d.raw_bytes if isinstance(d.raw_bytes, int) else len(json.dumps(d.messages or []))
        why = self.recurate_guard(raw_bytes)
        st = self.state.get("recurate")
        if not st:
            st = self.state["recurate"] = {"from": d.ts or _now(), "ops": [], "ids": [], "attempts": 0,
                                           "impossible": False}
        if r["op_id"] not in st["ops"]:
            st["ops"].append(r["op_id"])
        st["ids"] = sorted(set(st["ids"]) | set(carried))
        st["mode"] = "kept" if why else "dropped"
        r["recurate"] = self._recurate_wording(st)
        r["guard_ruler"] = self.recurate_ruler()[1]
        r["stored_ack_blocks"] = len(carried)
        if why:
            r["prefix_kept"] = why
        self._dirty = True
        self._log("warning", f"[TAGS] private: {len(carried)} tool_use block(s) of this op sit in a promoted "
                             f"stored ack (never edited): a re-curation is forced; "
                             f"{'prefix KEPT: ' + why if why else 'the prefix is dropped until it lands'}")

    def recurate_pending(self):
        """The ONE global window is open (RECURATE_SCOPE): not per prefix, not per stream."""
        with self.lock:
            return bool(self.state.get("recurate"))

    def recurate_seen(self, d, ids, why):
        """A request whose matched prefix's ack carries private tool_use `ids`: the ONE global
        state (RECURATE_SCOPE) is opened if it is not (a restart, a store read that failed at the
        op), `ids` joins its union, and a mode change (dropped <-> kept, the last request's
        window) gets a receipt per op stating the window. -> the wording. Never raises."""
        try:
            results = []
            with self.lock:
                st = self.state.get("recurate")
                if not st:
                    ops = []
                    for b in (self.state.get("bindings") or {}).values():
                        o = b.get("private_op")
                        if b.get("private") and o and set(b.get("tool_use_ids") or []) & set(ids) and o not in ops:
                            ops.append(o)
                    st = self.state["recurate"] = {"from": (d.ts if d is not None and d.ts else _now()),
                                                   "ops": ops, "ids": [], "attempts": 0, "impossible": False,
                                                   "mode": None}
                st["ids"] = sorted(set(st.get("ids") or []) | set(ids))
                mode = "kept" if why else "dropped"
                if st.get("mode") != mode:
                    st["mode"] = mode
                    ts = _now()
                    results = [{"ts": ts, "op_id": o, "op": "add", "tag": "private", "outcome": "applied",
                                "provenance": "auto", "by": "ferry", "recurate": self._recurate_wording(st),
                                "guard_ruler": self.recurate_ruler()[1],
                                **({"prefix_kept": why} if why else {})} for o in st.get("ops") or []]
                    self._append_receipts(results)
                    self._dirty = True
                    self.persist(force=True)
                wording = self._recurate_wording(st)
            self._row("gate", f"private-recurate: {wording}")
            return wording
        except Exception as e:
            self._log("error", f"[TAGS] recurate_seen failed: {type(e).__name__}: {e}")
            return None

    def recurate_due(self):
        """A forced re-curation should start now: one is pending, none is in flight, it was not
        found impossible, and the starvation counter is below DISCARD_STRIKES."""
        with self.lock:
            st = self.state.get("recurate")
            return bool(st and not st.get("impossible") and not self._recurate_flight
                        and self._discards < DISCARD_STRIKES)

    def recurate_started(self, before=None):
        """A forced re-curation starts: it counts toward the starvation counter (PR #19's)."""
        with self.lock:
            st = self.state.get("recurate") or {}
            self._recurate_flight = True
            st["attempts"] = int(st.get("attempts") or 0) + 1
            self._discards += 1
            n = self._discards
            self._dirty = True
            # Durable NOW (review F6): the attempt and the strike survive a crash mid-re-curation.
            self.persist(force=True)
        self._log("warning", f"[TAGS] private-recurate: forcing a re-curation of the raw history (the first "
                             f"private turn a stored ack carries: message {before}; attempt "
                             f"{st.get('attempts')}; consecutive {n})")
        self._row("gate", f"private-recurate: forced re-curation; consecutive={n}")
        if n >= DISCARD_STRIKES and not self._stands(DISCARD_ALARM_KIND):
            self._alarm(f"tags: {n} consecutive curations discarded or forced (late private): curation is starving",
                        kind=DISCARD_ALARM_KIND, consecutive=n, strikes=DISCARD_STRIKES,
                        step="pages are being tagged private after their curation landed; no further "
                             "re-curation is forced until a normal curation is promoted")

    def recurate_failed(self, impossible=False, why=""):
        """The forced re-curation did not land. `impossible` (no legal cut above the floor carries
        no private tool_use): RECURATE_IMPOSSIBLE_KIND, once, and never retried; else it may be
        forced again (each attempt counts toward the starvation counter)."""
        with self.lock:
            self._recurate_flight = False
            st = self.state.get("recurate")
            first = bool(st and impossible and not st.get("impossible"))
            if first:
                st["impossible"] = True
                ts = _now()
                self._append_receipts([{"ts": ts, "op_id": o, "op": "add", "tag": "private", "outcome": "applied",
                                        "provenance": "auto", "by": "ferry",
                                        "recurate": f"impossible: {why}; not retried. " + self._recurate_wording(st)}
                                       for o in st.get("ops") or []])
                self._dirty = True
                self.persist(force=True)
        self._log("error" if impossible else "warning", f"[TAGS] private-recurate: did not land: {why}")
        if first:
            self._alarm("tags: a late private cannot be re-curated out of the stored ack",
                        kind=RECURATE_IMPOSSIBLE_KIND, reason=why,
                        step="every legal cut of the raw history carries a private tool_use (an unbroken "
                             "private tool run). The prefix stays dropped while the raw history fits (else "
                             "kept, receipted); the next normal curation that lands clears this")

    def recurate_landed(self, removed=0):
        """A promoted curation's ack carries no private tool_use, and every stored prefix that did is
        removed (never edited): the window closes; each op gets its receipt. -> True if one was open."""
        with self.lock:
            self._recurate_flight = False
            st = self.state.pop("recurate", None)
            if st:
                ts = _now()
                self._append_receipts([{"ts": ts, "op_id": o, "op": "add", "tag": "private", "outcome": "applied",
                                        "provenance": "auto", "by": "ferry",
                                        "recurate": RECURATE_LANDED.format(ts=ts),
                                        "stored_prefixes_removed": removed} for o in st.get("ops") or []])
                self._dirty = True
                self.persist(force=True)
        if st:
            self._log("info", f"[TAGS] private-recurate: landed; {removed} stored prefix(es) carrying a private "
                              f"tool_use removed")
            self._row("gate", f"private-recurate: landed; removed={removed}")
            self._end_alarm(RECURATE_IMPOSSIBLE_KIND)
        return bool(st)

    def _recurate_health(self):
        with self.lock:
            st = self.state.get("recurate")
            if not st:
                return None
            return {"from": st.get("from"), "mode": st.get("mode"), "attempts": st.get("attempts"),
                    "impossible": bool(st.get("impossible")), "in_flight": self._recurate_flight,
                    "ack_blocks": len(st.get("ids") or []), "scope": RECURATE_SCOPE}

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
            if not self._stands(STARVATION_KIND):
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
                private_keys = self._private_here(d)
                off = self._not_for_agents(d, private_keys)
                # never a kind's `discard` (no archive record, a receipt with its key): it rides, or it is private
                keep = self._pinned_keys() | private_keys
                pos = self._pos(d)
                keys = self._pinned_keys(pos)
                prio = self.state.get("priority") or {}
                for gid in self._priority_kept(d, pos):
                    keys.update(d.keys[slice(*self._locate(pos, prio[gid]["keys"]))])
                mapped, ptr_of_key = [], {}
                for name, st in (self.state.get("sets") or {}).items():
                    for gid, g in (st.get("groups") or {}).items():
                        if g.get("mapped_in"):
                            loc = self._locate(pos, g["keys"])
                            if loc:
                                keys.update(d.keys[slice(*loc)])
                                mapped.append((loc[0], f"{name}|{gid}", loc))
                        for k, ptr in zip(g.get("keys") or [], g.get("pointers") or []):
                            if ptr:
                                ptr_of_key[k] = ptr
                keys -= off
                pending = self._pending_for(d, pos, current_messages)
                if self._dirty:
                    self.persist(force=True)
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
            held = [(raw[i], ptr_of_key[k]) for i, k in enumerate(d.keys) if k in ptr_of_key]
            for (m, ptr), same in zip(held, self._names_page(held)):
                if same:
                    pmap[id(m)] = ptr
            for m in d.matches or []:
                if not keep.isdisjoint(d.keys[m["start"]:m["end"]]):
                    continue
                for i in range(m["start"], m["end"]):
                    pmap[id(raw[i])] = ("discard", m["kind"], m["key"], m["chars"])
                kind_pages[m["key"]] = raw[m["start"]:m["end"]]
            self._plan_known()
            if not idx and not extra and not hidden_idx and not pmap and not pending:
                return None
            return {"idx": idx, "extra_chars": count_chars(extra) if extra else 0,
                    "pages": len(idx) + len(extra), "hidden_idx": hidden_idx, "mapped_in": mapped_in,
                    "pointer_of": pmap, "pending_slugs": pending, "_kind_pages": kind_pages,
                    "owner": d.owner, "session": d.session}
        except Exception as e:
            self._log("error", f"[TAGS] curation pins failed: {type(e).__name__}: {e}")
            self._plan_unknown(e)                         # the least that must be known: what is archived already
            return self.curation_known(d.messages, d.hashes, current_messages, fallback=True)

    def _pending_for(self, d, pos, current_messages):
        """The waiting set lines that belong into the index THIS curation writes (2026-12-26: they had no owner, and a subagent's
        curation took the mind's: they stood in its index and in no other). The session that hid the set; and another one that holds a
        turn of it (the same history gone on under another id, a fork). Never a subagent. A line from an older Ferry has no session:
        only the second rule. NOBODY gets a line that stands in the prefix this curation goes on from: sessions with one history
        share it, and a fork that curated first may have put the line there. For the session that hid the set the line has then
        arrived, and waits no longer. Caller holds the lock."""
        if d.agent:
            return []
        owners, sets, out = self.state.get("pending_owner") or {}, self.state.get("sets") or {}, []
        head = current_messages[0].get("content") if current_messages else None
        head = set(head.split("\n")) if isinstance(head, str) else ()
        for ln in list(self.state.get("pending_slugs") or []):
            who = owners.get(ln) or {}
            if ln in head:
                if who and who.get("session") == d.session:
                    self.state["pending_slugs"].remove(ln)
                    del owners[ln]
                    self._dirty = True
                continue
            if who.get("session") != d.session or not who:
                m = re.match(r"- \[set:([^\]]+)\]", ln)
                st = sets.get(who.get("set") or (m.group(1) if m else "")) or {}
                if not any(self._locate(pos, g.get("keys")) for g in (st.get("groups") or {}).values()):
                    continue
            out.append(ln)
        return out

    def _plan_known(self):
        self._end_alarm("tags-plan")

    def _plan_unknown(self, e):
        """A curation goes on without knowing pins and hidden sets: it may land above its target, or archive a hidden page twice. Nothing is lost,
        and what is private is decided elsewhere. But a log line alone hid it (2026-12-27): it stands until a curation knows them again."""
        self._alarm("tags: a curation runs without knowing the pins and hidden sets", kind="tags-plan", reason=f"{type(e).__name__}: {e}",
                    step="docs/RUNBOOK.md section 6, tags-plan: a fault in Ferry; the debug log has it")

    def curation_known(self, raw, hashes, current_messages, fallback=False):
        """-> {"pointer_of": {id(page): pointer}} for the pages of `current_messages` some set or
        pin already archived, or None. For a curation planned while the decision is NULL (the
        kill switch): the archive is append-only, so the pointers stay true whether tags act or
        not, and handing them over is what keeps the sweep from archiving a ka-thunked set twice
        (T18). Nothing else of the overlay is said, the pending set lines wait for a live curation,
        and nothing is written (the sidecar stays untouched under the switch). Never raises."""
        try:
            with self.lock:
                known = self._known_pointers()
            keys = self.keys_for(raw, hashes, current_messages) if known else []
            if known and not keys and current_messages:
                raise ValueError("no page keys")
            held = [(m, known[k]) for m, k in zip(current_messages, keys) if k in known]
            pmap = {id(m): ptr for (m, ptr), same in zip(held, self._names_page(held)) if same}
            if not fallback:
                self._plan_known()
            return {"pointer_of": pmap} if pmap else None
        except Exception as e:
            self._log("error", f"[TAGS] known pointers not handed to curation: {type(e).__name__}: {e}")
            self._plan_unknown(e)
            return None

    def check_starvation(self, payload, where, d=None):
        """pinned_est + floor_est >= target - margin raises `pin_starvation` (§6.4, T13);
        pinned_est is the pins resolving in `d`'s history when given, else the live one's (fix 2):
        at pin time (every consume step) and at every curation plan. floor_est is the
        frame (system + tools, chars/4). Re-raised at most once per alarm_rearm_seconds
        while it holds; cleared when it no longer does. Never raises. -> True if starved."""
        try:
            keys = d.keys if (d is not None and getattr(d, "live", False) and d.keys) else None
            with self.lock:
                pinned = self._pinned_est(keys)           # the pins resolving in THIS history (fix 2)
            stands = self._stands(STARVATION_KIND)
            if not pinned or not self.target:
                self._end_alarm(STARVATION_KIND)
                self._end_alarm(STARVATION_SUSPENDED)
                return False
            floor = frame_est(payload)
            line = self.target - self.margin
            if pinned + floor >= line:
                # A suspended alarm (the kill switch was on) is RESTORED here, at the first
                # live check after the switch lifts, if the condition still holds (review S1).
                if not stands or time.monotonic() - self._starve_at >= self.alarm_rearm:
                    self._starve_detail = dict(pinned_est=pinned, floor_est=floor, target=self.target,
                                               margin=self.margin, pin_budget=self.pin_budget)
                    self._alarm(STARVATION_ALARM, kind=STARVATION_KIND, where=where, **self._starve_detail,
                                step="unpin (ferry_tag.py ls, then unpin) or raise target: with these pins "
                                     "curation cannot land below target")
                    self._starve_at = time.monotonic()
                return True
            self._end_alarm(STARVATION_KIND)
            self._end_alarm(STARVATION_SUSPENDED)
            return False
        except Exception as e:
            self._log("error", f"[TAGS] starvation check failed: {type(e).__name__}: {e}")
            return False

    # -- quota ------------------------------------------------------------------------
    def _live_keys(self):
        """The page keys of the request pinned_est is counted for: the live FULL main-owner
        request being decided (set at the consume step), else the most recently recorded
        view (after a restart, for /health). [] when nothing is known."""
        if self._cur_keys is not None:
            return self._cur_keys
        o = next(reversed(self._views), None)
        return self._views[o]["keys"] if o is not None else []

    def _pins_live(self, keys=None):
        """-> {gid: pin} for the pins whose pages RESOLVE in this history (pin-rollout fix 2):
        every page key present, contiguous, in order (`_locate`, the test the re-insertion
        uses). A pin from another conversation is kept (pins persist: a mind's identity pages
        are pinned once and re-bind by page key when a history resends them) but its pages
        cannot ride this request: the overlay re-inserts only RAW pages of this very request
        (§3.6, §6.4; nothing is fetched from the archive for a pin), so it costs this request
        nothing and is not counted against its budget."""
        pos = {k: i for i, k in enumerate(self._live_keys() if keys is None else keys)}
        return {g: p for g, p in (self.state.get("pins") or {}).items()
                if self._locate(pos, p.get("keys")) or p.get("sys") and self._about_here(pos, p)}

    @staticmethod
    def _about_here(pos, p):
        """Only keys are known here, no pages: do a pin's user and assistant pages stand in order, close together? (Its
        notes may have another number now: Pos.)"""
        want = [pos.get(k) for k in p.get("keys") or [] if k not in p["sys"]]
        return bool(want) and None not in want and want == sorted(want) and want[-1] - want[0] <= 2 * len(p["keys"])

    def _pinned_est(self, keys=None):
        """pinned_est for ONE request: the pins resolving in its history (`_pins_live`).
        The budget (§6.4), the starvation check, the capacity guard and the re-thunk
        headroom all count this, never the store's total (`_pinned_total`)."""
        return sum(int(p.get("tokens_est") or 0) for p in self._pins_live(keys).values())

    def _pinned_total(self):
        """Every pin in the store, across sessions (/health.tags.pinned_total)."""
        return sum(int(p.get("tokens_est") or 0) for p in (self.state.get("pins") or {}).values())

    def _pinned_keys(self, pos=None):
        """The keys that say "this group is pinned". Not those of its `system` pages (`sys`): Claude Code repeats its
        notes, and one of a pin from another conversation has the key of a page in some other turn here. With `pos` (a
        request's positions) the pages themselves are asked for: a pin that stands there counts whole."""
        out = set()
        for p in (self.state.get("pins") or {}).values():
            keys, notes = p.get("keys") or [], p.get("sys") or []
            loc = self._locate(pos, keys, notes) if pos is not None else None
            out.update(pos.own[loc[0]:loc[1]] if loc else set(keys) - set(notes))
        return out

    def _quota(self):
        q = self.state.setdefault("quota", {})
        q.update(pin_budget_tokens=self.pin_budget, pinned_est=self._pinned_est(),
                 pinned_total=self._pinned_total(), set_by=self.pin_set_by)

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
    _cur_keys = None          # the page keys of the live request pinned_est counts in (fix 2)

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
                "synopsis": len(st.get("synopsis") or []), "session": st.get("session"),
                "returned": int(st.get("returned") or 0)}

    def _member_keys(self):
        return {k for st in (self.state.get("sets") or {}).values()
                for g in (st.get("groups") or {}).values() for k in g.get("keys", [])}

    @staticmethod
    def _pos(d):
        """{page key: index} of this request's raw history: one per request, read only."""
        if d.pos is None:
            d.pos = Pos(d.messages or [], d.keys or [], Tags._segs(d))
        return d.pos

    @staticmethod
    def _segs(d):
        """segment(d.messages): one per request (the raw history never changes under it), read only."""
        if d.segs is None:
            d.segs = segment(d.messages or [])
        return d.segs

    @staticmethod
    def _locate(pos, keys, notes=None):
        """-> (start, end) of a recorded group in this request's raw history, or None: by its keys, one after the other;
        else, with this request's own positions (Pos), by its user and assistant pages alone (Pos.find)."""
        if not keys:
            return None
        s = pos.get(keys[0])
        if s is None or [pos.get(k) for k in keys] != list(range(s, s + len(keys))):
            return pos.find(keys, notes) if s is not None and isinstance(pos, Pos) else None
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
        return {m["start"] for m in (d.matches or [])} | set(d.noted)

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
        segs = self._segs(d)
        closed = {s: e for (s, e) in segs}
        trailing = segs[-1][0] if segs else len(raw)
        drop, est, left_pinned, missing, names, ready, odd = set(), 0, 0, 0, set(), [], []
        for (name, gid, g) in hid:
            loc = self._locate(pos, g.get("keys"))
            other = loc is None                           # the turn is here with other notes in it than were archived
            loc = loc or self._locate(pos, g.get("keys"), [])
            if loc is None:
                continue
            s, e = loc
            if s < evicted or s >= trailing:              # behind the prefix, or the event
                continue
            if other:
                odd.append((name, gid, s, e))             # on the wire, and said (_put_back)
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
            ptrs = [*ptrs, *[None] * (e - s)][:e - s]     # one per page, whatever was recorded: _names_page says no to None
            ready.append((name, gid, g, s, e, ptrs))
        same = iter(self._names_page([x for (_n, _i, _g, s, e, ptrs) in ready for x in zip(raw[s:e], ptrs)]))   # one read
        agree = [all([next(same) for _ in range(s, e)]) for (_n, _i, _g, s, e, _p) in ready]
        back = odd
        for (name, gid, g, s, e, ptrs), ok in zip(ready, agree):
            if not ok:
                # On the wire. Another text than the archived one: in the session that hid it the group is hidden
                # no longer (_put_back). A record that cannot be READ proves nothing: this request only (said once, _load_records).
                if all(p and (self._rec_sha.get(p) or not volatile_page(m)) for m, p in zip(raw[s:e], ptrs)):
                    back.append((name, gid, s, e))
                continue
            drop.update(id(raw[i]) for i in range(s, e))
            est += int(g.get("chars") or 0) // 4
            names.add(name)
        back = [(name, gid) for (name, gid, s, e) in back if not drop.issuperset(id(m) for m in raw[s:e])]
        if back:                                          # (another hidden set may hold this very text: still off the wire)
            self._put_back(d, back)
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
        elif not alternates(wire, d.messages):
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

    def _put_back(self, d, back):
        """Hidden groups [(set, gid)] whose pages no longer say what their archived records say (another reminder
        in a page with the same key): the archive does not hold this text, so it goes back on the wire, and
        the set says so. The group is not hidden any more, so every number that counts hidden groups stays
        true (overlay_est, _would_not_fit) and this is said once: a receipt and a tag row per set, one alarm.
        A PRECAUTION as far as one conversation goes (see volatile_page): UNOBSERVED (as of 2026-12-25: 10
        sessions, about 640 request pairs, 2.1.353 and 2.1.285).
        `ka-thunk` again archives the pages as they are now and hides them.

        ONLY FOR THE SESSION THAT HID THE SET (`hidden_by`). A page is known by what it says, so another
        conversation, or a subagent, can hold the same words with another reminder: there the page is on the
        wire for that request, and nothing changes for the conversation that hid it. A set hidden before the
        session was recorded is treated the same way. A session whose set was hidden AGAIN by another one, with
        that one's text (`hidden_before`), is told once: its pages are on its wire from then on. Never raises."""
        if d.agent or not d.session:
            return
        done = {}
        try:
            with self.lock:
                for name in dict.fromkeys(n for n, _g in back):
                    st = (self.state.get("sets") or {}).get(name) or {}
                    if d.session in (st.get("hidden_before") or []):
                        st["hidden_before"] = [x for x in st["hidden_before"] if x != d.session]
                        self._min_receipt(op="returned", set=name, owner=d.owner, outcome="applied", applied_ts=d.ts,
                                          provenance="auto", by="ferry", set_state=st.get("state"),
                                          note="another session hid this set again, with its own text in these pages: they are "
                                               "on the wire here; ka-thunk from this session hides them as they are here")
                        self.persist(force=True)
        except Exception as e:
            self._log("error", f"[TAGS] a set hidden again elsewhere, not said: {type(e).__name__}: {e}")
        try:
            with self.lock:
                sets = self.state.get("sets") or {}
                for name, gid in back:
                    if (sets.get(name) or {}).get("hidden_by") != d.session:
                        continue
                    g = ((sets.get(name) or {}).get("groups") or {}).get(gid)
                    if g and g.get("hidden") and not g.get("mapped_in"):
                        g["hidden"] = False
                        n, est = done.get(name, (0, 0))
                        done[name] = (n + 1, est + int(g.get("chars") or 0) // 4)
                for name, (n, est) in done.items():
                    st = sets[name]
                    st["returned"] = int(st.get("returned") or 0) + n
                    if st.get("state") == "thunked" and not any(g.get("hidden") for g in st["groups"].values()):
                        st["state"] = "closed"            # nothing of it is hidden: it is not thunked
                    self._min_receipt(op="returned", set=name, groups=n, est=est, owner=d.owner, outcome="applied",
                                      applied_ts=d.ts, provenance="auto", by="ferry", set_state=st["state"], note=RETURNED_NOTE)
                if done:
                    self._dirty = True
                    self.persist(force=True)
            for name, (n, est) in done.items():
                self.tag(d.session, op="returned", owner=d.owner, applied_ts=d.ts, mapped_in_est=est, provenance="auto",
                         outcome=f"applied set={name} groups={n} landed=in-place")
            if done:
                self._alarm("tags: hidden pages are back on the wire", kind="tags-set-returned",
                            sets=", ".join(f"{k} ({n} groups, ~{est} est)" for k, (n, est) in sorted(done.items())),
                            reason=RETURNED_NOTE, step="ferry_tag.py ka-thunk <set> archives them as they are now and hides them")
        except Exception as e:
            self._log("error", f"[TAGS] hidden pages back on the wire, not recorded: {type(e).__name__}: {e}")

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
        request's overlay left it, the overlay view this OWNER's next consume reads (raw pages
        behind the prefix, the wire's est: `_overlay_of`, tags.view.json), and, once per prefix, the archive pointers of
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
            changed, pinned = False, self._pinned_keys()
            summary = ""
            c0 = current_messages[0].get("content") if current_messages and d.evicted else None
            if isinstance(c0, str) and "→ archive_" in c0:
                summary = c0
            prefix_id = hashlib.sha256(utf8(summary)).hexdigest()[:16] if summary else None
            for st in sets.values():
                mem = st.setdefault("members", {})
                for gid, g in (st.get("groups") or {}).items():
                    loc = self._locate(pos, g.get("keys"))
                    if loc is None:
                        continue
                    s, e = loc
                    on = id(raw[s]) in wire_ids
                    if (g.get("hidden") and not g.get("mapped_in")
                            and (s < d.evicted or not on or any(k in pinned for k in g["keys"]))):
                        d.thunked_est += int(g.get("chars") or 0) // 4   # not one that is on the wire all the same
                    if s < d.evicted:
                        state = "mapped-in" if (g.get("mapped_in") and on) else "archived"
                        if summary and not g.get("pointers") and g.get("prefix_seen") != prefix_id:
                            g["prefix_seen"] = prefix_id
                            # After a model change the live pages carry no thinking: a pointer may then
                            # name a look-alike's record, equal but for the thinking (_find_pointers).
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
            if changed:                                   # a member's state or a pointer: durable now
                self._dirty = True
                self.persist(force=True)
            if d.agent:
                return                                    # no op is ever decided at an agent's request
            ov = {"evicted": d.evicted, "wire_est": pages_chars(final) // 4,
                  "main": bool(d.main), "ts": d.ts}
            old = self._overlays.get(d.owner) or {}
            if ((old.get("evicted"), old.get("wire_est")) != (ov["evicted"], ov["wire_est"])
                    or next(reversed(self._overlays), None) != d.owner):
                self._overlays.pop(d.owner, None)
                self._overlays[d.owner] = ov              # most recently noted last
                while len(self._overlays) > VIEWS_MAX:
                    del self._overlays[next(iter(self._overlays))]
                self._write_views()                       # before the forward: the next op's re-thunk reads it
                if self._save_owed:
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
        if d.minimal:                                     # stage 4: the row says it was minimal (§3.8)
            out.append(f"minimal={d.minimal['rule']}")
            out.append(f"minimal_body={d.minimal['body_n']}")
        if d.breakout:
            out.append(f"minimal_broke_out={d.breakout}")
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
                try:
                    results = self._decide_held(d, payload)
                except BaseException:                     # all or nothing, as in _consume_data
                    self._restore(snapshot)
                    raise
                if results is None:
                    self._restore(snapshot)
                    return
                written = self._append_receipts([r for r in results if r["outcome"] != "queued"])
                if written:
                    self._say_undone(results)
                if self._terminal is None:
                    self._terminal = self._load_terminal()
                for r in results:
                    if r["outcome"] == "queued":
                        continue
                    if r["outcome"] != "applied" and written:
                        self._terminal.add(r["op_id"])
                    if written:
                        self._await_cache(d, r)
                    self.tag(d.session, op=r["op"], op_id=r["op_id"], owner=d.owner,
                             applied_ts=r.get("applied_ts"), applied_at_ord=r.get("applied_at_ord"),
                             withheld_est=r.get("withheld_est"), mapped_in_est=self._back_est(r),
                             outcome=self._outcome_note(r), provenance=r["provenance"])
        except Exception as e:
            self._log("error", f"[TAGS] stage-3 pre-step failed: {type(e).__name__}: {e}")
            self._row("error", f"tags: stage-3 pre-step failed: {type(e).__name__}", session=d.session)

    def _decide_held(self, d, payload):
        """Auto-tag the open sets, decide the held ops, save. -> the receipts ([]: nothing to say), or None:
        tags.json was not written (the caller restores the state). Caller holds the lock."""
        changed = self._autotag(d)
        results = []
        held = list(self.state.get("held_ops") or [])
        busy = self._busy() if held else False
        if held and (not busy or any(op.get("own_turn") for op in held)):
            self.state["held_ops"] = []
            applied_ops = self.state.setdefault("applied_ops", [])
            for op in held:
                if not self._owner_matches(d, op) or busy and not op.get("own_turn"):
                    self.state["held_ops"].append(op)     # another owner's, or for after the curation: not decided here
                    continue
                asked = self._asked(d, op)
                r = self._apply_op(d, op, payload)
                changed = self._note_undone(d, op, r, asked) or changed
                results.append(r)
                if r["outcome"] == "applied":
                    applied_ops.append(op["op_id"])
                    self.state["last_op_at"] = r.get("applied_ts")
                    if r["op"] in THRASH_VERBS:
                        r.update(cache_read_before=None, cache_read_after=None)
                    self._receipt(**{k: v for k, v in r.items() if k not in ("id", "ts")})
                elif r["outcome"] == "queued":
                    self.state["held_ops"].append(op)
            changed = changed or any(r["outcome"] != "queued" for r in results)
            self._dirty = self._dirty or any(r.get("holds") for r in results)   # the count: saved with the ledger
        if not changed:                                   # an op still waiting is no change: no write for it
            return []
        self._quota()
        self._dirty = True
        return results if self.persist(force=True) else None

    def _autotag(self, d):
        """Every CLOSED history group from an open set's start on joins it, except groups
        a declared kind matched (kinds and sets never meet, §3.5). Caller holds the lock."""
        sets = self.state.get("sets") or {}
        opened = [(n, st) for n, st in sets.items() if st.get("state") == "open" and st.get("open_from")]
        if not opened or not d.keys:
            return False
        raw = d.messages
        pos = self._pos(d)
        segs = self._segs(d)[:-1]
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
        if not Tags._is_key(d, 0, ex["key"]):
            return f"page 1 is {keys[0]}, the op was counted on {ex['key']}"
        if not Tags._is_key(d, n - 1, ex["end_key"]):
            return f"page {n} is {keys[n - 1]}, the op was counted on {ex['end_key']}"
        return None

    def _near(self, name):
        import difflib
        return difflib.get_close_matches(name, list((self.state.get("sets") or {}).keys()), n=3, cutoff=0.5)

    def _pins_of(self, key):
        """The recorded pins that hold the page `key`, by their ids."""
        pins = self.state.get("pins") or {}
        return [key] if key in pins else [g for g, p in pins.items() if key in (p.get("keys") or [])]

    def _select_key(self, d, key):
        """--key <hash16>.<n>: the whole turn that holds this page. What a viewer reads (`ls --json`) can be given back, and says nothing.
        A pin is found by ALL its pages. Any other key by its text alone, for the number counts copies and moves when an earlier one goes:
        in several turns it is refused, never guessed."""
        if not isinstance(key, str) or not PAGE_KEY_RE.fullmatch(key):
            return None, "malformed-selector"
        pinned = self._pins_of(key)
        if len(pinned) == 1:
            p = self.state["pins"][pinned[0]]
            loc = self._locate(self._pos(d), p.get("keys"), p.get("sys") or [])
            if loc:
                return list(range(*loc)), None
        text, lists = key.partition(".")[0], d.key_lists()
        turns = [(s, e) for (s, e) in self._segs(d) if any(ks[i].partition(".")[0] == text for ks in lists for i in range(s, e))]
        if len(turns) > 1:
            return None, f"refused:ambiguous-key ({len(turns)} turns hold a page with this text)"
        return (list(range(*turns[0])), None) if turns else (None, "no-such-key (no turn of this conversation holds that page)")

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
        if verb == "set-open" and st is None and tagnames.meant(name):
            r["outcome"] = f"failed:near-reserved-tag ({tagnames.refusal(name, tagnames.meant(name))})"
            return r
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

    def _thunk_est(self, st, hidden_only=False):
        """est(set): the members a ka-thunk withholds (pinned members are pinned_est's); hidden_only: those
        that are hidden now (a group may have gone back on the wire, _put_back)."""
        pinned = self._pinned_keys()
        return sum(int(g.get("chars") or 0) // 4 for g in (st.get("groups") or {}).values()
                   if (g.get("hidden") or not hidden_only) and not any(k in pinned for k in g.get("keys", [])))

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
            est = self._thunk_est(st, hidden_only=True)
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
        # Stage 2b (§6.6): a private page's record carries "private": true, exactly as a
        # curation would write it. Caller holds the lock (the bindings are this moment's).
        priv = self._private_here(d)
        keys = d.keys or []
        flags = [bool(priv) and i < len(keys) and keys[i] in priv
                 for (s, e, _g) in todo for i in range(s, e)]
        prod = self._producer_()
        archived = (prod._archive_turns(pages, private=flags) if any(flags)
                    else prod._archive_turns(pages))
        if archived is None:
            # The archive refused the write (a torn tail the ledger names, PR #17; alarmed).
            raise RuntimeError("archive refused the write (torn tail named by the batch ledger)")
        fname, first, last, _chars = archived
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
        ov = self._overlay_of(d)
        known = self._known_pointers()
        todo, unplaced, again, reused = [], 0, 0, 0
        was, look = {}, []
        for gid, g in groups.items():
            loc = self._locate(pos, g.get("keys"))
            mine = g.get("pointers") or []
            whole = len(mine) == len(g["keys"]) and all(mine)
            have = mine if whole else [known.get(k) for k in g.get("keys") or []]
            pairs = list(zip(d.messages[loc[0]:loc[1]], have)) if loc is not None and have and all(have) else []
            look.append((gid, g, loc, whole, have, pairs))
        same = iter(self._names_page([x for t in look for x in t[5]]))        # one read for the whole set
        for (gid, g, loc, whole, have, pairs) in look:
            agree = all([next(same) for _ in pairs])
            # Already archived, by this set or another (or a pin): and the SAME text, where this history has
            # the pages to compare (where it has not, they are compared before anything is withheld).
            if have and all(have) and agree:
                if not whole:
                    g["pointers"] = have
                    reused += 1
                continue
            if loc is None:
                unplaced += 1                             # not in this history: cannot be archived now
                continue
            if loc[0] < int(ov.get("evicted") or 0):
                again += 1                                # curation archived it; its slug was not found
            was[gid] = g.get("pointers")
            todo.append((loc[0], loc[1], g))
        try:
            batch = self._archive_groups(d, todo)
        except Exception as e:
            r["outcome"] = f"failed:archive ({type(e).__name__}: {e}); nothing hidden"
            for gid, before in was.items():
                groups[gid]["pointers"] = before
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
            # Whose index it goes into (_pending_for). Beside the lines, which stay plain text: an older Ferry joins them.
            owners = self.state.setdefault("pending_owner", {})
            owners[slugs[-1]] = {"session": d.session, "set": name}
            for ln in set(owners) - set(slugs):
                del owners[ln]
        withheld, left_pinned, private_n = 0, 0, 0
        priv = self._private_here(d)
        for gid, g in groups.items():
            g["mapped_in"] = False
            g["hidden"] = True
            if any(k in pinned for k in g["keys"]):
                left_pinned += 1
            else:
                withheld += int(g.get("chars") or 0) // 4
            private_n += 1 if is_private(g, priv) else 0
        st["state"] = "thunked"
        prev = st.get("hidden_by")                        # told once if its own text is another (_put_back)
        st["hidden_before"] = [x for x in dict.fromkeys([*(st.get("hidden_before") or []), prev]) if x and x != d.session]
        st["hidden_by"] = d.session or None               # whose history may give it up (_put_back)
        st.pop("returned", None)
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
        ov, sure = self._overlay_of(d), True
        if (not ov or d.reset or d.rewrite) and int(op.get("holds") or 0) < HOLDS_MAX:
            # What is behind the prefix is known from this owner's LAST request. A fork, a new session id,
            # an update, a history that was just /compacted: there is no such record, and "nothing is
            # behind" answered `in-place` for groups that then never came back. This request leaves the
            # record (_note_overlay); the next one decides.
            op["holds"] = int(op.get("holds") or 0) + 1   # travels with the op (held_ops)
            why = ("its first page is not the one of the last request" if ov
                   else "no request of this session has left a record")
            r.update(outcome="queued", holds=op["holds"],
                     note=f"not known here what is behind this conversation's prefix ({why}): held, {op['holds']} of "
                          f"{HOLDS_MAX}; then it is decided from the newest main record")
            return r
        if not ov or d.reset or d.rewrite:
            # NEVER FOR EVER (a new session id on every request, a first page that changes on every request,
            # two histories taking turns under one owner; a precaution, a reviewer built these): decided on the newest main record there is, and
            # said so. It may be of another history, so a group it calls resident is mapped in as well, within
            # the budget: mapped in is where it comes back if it is behind the prefix, and changes nothing if not.
            sure = False
            own, ov = next(((o, v) for o, v in reversed(self._overlays.items()) if v.get("main")), (None, ov or {}))
            r["decided_from"] = (f"after {op['holds']} holds, from the newest main record: "
                                 + (f"{own} at {ov.get('ts')}, {ov.get('evicted')} pages behind its prefix" if own
                                    else "none, nothing taken as behind a prefix"))
        if self._thrash_refused(d, r):
            return r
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
        in_place_est, pinned, unsure = 0, self._pinned_keys(), []
        for gid, g in groups.items():
            loc = self._locate(pos, g.get("keys"))
            # Was it off the wire? (hidden, archived, not a pin's: _withhold's own conditions)
            held = (g.get("hidden") and not g.get("mapped_in") and all(g.get("pointers") or [None])
                    and not any(k in pinned for k in g["keys"]))
            g["hidden"] = False
            g["mapped_in"] = False
            if loc is None:
                unplaced += 1                             # not in this history: its pointers, reported
                unplaced_ptrs.extend(p for p in (g.get("pointers") or []) if p)
                if not sure:
                    unsure.append((-1, g))                # it may be the other history's turn
                continue
            if loc[0] >= evicted:
                if not sure:
                    unsure.append((loc[0], g))
                in_place += 1
                in_place_est += int(g.get("chars") or 0) // 4 if held else 0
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
        room_left = budget - spent
        for (_s, g) in sorted(unsure, key=lambda x: x[0], reverse=True):
            room_left -= int(g.get("chars") or 0) // 4
            if room_left < 0:
                break
            g["mapped_in"] = True
        st["state"] = "closed"
        for k in ("returned", "hidden_by", "hidden_before"):
            st.pop(k, None)
        st["last_re_thunk"] = d.ts
        st["budget"] = budget
        landed = "+".join(x for x, n in (("in-place", in_place), ("after-ack", mapped)) if n) or "nothing"
        r.update(outcome="applied", groups=len(groups), in_place=in_place, in_place_est=in_place_est or None,
                 mapped_in=mapped,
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
                             "via": r["via"], "pin_reason": "synopsis", "tool_use_ids": [],
                             "sys": [d.keys[i] for i in range(s, e) if raw[i].get("role") == "system"],
                             "next": d.keys[e].partition(".")[0] if e < len(d.keys) else None}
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
                owners = self.state.get("pending_owner") or {}
                # Another session's copy of a line leaves it waiting for the session that hid the set.
                done = {ln for ln in done if (owners.get(ln) or {}).get("session", arg.get("session")) == arg.get("session")}
                if done:
                    for ln in done:
                        owners.pop(ln, None)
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

def relay_completed(body, sse):
    """Card T8(a), design §3.3: did a 200 actually COMPLETE? (a seen mark needs it).

    SSE: a `message_stop` event was relayed and no `error` event was (an Anthropic
    mid-stream overload is a 200 that carries `event: error` and never stops; a
    length-framed body closed early relays cleanly but never reaches message_stop).
    Non-stream JSON: the whole body parses as one JSON object that is not an error.
    Never raises; anything it cannot read is NOT complete."""
    try:
        text = bytes(body or b"").decode("utf-8", errors="replace")
        if not sse:
            obj = json.loads(text)
            return isinstance(obj, dict) and obj.get("type") != "error"
        stopped = False
        for line in text.split("\n"):
            line = line.rstrip("\r")
            kind = None
            if line.startswith("event:"):
                kind = line[6:].strip()
            elif line.startswith("data:"):
                try:
                    d = json.loads(line[5:].strip())
                    kind = d.get("type") if isinstance(d, dict) else None
                except ValueError:
                    continue
            if kind == "error":
                return False
            if kind == "message_stop":
                stopped = True
        return stopped
    except Exception:
        return False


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
    NOT tags.view.json: it is written before a mind's first tags.json and holds no decision.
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


def private_indices(bindings, raw, lists, segs=None):
    """The indices of `raw` that are private: every page whose key (today's, or an older Ferry's) is
    marked, and THE GROUP IS PRIVATE WHOLE: `private` is put on whole closed groups, so one marked page
    in a closed group says what the group is, whatever Claude Code did to the others for another model.
    OBSERVED (2026-12-25, 2.1.353): it strips thinking, rewords system pages, rebuilds page 1, and their keys
    name nothing any more (pagekey, OTHER MODELS).

    FAIL CLOSED, a precaution: while some private key names no page of this history, its page may be here
    under another key, in a group that rewriting left open (two assistant pages in a row; not seen): then any group with a marked
    page is private whole, closed or not. This contains the rule of 2026-12-24 (only a group whose FIRST
    page was marked). Neither can spread: a group ends at the next user turn, and a history with no marked
    page has nothing private, so a group whose pages ALL changed is not seen (docs/RUNBOOK.md).

    `lists`: the page keys of `raw`, today's first, then each older version's. An alias (_alias_private) is
    for older Ferrys: it repeats a key that is here itself."""
    own = {k for k, b in bindings.items() if isinstance(b, dict) and b.get("private") and not b.get("alias_of")}
    hit = {i for ks in lists for i, k in enumerate(ks) if k in own}
    if hit:
        lost = not own <= {k for ks in lists for k in ks}
        segs = segment(raw) if segs is None else segs
        alone = lone_system(raw, hit, segs)
        for (s, e) in segs:
            if not hit.isdisjoint(range(s, e)) and alone.isdisjoint(range(s, e)) and (lost or is_closed(raw, s, e)):
                hit.update(range(s, e))
    return hit


def lone_system(raw, hit, segs):
    """Those of `hit` that are `system` pages in a group with no other page in `hit`. Claude Code repeats its notes word
    for word (one stood 255 times in one archive), and a key is the text and how often it came before: in another
    conversation the 40th copy stands in another turn. It is the same text, so the page itself keeps its mark (a line
    by size), but it says nothing about the turn it stands in."""
    return {i for (s, e) in segs for here in [hit.intersection(range(s, e))]
            if here and all(raw[i].get("role") == "system" for i in here) for i in here}


def private_decision(bindings, raw, hashes, current_messages):
    """THE privacy decision from a set of bindings (Tags._curation_private and the read-only
    path share it, so tags on and tags off decide alike). `bindings`: {page key: binding};
    only those with `private` count. -> None (no private page in this request and no
    pointer to rewrite) or {"all": False, "idx": [...], "ptrs": {...}}. Raises on a hash
    count that does not match the request (the caller fails closed).

    A page is private by its key or by a key an older Ferry gave it, or by its group (private_indices)."""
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
    lists = [keys] + [ks for _v, ks in Tags.older_keys_of(raw, hashes)]
    ids = {id(raw[i]) for i in private_indices(bindings, raw, lists)}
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
        return sum(1 for b in (st.get("bindings") or {}).values()
                   if isinstance(b, dict) and b.get("private") and not b.get("alias_of"))
    except Exception:
        return "unreadable"
