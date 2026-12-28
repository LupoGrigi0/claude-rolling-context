"""
Claude Rolling Context Proxy

A transparent proxy between Claude Code and the Anthropic API.
Compresses old messages in the background using Haiku, keeping recent messages
verbatim. Zero latency — compression runs async, applied on the next request.

Uses content-based matching: hashes each message, recognizes previously compressed
messages by their content, and replaces them with the compressed version.
No sessions, no fingerprints — just content recognition.

Pure stdlib — no external dependencies needed.
"""

import hashlib
import collections
import functools
import json
import os

# PRIVACY: everything this proxy writes -- the verbatim archive, proxy-state.json
# (carry + gists), metrics, the debug log -- is the mind's own session. With the
# box's default umask 0002 under a 0755 home it was readable by EVERY local user
# (Zara, 2026-11-26). Owner-only for all files and dirs this process creates.
os.umask(0o077)
from collections import OrderedDict
import sys
import logging
import logging.handlers
import threading
import time
import ssl
import http.client
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse

import endpoints
import lead_context
import lead_head
import upstream_errors
import tmpfiles
import switch

# TEST HOOK ONLY (Hark, 2026-12-20; the RSS-growth hunt): with BOTH FERRY_TEST_HOOKS=1 and
# FERRY_TRACEMALLOC=1 the proxy traces allocations (25 frames) and GET /health?test=tracemalloc
# reports the top sites and the diff against the first call. Without both, nothing is imported,
# started or answered differently.
_TRACEMALLOC_ON = (os.environ.get("FERRY_TEST_HOOKS") == "1"
                   and os.environ.get("FERRY_TRACEMALLOC") == "1")
_tracemalloc_first = None
if _TRACEMALLOC_ON:
    import tracemalloc
    tracemalloc.start(25)
try:
    # Instrumentation, never a dependency: the proxy must still start (and in
    # default upstream mode behave byte-identically) if metrics.py is absent.
    import metrics
except Exception:                                   # pragma: no cover
    metrics = None
from compressor import RollingCompressor, CURATION_MODE, measured_split, scaffolding_chars

# The debug log ROTATES (ship item S9). It is DEBUG-level and a proxy can
# run for weeks; an unbounded file in a mind's home is a disk-full waiting for
# a date. 10 MB x 3 backups keeps the last few days of a busy mind, bounded.
LOG_MAX_BYTES = 10 * 1024 * 1024
LOG_BACKUPS = 3


class FlushFileHandler(logging.handlers.RotatingFileHandler):
    def emit(self, record):
        super().emit(record)
        self.flush()

def _log_filename():
    """One debug log PER PROXY, not one shared by all of them.

    2026-08-28: three fairy proxies all ran as the same Unix user and all
    appended to ~/.claude/rolling-context-debug.log. When a curation landed
    badly and took a thrash strike, the diagnostic lines that would have
    explained it -- "Injecting: 559,202 -> 139,179 chars (282 -> 59
    messages)" -- were interleaved from three different minds with nothing
    to say which was which. The measurement existed and was unusable.

    Worse: the unit suite imports this module, so `python3 tests/...` wrote
    six THRASH WARNINGS into the production log. Grepping for a real strike
    returned test output first, timestamped and indistinguishable.

    Named by FERRY_DATA's basename when set (that is already per-instance and
    is what the metrics file is keyed on, so log and metrics join by eye),
    else by listen port, else the old shared name so a plain single-proxy
    setup is unchanged. ROLLING_CONTEXT_LOG overrides everything -- the test
    suite points it at /tmp and stops polluting anything.
    """
    override = os.environ.get("ROLLING_CONTEXT_LOG")
    if override:
        return override
    tag = ""
    fd = os.environ.get("FERRY_DATA")
    if fd:
        tag = os.path.basename(os.path.normpath(fd))
    else:
        # endpoints.LISTEN_PORT, not the module-level LISTEN_PORT: that is
        # bound a dozen lines BELOW this call site, so naming it here is a
        # NameError at import. Caught before it shipped, but only because the
        # syntax check runs the module rather than just parsing it.
        tag = str(getattr(endpoints, "LISTEN_PORT", "") or "")
    # ~/.claude as before; a CLAUDE_CONFIG_DIR mind may have none, and the
    # handler below would then kill the proxy at import (and every restart
    # would die the same way) -- so fall back to the config dir.
    base = os.path.join(os.path.expanduser("~"), ".claude")
    if not os.path.isdir(base):
        base = endpoints.config_dir()
        os.makedirs(base, exist_ok=True)
    return os.path.join(base,
                        f"rolling-context-debug{'-' + tag if tag else ''}.log")


_log_path = _log_filename()
# umask covers NEW files; an existing log keeps its old mode (0664 under the box
# default). It can hold message content, so make it owner-only too.
# POSIX only: Windows Python has no os.getuid, and the proxy died AT IMPORT
# there (Lodestone/Lantern, 2026-11-26 -- a mind lost its route for hours).
# Windows privacy is the user profile's ACL, not mode bits.
_POSIX_UID = os.getuid() if hasattr(os, "getuid") else None
# Every Ferry debug log in this dir, not only the current one: old test-run logs
# (rolling-context-debug-tmp*.log) were found 0644 on Den (Forge, 2026-11-29).
import glob as _glob
for _lp in set([_log_path] + _glob.glob(os.path.join(os.path.dirname(_log_path),
                                                     "rolling-context-debug*.log*"))):
    try:
        if (_POSIX_UID is not None and not os.path.islink(_lp)
                and os.stat(_lp).st_uid == _POSIX_UID and os.stat(_lp).st_mode & 0o077):
            os.chmod(_lp, 0o600)
    except OSError:
        pass
# encoding is explicit: without it Windows falls back to cp1252 and the em
# dashes in these log messages land as mojibake.
_log_handler = FlushFileHandler(_log_path, mode="a", encoding="utf-8",
                                maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS)
_log_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout), _log_handler],
)
log = logging.getLogger("rolling-context")


def _error_body_to_debug_log(line):
    """FERRY_LOG_ERROR_BODY=1 (upstream_errors): to the debug log's FILE only, never stdout (the hook's proxy log)."""
    _log_handler.handle(log.makeRecord(log.name, logging.WARNING, __file__, 0, line, (), None))


upstream_errors.body_sink = _error_body_to_debug_log

LISTEN_PORT = endpoints.LISTEN_PORT

UPSTREAM_URL = endpoints.load_upstream()
TRIGGER_TOKENS = int(os.environ.get("ROLLING_CONTEXT_TRIGGER") or "100000")
TARGET_TOKENS = int(os.environ.get("ROLLING_CONTEXT_TARGET") or "40000")

# ---------------------------------------------------------------------------
# THRASH DETECTOR — convergence, not rate.
#
# 2026-08-26: three instances burned 12.1 MILLION input tokens in three minutes
# while moving almost nothing. 21 curations in two minutes, two turns evicted
# each time, context pinned in the low 83,000s against a target of 12,000.
#
# The cause was an IRREDUCIBLE FLOOR: system prompt + MCP tool definitions
# came to ~83,000 tokens, none of which is a conversation turn, so
# Ferry could not evict any of it. (CLAUDE.md was listed here until 2026-12-24.
# It is NOT in the system prompt: Claude Code sends it at the head of user messages,
# ordinary turns Ferry evicts. It is part of the floor only because Ferry carries
# it in front of the injected prefix on every request: lead_context.py.)
# A target below the floor is unsatisfiable, so every request re-triggered and
# evicted the only two turns available.
#
# Lupo, shown the log, asked the right question: might it just be "doing the
# right thing only really really fast"? That is what makes rate the wrong
# signal. Fast curation that reaches target is Ferry working; fast curation
# that plateaus is Ferry on a treadmill, and from outside they look identical.
#
#   THRASHING IS HIGH ACTIVITY WITH NO CONVERGENCE TOWARD TARGET.
#
# So measure WHERE A CURATION LANDS, not how often one happens. Note that
# comparing trigger-to-trigger would false-positive on a HEALTHY run: after a
# good curation the context climbs back to the trigger, so consecutive triggers
# always sit at about the same level. The landing point is the honest signal.
#
# Observed, and all three cases must classify correctly:
#   thrash     landed ~83,840  target  12,000  -> unproductive
#   fairie     landed  96,277  target 100,000  -> productive (under)
#   passenger  landed 111,007  target 100,000  -> productive (short but real)
#
# A single short cycle self-corrects on the next trigger. A SEQUENCE of them
# that never reaches target is thrashing wearing a larger number, so we strike
# out rather than trip on one.
# ---------------------------------------------------------------------------
# HYSTERESIS AND THE TWO-MODE RATE LIMITER (DESIGN-REV2 §20.3, §25).
#
# THE BUG: the trigger has no memory of having fired. Curation runs in the
# background and only takes effect on a LATER request, so Ferry re-triggers on
# the pre-curation context and evicts a handful of turns for nothing. Observed
# repeatedly: cycles evicting 851 / 1,182 / 1,291 / 2,320 tokens back to back.
#
# THE FIX is not a timer. A lane's `awaiting` is already set when a cycle
# starts and cleared when its curated prefix is OBSERVED in an incoming request
# (see _note_injected). That is exactly the question "has the last cycle
# landed yet?" -- an OBSERVATION, not a guess about how long compression takes.
# Do not fire again until it has.
#
# THE RATE LIMITS are Lupo's (2026-08-26): a minimum interval, and a cap per
# window. And so is the caveat that makes them two-mode -- a limiter that is
# correct in the steady state can be catastrophic in a panic:
#
#   "a model pulls in something huge, goes way over budget, and ferry freaks
#    out... ferry needs to do 5 or 6 max evictions to pull a model back under
#    target.. if a tuning parameter prevents that kind of reaction... that could
#    lead to a less than desirable outcome."
#
# So RECOVERY MODE suspends the rate limits while context is above trigger AND
# the last cycle actually moved it down. It never suspends the landing check:
# firing before the previous cycle lands is useless in every mode.
#
#   A limiter must prevent THRASHING and never prevent WORKING,
#   and "is it still coming down?" is what tells those apart.
#
# That is the same discriminator as the thrash detector: convergence, not rate.
# How long to wait for a cycle to be OBSERVED landing before assuming it never
# will. Without this the landing check deadlocks: `awaiting` is set when the
# compression thread starts and cleared only when a request is seen carrying the
# curated prefix — so a compression that FAILS, or a client that simply stops
# talking, pins it True forever and Ferry never curates again.
#
# Third time this exact shape has bitten in one day (thrash lockout 08:44Z,
# unreachable-target refusal 12:00Z, this). The pattern: a guard whose release
# condition depends on the very thing the guard prevents. Every such guard needs
# a second exit that does not.
LANDING_TIMEOUT = float(os.environ.get("ROLLING_CONTEXT_LANDING_TIMEOUT") or "90")
MIN_CYCLE_INTERVAL = float(os.environ.get("ROLLING_CONTEXT_MIN_INTERVAL") or "10")
MAX_CYCLES_PER_WINDOW = int(os.environ.get("ROLLING_CONTEXT_MAX_CYCLES") or "4")
CYCLE_WINDOW_SECONDS = float(os.environ.get("ROLLING_CONTEXT_CYCLE_WINDOW") or "300")

# TWO LANES (Crossing, 2026-12-26). One proxy serves a mind's main loop and its subagents. With one gate
# for all, a helper that used up the slots, waited for its landing or kept failing held back the mind's own
# curation, for up to 300 s a time and without a bound when there were several, and the mind could grow
# over its window meanwhile. A slot per conversation would be no bound at all on a shared machine. So:
#   the MAIN lane: main loops. It never waits for a helper;
#   the HELPER lane: all subagents together.
# Each has the whole gate for itself: one curation at a time, one landing awaited, the interval, the cap
# per window, the cooldown after a failure. So at most two curations run at once, and a main loop that
# thrashes is held by its own cap as ever. Two main sessions on one proxy share the main lane.
def _new_lane(name):
    return {
        "name": name,
        "awaiting": False,     # a curation of this lane has not been seen to land yet (or LANDING_TIMEOUT)
        "awaiting_since": 0.0,
        "last_cycle_at": 0.0,
        "recent": [],          # monotonic timestamps of recent cycle starts
        "last_trigger_ctx": None,
        "failed_at": 0.0,      # when its last curation failed (FAILURE_COOLDOWN), and how many did in a row
        "failures": 0,
        "overlay_at_plan": None, "landing_deferrals": 0,      # _tags_landing_deferred
        "lock": threading.Lock(), "reserved": None,           # who is about to start a curation (_reserve_lane)
    }


_hysteresis = _new_lane("main")
_helpers = _new_lane("helper")


def _lane(who):
    """The lane of a conversation (session, agent)."""
    return _helpers if who and who[1] else _hysteresis


def _lane_of(entry):
    """The lane a store entry's curation runs in."""
    return _helpers if entry.get("lane") == "helper" else _hysteresis


# A LANE IS RESERVED BY WHOEVER IS ABOUT TO START (2026-12-27). "Is one running?" and "start one" were two steps with
# the whole plan between them: two requests of a lane answered at the same moment both passed the first and both
# started. Now the check and the reservation are one step, under the lane's own lock; the lock is held for the
# check alone, and the main lane's is never waited for by, nor waits for, a helper's.
#
# A reservation that stays would stop a mind's curation for good, so it cannot:
#   - it is the request thread's own, and do_POST gives back whatever that thread still holds, however it ends;
#   - once the curation runs it is the entry's live thread that fills the lane, and the reservation is given back;
#   - one whose thread is dead, or that is older than RESERVED_FOR, counts for nothing. Neither should ever happen:
#     it is taken away with an error line and an error row.
RESERVED_FOR = 120.0           # seconds; a plan takes milliseconds


class LaneLost(Exception):
    """The reservation was taken away meanwhile (RESERVED_FOR): somebody else may be starting one."""


def _lane_busy(lane):
    """Is a curation of this lane running, or about to start? Caller holds the lane's lock."""
    if store.any_alive(lane["name"]):
        return True
    held = lane["reserved"]
    if held is None:
        return False
    age = time.monotonic() - held["at"]
    if held["by"].is_alive() and age < RESERVED_FOR:
        return True
    lane["reserved"] = None
    why = (f"the {lane['name']} lane was still reserved after {age:.0f} s "
           f"({held['what']}; its request {'still runs' if held['by'].is_alive() else 'is gone'}): taken away, curation goes on")
    log.error(f"[FERRY] {why}")
    if _metrics:
        _metrics.row("error", note=f"lane reservation: {why}")
    return False


def _reserve_lane(lane, what):
    """Caller holds the lane's lock and has seen that it is not busy."""
    lane["reserved"] = {"by": threading.current_thread(), "at": time.monotonic(), "what": what, "entry": None}


def _reserve_if_free(lane, what):
    """-> True when the lane is this thread's now."""
    with lane["lock"]:
        if _lane_busy(lane):
            return False
        _reserve_lane(lane, what)
        return True


def _reserved_entry(lane, entry):
    """The store entry the reservation is for: what _start_failed takes back."""
    held = lane["reserved"]
    if held is not None and held["by"] is threading.current_thread():
        held["entry"] = entry
    return entry


def _still_reserved(lane):
    held = lane["reserved"]
    if held is None or held["by"] is not threading.current_thread():
        raise LaneLost(f"the {lane['name']} lane is no longer reserved for this request: it starts no curation")


def _release_lanes():
    """Whatever this thread holds. An entry it was for and that never began goes with it: nothing else would
    ever take it out of the store. Never raises."""
    me = threading.current_thread()
    for lane in (_hysteresis, _helpers):
        if (lane["reserved"] or {}).get("by") is not me:
            continue
        with lane["lock"]:
            held = lane["reserved"]
            if (held or {}).get("by") is not me:
                continue
            lane["reserved"] = None
        entry = held["entry"]
        if entry is not None and entry["thread"] is None and entry["prefix"] is None and entry["pending"] is None:
            try:
                store.remove(entry)
            except Exception as e:
                log.error(f"[FERRY] an empty store entry stays: {upstream_errors.safe(e)}")


def _start_failed(e):
    """A fault between the reservation and the running curation, in a request that has its answer already.
    -> True: it was that. What had been set up is taken back, so that the next request can start one. No cooldown:
    nothing was archived or sent. Counted like any other failure: two in a row are the alarm. Never raises."""
    if isinstance(e, LaneLost):
        log.error(f"[FERRY] {e}")
        return True
    me = threading.current_thread()
    lane = next((x for x in (_hysteresis, _helpers) if (x["reserved"] or {}).get("by") is me and x["reserved"]["what"] != EMERGENCY), None)
    if lane is None:
        return False
    try:
        held, why = lane["reserved"], f"curation not started: {upstream_errors.safe(e)}"
        log.error(f"[FERRY] {why}\n{upstream_errors.trace(e)}")
        entry = held["entry"]
        if entry is not None:
            entry["thread"] = None
            store.remove(entry)
            _forget_landing(entry)
            if held["what"] == ORDINARY:
                lane["awaiting"] = False         # (it was free when this one was let through)
        if held["what"] == RECURATION and _tagger is not None:
            _tagger.recurate_failed(False, f"the forced re-curation could not be started: {type(e).__name__}")
        if _metrics:
            _metrics.row("error", note=why)
        _curation_failed(lane, e)
    except Exception as again:
        log.error(f"[FERRY] a curation that could not be started was not wholly taken back: {upstream_errors.safe(again)}")
    finally:
        _release_lanes()
    return True


ORDINARY, EMERGENCY, RECURATION = "a curation", "the emergency curation after a 400", "a forced re-curation"


def _hysteresis_gate(total_input, now, log, lane=_hysteresis):
    """Return (allowed: bool, reason: str). Pure decision, no side effects."""
    prev_ctx = lane["last_trigger_ctx"]
    falling = prev_ctx is not None and total_input < prev_ctx
    recovery = falling and total_input > TRIGGER_TOKENS

    # 1. THE LANDING CHECK — never suspended by recovery, but it MUST time out.
    if lane["awaiting"]:
        waited = now - lane["awaiting_since"]
        if waited < LANDING_TIMEOUT:
            return False, (f"previous cycle has not landed yet ({waited:.0f}s; "
                           f"no request has carried its curated prefix); firing "
                           f"now would evict a handful of turns for nothing")
        # Never observed. The compression may have failed, or the client may
        # simply not echo the prefix. Proceed rather than stall forever.
        lane["awaiting"] = False
        return True, (f"previous cycle never observed landing after "
                      f"{waited:.0f}s — proceeding rather than stalling")

    # 2/3. RATE LIMITS — suspended in recovery.
    if recovery:
        # prev_ctx cannot be None here (recovery requires `falling`, which
        # requires it) -- but that is an IMPLICIT coupling, and mutation testing
        # broke it in one edit: dropping `falling` from the recovery condition
        # crashed this line with TypeError on None.__format__. A diagnostic that
        # can crash the request path is not a diagnostic. Format defensively.
        _was = f"{prev_ctx:,}" if prev_ctx is not None else "?"
        return True, (f"recovery mode: {_was} -> {total_input:,} and still "
                      f"above trigger")

    since = now - lane["last_cycle_at"]
    if lane["last_cycle_at"] and since < MIN_CYCLE_INTERVAL:
        return False, (f"only {since:.1f}s since the last cycle "
                       f"(minimum {MIN_CYCLE_INTERVAL:.0f}s)")

    recent = [t for t in lane["recent"] if now - t < CYCLE_WINDOW_SECONDS]
    lane["recent"] = recent
    if len(recent) >= MAX_CYCLES_PER_WINDOW:
        return False, (f"{len(recent)} cycles in the last "
                       f"{CYCLE_WINDOW_SECONDS:.0f}s (max {MAX_CYCLES_PER_WINDOW}) "
                       f"and context is not falling")
    return True, "ok"


def _hysteresis_note_cycle(total_input, now, lane=_hysteresis):
    lane["awaiting_since"] = now
    lane["last_cycle_at"] = now
    lane["recent"].append(now)
    lane["last_trigger_ctx"] = total_input


THRASH_TOLERANCE = float(os.environ.get("ROLLING_CONTEXT_THRASH_TOLERANCE") or "1.25")
THRASH_STRIKES = int(os.environ.get("ROLLING_CONTEXT_THRASH_STRIKES") or "3")


# ---------------------------------------------------------------------------
# THE OBSERVED FLOOR. The smallest real context this proxy has ever seen is a
# hard upper bound on the unevictable scaffolding, because
#     context = floor + messages,  messages >= 0.
# That is a MEASUREMENT. The alternative in use until 2026-08-28 was
# `real_token_count - chars/4`, an estimate that ran high and produced
# "TARGET UNREACHABLE: ...~104,780..." on a proxy that then landed at 97,486.
# One integer, and it makes that contradiction impossible.
# OFF BY DEFAULT. The bound is sound arithmetic (floor <= smallest observed
# context) fed by an unsound observation set. Until the interleaved-request
# problem is solved AND tested under live agentic load, the old behaviour --
# an over-high estimate that produces a WARNING -- is strictly safer than a
# too-low bound that SILENTLY STOPS EVICTION. A wrong number a human can see
# beats a correct-looking number that disables the system.
#
# Set ROLLING_CONTEXT_OBSERVED_FLOOR=1 to re-enable, deliberately, under
# supervision.
OBSERVED_FLOOR_ON = (os.environ.get("ROLLING_CONTEXT_OBSERVED_FLOOR") or "0") == "1"

_observed = {"floor": None}


def _note_observed_floor(real_token_count):
    """Record a real context measurement. Ignores junk rather than trusting it."""
    if not isinstance(real_token_count, int) or real_token_count <= 0:
        return
    cur = _observed["floor"]
    if cur is None or real_token_count < cur:
        _observed["floor"] = real_token_count


def _note_gate(reason, total_input, model=None, window=None):
    """Record a curation that was WANTED and DECLINED.

    One helper, three call sites, so the contract of a gate row is stated in
    exactly one place. Written as a helper rather than inline specifically so
    it can be mutation-tested: the first version of this lived inline at each
    site, and a mutation that made a gate row claim `tokens_evicted=0`
    SURVIVED a green suite, because the test was asserting against rows the
    test itself had written. A fixture I invented cannot test a path I wrote.

    A gate row carries the context it saw and WHY. It must never carry a
    cycle number or tokens_evicted: blank is not zero, and a 0 in
    tokens_evicted is a curation that RAN and moved nothing -- the 12.1M
    token failure -- which is a different and far worse event than one that
    correctly declined to run.
    """
    if not _metrics:
        return
    _metrics.row("gate", context_tokens=total_input or None,
                 model=model, window=window, note=reason)


def _params_note():
    """Every tuning knob this proxy is actually running with, as 'k=v, k=v'.

    Written into the proxy_start row so the visualizer draws the watermark
    lines from the values the PROXY used, not from defaults typed into a
    page. A trigger line at 100k over a run started at 150k is not a cosmetic
    error -- it is a graph that says "converging" about a run that wasn't.

    Read at call time, never cached: the tests rebind these constants, and a
    note computed at import would describe a proxy that never ran.
    """
    from compressor import MIN_KEEP_RATIO
    return (f"mode=ferry, trigger={TRIGGER_TOKENS}, target={TARGET_TOKENS}, "
            f"min_keep={MIN_KEEP_RATIO}, "
            f"landing_timeout={LANDING_TIMEOUT}, "
            f"min_interval={MIN_CYCLE_INTERVAL}, "
            f"max_cycles={MAX_CYCLES_PER_WINDOW}, "
            f"cycle_window={CYCLE_WINDOW_SECONDS}, "
            f"thrash_tolerance={THRASH_TOLERANCE}, "
            f"thrash_strikes={THRASH_STRIKES}, "
            f"port={LISTEN_PORT}, "
            # Design §9: the proxy_start row says what the tags layer is doing;
            # set-points change only at restart, so this IS the row per change.
            f"tags={_tags['state']}")

# EVERY CONVERSATION FOR ITSELF (adversarial review, 2026-12-26). One proxy serves a main loop, its
# subagents, forks. With ONE watched curation and ONE strike count, two of them that take turns
# replaced each other's watch before it was judged (400 curations, no strike), a healthy one wiped
# the strikes of one that thrashes, and one that thrashes locked the others out: a helper could stop
# the curation of the mind itself. So the watch, the strikes and the lockout belong to a conversation:
# (session, agent). The hysteresis gate is common to a lane: main loops, and all helpers (_new_lane).
def _record(who):
    return {
        "who": who,
        "seen": time.monotonic(),
        "head": None, "count": 0,   # the first message and the length of its history at its last curation
        "watch": None,         # the curation whose landing is judged next (_watch_landing)
        "unused": [],          # its last curations that it did not use, in a row (_note_raw)
        "strikes": 0,          # consecutive landings that missed target
        "locked_out": False,   # stop curating it: it is provably not converging
        "last_landing": None,
        "floor_at_lockout": None,
        "raw_at_lockout": None,   # the whole request that landing was measured on: what exit 2 compares with
        "lockout_note": None,  # why, for /health -> ferry-canary (ship item S7)
    }


# The record of "no conversation" (who = None): only calls that name none use it, never a request.
_convergence = _record(None)
_conversations = collections.OrderedDict()   # (session, agent) -> its record; only of those that were curated
CONVERSATIONS_MAX = 64         # the one not seen for longest goes first
CONVERSATION_GONE = 3600.0     # seconds unseen: its alarm and its lockout are no longer reported (the record stays)
_judging = threading.RLock()   # two requests answered at the same moment: one judges, the other finds it judged


def _one_at_a_time(f):
    @functools.wraps(f)
    def held(*a, **kw):
        with _judging:
            return f(*a, **kw)
    return held


def _conv(who, make=False):
    """The record of a conversation, or None."""
    if who is None:
        return _convergence
    if make and who not in _conversations:
        _conversations[who] = _record(who)
        while len(_conversations) > CONVERSATIONS_MAX:
            _conversations.popitem(last=False)
    return _conversations.get(who)


@_one_at_a_time
def _watch_landing(entry, msg_hashes, who, count=None):
    """A curation started (or F13 made one): its landing is the next thing to judge in this
    conversation. Remembered: the store entry it produces, how many messages the client's history
    had, and its first message. `count` (_count_of): what the provider counted for the request that
    started it, or None. -> the watch.

    `awaiting` and `watch` are two things. `awaiting` only holds the lane's NEXT curation back and keeps
    its own exits (any injected request of the lane, a discard, LANDING_TIMEOUT). `watch` never holds anything back,
    so one that is never answered stops nothing: the conversation's next curation replaces it."""
    _lane(who)["awaiting"] = True
    r = _conv(who, True)
    r.update(head=msg_hashes[0] if msg_hashes else None, count=len(msg_hashes), seen=time.monotonic())
    if who is not None:
        _conversations.move_to_end(who)
    r["watch"] = {"entry": entry, "count": r["count"], "who": who, "head": r["head"],
                  "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "missed": False,
                  "tail": msg_hashes[-1] if msg_hashes else None,
                  "counts": {"start": _count_kept(count, count["wire"]) if count else None, "last": None, "closed": None,
                             "off": "" if count else "no-count-at-the-start"},
                  "overlay_at_plan": None, "landing_deferrals": 0}
    return r["watch"]


def _watch_of(who, entry=None):
    """The watched curation that produced `entry` (another conversation can carry its prefix: a
    fork), else the one of `who`."""
    if entry is not None:
        for r in (_convergence, *list(_conversations.values())):
            if r["watch"] is not None and r["watch"]["entry"] is entry:
                return r["watch"]
    return (_conv(who) or {}).get("watch")


def _same_history(w, who, msg_hashes):
    """The conversation the watched curation was made for, no shorter than it was then. Not a
    subagent, a fork, another session, a /compact (another first message) or a rewind."""
    return who == w["who"] and len(msg_hashes) >= w["count"] and msg_hashes[:1] == [w["head"]]


@_one_at_a_time
def _forget_landing(entry):
    """`entry` will never land, for a reason that says nothing about convergence (it failed, or the
    tags layer discarded it or removed it; each says so itself): there is nothing to judge."""
    for r in (_convergence, *list(_conversations.values())):
        if r["watch"] is not None and r["watch"]["entry"] is entry:
            r["watch"] = None


def _landing_over(who=None):
    """-> (the curation watched for `who`, True when it is finished: promoted, or it found nothing to
    evict). Read BEFORE the request is matched: a request matched earlier could not carry its prefix."""
    w = _watch_of(who)
    return w, bool(w and (w["entry"].get("prefix") is not None or w["entry"].get("nothing")))


@_one_at_a_time
def _conversation_seen(who=None, msg_hashes=(), loop=False):
    """At every request (and /health, without one): this conversation is alive; what is over ends.
    `loop`: the request is the conversation's own loop, not a side call that shares its session.
    A loop that starts with another first message and a shorter history than at its last curation is a
    new conversation (a /compact): what its curations did before says nothing about it. Its strikes
    stay: system, tools and files are the same. The curation-not-landing alarm also ends when its
    conversation has not been seen for an hour, or its record is gone."""
    now, r = time.monotonic(), None if who is None else _conv(who)
    back = new = False
    if r is not None:
        back = r["locked_out"] and now - r["seen"] >= CONVERSATION_GONE
        new = bool(loop and msg_hashes and msg_hashes[0] != r["head"] and len(msg_hashes) < r["count"])
        r["seen"] = now
        _conversations.move_to_end(who)
        if new:
            r.update(watch=None, unused=[], count=0)
    if _standing is not None and _standing_who is not None:
        s = _conv(_standing_who)
        if s is None or now - s["seen"] >= CONVERSATION_GONE or (new and who == _standing_who):
            _clear_not_landing()
    _show_lockout(back)


# An image has no characters. Its tokens are width x height / 750 and an image is scaled down to about
# 1,600 at most (Anthropic's documented rule; not measured here): 1,500 for a screenshot.
IMAGE_TOKENS = 1500
BYTES_PER_TOKEN_MIN = 2.5      # the densest text assumed (the emergency estimate's number); in UTF-8 bytes, so
#                                that a script with a token per character is not cut short


def _late_parts(messages):
    """-> (UTF-8 bytes of what compressor._count_chars counts, images)."""
    size = images = 0
    for m in messages:
        c = m.get("content", "")
        for b in [{"type": "text", "text": c}] if isinstance(c, str) else c if isinstance(c, list) else ():
            if not isinstance(b, dict):
                continue
            kind, inner = b.get("type"), b.get("content")
            texts = ([b.get("text")] if kind == "text" else [json.dumps(b.get("input", {}))] if kind == "tool_use"
                     else [inner] if kind == "tool_result" and isinstance(inner, str)
                     else [x.get("text") for x in inner if isinstance(x, dict)] if kind == "tool_result" and isinstance(inner, list)
                     else [])
            size += sum(len(t.encode("utf-8", "surrogatepass")) for t in texts if isinstance(t, str))
            images += (kind == "image") + (sum(isinstance(x, dict) and x.get("type") == "image" for x in inner)
                                           if kind == "tool_result" and isinstance(inner, list) else 0)
    return size, images


def _late_tokens(total_input, messages, count, payload, plan_wire):
    """Tokens of the messages that joined the history after its first `count` (the curation could
    not evict them), by THIS request's own tokens per character: system and tools count in the
    size, and only messages that are on the wire are subtracted. `plan_wire`: that wire before the
    carry put the instruction files on it (it copies the message it puts them in). The carried
    files, like system and tools, and the pages the tags layer pins are what NO curation evicts:
    they count in the size and stay in the landing. A mind whose frame and pins are over the
    target is not converging, and this is how that is seen. A history no longer than `count` (a
    rewind) has none.

    What has no characters makes the text look dense, and `late` too large: a real thrash took 22 to
    34 curations to be seen (review, 2026-12-26). So images count at IMAGE_TOKENS each, on both
    sides, and never bring the rate below chars/4; and text is never denser than
    BYTES_PER_TOKEN_MIN.

    KNOWN LIMIT: thinking has no fair estimate (its text is often empty beside a signature) and is
    not taken off: it stays in the landing. So the provider's own counts come first (_late), and this
    is for what they do not cover: the last turn, and all of it where there is no count."""
    on = {id(m) for m in plan_wire}
    new = [m for m in messages[count:] if id(m) in on]
    wire = payload.get("messages") or []
    system, tools, _n = scaffolding_chars(payload)
    size = compressor._count_chars(wire) + system + tools
    if not size or not new:
        return 0
    rate, images = total_input / size, _late_parts(wire)[1]
    if images:
        rate = max(min(rate, 0.25), (total_input - IMAGE_TOKENS * images) / size)
    text, late_images = _late_parts(new)
    late = min(compressor._count_chars(new) * rate, text / BYTES_PER_TOKEN_MIN) + IMAGE_TOKENS * late_images
    return min(total_input, round(late))


# WHAT ARRIVED DURING A CURATION, BY THE PROVIDER'S OWN COUNTS (Crossing's coordinator, 2026-12-27). Characters say
# nothing of thinking and little of images: near the ceiling 62 of 100 good landings got a strike for the
# thinking of the turns that arrived meanwhile. But the provider counts every request. While the curation runs the
# conversation goes on with the prefix it had, so between the request that started it and the last one before the
# landing nothing grows but the messages that arrived: the difference of the two counts IS them. What comes after that
# last one (the reply to it and the next turn) is estimated as before.
#
# A count that is too large would hide a thrash, so it is used only while everything else on the wire stood still:
# the same model, tools, system prompt, carried files, and the same older messages (a pin that comes or goes, a page
# hidden or back); the history goes on from the same message; no count is smaller than the one before it. Anything
# else, and the estimate stands, and the row says which it was: `late_from=count` or `late_from=estimate(<why>)`.
SAME_WIRE_CHARS = 400          # how much the rest of the wire may differ and still be the same: ~100 tokens


def _count_of(total, model, payload, plan_wire, placed):
    """A request's size as the provider counted it, and what it was counted on."""
    system, tools, n = scaffolding_chars(payload)
    return {"total": total, "model": model, "tools": n, "frame": system + tools + placed, "wire": plan_wire}


def _count_kept(count, base):
    """The numbers of it that a watch keeps; `base`: its messages without those that arrived. No text, no messages."""
    return dict({k: count[k] for k in ("total", "model", "tools", "frame")}, base=(len(base), compressor._count_chars(base)))


def _counted_alike(a, b):
    """-> why two counts cannot be compared, or ""."""
    return ("model" if a["model"] != b["model"] else "tools" if a["tools"] != b["tools"]
            else "frame" if abs(a["frame"] - b["frame"]) > SAME_WIRE_CHARS else "")


def _is_prompt(m):
    """A user turn that is no answer to a tool: with it the turns before it are finished."""
    c = m.get("content")
    return m.get("role") == "user" and not (isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c))


def _has_thinking(messages):
    return any(isinstance(b, dict) and b.get("type") in ("thinking", "redacted_thinking")
               for m in messages if isinstance(m.get("content"), list) for b in m["content"])


@_one_at_a_time
def _note_count(who, count, messages, msg_hashes, entry):
    """An answered turn of a conversation's own loop, with `entry`'s prefix or none: while a curation is awaited, remember
    what the provider counted. `count`: _count_of, or None when the provider did not say (it is passed over)."""
    w = (_conv(who) or {}).get("watch")
    if w is None or count is None or w["counts"]["off"] or entry is w["entry"]:
        return
    c, n = w["counts"], w["count"]
    if len(messages) < n or not n or msg_hashes[n - 1] != w["tail"] or msg_hashes[0] != w["head"]:
        c["off"] = "history"
        return
    arrived = {id(m) for m in messages[n:]}
    now = _count_kept(count, [m for m in count["wire"] if id(m) not in arrived])
    (was_n, was_chars), (is_n, is_chars) = c["start"]["base"], now["base"]
    c["off"] = (_counted_alike(c["start"], now) or ("wire" if was_n != is_n or abs(was_chars - is_chars) > SAME_WIRE_CHARS else "")
                or ("smaller" if now["total"] < (c["last"] or c["start"])["total"] else ""))
    if not c["off"]:
        c["last"] = {"n": len(messages), "total": now["total"], "hash": msg_hashes[-1]}
        if _is_prompt(messages[-1]):
            c["closed"] = c["last"]


def _late(w, total_input, messages, msg_hashes, payload, plan_wire, count):
    """-> (tokens of the messages that arrived after the watched curation started, where the number is from)."""
    n, c = w["count"], w["counts"]
    if len(messages) <= n:
        return 0, "none"
    estimate = _late_tokens(total_input, messages, n, payload, plan_wire)
    last, why = c["last"], c["off"]
    # Some models drop the thinking of a finished turn. If it was counted while its turn was open (a tool was
    # answered) and the turn is finished since, it may be gone from the landing: go by the last count that began a turn.
    if last and _has_thinking(messages[n:last["n"]]) and any(_is_prompt(m) for m in messages[last["n"]:]):
        last = c["closed"]
    if not why and count is None:
        why = "no-count-at-the-landing"
    if not why and last is None:
        why = "no-count-between"
    why = why or _counted_alike(c["start"], _count_kept(count, ()))
    if not why:
        arrived, on = messages[n:last["n"]], {id(m) for m in plan_wire}
        grown = last["total"] - c["start"]["total"]
        rest = _late_tokens(total_input, messages, last["n"], payload, plan_wire)
        if len(messages) < last["n"] or msg_hashes[last["n"] - 1] != last["hash"]:
            why = "history"
        elif any(id(m) not in on for m in arrived):
            why = "wire"                   # counted then, and not on this wire: hidden since
        elif not _has_thinking(arrived) and grown > 2 * (estimate - rest) + 2000:
            why = "too-large"              # no text and no image can weigh that
        else:
            return min(total_input, grown + rest), "count"
    return estimate, f"estimate({why})"


@_one_at_a_time
def _note_injected(total_input, entry, seen, messages, msg_hashes, who, payload, turn,
                   tdec, log, metrics, model=None, window=None, plan_wire=None, count=None):
    """A request went out with `entry`'s prefix. Releases the gate as ever; judges the watched
    curation only when this request is evidence about it. -> marks for its metrics row.
    `seen`: _landing_over() as it was before this request was matched. `turn`: a turn of the
    conversation's own loop the upstream answered. A count_tokens probe or a 429 has no landing to
    read; a side call with the whole history goes out without the tools, so it reads too small: a
    landing over the ceiling passed for a good one, and its strikes were gone. `plan_wire`:
    _late_tokens; None: nothing was carried. `count`: _count_of this request, or None."""
    lane = _lane(who)
    if lane["awaiting"] and not _tags_landing_deferred(tdec, total_input, lane=lane):
        lane["awaiting"] = False
    if turn:
        _prefix_used(who)
    w = _watch_of(who, entry)
    if w is None or not turn:
        return []
    # Finished, and this same history, no shorter than it was, still goes out with an OLDER prefix.
    unused = (entry is not w["entry"] and seen[0] is w and seen[1] and not entry.get("recurate")
              and _same_history(w, who, msg_hashes))
    if entry is not w["entry"] and not unused:
        return []                 # it ran while this request was sent, or this is another conversation
    if _tags_landing_deferred(tdec, total_input, model, w):
        return []
    late, source = _late(w, total_input, messages, msg_hashes, payload,
                         payload.get("messages") or [] if plan_wire is None else plan_wire, count)
    # The verdict is about the conversation the curation was made for, whoever carries its prefix.
    return _thrash_note_landing(total_input, log, metrics, model=model, window=window, late=late, unused=unused,
                                who=w["who"], source=source)


# CURATIONS THAT NEVER LAND (Crossing, 2026-12-25). When no stored prefix fits a history at all it goes
# out raw and is curated again and again. That is no strike (a lockout would stop the very curation
# that might still land) but an ALARM: two curations in a row that their own conversation did not
# use. A curation counts once, on evidence: it was promoted, and a later answered turn of the SAME
# conversation (session and agent), no shorter than its history was then, went out raw. The first
# message may be another one: a history whose first message changes with every request is one of the
# cases this is for (a /compact is shorter, and _conversation_seen ends the count). No such turn (the
# mind went quiet, the session ended, only subagents since) is no evidence. Nor is a curation that
# failed, that the tags layer discarded or removed (_forget_landing), or whose prefix was held back
# for a private page.
NOT_LANDING = "curation-not-landing"


@_one_at_a_time
def _note_raw(seen, who, msg_hashes, total_input, turn, why):
    """A request went out with no prefix although Ferry is on and looked for one."""
    r = _conv(who)
    w = (r or {}).get("watch")
    if (not turn or w is None or seen[0] is not w or not seen[1] or w["missed"]
            or w["entry"].get("prefix") is None or len(msg_hashes) < w["count"]):
        return
    w["missed"] = True
    e = w["entry"]
    if why == "no match" and w["head"] in e.get("_refused_for", ()):
        why = "match refused: too short or too repetitive to identify"
    elif why == "no match" and not any(x is e for x in store.compressions):
        why = "evicted from the store"
    elif why == "no match" and msg_hashes[0] != w["head"]:
        why = "no match: the first message of the history is another one"
    r["unused"] = (r["unused"] + [f"started {w['at']} on {w['count']} messages, replaces "
                                  f"{len(e.get('original_hashes') or [])}: {why}"])[-2:]
    log.warning(f"[FERRY] a finished curation is not used by its own conversation: {r['unused'][-1]}")
    if len(r["unused"]) == 2:
        _raise_not_landing(who=who, session=who[0][:8], agent=who[1][:8], messages=len(msg_hashes), tokens=total_input,
                           curation_1=r["unused"][0], curation_2=r["unused"][1])


@_one_at_a_time
def _prefix_used(who):
    """An answered turn carried a prefix: that conversation's count is over; the alarm is too, if it
    is that conversation or any main one (a subagent's own prefix says nothing about its parent)."""
    r = _conv(who)
    if r is not None:
        r["unused"] = []
    if _standing is not None and (not who[1] or (_standing["session"], _standing["agent"]) == (who[0][:8], who[1][:8])):
        _clear_not_landing()


# WHOSE LOCKOUT IS REPORTED. /health `curation_locked_out` (ferry-canary fails on it) is about a main
# loop: a helper that thrashes is locked out alone and the mind goes on being curated, so it is an
# alarm and a warning, not a failure. A conversation not seen for an hour is no longer reported; its
# record keeps the lockout, and the report comes back with it.
NOT_CONVERGING = "NOT CONVERGING -- curation disabled (thrash lockout)"


def _locked_conversations():
    """Those locked out and still alive, main loops first."""
    now = time.monotonic()
    live = [r for r in (_convergence, *list(_conversations.values()))
            if r["locked_out"] and (r["who"] is None or now - r["seen"] < CONVERSATION_GONE)]
    return sorted(live, key=lambda r: bool(r["who"] and r["who"][1]))


def _lockout_detail(r):
    who = {"session": r["who"][0][:8], "agent": r["who"][1][:8]} if r["who"] else {}
    return dict(kind="thrash", floor=r["floor_at_lockout"], target=TARGET_TOKENS, **who)


def _show_lockout(take=False):
    """The alarm says what is locked out now. `take`: also from another alarm (a lockout that is new,
    or whose conversation is back)."""
    locked, a = _locked_conversations(), _alarm_of("thrash")
    if not locked:
        if a is not None:
            _clear_alarm(a)
        return
    d = _lockout_detail(locked[0])
    if take or a is None or any(a.get(k) != v for k, v in d.items()):
        _raise_alarm(NOT_CONVERGING, **d)


@_one_at_a_time
def _thrash_note_landing(total_input, log, metrics, model=None, window=None, late=0, unused=False, who=None,
                         source="estimate"):
    """Judge the watched curation by the request that carries its prefix.

    That request's token count IS the landing point of the curation that produced it -- the one
    number that says whether the cycle accomplished anything -- once `late` is taken off: the
    tokens of messages that arrived after it started, which it never saw (T27, 2026-12-25: a 12k
    turn during a curation made 89k read as 101,914, the third strike). Everything else (turns
    evicted, bytes archived) can look healthy while the resident set does not move.
    `who`: whose curation it was; its strikes, its lockout. `source`: where `late` is from (_late).
    `unused`: the curation is over and the history still goes out with an older prefix. That can
    only be a strike, never a good landing. -> marks for the request's metrics row, whose
    context_tokens is the whole size.
    """
    r = _conv(who)
    if r is None or r["watch"] is None:
        return []
    name = "" if who is None else f" [session {who[0][:8]}{' agent ' + who[1][:8] if who[1] else ''}]"
    net = max(0, total_input - late)
    ceiling = TARGET_TOKENS * THRASH_TOLERANCE
    if unused and net <= ceiling:
        return []
    r["watch"] = None
    r["last_landing"] = net
    size = f"{net:,} (request {total_input:,}, ~{late:,} of it arrived after the curation started, by {source}){name}"
    marks = ["landing=unused" if unused else f"landing={net}", f"late={late}", f"late_from={source}"]
    if net <= ceiling:
        log.info(f"[FERRY] landing: {size}, target {TARGET_TOKENS:,} (ceiling {ceiling:,.0f})")
        if r["strikes"]:
            log.info(f"[FERRY] convergence restored: landed at {net:,} "
                     f"(target {TARGET_TOKENS:,}) -- strike count reset")
        r["strikes"] = 0
        return marks
    r["strikes"] += 1
    log.warning(
        ("[FERRY] the last curation is not in use on this history, still at " if unused else
         "[FERRY] curation landed at ")
        + f"{size}, target {TARGET_TOKENS:,} "
        f"(ceiling {ceiling:,.0f}) -- strike {r['strikes']}/{THRASH_STRIKES}")
    if r["strikes"] >= THRASH_STRIKES and not r["locked_out"]:
        # Announce ONCE, on the transition. A warning that repeats every cycle
        # is a warning people learn to scroll past -- and this one has to still
        # be findable in a log six hours later.
        r["locked_out"] = True
        r["floor_at_lockout"] = net
        r["raw_at_lockout"] = total_input
        r["lockout_note"] = (
            f"{THRASH_STRIKES} cycles landed above {ceiling:,.0f}; "
            f"floor >= {net:,}; target={TARGET_TOKENS}")
        # ERROR, not WARNING (S7): from here the mind is on native compaction
        # with nothing curating it. /health reports it too, so ferry-canary
        # exits non-zero -- a log line alone is a failure with no audience.
        log.error(
            f"[FERRY] *** NOT CONVERGING -- CURATION DISABLED ***{name} {THRASH_STRIKES} "
            f"consecutive cycles failed to reach target. The unevictable floor is "
            f"at least {net:,} tokens (system prompt + tool definitions, which are not "
            f"conversation turns{', and the instruction files Ferry carries on every request' if _carry_state['enabled'] else ''}). "
            f"Raise ROLLING_CONTEXT_TARGET above that floor and restart. "
            f"Serving requests untouched until then -- a Ferry that declines to "
            f"curate costs nothing; one that curates uselessly bills by the token "
            f"AND invalidates prompt caching on every cycle.")
        # And where a human looks without reading logs (Hark, 2026-12-13):
        # status.json + /health + an alarm row. Kind "thrash" is NOT cleared by
        # the next successful turn (a locked-out proxy still serves fine); only
        # the lockout ending clears it.
        _show_lockout(take=True)
        if metrics:
            metrics.row("error", model=model, window=window,
                        note=f"thrash lockout{name}: {THRASH_STRIKES} cycles landed above "
                             f"{ceiling:,.0f}; floor >= {net:,}; "
                             f"target={TARGET_TOKENS}")
    return marks


def _tags_landing_deferred(tdec, total_input, model=None, watch=None, lane=_hysteresis):
    """H6 (ferry-tags §4): a landing measured on a request whose overlay changed by more
    than tags.thrash_overlay_tolerance since the plan is NOT judged (a gate row says so;
    `awaiting` stays set); after 3 deferrals it is judged on the measured number. Runs
    under the kill switch and `disabled` too (then the overlay is 0): the switch must
    never falsify the thrash state. Tags off (no module) -> never deferred.
    `watch`: the judgement (it writes the rows). Without it: the hold of the lane's gate, counted apart."""
    st = lane if watch is None else watch
    if _tagger is None or st.get("overlay_at_plan") is None:
        return False
    now = _tagger.overlay_est(tdec) if tdec is not None and tdec.live else 0
    delta = now - st["overlay_at_plan"]
    if abs(delta) <= _tagger.overlay_tolerance:
        st["overlay_at_plan"] = None
        return False
    n = st.get("landing_deferrals", 0)
    if n >= 3:
        if watch is not None:
            _note_gate(f"landing judged after {n} deferrals on the measured number "
                       f"(overlay changed {delta:+,} est)", total_input, model=model, window=_window)
        st["overlay_at_plan"] = None
        return False
    st["landing_deferrals"] = n + 1
    if watch is not None:
        _note_gate(f"landing deferred: overlay changed {delta:+,} est"
                   + ("" if tdec is not None and tdec.live else " (off path)"),
                   total_input, model=model, window=_window)
    return True


@_one_at_a_time
def _thrash_maybe_clear(total_input, log, withheld_est=0, who=None, loop=True):
    """End a lockout when the situation has genuinely changed.

    TWO exits, and the second one exists because the first DEADLOCKS.
    Observed live 2026-08-26 08:36Z: passenger locked out at a floor of 134,043
    against a target of 100,000. The only clear condition was "context below
    target" -- but the lockout disables curation, and only curation can lower
    the context. Locked forever, context climbing toward the model's hard limit,
    where it would have started rejecting every request at ~180k tokens.

    A safety mechanism whose failure mode is worse than the failure it prevents
    is not a safety mechanism. It was mine, it shipped six hours earlier, and it
    had a test suite that never asked whether the exit was reachable.

    Exit 1: context below target -- a genuinely fresh, small conversation. Only in the
            conversation's own loop (`loop`): a side call is always small and shares its
            session, and the next title Claude Code asked for ended the lockout.
            `withheld_est` (pages a ka-thunked set keeps off the wire, ferry-tags
            §4 H6) is counted back in: a wire made small by a withheld set is not
            a small conversation.
    Exit 2: context has grown well ABOVE the floor we locked out at, which means
            there is substantial NEW evictable material that did not exist when
            we gave up. Worth one more attempt. This makes the lockout a rate
            limiter rather than an absolute stop. Measured on the wire as is, the
            same number the floor was measured on; never blocked by a withheld
            set (review F1, 2026-12-19: blocking it reintroduced the deadlock).
    """
    r = _conv(who)            # its own lockout: another conversation's small context ends nothing
    if r is None or not r["locked_out"]:
        return
    if loop and total_input + max(0, int(withheld_est or 0)) < TARGET_TOKENS:
        log.info(f"[FERRY] context is {total_input:,}"
                 + (f" (+{int(withheld_est):,} withheld)" if withheld_est else "")
                 + f", below target {TARGET_TOKENS:,} -- clearing thrash lockout")
        r["locked_out"] = False
        _end_alarm("thrash")
        r["strikes"] = 0
        r["lockout_note"] = None
        return
    floor = r.get("floor_at_lockout")
    if floor is None:
        return
    floor = r.get("raw_at_lockout") or floor   # the wire as is, like total_input here
    retry_at = max(TRIGGER_TOKENS, floor + max(1, (TRIGGER_TOKENS - TARGET_TOKENS) // 2))
    if total_input >= retry_at:
        log.info(f"[FERRY] context {total_input:,} is well above the "
                 f"{floor:,} floor we locked out at -- there is new evictable "
                 f"material, retrying curation once")
        r["locked_out"] = False
        _end_alarm("thrash")
        r["strikes"] = 0
        r["lockout_note"] = None
# Empty = native mode compresses with the session's own model (prompt-cache
# hit); set to pin a specific summarizer model.
SUMMARIZER_MODEL = os.environ.get("ROLLING_CONTEXT_MODEL") or ""
# After a failed compression, wait this long before trying again — otherwise a
# failing summarizer (e.g. rate-limited) gets re-hammered on every request.
FAILURE_COOLDOWN = int(os.environ.get("ROLLING_CONTEXT_FAILURE_COOLDOWN") or "300")

ssl_ctx = ssl.create_default_context()
_parsed_upstream = urlparse(UPSTREAM_URL)
UPSTREAM_PATH = _parsed_upstream.path or ""


def _join_path(upstream_path: str, request_path: str) -> str:
    """Join upstream path with request path, handling edge cases."""
    if not upstream_path:
        return request_path
    if not request_path or request_path == "/":
        return upstream_path
    if upstream_path.endswith("/") and request_path.startswith("/"):
        return upstream_path[:-1] + request_path
    if not upstream_path.endswith("/") and not request_path.startswith("/"):
        return upstream_path + "/" + request_path
    return upstream_path + request_path


# The one path that carries a conversation turn. do_POST dispatches on the
# /v1/messages PREFIX (so sibling endpoints still get proxied correctly), but
# metrics must be stricter: /v1/messages/count_tokens is a probe, not a turn,
# and counting it would poison the context curve it shares a file with.
TURN_PATH = "/v1/messages"


def _is_turn_path(request_path: str) -> bool:
    """True only for the exact /v1/messages endpoint (query string and a
    trailing slash don't change what it is). Metrics-only: routing is
    unchanged."""
    path = urlparse(request_path or "").path.rstrip("/")
    return path == TURN_PATH


compressor = RollingCompressor(
    trigger_tokens=TRIGGER_TOKENS,
    target_tokens=TARGET_TOKENS,
    summarizer_model=SUMMARIZER_MODEL,
)


def _upstream_conn():
    """Create a connection to the upstream server."""
    if _parsed_upstream.scheme == "https":
        return http.client.HTTPSConnection(
            _parsed_upstream.hostname,
            _parsed_upstream.port or 443,
            context=ssl_ctx,
            timeout=600,
        )
    else:
        return http.client.HTTPConnection(
            _parsed_upstream.hostname,
            _parsed_upstream.port or 80,
            timeout=600,
        )


# ---------------------------------------------------------------------------
# Content-based matching
# ---------------------------------------------------------------------------

import re

# The normaliser and hash live in pagekey.py (stage 0 of ferry-tags, card U1)
# so Zara's Observatory can import the SAME functions and join a page to a
# transcript line byte for byte. These are the production functions under
# their old names, not copies: tests/test_pagekey.py asserts the identity.
from pagekey import (  # noqa: E402
    PAGE_KEY_VERSION,
    VOLATILE_TAGS_RE as _VOLATILE_TAGS_RE,
    strip_volatile_tags as _strip_volatile_tags,
    normalize_content as _normalize_content,
    hash_message as _hash_message,
    hash_messages as _hash_messages,
    legacy_hash_message as _legacy_hash_message,
    legacy_hashes as _legacy_hashes,
    v2_hashes as _v2_hashes,
    BLANK_HASHES,
)


# --- per-session toggle (issue #6) ------------------------------------------
# /rolling-context:off prints a marker; slash command output is inserted into
# the transcript inside <local-command-stdout>, so every later request in that
# conversation carries it. Reading the newest marker gives us per-session scope
# without tracking sessions — the same content recognition the proxy already
# runs on. Matching is confined to <local-command-stdout> blocks so that merely
# reading switch.py in a conversation (a tool result, not a command block)
# cannot toggle anything.

_STDOUT_BLOCK_RE = re.compile(
    r"<local-command-stdout>(.*?)</local-command-stdout>", re.DOTALL
)
_SESSION_MARKER_RE = re.compile(r"<<rolling-context:session-(off|on)>>")


def _iter_text(content):
    """Yield the plain-text pieces of a message without serializing it.

    Deliberately not json.dumps — this runs over the whole history on every
    request, and the marker only ever lives in text.
    """
    if isinstance(content, str):
        yield content
    elif isinstance(content, list):
        for block in content:
            if isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str):
                    yield text
                nested = block.get("content")
                if isinstance(nested, (str, list)):
                    yield from _iter_text(nested)


class SessionToggleStore:
    """Latches each session's toggle against its Claude Code session id.

    The marker only ever appears in the conversation that ran the command, but
    Claude Code sends X-Claude-Code-Session-Id on every request and a subagent
    inherits its parent's session id (subagents get their own transcript, not
    their own session). Latching the marker against that id is what makes
    /rolling-context:off reach the subagents a session spawns.

    It also outlives the marker: if a conversation is /compact'ed and the
    marker is summarized away, the latch still holds.

    Bounded and lossy on purpose. Overflowing or restarting the proxy forgets a
    session, which costs savings for one more request until the marker is seen
    again — never correctness.
    """

    def __init__(self, limit=512):
        self._lock = threading.Lock()
        self._state = OrderedDict()
        self._limit = limit

    def set(self, session_id: str, disabled: bool):
        if not session_id:
            return
        with self._lock:
            previous = self._state.get(session_id)
            self._state[session_id] = disabled
            self._state.move_to_end(session_id)
            while len(self._state) > self._limit:
                self._state.popitem(last=False)
            return previous != disabled

    def get(self, session_id: str):
        if not session_id:
            return None
        with self._lock:
            if session_id not in self._state:
                return None
            self._state.move_to_end(session_id)
            return self._state[session_id]

    def __len__(self):
        return len(self._state)


session_toggles = SessionToggleStore()
_off_for = OrderedDict()       # session id -> why Ferry (and so its tags) was off at its last request: /health, ferry_tag.py


def _keep_off_for():
    """<data dir>/off-for.json (0600): a proxy started anew does not know which conversations are switched off until each of them
    speaks, and ferry_tag.py would tell one of them that all is well. Only what is SAID of it: the switch itself is read from the
    conversation. Never raises."""
    if not _ferry_curation:
        return
    path = os.path.join(_ferry_data, "off-for.json")
    try:
        fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(dict(_off_for.copy()), f)
        os.replace(path + ".tmp", path)
    except Exception as e:
        log.error(f"[FERRY] could not write off-for.json: {type(e).__name__}: {e}")


def _load_off_for():
    try:
        with open(os.path.join(_ferry_data, "off-for.json"), encoding="utf-8") as f:
            _off_for.update((str(k), str(v)) for k, v in list(json.load(f).items())[-64:])
    except (OSError, ValueError, AttributeError):
        pass


def _session_disabled(messages: list):
    """Newest /rolling-context session marker in this conversation.

    Returns True (off), False (on), or None (never set — follow the machine
    setting). Scans newest-first so the last toggle wins.
    """
    for msg in reversed(messages):
        # ONLY text Claude Code writes for a slash command: a USER message's own
        # text (a str, or its top-level text blocks). Never tool_result content or
        # assistant text: a subagent that read Ferry's toggle tests carried the off
        # marker inside a tool result and switched its whole session off for 9 h
        # (Hark, 2026-12-25).
        if msg.get("role") != "user":
            continue
        c = msg.get("content", "")
        texts = [c] if isinstance(c, str) else [
            b.get("text", "") for b in (c if isinstance(c, list) else [])
            if isinstance(b, dict) and b.get("type") == "text"]
        for text in texts:
            # Cheap reject first: the vast majority of messages never match.
            if "rolling-context:session-" not in text:
                continue
            for block in reversed(_STDOUT_BLOCK_RE.findall(text)):
                found = _SESSION_MARKER_RE.findall(block)
                if found:
                    return found[-1] == "off"
    return None


# THE STORE IS BOUNDED (Hark, 2026-12-20; Forge's 4-hour rig: RSS 46 -> 264 MB, linear).
# Every curation adds one entry and nothing ever removed a resolved one, so a long-lived proxy
# kept every prefix it ever made (~55 KB each) plus, until the same fix, the evicted turns.
# find_match only ever picks the chain ending FURTHEST into the request, so an older entry is
# used only by a history that lacks every newer chain (a rewind, an edit, a fork from an older
# point). The bound keeps the most recently MATCHED (or made) entries; an entry still being
# made (no prefix yet) or whose curation thread is alive is never evicted. A history that would
# have matched an evicted entry now gets no match: it is sent raw and curated afresh -- the same
# path as a proxy whose proxy-state.json was lost. 256 entries is three times the 82 Crossing
# measured on ferry (2026-09-02). ROLLING_CONTEXT_MAX_STORED overrides it.
MAX_STORED_COMPRESSIONS = max(1, int(os.environ.get("ROLLING_CONTEXT_MAX_STORED") or "256"))


# How long a start may spend reading the archive to convert chains an older Ferry stored
# (CompressionStore._rehash_from_archive). Once per upgrade; the hooks wait for /health.
REHASH_BUDGET_SECONDS = 5.0


# find_match says so when checking the stored chains, lineage included, takes longer (Crossing).
MATCH_SLOW_SECONDS = 0.05


_LINEAGE_RE = re.compile(r"[0-9]+:[0-9a-f]{16}")


def _lineage(hashes, end):
    """Where a chain ends and what the whole history up to there was: `<end>:<digest>`."""
    return f"{end}:{hashlib.sha256(''.join(hashes[:end]).encode()).hexdigest()[:16]}"


def _anchored(chain):
    """The chain's own content says which turns these are: at least three of its messages come
    exactly ONCE in it. A run of keepalives has none, however many different ones take turns: the
    same words are in any later conversation of the same mind. Work between keepalives has plenty,
    even when the chain happens to start on one. A message that was nothing but reminders never
    counts: any two of them are the same (pagekey.BLANK_HASHES)."""
    return sum(1 for h, n in collections.Counter(chain).items() if n == 1 and h not in BLANK_HASHES) >= 3


def _debug_view(messages):
    """The part of each message find_match's mismatch DEBUG line prints: role and size. NEVER TEXT
    (2026-12-25): the line used to print 500 characters of the page, a private one's too, and a page
    can be made private after a log line about it was written."""
    return [{"role": upstream_errors.role_of(m), "chars": len(str(m.get("content", "")))}
            for m in messages if isinstance(m, dict)]


class CompressionStore:
    """Content-based compression tracking. No sessions, no fingerprints, no keys.

    Stores a list of compressions. Each has original_hashes (what was compressed)
    and prefix (the replacement). On ANY request, scans messages — if the hashes
    match a stored compression, replaces them with the prefix.

    ONE HASH LIST PER KEY VERSION (pagekey VERSIONS), and the field's NAME says which:
    `original_hashes` 1, `match_hashes` 2, `v3_hashes` 3. All are kept, so that every older
    Ferry finds the list it reads after a rollback, and entries that only have the older ones still
    match. `v3_hashes` also ignores whether a lone text is a list or a string (measured: the newest
    message is a list, a string on the next request) and blocks that are only a reminder (a
    precaution: Claude Code dropping one is unobserved, see pagekey). `match_hashes` ignores thinking blocks
    (pagekey.hash_message): it is what survives a change between claude-opus-5-5 and
    claude-opus-5-6, when Claude Code strips the old model's thinking from the history. (To other
    models it rewrites more, and no hash here survives that: docs/RUNBOOK.md.) `original_hashes` keeps the thinking-inclusive
    hashes every earlier Ferry wrote, for the two moments when only they can match:
      * after an UPGRADE: an entry written by an older Ferry lacks the newer lists. It still
        matches by the ones it has and is converted the first time it does (or at load, from
        the archive: _rehash_from_archive), so no stored chain is lost;
      * after a ROLLBACK (bin/ferry-restart rolls back by itself): the older code reads
        its own list and ignores the newer ones.

    `lineage` (version 2 hashes) and `v3_lineage` (_lineage): the position a chain ends at and a digest of the raw history up to
    there. A chain holds only the turns ITS curation evicted, not the ones before, so a chain of
    identical turns fits any conversation that repeats them; its lineage fits one history.
    """

    def __init__(self, persist_path=None, max_entries=None):
        self._lock = threading.Lock()
        self._persist_lock = threading.Lock()   # persist(): snapshot + write, one at a time (F7)
        self._compressions = []  # list of compression entries
        self.max_entries = max_entries or MAX_STORED_COMPRESSIONS
        self._use = 0            # recency clock: add() and every find_match win stamp `_used`
        self.evicted = 0         # entries removed by the bound (the FERRY_TEST_HOOKS /health reports it)
        # Ferry: restart-safety. Without this, a proxy restart forgets the
        # match table, so the next request ships the client's FULL history
        # (over budget) and re-curates from scratch — re-archiving turns and
        # losing the pointer index that lived only in the injected prefix.
        # Only resolved entries (original_hashes + prefix) are persisted;
        # thread/pending/_debug are transient. Off unless a path is given, so
        # default (non-Ferry) mode is byte-identical to upstream.
        self._persist_path = persist_path
        self._unsaved = False    # chains converted at load, not on disk yet (save_conversion)
        if persist_path:
            self._load()

    def _load(self):
        try:
            with open(self._persist_path, encoding="utf-8") as f:
                saved = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError, ValueError):
            return
        for e in saved:
            if e.get("prefix") and e.get("original_hashes"):
                mh = e.get("match_hashes")
                self._compressions.append({
                    "original_hashes": e["original_hashes"],
                    "match_hashes": (mh if isinstance(mh, list) and len(mh) == len(e["original_hashes"])
                                     else None),
                    "v3_hashes": (e["v3_hashes"] if isinstance(e.get("v3_hashes"), list)
                                  and len(e["v3_hashes"]) == len(e["original_hashes"]) else None),
                    "lineage": e["lineage"] if _LINEAGE_RE.fullmatch(str(e.get("lineage") or "")) else None,
                    "v3_lineage": e["v3_lineage"] if _LINEAGE_RE.fullmatch(str(e.get("v3_lineage") or "")) else None,
                    "rehash": e["rehash"] if isinstance(e.get("rehash"), dict) else None,
                    "prefix": e["prefix"],
                    "pending": None, "pending_hashes": None, "thread": None,
                    "_used": len(self._compressions),
                })
        self._use = len(self._compressions)
        if len(self._compressions) > self.max_entries:
            self.prune()
        if self._compressions:
            log.info(f"[FERRY] restored {len(self._compressions)} compression(s) "
                     f"from {self._persist_path}")
            try:
                self._rehash_from_archive()
            except Exception as err:          # the first match converts what this could not
                log.error(f"[FERRY] legacy chains not re-hashed at load: {upstream_errors.safe(err)}")

    def _rehash_from_archive(self, budget=REHASH_BUDGET_SECONDS):
        """Chains stored before `v3_hashes` (or `match_hashes`) existed, converted at load from the archived
        originals, so a session that changed model at the same moment as the upgrade matches too
        (its history no longer carries the thinking its chain was hashed with).

        Nothing is guessed from positions or pointers: a record stands for a stored hash only if
        the legacy hash OF THAT RECORD is that hash, so the record is the exact message, thinking
        included. A hash no record reproduces stays as it is and still matches by its legacy value
        (a page curation did not archive: a discard kind's reply, or a missing archive file).
        Newest file first. Past `budget` seconds the scan stops; what it found is used, and the
        next start goes on from there. A file that cannot be read is skipped and tried again."""
        todo = [e for e in self._compressions if not e.get("v3_hashes") or e.get("rehash")]
        if not todo or not self._persist_path:
            return
        want = {h for e in todo for h in e["original_hashes"]}
        adir = os.path.join(os.path.dirname(self._persist_path), "archive")
        try:
            files = sorted((f for f in os.listdir(adir) if f.startswith("archive_") and f.endswith(".jsonl")),
                           reverse=True)
        except OSError:
            files = []
        # Where the last start got to, if every chain here was part of it.
        prog = todo[0].get("rehash") or {}
        if any((e.get("rehash") or {}) != prog or not e.get("v3_hashes") for e in todo):
            prog = {}                             # (without v3_hashes it was an older Ferry's scan)
        done, at, skipped = set(prog.get("done") or ()), prog.get("at"), []
        t0, swap, stopped = time.monotonic(), {}, False
        for fname in files:
            if fname in done:
                continue
            pos = int(at[1]) if at and at[0] == fname else 0
            try:
                with open(os.path.join(adir, fname), "rb") as f:
                    f.seek(pos)
                    for line in f:
                        if time.monotonic() - t0 > budget:
                            stopped = True
                            break
                        pos += len(line)
                        # Nothing here that any version hashes differently: all are the same.
                        if (b'thinking"' not in line and b"-reminder>" not in line and b"<local-command-" not in line
                                and b"<available-deferred-tools>" not in line
                                and not line.startswith((b'{"role": "user", "content": [{"type": "text"',
                                                         b'{"role": "system", "content": [{"type": "text"'))):
                            continue
                        try:
                            m = json.loads(line)
                            h = _legacy_hash_message(m)
                        except (ValueError, AttributeError, TypeError):
                            continue
                        if h in want:
                            swap[h] = (_hash_message(m, 2), _hash_message(m))
            except OSError as err:
                log.warning(f"[FERRY] {fname} not read for the re-hash, tried again at the next start: {err}")
                skipped.append(fname)
                continue                      # the other files still count
            if stopped:
                at = [fname, pos]
                break
            done.add(fname)
        rest = {"done": sorted(done), "at": at if stopped else None} if stopped or skipped else None
        for e in todo:
            v1 = e["original_hashes"]
            v2 = [swap[o][0] if o in swap else m for o, m in zip(v1, e.get("match_hashes") or v1)]
            e["v3_hashes"] = [swap[o][1] if o in swap else m for o, m in zip(v1, e.get("v3_hashes") or v2)]
            e["match_hashes"] = v2
            e["rehash"] = rest                # saved with the entry: the next start goes on from here
        log.info(f"[FERRY] {len(todo)} stored chain(s) from an older Ferry: {len(swap)} message hash(es) "
                 f"re-computed from {len(files)} archive file(s) in "
                 f"{time.monotonic() - t0:.1f}s{'' if rest is None else ' (NOT COMPLETE: the next start goes on)'}")
        # NOT persisted here: this runs in the constructor, i.e. in ANY process that imports
        # server.py (a test, a tool, a second proxy that will fail to bind). Its copy may be older
        # than what the running proxy has written since.
        self._unsaved = True

    def save_conversion(self):
        """Persist what _rehash_from_archive converted. main() calls it once the port is bound:
        only then is this process the one proxy of its data dir."""
        if self._unsaved:
            self.persist()

    def persist(self):
        """Atomically write resolved entries. Call after any prefix change."""
        if not self._persist_path:
            return
        # ONE WRITER AT A TIME, snapshot through replace (ferry-tags 2b review F7, the fix
        # Crossing specified): two persists used to snapshot and write unordered, so an OLDER
        # snapshot could land last -- stale state on disk, and since late private rewrites
        # prefixes, a pre-scrub gist back in proxy-state.json. `_persist_lock`, not `_lock`,
        # so find_match and promotion never wait on disk I/O; always acquired before `_lock`.
        # The tmp name is per call (pid + thread id) as a belt.
        with self._persist_lock:
            with self._lock:
                self._unsaved = False
                snapshot = [self._saved(e)
                            for e in self._compressions if e.get("prefix")]
            tmp = f"{self._persist_path}.tmp.{os.getpid()}.{threading.get_ident()}"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    # Lossless even with a lone surrogate (else every later persist,
                    # and so every curation's state, fails): same rule as the archive.
                    from curation import _json_text
                    f.write(_json_text(snapshot))
                os.replace(tmp, self._persist_path)
            except OSError as err:
                log.warning(f"[FERRY] persist failed: {err}")
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    @staticmethod
    def _saved(e):
        """What one resolved entry is on disk."""
        out = {"original_hashes": e["original_hashes"], "prefix": e["prefix"]}
        for k in ("match_hashes", "v3_hashes", "lineage", "v3_lineage", "rehash"):
            if e.get(k):
                out[k] = e[k]
        return out

    def find_match(self, msg_hashes: list, messages: list = None):
        """Find a compression whose hash chain appears in msg_hashes.

        Returns the match whose chain ends furthest into the request
        (latest compression = covers the most history).
        Replaces everything up to and including the match, since the
        compression already contains a summary of everything before it.

        `msg_hashes` are today's (version 3). A message matches a stored one when the version 1
        hashes agree, or those of a later version do AND one of the two carries no thinking: two
        different thinkings are two different messages, whatever they say. An entry matched
        by older hashes is converted here, while the history still carries what they were made of.
        """
        legacy = _legacy_hashes(messages, msg_hashes) if messages else msg_hashes
        v2 = _v2_hashes(messages, msg_hashes) if messages else msg_hashes
        live = (legacy, v2, msg_hashes)
        where = {}                       # hash -> the positions a chain starting with it can start at
        for i, hs in enumerate(zip(*live)):
            for h in set(hs):
                where.setdefault(h, []).append(i)
        converted, refused, t0 = 0, [], time.perf_counter()
        with self._lock:
            best = None
            best_end = -1  # position in msg_hashes where the match ends
            for entry in self._compressions:
                oh = entry["original_hashes"]
                if not oh:
                    continue
                # Search for the hash chain in msg_hashes
                chain_len = len(oh)
                mh = entry.get("v3_hashes") or entry.get("match_hashes") or oh
                at, unproven = self._chain_at(entry, live, where)
                if unproven and msg_hashes[0] not in entry.setdefault("_refused_for", set()):
                    entry["_refused_for"].add(msg_hashes[0])       # one row per chain and conversation
                    refused.append(chain_len)
                if at is not None:
                    end = at + chain_len
                    if end > best_end:
                        best = entry
                        best_end = end
                    if (entry.get("v3_hashes") != msg_hashes[at:end] or entry.get("match_hashes") != v2[at:end]
                            or entry.get("rehash")):
                        entry["v3_hashes"], entry["match_hashes"] = msg_hashes[at:end], v2[at:end]
                        entry["rehash"] = None
                        converted += 1
                    # An older Ferry's chain, proven by its thinking: the one moment its place is known.
                    proven = legacy[at:end] == oh != v2[at:end]
                    if (proven and not entry.get("lineage")) or (entry.get("lineage") and not entry.get("v3_lineage")):
                        entry["lineage"] = entry.get("lineage") or _lineage(v2, end)
                        entry["v3_lineage"] = _lineage(msg_hashes, end)
                        converted += 1
                elif chain_len <= len(msg_hashes):
                    # DEBUG, NOT WARNING -- and the level is the whole point.
                    #
                    # This loop scans EVERY stored compression and keeps the one
                    # reaching furthest into the request. At most one can match;
                    # the rest are older compressions whose hash chains were
                    # themselves already replaced by pointers, so they CANNOT
                    # appear. "No match" is the expected result for every
                    # non-current entry -- ~82 per request on ferry.
                    #
                    # At WARNING that produced 425,141 lines in ferry's log by
                    # 2026-09-02, against 108 real warnings. Among the 108:
                    # "*** NOT CONVERGING -- CURATION DISABLED ***", the loudest
                    # event Ferry can emit, sitting at one part in 3,937. I had
                    # written into the UI spec that lockout must be impossible to
                    # miss, and shipped a log where it was impossible to find.
                    #
                    # Nothing here was ever broken. A 0%-success subsystem and a
                    # normal negative logged too loudly look identical from
                    # outside, and I started writing up the first before reading
                    # the code. Kept at DEBUG so a genuine matching failure is
                    # still diagnosable by turning the level down.
                    #
                    # THE RULE: an expected per-item negative is DEBUG. WARNING
                    # is for what a human must act on. A monitor you learn to
                    # skim is already broken, correct output or not.
                    mismatches = []
                    for i in range(min(chain_len, len(msg_hashes))):
                        if mh[i] not in (msg_hashes[i], v2[i]) and oh[i] != legacy[i]:
                            mismatches.append(i)
                    log.debug(
                        f"[MATCH] No match: chain={chain_len} req={len(msg_hashes)} "
                        f"mismatches={len(mismatches)} at positions: "
                        f"{mismatches[:10]}{'...' if len(mismatches) > 10 else ''}"
                    )
                    # The first mismatched message, by role and size (_debug_view: never its text)
                    if mismatches and messages and entry.get("_debug_messages"):
                        idx = mismatches[0]
                        stored_msg = entry["_debug_messages"][idx] if idx < len(entry["_debug_messages"]) else None
                        incoming_msg = messages[idx] if idx < len(messages) else None
                        if stored_msg and incoming_msg:
                            log.debug(
                                f"[MATCH] Mismatch at [{idx}]: stored {upstream_errors.role_of(stored_msg)}, {stored_msg.get('chars')} "
                                f"chars; incoming {upstream_errors.role_of(incoming_msg)}, "
                                f"{len(str(incoming_msg.get('content', '')))} chars"
                            )
            took, stored = time.perf_counter() - t0, len(self._compressions)
            if best is not None:
                self._use += 1
                best["_used"] = self._use
        if took > MATCH_SLOW_SECONDS:
            log.info(f"[MATCH] slow: chains and lineage checked in {took * 1000:.0f} ms "
                     f"({stored} stored, {len(msg_hashes)} messages)")
        if converted:
            log.info("[MATCH] stored chain(s) brought up to today's hashes on a match by the ones they had "
                     "(an older Ferry's, or the messages' form changed since)")
            self.persist()
        for n in refused:
            log.warning(f"[MATCH] refused: a chain of {n} turns fits this history but is too short or too repetitive to identify it, and nothing proves it is "
                        f"the same history (another conversation, or a /compact)")
            _note_gate(f"match refused: {n} turns, too short or too repetitive to identify, not proven to be this history", None)
        return best, best_end

    @staticmethod
    def _chain_at(entry, live, where):
        """-> (where `entry`'s chain starts in the request or None, True when it fits but was
        refused). `live`: the request's hashes in versions 1, 2 and 3.

        Proof, in order: the same thinking (a signature is unique); for an _anchored chain its
        content, first occurrence, as ever; for a chain of repeated turns its lineage: the same
        end position AND the same history before it. Position alone would do for an idle mind but
        also for a new conversation that idles just as long. Without a lineage (an older Ferry's
        chain, not yet proven once) the exact stored hashes are enough, as they always were."""
        l1, l2, l3 = live
        o1 = entry["original_hashes"]
        o2 = entry.get("match_hashes") or o1       # a list the entry lacks: the next older one, which
        o3 = entry.get("v3_hashes") or o2          # agrees wherever the versions do and never falsely
        lineage, by = ((entry["v3_lineage"], l3) if entry.get("v3_lineage") else (entry.get("lineage"), l2))
        n, first, anchored = len(o1), None, _anchored(o3)

        def same(s):
            return all(o1[j] == l1[s + j]
                       or ((o3[j] == l3[s + j] or o2[j] == l2[s + j]) and (o1[j] == o2[j] or l1[s + j] == l2[s + j]))
                       for j in range(n))
        heads = {o1[0], o2[0], o3[0]}
        starts = where.get(o1[0], ()) if len(heads) == 1 else sorted({i for h in heads for i in where.get(h, ())})
        for s in starts:
            if s + n > len(l3):
                break
            if l1[s:s + n] == o1 and (anchored or not lineage or l1[s:s + n] != l2[s:s + n]):
                return s, False
            if first is None and same(s):
                first = s
        if anchored or first is None:
            return first, False
        if lineage:
            end = int(lineage.partition(":")[0])
            if n <= end <= len(l3) and same(end - n) and _lineage(by, end) == lineage:
                return end - n, False
        return None, True

    def prune(self) -> int:
        """Hold the store at `max_entries`: evict the least recently used RESOLVED entries
        (a prefix, no live thread, no pending result). -> how many were evicted. The caller
        persists. Never evicts the entry the latest request matched or the newest one made."""
        with self._lock:
            over = len(self._compressions) - self.max_entries
            if over <= 0:
                return 0

            def evictable(e):
                t = e.get("thread")
                return (e.get("prefix") is not None and e.get("pending") is None
                        and not (t is not None and t.is_alive()))
            cands = sorted((e for e in self._compressions if evictable(e)),
                           key=lambda e: e.get("_used", 0))[:over]
            gone = {id(e) for e in cands}
            if gone:
                self._compressions = [e for e in self._compressions if id(e) not in gone]
                self.evicted += len(gone)
        if gone:
            log.info(f"[FERRY] store bound: evicted {len(gone)} least recently matched "
                     f"compression(s); {len(self._compressions)} kept (max {self.max_entries})")
        return len(gone)

    def add(self, lane="main") -> dict:
        entry = {
            "lane": lane,            # which gate its curation runs under (_new_lane)
            "original_hashes": [],   # hashes of original messages we replaced (thinking included)
            "match_hashes": None,    # the same messages' version 2 hashes (thinking left out)
            "v3_hashes": None,       # ... version 3: what a request matches
            "lineage": None,         # the end position and digest of the history the chain came from (version 2)
            "v3_lineage": None,
            "prefix": None,          # compressed replacement messages
            "pending": None,         # pending compression result
            "pending_hashes": None,  # hashes for pending
            "pending_match": None,   # match_hashes for pending
            "pending_v3": None,
            "pending_lineage": None,
            "pending_v3_lineage": None,
            "thread": None,          # background compression thread
        }
        with self._lock:
            self._use += 1
            entry["_used"] = self._use
            self._compressions.append(entry)
        self.prune()      # the bound (the next persist writes it; a restart re-applies it at load)
        return entry

    def remove(self, entry: dict):
        with self._lock:
            self._compressions = [e for e in self._compressions if e is not entry]
        self.persist()  # Ferry: keep the durable snapshot in sync (no-op off-mode)

    @property
    def compressions(self):
        return self._compressions

    def any_in_flight(self):
        """True while any entry has neither a promoted prefix nor a pending result yet
        (2b's promotion gate), read UNDER the store's lock like any_alive (stage-3 merge)."""
        with self._lock:
            return any(e.get("prefix") is None and e.get("pending") is None for e in self._compressions)

    def any_alive(self, lane=None):
        """True while any entry's curation thread (of that lane) is alive, read UNDER the store's lock
        (review F7: H8's curation_busy iterated the list bare while curation and the
        request threads add and remove entries)."""
        with self._lock:
            return any(e["thread"] is not None and e["thread"].is_alive() for e in self._compressions
                       if lane is None or e.get("lane", "main") == lane)

    def any_unlanded(self):
        """any_alive, or a finished result not promoted yet: the tags layer's curation_busy (review M2).
        The spool is decided BEFORE the promotion, so on the request a curation lands on, what the tags
        layer knows of the prefix is still the one before it. Never true for long: every request that
        reaches the promotion loop promotes (or discards) every pending result."""
        with self._lock:
            return any(e.get("pending") is not None or (e["thread"] is not None and e["thread"].is_alive())
                       for e in self._compressions)


# Ferry: persist proxy state only in curation mode (default mode stays
# in-memory-only, byte-identical to upstream). Path derives from FERRY_DATA.
_ferry_curation = (os.environ.get("ROLLING_CONTEXT_CURATION") or "").lower() == "ferry"
_ferry_data = os.environ.get("FERRY_DATA") or os.path.join(
    os.path.expanduser("~"), "ferry-data")
_persist_path = os.path.join(_ferry_data, "proxy-state.json") if _ferry_curation else None
if _persist_path:
    os.makedirs(_ferry_data, exist_ok=True)

    # Tighten a data dir an earlier Ferry created world-readable. The dir is the
    # gate: 0700 here keeps every file under it private, old modes or not.
    # ...and every file already under it (metrics.csv, proxy-state.json, the
    # archive): umask cannot touch existing files (Forge, 2026-11-26).
    _uid = _POSIX_UID
    for _root, _dirs, _files in ([] if _uid is None else os.walk(_ferry_data)):
        for _name, _mode in [(_root, 0o700)] + [(os.path.join(_root, f), 0o600) for f in _files]:
            try:
                _st = os.lstat(_name)
                if _st.st_uid == _uid and not os.path.islink(_name) and _st.st_mode & 0o077:
                    os.chmod(_name, _mode)
            except OSError:
                pass
# HANG EVIDENCE (Forge, 2026-12-17: Ferry stopped answering /health for ~4.5 min
# with no request in flight while the pulse thread kept running; the watchdog
# restarted it and the cause was lost). SIGUSR1 appends every thread's stack to
# $FERRY_DATA/stacks.log (0600). tools/ferry-watchdog sends it before it restarts a
# proxy whose /health is dead, and ONLY then: the all-threads dump is a last resort and
# can rarely kill the process after writing (measured ~2/10). POSIX only.
# In summarize mode, which writes no ~/ferry-data, the dump goes to stderr (the hook's proxy log):
# without a handler there the signal's default action ends the process.
_stacks_file = None
try:
    import faulthandler
    import signal
    if _persist_path and hasattr(signal, "SIGUSR1"):   # Ferry mode only: never create ~/ferry-data otherwise
        os.makedirs(_ferry_data, exist_ok=True)
        _fd = os.open(os.path.join(_ferry_data, "stacks.log"),
                      os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        _stacks_file = os.fdopen(_fd, "a", buffering=1)
        faulthandler.register(signal.SIGUSR1, file=_stacks_file, all_threads=True, chain=False)
    elif hasattr(signal, "SIGUSR1"):
        signal.signal(signal.SIGUSR1, signal.SIG_IGN)      # stays, if stderr cannot take a dump
        faulthandler.register(signal.SIGUSR1, file=sys.stderr, all_threads=True, chain=False)
except Exception as _e:
    _stacks_file = None
    logging.getLogger(__name__).warning(f"[FERRY] stack-dump handler not installed: {_e!r}")

tmpfiles.sweep(_ferry_data, log)          # before anything here writes: what a killed proxy left of a write
store = CompressionStore(persist_path=_persist_path)

# Ferry metrics: None in default mode, and every call site is guarded — the
# upstream path stays exactly as it was. In curation mode they follow the SAME
# data dir as the archive and the state file (FERRY_DATA, else ~/ferry-data):
# a supported config must not lose its instrumentation without saying so.
_metrics = (metrics.get_writer(_ferry_data if _ferry_curation else None)
            if metrics else None)


def _metrics_off_reason():
    """One sentence naming why there is no metrics file. Printed ONCE, in the
    startup banner (see main): a missing measurement that announces itself is
    a gap, while a missing measurement that stays quiet is a lie the graph
    tells later."""
    if metrics is None:
        return "proxy/metrics.py is not installed"
    return metrics.disabled_reason() or "unknown"


# The model's real context window is nowhere in the request or the response;
# set FERRY_WINDOW to record it (blank otherwise — a guessed window would
# turn every "% of context used" chart into fiction).
_window = os.environ.get("FERRY_WINDOW") or None


def _window_tokens(w):
    """FERRY_WINDOW as tokens (a number, or a k/m suffix: 200k, 1m), else None (unknown)."""
    try:
        t = str(w or "").strip().lower().replace("_", "").replace(",", "")
        mult = 1000 if t.endswith("k") else 1000000 if t.endswith("m") else 1
        t = t[:-1] if mult > 1 else t
        n = int(float(t) * mult) if t else 0
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None
DEBUG_ENDPOINTS = os.environ.get("FERRY_DEBUG_ENDPOINTS") == "1"

# ---------------------------------------------------------------------------
# F13 -- ANY 400 ON A FULL-HISTORY TURN: CURATE NOW AND RETRY ONCE; A SECOND
# 400 RAISES AN ALARM. (Zara, 2026-11-30: after a reattach the stored curation
# no longer matched, the raw 1,386-message history went out, Anthropic said 400,
# and since a 400 carries no token count the trigger could never fire again --
# a deadlock. Lupo's design: do not parse the wording, which can change and
# differs per provider; curating early is Ferry's normal, lossless operation.)
# The alarm needs nothing but this mind's disk: ~/ferry-data/status.json,
# /health "alarm", and an "alarm" metrics row -- not HACS, which may be dead.
_alarm = None
_off_over_trigger = 0   # consecutive over-trigger requests while Ferry is off
# Alarm kinds a 200 turn does NOT clear: their cause outlives one good response
# and each has its own clearing rule (thrash: the lockout ends, _thrash_maybe_clear;
# raw-size: a request under the limit, _check_raw_size).
# "pin-starvation" (ferry-tags §6.4, T13): the pins are still there after a 200, so a
# success does not clear it; ferry_tags.check_starvation clears it when it no longer holds.
# "pin-starvation-suspended" (review S1): the same alarm re-labelled while the tags kill
# switch is on; it outlives a 200 too, and check_starvation restores or clears it.
# "private-discard-starvation" (private-ack-scrub): 3 consecutive pending curations discarded
# by the promotion gate; a 200 is no evidence curation works again, a promotion clears it.
# "private-recurate-impossible" (private-recurate): no legal cut of the raw history carries no
# private tool_use; a 200 changes nothing, a clean curation landing clears it.
_PERSISTENT_ALARMS = ("off-over-trigger", "curation-failing", "thrash", "raw-size", "pin-starvation", "pin-starvation-suspended",
                      "private-discard-starvation", "private-recurate-impossible",
                      "model-leak", "carry", "carry-agent", "curation-not-landing",
                      # (the lowest: they end when tags are on again, _tags_watch)
                      "tags-config", "tags-module", "tags-rule", "tags-kill-switch",
                      "tags-fault",           # ends after TAGS_FAULT_CLEAN requests of the mind's own without one (_Border)
                      "tags-store",           # ends when the store reads again (ferry_tags.check_store)
                      "tags-private-unknown", "tags-plan",          # end at the next curation that knows (_curation_private, ferry_tags._plan_known)
                      "tags-private-undone", "tags-helper-undone",  # end when the mark is put, not needed, or about nothing any more (_undone_check)
                      "tags-spool")           # ends when the queue of tag ops can be read again (ferry_tags._spool_fine)
# "curation-not-landing" (_note_raw): a 200 is what a raw request gets too; an injected prefix clears it.
# It never displaces another alarm: while one holds the slot that one says `also: curation-not-landing`
# with the numbers, and when it clears this one takes the slot. So every other kind may take the slot
# FROM it (nothing is hidden), but for the one below it: carry-agent (_carry_alarm).
_standing = None       # the curation-not-landing alarm while it holds, wherever it is shown
_standing_who = None   # its conversation: the alarm ends with it (_conversation_seen)
_last_session = None   # the main session last seen (not subagents)
# An alarm written while this proxy was NOT running (ferry_config's DEAF, a
# previous process's F13) is adopted at start, so the next successful turn
# clears it -- otherwise a fixed mind keeps reporting DEAF forever
# (WakeTest-8bc1, 2026-12-10: "ok:false DEAF" stayed after ferry-restart).
try:
    if _ferry_curation:
        with open(os.path.join(_ferry_data, "status.json"), encoding="utf-8") as _sf:
            _st = json.load(_sf)
        if _st.get("ok") is False and _st.get("alarm"):
            _alarm = {k: v for k, v in _st.items() if k not in ("ok", "others", "tags_off")}
            # Say it may be stale: an idle mind keeps it until its next turn (Forge).
            _alarm["carried_over"] = ("raised while this proxy was not running; clears "
                                      "on the next successful turn -- may be stale")
            # A PERSISTENT kind (thrash, raw-size) describes live state this new
            # process does not hold: the lockout is not persisted, and raw-size is
            # re-checked on every main request. Carried over, it must clear like any
            # other, or it never clears (Hark, TagsFx-01, 2026-12-17: a 12-14 thrash
            # alarm still showing with locked_out false). If the condition recurs,
            # this process raises it afresh.
            if _alarm.get("kind") in _PERSISTENT_ALARMS:
                _alarm["kind"] = "carried:" + _alarm["kind"]
except (OSError, ValueError):
    pass


def _estimate_tokens_from_400(body_bytes, total_chars):
    """N from 'N tokens > M' if the error says so (any provider wording that
    contains it), else a CONSERVATIVE chars estimate: 2.5 chars/token (lower
    than any ratio measured on a real mind, 2.6-2.8), so the cut is not short."""
    try:
        # Ferry's own pattern, not upstream_errors': that one is strict because it decides what is WRITTEN.
        m = re.search(r"(\d[\d,]{3,})\s*tokens?\s*>\s*(\d[\d,]{3,})",
                      body_bytes.decode("utf-8", "replace"))
        if m:
            return int(m.group(1).replace(",", "")), "from the error"
    except Exception:
        pass
    return int(total_chars / 2.5), "estimated at 2.5 chars/token"


def _write_status(state):
    """~/ferry-data/status.json -- the place a human or the Observatory looks.
    Never raises; failing to write the alarm must not break the request."""
    if not _ferry_curation:
        return
    try:
        tmp = os.path.join(_ferry_data, "status.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
            f.write("\n")
        os.replace(tmp, os.path.join(_ferry_data, "status.json"))
    except Exception as e:
        log.error(f"[FERRY] could not write status.json: {e}")


# WHO HAS THE SLOT: THE WORST ONE (2026-12-27). It was whoever spoke last: raw-size, said again every 300 s, stood over a
# lockout; and a refused pin took the slot from `curation-failing` and went with the next good turn: nothing was shown any
# more, and curation went on failing. Now each kind has a rank, and all the others that stand are in the one that has the
# slot, whole, in `others`, the worst first (curation-not-landing: in `also`). docs/ALARMS.md has the table.
# THE ORDER: prevent what cannot be undone, allow what can. A curation that stopped can be started again; a private page's
# words that went out cannot be called back: private stands above "not curated" (Crossing's coordinator, 2026-12-27).
_ALARM_RANKS = (
    (9, (None, "key-file")),                                                 # requests fail: the mind gets no answer
    (8, ("tags-private-undone", "tags-reset-private", "tags-private-provider", "tags-store",     # words of private pages may
         "private-discard-starvation", "private-recurate-impossible", "tags-private-unknown")),                          # be written or sent
    (7, ("off-over-trigger", "curation-failing", "thrash")),                 # it is not curated: it grows to its wall
    (6, ("raw-size", "pin-starvation", "pin-starvation-suspended")),         # that is coming (and 7 for a subagent)
    (5, ("tags-config", "tags-module", "tags-spool", "tags-op-undone")),                   # (and every kind that is not here, tags-* as a rule)
    (4, ("model-leak",)), (3, ("carry",)), (2, ("curation-not-landing",)), (1.5, ("carry-agent", "tags-helper-undone")),
    (1, ("tags-rule", "tags-kill-switch")))                                  # one rule; and what a human did on purpose


def _alarm_rank(a):
    if a.get("carried_over"):
        return 0                               # of an earlier process: perhaps not true any more
    kind = a.get("kind")
    rank = next((n for n, kinds in _ALARM_RANKS if kind in kinds), 5)
    return 6 if rank == 7 and (a.get("agent") or a.get("lane", "main") != "main") else rank


def _alarms(a):
    """Every alarm that stands, the worst first. `a`: the slot, read once."""
    return [] if a is None else [a, *(a.get("others") or ())]


def _alarm_of(kind, lane=None):
    return next((x for x in _alarms(_alarm) if x.get("kind") == kind and lane in (None, x.get("lane", "main"))), None)


def _in_order(alarms):
    """-> what the slot holds when these stand (newest first). Caller holds _alarm_swap."""
    standing = _standing
    if standing is not None and not any(x.get("kind") == NOT_LANDING for x in alarms):
        alarms = [*alarms, dict(alarm=_NOT_LANDING_WHY, at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), kind=NOT_LANDING, **standing)]
    if not alarms:
        return None
    top, *rest = sorted(alarms, key=_alarm_rank, reverse=True)
    for x in alarms:
        for k in ("others", "also", "also_detail", "tags_off"):
            x.pop(k, None)
    rest = [x for x in rest if x.get("kind") != NOT_LANDING]
    if rest:
        top["others"] = rest
    if standing is not None and top.get("kind") != NOT_LANDING:
        top.update(also=NOT_LANDING, also_detail=standing)
    off = next((x["alarm"] for x in rest if x.get("kind") in TAGS_STANDING), None)
    if off:
        top["tags_off"] = off                  # the sentence, for a reader who looks at the slot alone
    return top


# THE ALARM IS READ ONCE, then the copy is used: `_alarm` is one slot for all requests, and another one can clear it between
# two reads (2026-12-27: two requests answered at the same moment, and one client got a 502 instead of its good answer).
_alarm_swap = threading.Lock()         # for the one step in which it is looked at and taken; never held over a write

# TAGS ARE DECLARED, AND OFF (or one rule is). The alarm stands for as long as that is so (2026-12-27: `tags-config` went with
# the first good turn, and a mind then marked pages private that nothing protected). One of them at a time.
TAGS_STANDING = ("tags-config", "tags-module", "tags-rule", "tags-kill-switch")
_tags_fault = None             # (why, detail): what was wrong with the tags at the start of this proxy


def _end_alarm(kind, lane=None):
    """What this kind says is not so any more. It need not be the one that has the slot."""
    a = _alarm_of(kind, lane)
    if a is not None:
        _clear_alarm(a)


def _good_turn(seen):
    """An answered turn ends what stood when it came in (`seen`), unless that has an end of its own."""
    for a in seen:
        if a.get("kind") not in _PERSISTENT_ALARMS:
            _clear_alarm(a)


def _tags_off_now():
    """-> (why, detail) of the alarm about the tags that should stand now, or None."""
    if _tags_fault is not None and _tags_fault[1]["kind"] != "tags-rule":
        return _tags_fault
    if _tagger is not None and _tagger.kill_switch_on():
        return ("tags are off: the kill switch is on. A page marked private now is NOT protected",
                {"kind": "tags-kill-switch", "reason": f"the file {_tagger.kill_switch} exists",
                 "step": "when whoever set it agrees: python3 proxy/ferry_tag.py kill-switch off"})
    return _tags_fault


def _tags_watch():
    """At every request and every look at /health. Never raises."""
    try:
        now, stood = _tags_off_now(), [x for x in _alarms(_alarm) if x.get("kind") in TAGS_STANDING]
        kind = now[1]["kind"] if now else None
        if now and not any(x["kind"] == kind for x in stood):
            _raise_alarm(now[0], **now[1])
        for x in stood:
            if x["kind"] != kind:
                _clear_alarm(x)
    except Exception as e:
        log.error(f"[FERRY] the state of the tags was not checked: {upstream_errors.safe(e)}")


def _raise_alarm(why, **detail):
    """One of a kind stands (curation-failing: one of each lane); it takes the slot if none is worse."""
    global _alarm
    a = dict(alarm=why, at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **detail)

    def same(x):
        k = [str(y.get("kind") or y.get("alarm")).replace("-suspended", "") for y in (a, x)]
        return k[0] == k[1] and a.get("lane") == x.get("lane")
    with _alarm_swap:                          # (else it could be taken away as the one before it: _clear_alarm)
        top = _alarm = _in_order([a, *(x for x in _alarms(_alarm) if not same(x))])
    log.error(f"[FERRY] ALARM: {why} {detail}")
    _write_status({"ok": False, **top})
    if _metrics:
        _metrics.row("alarm", note=f"{why}; " + "; ".join(f"{k}={v}" for k, v in detail.items()))


def _clear_alarm(seen=None):
    """`seen`: the alarm the caller decided about, wherever it stands; another one that was raised since stays.
    Without it: the one in the slot."""
    global _alarm
    with _alarm_swap:
        stood = _alarms(_alarm)
        was = next((x for x in stood if seen is None or x is seen), None)
        if was is None:
            return
        _alarm = _in_order([x for x in stood if x is not was])
    if was is not None:
        log.info(f"[FERRY] alarm cleared (was: {was.get('alarm')})")
        _write_status({"ok": True, "cleared": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                       "previous_alarm": was})
        now = _alarm
        if now is not None:                    # another stands, or was raised while that was written: status.json must say so
            _write_status({"ok": False, **now})
        # A lockout still in force that is not shown (that of another conversation, when this one's has ended) is
        # raised now rather than going invisible (Forge, 12-13).
        locked = _locked_conversations()
        if locked and _alarm_of("thrash") is None:
            _raise_alarm(NOT_CONVERGING, **_lockout_detail(locked[0]))


_NOT_LANDING_WHY = "curations are not landing: two in a row were not used by the conversation they were made for"


def _raise_not_landing(session, agent="", who=None, **detail):
    """Raised once while it holds. Sizes, counts and ids only."""
    global _standing, _standing_who
    if _standing is not None:
        return
    _standing_who = who
    _standing = dict(detail, session=session, agent=agent,
                     step="the history goes out raw and is curated again and again: docs/RUNBOOK.md section 4")
    a = _alarm
    if a is None or _alarm_rank(a) < _alarm_rank({"kind": NOT_LANDING}):
        _raise_alarm(_NOT_LANDING_WHY, kind=NOT_LANDING, **_standing)
        return
    a.update(also=NOT_LANDING, also_detail=_standing)
    log.error(f"[FERRY] ALARM: {_NOT_LANDING_WHY} {_standing} (shown beside {a.get('kind')})")
    _write_status({"ok": False, **a})
    if _metrics:
        _metrics.row("alarm", note=f"{_NOT_LANDING_WHY}; kind={NOT_LANDING}; "
                                   + "; ".join(f"{k}={v}" for k, v in _standing.items()))


def _clear_not_landing():
    global _standing, _standing_who
    _standing = _standing_who = None
    a = _alarm
    if a is None:
        return
    if a.get("kind") == NOT_LANDING:
        _clear_alarm(a)
    elif a.pop("also", None):
        a.pop("also_detail", None)
        log.info(f"[FERRY] alarm cleared (was: {_NOT_LANDING_WHY})")
        _write_status({"ok": False, **a})


# ---------------------------------------------------------------------------
# FERRY TAGS, STAGE 0: THE /health SCAFFOLD ONLY (design v1 §9, §11 stage 0;
# card T29 scaffold, T31's proxy half). No tags behaviour exists in this file
# yet: nothing here reads a request, a body or the archive. This block READS the
# `ferry.tags` sub-block that hooks/ferry_config.py (the ONE resolver) serialised
# into FERRY_TAGS_JSON, re-validates it with the resolver's own tags_error(), and
# reports the result as /health "tags" so an operator can see, before any
# module ships, what this proxy would do and which kill-switch file it would
# check (this mind's own file, in its data dir). An invalid block is an ALARM row + status.json
# ok:false + state "config-error" -- and the proxy STAYS UP, tags off. The
# key-file refusal above is for a secret the proxy cannot operate without; a
# tags setting is not that, and a mind must never meet a dead port over it.
_HOOKS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks")
# Mirror of hooks/ferry_config.default_kill_switch(), for the one path on which that
# module cannot be imported (below): `<this proxy's data dir>/tags-kill-switch`.
_DEFAULT_KILL_SWITCH = os.path.join(_ferry_data, "tags-kill-switch")


def _tags_scaffold():
    raw = os.environ.get("FERRY_TAGS_JSON") or ""
    try:
        if _HOOKS_DIR not in sys.path:
            sys.path.append(_HOOKS_DIR)       # append: never shadow a proxy/ module
        import ferry_config
        # Stage 1 (T31): the proxy re-validates the WHOLE block against its own
        # trigger/target (budgets below target, the pin cap at 25% of trigger).
        # A bad rule is left out alone where that is safe (2026-12-27, tags_usable).
        usable, bad, err = ferry_config.tags_usable(raw, TRIGGER_TOKENS, TARGET_TOKENS)
        return (dict(ferry_config.tags_view(usable, TRIGGER_TOKENS, TARGET_TOKENS, _ferry_data),
                     bad_rules=[f"{name}: {field} {why}" for name, field, why in bad]), err, usable)
    except Exception as e:                    # the validator itself unusable: still no dead port
        why = f"{type(e).__name__}: {e}"
        if raw == "":
            # NO BLOCK: there is nothing to validate, so nothing is invalid. The
            # unusable validator is logged, never alarmed -- an alarm here would
            # report ok:false for the life of the process over a block that does
            # not exist (stage-0 review finding 3). State absent, the defaults.
            log.error(f"[FERRY] hooks/ferry_config.py unusable ({why}); no tags block, defaults apply")
            return ({"state": "absent", "enabled": False, "switch_path": _DEFAULT_KILL_SWITCH,
                     "raw_size_alarm_chars": None, "reason": None, "bad_rules": []}, None, raw)
        return ({"state": "config-error", "enabled": False, "switch_path": _DEFAULT_KILL_SWITCH,
                 "raw_size_alarm_chars": None, "bad_rules": [],
                 "reason": f"hooks/ferry_config.py could not validate the block: {why}"},
                ("tags", f"validator unavailable: {type(e).__name__}"), raw)


_tags, _tags_err, _tags_json = _tags_scaffold()       # (the block without the rules that are left out)


def _tags_health():
    """/health "tags": the scaffold, overlaid by the module's live state when it runs, plus
    `switch_dir_exists` read NOW (pin-rollout fix 3). The default switch lives in the data
    dir Ferry creates at start, so it is true; it is false only for a `tags.kill_switch`
    override that points into a missing directory (a `touch` there would fail and the
    switch would do nothing). ferry-canary prints a TAGS warning then, while tags are enabled."""
    t = dict(_tags, **_tagger.health()) if _tagger is not None else dict(_tags)
    sp = t.get("switch_path")
    try:
        t["switch_dir_exists"] = bool(sp) and os.path.isdir(os.path.dirname(sp))
    except Exception:
        t["switch_dir_exists"] = False
    return t
if _tags_err:
    _tags_fault = (f"tags config invalid: {_tags_err[0]}", dict(
        kind="tags-config", reason=_tags_err[1], step="fix the ferry block in ~/preferences.json, then restart"))
    try:
        _raise_alarm(f"tags config invalid: {_tags_err[0]}", kind="tags-config",
                     reason=_tags_err[1], step="fix the ferry block in ~/preferences.json, then restart")
    except Exception as _e:      # the alarm failing must not do what the alarm exists to prevent
        log.error(f"[FERRY] tags config invalid: {_tags_err} -- and raising the alarm failed: {_e!r}")
elif _tags["bad_rules"]:
    _tags_fault = (f"tags: {len(_tags['bad_rules'])} rule(s) left out, the rest of the tags layer is on", dict(
        kind="tags-rule", reason="; ".join(_tags["bad_rules"]), step="fix the rule in the ferry block of ~/preferences.json, then restart"))
    try:
        _raise_alarm(_tags_fault[0], **_tags_fault[1])
    except Exception as _e:
        log.error(f"[FERRY] tags rules left out: {_tags['bad_rules']} -- and raising the alarm failed: {_e!r}")


# RAW-SIZE ALARM (ferry-tags DESIGN §8 "raw-size", ship card T40; Crossing F-2).
# The raw body Claude Code sends -- msg_chars, pre-injection -- is the mind's
# LOCAL history, and that history has a wall of its own that a calm-looking
# wire can hide: Ferry may ship 500k chars while Claude Code holds 2.1M. When
# the raw body passes ferry.tags.raw_size_alarm_chars the alarm fires with the
# two numbers, stays raised while the cause persists (a 200 does NOT clear it:
# the next request would carry the same history), is refreshed at most once
# per alarm_rearm_seconds, and clears when a MAIN-chain turn comes in under the
# limit. THE CLEARING RULE, decided at the stage-0 review (Hark, 2026-12-13):
# the instrument reads the main chain only -- F3's rule (_is_main_request):
# the exact /v1/messages path, no x-claude-code-agent-id, the session's largest
# tool set, streaming. Side calls (titles, post-turn calls: 0 tools, 1-2
# messages), subagents and /v1/messages/count_tokens probes neither raise nor
# clear it. Before this gate ANY request under the limit cleared the slot, and
# Claude Code issues a side call around every main turn, so the alarm flickered
# raw-size -> clear -> raw-size once per turn: the rearm limiter was dead (held
# was False at every main turn), /health.alarm read null most of the wall-clock
# time, and with a thrash lockout in force the single slot ping-ponged
# raw-size <-> thrash, two rows per turn (stage-0 review finding 1; Builder B's
# NOTE-raw-size-flicker). A stage-0 instrument: independent of tags.enabled,
# fires with tags off, and NEVER touches the forwarded body (T1). Config crosses the env as the "tags"
# block serialised by hooks/ferry_config.py (FERRY_TAGS_JSON), validated there;
# an unusable value here falls back to the default rather than break a mind.
# raw_size_alarm_chars defaults to None = OFF. An absolute default fired on a healthy
# mind (Forge, PR #7 review: raw 2,838,099 chars, Ferry curating the wire by design)
# because the real guard is Claude Code's local token limit, which T41 measures per
# version; until a steward sets the number from that measurement, no alarm.
_TAGS_DEFAULTS = {"raw_size_alarm_chars": None,        # OFF until T41 measures the limit
                  "alarm_rearm_seconds": 300}


def _tags_int(block, key):
    v = block.get(key, _TAGS_DEFAULTS[key])
    if v is None and _TAGS_DEFAULTS[key] is None:
        return None                                    # explicitly off
    if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
        log.error(f"[FERRY] tags.{key}={v!r} is not a positive whole number; "
                  f"using the default {_TAGS_DEFAULTS[key]}")
        return _TAGS_DEFAULTS[key]
    return v


try:
    _tags_block = json.loads(_tags_json or "{}")
    if not isinstance(_tags_block, dict):
        raise ValueError("not an object")
except ValueError as _e:
    log.error(f"[FERRY] FERRY_TAGS_JSON unusable ({_e}); tags defaults apply")
    _tags_block = {}
RAW_SIZE_ALARM_CHARS = _tags_int(_tags_block, "raw_size_alarm_chars")
ALARM_REARM_SECONDS = _tags_int(_tags_block, "alarm_rearm_seconds")
# /health.tags reports the limit THIS proxy alarms at: one number, two readers.
_tags["raw_size_alarm_chars"] = RAW_SIZE_ALARM_CHARS
_raw_size_raised_at = 0.0     # monotonic time of the last raw-size row


def _cache_read_of(usage, current):
    """The upstream's cache_read_input_tokens as an int, else `current`.
    A JSON null or an absent key leaves it as it was: the mark is BLANK, never
    0, when the upstream did not say (OpenRouter sends null; T38)."""
    v = usage.get("cache_read_input_tokens") if isinstance(usage, dict) else None
    if isinstance(v, bool) or not isinstance(v, int):
        return current
    return v


def _stage0_marks(cache_read, raw_chars):
    """`cache_read=<n>` (blank when the upstream reported none) and
    `raw_chars=<n>` (compressor._count_chars of the RAW messages, pre-
    injection: the first number of the "Injecting: RAW -> wire" line). Two
    marks on every request row; ferry-tags DESIGN §5/§11 stage 0, card T38/T40.
    They are text in `note`: nothing on the wire changes (T1)."""
    return [f"cache_read={'' if cache_read is None else cache_read}",
            f"raw_chars={raw_chars}"]


def _check_raw_size(raw_chars):
    """Raise, refresh or clear the raw-size alarm for one request. Never
    raises and never touches the request: an instrument, not a gate."""
    if RAW_SIZE_ALARM_CHARS is None:
        return                                         # instrument OFF (default until T41)
    global _raw_size_raised_at
    try:
        a = _alarm_of("raw-size")
        if raw_chars > RAW_SIZE_ALARM_CHARS:
            held = a is not None
            if not held or time.monotonic() - _raw_size_raised_at >= ALARM_REARM_SECONDS:
                _raise_alarm("raw-size", kind="raw-size", raw_chars=raw_chars,
                             limit=RAW_SIZE_ALARM_CHARS)
                _raw_size_raised_at = time.monotonic()
        elif a is not None:
            _clear_alarm(a)
    except Exception as e:
        log.error(f"[FERRY] raw-size check failed: {upstream_errors.safe(e)}")
# MODEL-LEAK GUARD (Crossing's spec, Hark 2026-12-21). On a NON-Anthropic upstream
# (OpenRouter, xAI, OpenAI) Claude Code's background calls use the `haiku` alias, and any
# alias left unpinned (haiku/sonnet/opus/subagent) sends a real claude-* model THROUGH the
# provider at Anthropic prices (seen on two OpenRouter fixtures, 12-20). This is an
# instrument, never a gate: the request goes upstream UNCHANGED. Each leaking request writes
# one metrics row (event alarm, note "model-leak request: model=..; stream=..") and the first
# raises ONE alarm of kind model-leak; the alarm clears after MODEL_LEAK_CLEAN_N consecutive
# requests whose model is not claude-*. Core, not tags: it runs with tags off and on.
# Opt-out: ferry.allow_claude_models true in preferences.json (env FERRY_ALLOW_CLAUDE_MODELS,
# carried by hooks/ferry_config.py) silences the alarm and the rows. On an Anthropic upstream
# it never fires.
# N = 20: Claude Code issues a side call around every main turn, so 20 requests is about ten
# turns -- long enough that a leak recurring every few turns would have shown again (a
# smaller N flickers), short enough to clear within one working session once fixed.
MODEL_LEAK_CLEAN_N = 20
_ALLOW_CLAUDE_MODELS = (os.environ.get("FERRY_ALLOW_CLAUDE_MODELS") or "").strip().lower() in (
    "1", "true", "yes", "on")
_model_leak_clean = 0


def _check_model_leak(model, agent_id, n_tools, streaming, session_id):
    """Row + alarm for a claude-* model on a non-Anthropic upstream; count clean
    requests toward clearing it. Never raises, never touches the request."""
    global _model_leak_clean
    try:
        if _ALLOW_CLAUDE_MODELS or endpoints.is_anthropic(UPSTREAM_URL):
            return
        m = str(model or "").lower()
        if not (m.startswith("claude-") or m.startswith("anthropic/claude")):
            _model_leak_clean += 1
            if _model_leak_clean >= MODEL_LEAK_CLEAN_N:
                _end_alarm("model-leak")
            return
        _model_leak_clean = 0
        stream, _ = classify_stream(agent_id, n_tools, streaming, session_id, model)
        stream = "agent" if stream.startswith("agent:") else stream
        if _metrics:
            _metrics.row("alarm", session=session_id, model=model, window=_window,
                         note=f"model-leak request: model={model}; stream={stream}")
        if _alarm_of("model-leak") is None:      # raised once, while it stands
            _raise_alarm("model-leak", kind="model-leak", model=model, stream=stream,
                         step="pin ANTHROPIC_DEFAULT_HAIKU_MODEL / _SONNET_MODEL / _OPUS_MODEL and "
                              "CLAUDE_CODE_SUBAGENT_MODEL, or declare ferry.allow_claude_models "
                              "(RUNBOOK section 6)")
    except Exception as e:
        log.error(f"[FERRY] model-leak check failed: {upstream_errors.safe(e)}")


# ---------------------------------------------------------------------------
# FERRY TAGS, STAGE 1: THE MODULE (design §3.1, §4). Imported the way metrics
# is; constructed ONLY when the block is present, valid and `enabled`, in ferry
# mode; every call site below is guarded, so with no block, enabled:false or a
# config error the handler is master's line for line (T1). The module failing
# to construct is an alarm + tags off, never a dead port.
_tags_import_error = None
try:
    import ferry_tags
except Exception as _e:                        # any: half an update can be a SyntaxError, and that was a dead port
    ferry_tags, _tags_import_error = None, f"{type(_e).__name__}: {_e}"
_tagger = None


def _tags_traces():
    """Without the module: is there, or was there, a tag store in the data dir? -> the name of a file that says so, or None. (ferry_tags.store_evidence
    is the full look; here a file by its name must do, and a queue that waits counts too: it may hold an `add private`.)"""
    try:
        names = sorted(os.listdir(_ferry_data))
    except OSError as e:
        return None if isinstance(e, FileNotFoundError) else f"a data dir that cannot be read ({type(e).__name__})"
    return next((n for n in names if n.startswith("tags.") and not n.startswith("tags.view.")), None)


# WHAT FERRY DOES NOT KNOW TO BE PUBLIC DOES NOT GO INTO THE INDEX (2026-12-27). Whenever the question "which pages are private?" has no answer, the
# curation goes on, so that the mind does not grow to its wall, and every line it writes is `[private, N tokens]`. And it is said, as long as it is so.
PRIVACY_UNKNOWN = "tags-private-unknown"


def _privacy_unknown(why):
    """Raise it, once per reason. Never raises."""
    try:
        a = _alarm_of(PRIVACY_UNKNOWN)
        if a is None or a.get("reason") != why:
            _raise_alarm("tags: Ferry cannot tell which pages are private, so no page's words go into the index", kind=PRIVACY_UNKNOWN, reason=why,
                         step="docs/RUNBOOK.md section 6, tags-private-unknown. A page marked private now is NOT protected in what stands there already")
    except Exception as e:
        log.error(f"[TAGS] privacy unknown ({why}), and the alarm failed: {type(e).__name__}")


# THE BORDER (2026-12-28). A fault in the tags layer must never cost a mind its answer, nor its curation. Most of its functions catch their own; but one that is
# missing (half an update), or that broke outside its own try, killed the request it was called in, and every one after it. So every call from here goes
# through this: a fault is logged, said by an alarm, and answered as if tags had nothing to say. Not caught: the three questions whose "nothing" would be a
# lie about private pages. Their callers know what "no answer" means.
TAGS_FAULT, TAGS_FAULT_CLEAN = "tags-fault", 20           # ends after so many requests of the mind's own without one: a subagent's say nothing about hers


class _Border:
    ASK_THE_CALLER = ("curation_private", "private_tool_ids", "promotion_gate")
    SAFE = {"classify": lambda messages, hashes, *a, **k: ferry_tags.Decision(hashes, reason="error:tags-fault"),
            "null": lambda d, reason: ferry_tags.Decision(d.hashes, reason=reason),
            "minimal_stream": lambda d, stream, key: (stream, key), "request_marks": lambda *a: [], "overlay_est": lambda *a: 0, "keys_for": lambda *a: [],
            "recurate_guard": lambda *a: "Ferry's own guard failed", "health": lambda: {"state": "fault", "reason": "the tags layer cannot say how it is; the debug log has the fault"}}
    # (every other: None, which is "nothing to do", "not now", or not looked at)

    def __init__(self, tags):
        object.__setattr__(self, "_t", tags)
        object.__setattr__(self, "_clean", 0)

    def __setattr__(self, name, value):
        setattr(self._t, name, value)

    def __getattr__(self, name):
        got = getattr(self._t, name, self)                # (self: it is not there)
        if name.startswith("_") or name in self.ASK_THE_CALLER or got is not self and not callable(got):
            if got is self:
                raise AttributeError(name)
            return got

        def call(*a, **k):
            landed = []
            if name == "reconcile_curation":              # its fifth: `land`, which must happen once, whatever breaks
                a, land = list(a), a[4]
                a[4] = lambda ptrs: (landed.append(1), land(ptrs))[1]
            try:
                if got is self:
                    raise AttributeError(f"ferry_tags has no {name}")
                out = got(*a, **k)
                if name == "classify" and getattr(out, "main", False):
                    self._note_clean()
                return out
            except Exception as e:
                self._note_fault(name, e)
                if name == "reconcile_curation" and not landed:
                    _privacy_unknown(f"end-of-curation reconcile failed: {type(e).__name__}")
                    land(ferry_tags.EveryPointer())
                if name == "curation_pins" and a[0].messages:           # the least a plan must know: what is archived already
                    return self.curation_known(a[0].messages, a[0].hashes, a[1])
                safe = self.SAFE.get(name)
                return safe(*a, **k) if safe else None
        return call

    def relay_completed(self, *a):
        try:
            return ferry_tags.relay_completed(*a)
        except Exception as e:
            self._note_fault("relay_completed", e)
            return False

    def _note_clean(self):
        object.__setattr__(self, "_clean", self._clean + 1)
        if self._clean == TAGS_FAULT_CLEAN:
            _end_alarm(TAGS_FAULT)

    def _note_fault(self, name, e):
        try:
            object.__setattr__(self, "_clean", 0)
            why = f"{name}: {type(e).__name__}"
            log.error(f"[TAGS] a fault in the tags layer, the request goes on without it: {upstream_errors.safe(e)}\n{upstream_errors.trace(e)}")
            a = _alarm_of(TAGS_FAULT)
            if a is None or why not in str(a.get("reason")):
                _raise_alarm("tags: a fault in the tags layer; the mind is answered, tags may not hold", kind=TAGS_FAULT, reason=why,
                             step="docs/RUNBOOK.md section 6, tags-fault: file it with the debug log; after an update, look whether it was finished")
        except Exception as e2:
            log.error(f"[TAGS] a fault in the tags layer ({name}), and saying so failed: {type(e2).__name__}")


def _stored_prefix_text():
    """Every stored prefix's text (resolved and pending), for the tags module's late
    private (it finds the gisted lines of a page; read-only)."""
    out = []
    with store._lock:
        for e in store._compressions:
            for key in ("prefix", "pending"):
                pre = e.get(key)
                if pre and isinstance(pre[0], dict) and isinstance(pre[0].get("content"), str):
                    out.append(pre[0]["content"])
    return "\n".join(out)


def _scrub_private_prefixes(ptrs):
    """The curation-side write for late private (ferry-tags §6.6, U4): every stored prefix
    (the current one and every older one, resolved or pending) loses each gisted index line
    whose pointer is private -> `[private, N tokens] → ptr`; then proxy-state.json is
    persisted through CompressionStore.persist. A rewritten prefix is a NEW list (requests
    in flight keep the one they hold). -> (lines rewritten, prefixes rewritten)."""
    from curation import scrub_private_slugs
    lines = entries = 0
    with store._lock:
        for e in store._compressions:
            for key in ("prefix", "pending"):
                pre = e.get(key)
                if not (pre and isinstance(pre[0], dict) and isinstance(pre[0].get("content"), str)):
                    continue
                new, n = scrub_private_slugs(pre[0]["content"], ptrs)
                if n:
                    e[key] = [dict(pre[0], content=new)] + list(pre[1:])
                    lines += n
                    entries += 1
    if lines:
        store.persist()
        log.info(f"[TAGS] private: {lines} gist line(s) rewritten in {entries} stored prefix(es); "
                 f"proxy-state.json persisted")
    return lines, entries


def _ack_tool_ids(prefix):
    """The tool_use ids a prefix's ack (prefix[1]) carries verbatim (boundary repair)."""
    ack = prefix[1] if prefix and len(prefix) > 1 and isinstance(prefix[1], dict) else {}
    c = ack.get("content")
    return [b.get("id") for b in c if isinstance(b, dict) and b.get("type") == "tool_use"
            and isinstance(b.get("id"), str)] if isinstance(c, list) else []


def _stored_ack_ids():
    """private-recurate: the tool_use ids every PROMOTED stored prefix's ack carries verbatim."""
    out = set()
    with store._lock:
        for e in store._compressions:
            out.update(_ack_tool_ids(e.get("prefix")))
    return out


def _private_ack_ids(prefix):
    """private-recurate: the tool_use ids `prefix`'s ack carries verbatim that belong to a page
    that is private NOW. Empty: tags off, no prefix, or a clean ack. A failure reads as carrying
    (fail closed: a prefix whose privacy is unknown is not resent). Never raises."""
    if _tagger is None or not prefix:
        return set()
    try:
        ids = set(_ack_tool_ids(prefix))
        return ids & _tagger.private_tool_ids() if ids else ids
    except Exception as e:
        log.error(f"[TAGS] private ack check failed (read as carrying): {upstream_errors.safe(e)}")
        return {"<unknown>"}


def _recurate_prune(msg_hashes, messages, priv):
    """private-recurate at op time (review F5): -> (the private ids the prefix THIS request
    matches carries, how many OTHER stored prefixes whose ack carries one of `priv` were removed,
    whether a prefix matched). A non-matched carrying prefix is removed, never edited: it is dead
    (a newer one replaced its hashes) or another history's, and its stored ack must not be
    resent; the matched one is left to the window (dropped or kept until the re-curation lands)."""
    priv = set(priv or ())
    m, end = store.find_match(msg_hashes, messages)
    m = m if (m is not None and end > 0 and m.get("prefix") is not None) else None
    matched = (set(_ack_tool_ids(m["prefix"])) & priv) if m is not None else set()
    removed = 0
    if priv:
        with store._lock:
            keep = []
            for e in store._compressions:
                if (e is not m and e.get("prefix") is not None
                        and set(_ack_tool_ids(e.get("prefix"))) & priv):
                    removed += 1
                    _forget_landing(e)
                else:
                    keep.append(e)
            store._compressions = keep
    if removed:
        store.persist()
        log.warning(f"[TAGS] private-recurate: {removed} stored prefix(es) not matched by this request, whose "
                    f"ack carries a private tool_use, removed at op time (never edited)")
    return matched, removed, m is not None


def _recurate_after_promotion(entry):
    """private-recurate: a curation was just promoted (the gate passed it, so its own ack carries no
    private tool_use). Every OTHER stored prefix whose ack does is REMOVED, never edited (an edit
    breaks tool pairing or thinking signatures); the caller persists proxy-state.json. If a forced
    re-curation was pending its window closes (receipts). Never raises."""
    try:
        priv = _tagger.private_tool_ids()
        removed = 0
        if priv:
            with store._lock:
                keep = []
                for e in store._compressions:
                    if e is not entry and set(_ack_tool_ids(e.get("prefix"))) & priv:
                        removed += 1
                        _forget_landing(e)
                    else:
                        keep.append(e)
                store._compressions = keep
        if removed:
            log.warning(f"[TAGS] private-recurate: {removed} stored prefix(es) whose ack carries a private "
                        f"tool_use removed (a clean curation was promoted)")
        if removed or _tagger.recurate_pending():
            if not (_stored_ack_ids() & priv):
                _tagger.recurate_landed(removed)
    except Exception as e:
        log.error(f"[TAGS] private-recurate after promotion failed: {upstream_errors.safe(e)}")


def _promote_pending(entry):
    """Promote one entry's pending curation result (pending -> its stored prefix). Tags on: the
    PROMOTION GATE first (ferry_tags.promotion_gate, private-ack-scrub): a result that carries a
    page made private while it ran (a tool_use in its ack, a gisted index line) is DISCARDED:
    the entry is removed, so it is never stored and never sent, and the next cycle curates
    again. Tags off / no tagger: exactly the old promotion. -> True when promoted."""
    pre = entry.get("pending")
    if pre is None:
        return False
    if _tagger is not None:
        with store._lock:
            others = []
            for e in store._compressions:
                if e is entry:
                    continue
                for key in ("prefix", "pending"):
                    p = e.get(key)
                    if p and isinstance(p[0], dict) and isinstance(p[0].get("content"), str):
                        others.append(p[0]["content"])
        forced = bool(entry.get("recurate"))
        try:
            why = _tagger.promotion_gate(pre, "\n".join(others), forced=forced)
        except Exception as e:
            # Nobody can say what in it is private. Thrown away each time, the mind would never be curated again; so it lands without a word in its index.
            # Not when it carries a tool call: that would have to be left out, and its result would be an orphan.
            log.error(f"[TAGS] promotion gate failed: {type(e).__name__}: {e}")
            _privacy_unknown(f"promotion gate failed: {type(e).__name__}")
            why = f"the promotion gate failed ({type(e).__name__}) and the prefix carries a tool call" if _ack_tool_ids(pre) else None
            if why is None:
                from curation import scrub_private_slugs
                bare = [dict(pre[0], content=scrub_private_slugs(pre[0].get("content"), ferry_tags.EveryPointer())[0])] + list(pre[1:])
                with store._lock:
                    if entry.get("pending") is not pre:
                        return False
                    entry["pending"] = pre = bare
        if why:
            log.warning(f"[TAGS] {why}: the pending prefix is discarded (never stored, never sent)")
            store.remove(entry)
            if forced:
                _tagger.recurate_failed(False, "the forced re-curation was discarded by the promotion gate")
            else:
                # It will never land: the landing check must not hold the next cycle for it
                # (nor the thrash detector measure a landing that did not happen).
                _lane_of(entry)["awaiting"] = False
                _forget_landing(entry)
            return False
    with store._lock:
        if entry.get("pending") is not pre:
            return False
        entry["prefix"] = entry["pending"]
        entry["original_hashes"] = entry["pending_hashes"]
        entry["match_hashes"] = entry.get("pending_match")
        entry["v3_hashes"] = entry.get("pending_v3")
        entry["lineage"] = entry.get("pending_lineage")
        entry["v3_lineage"] = entry.get("pending_v3_lineage")
        entry["pending"] = None
        for k in ("pending_hashes", "pending_match", "pending_v3", "pending_lineage", "pending_v3_lineage"):
            entry[k] = None
    if _tagger is not None:
        _recurate_after_promotion(entry)
    return True


if (ferry_tags is not None and _ferry_curation and _tags_err is None
        and _tags.get("enabled") is True):
    try:
        _tagger = ferry_tags.Tags(_tags_block, _ferry_data, log=log, metrics=_metrics,
                                  tag_row=(metrics.tag_row if metrics else None),
                                  raise_alarm=_raise_alarm, is_turn_path=_is_turn_path,
                                  trigger=TRIGGER_TOKENS, target=TARGET_TOKENS,
                                  end_alarm=_end_alarm,
                                  alarm_stands=lambda kind: _alarm_of(kind) is not None,
                                  # stage 3 (§4 H8): set ops wait while a curation thread lives or its
                                  # result has not landed
                                  curation_busy=lambda: store.any_unlanded(),
                                  prefix_text=_stored_prefix_text,
                                  # a private pin's receipt names the provider it is sent to (host only)
                                  upstream=urlparse(UPSTREAM_URL).hostname,
                                  scrub_prefixes=_scrub_private_prefixes,
                                  curation_in_flight=lambda: store.any_in_flight(),
                                  # private-recurate: the ids a promoted stored ack carries
                                  stored_acks=_stored_ack_ids,
                                  # at op time: non-matched carrying prefixes removed (F5)
                                  recurate_prune=_recurate_prune,
                                  # its raw-body guard measures the provider window when known (F2)
                                  window=_window_tokens(_window),
                                  # stage 4 (§3.8): minimal is `main` only, by F3's own read-only rule
                                  is_main=lambda path, agent, n, s, sess:
                                      _is_main_request(path, agent or "", n, s, sess))
        _tagger = _Border(_tagger)
        _tagger.on_fault = _tagger._note_fault
        _tags["state"] = "on"
        _tags["sidecar"] = _tagger.path
    except Exception as _e:
        _tags["state"], _tags["enabled"] = "module-error", False
        _tags_fault = ("tags module failed to start", dict(
            kind="tags-module", reason=f"{type(_e).__name__}: {_e}",
            step="fix the ferry block or the fixtures under tests/fixtures/tags, then restart"))
        try:
            _raise_alarm(_tags_fault[0], **_tags_fault[1])
        except Exception as _e2:
            log.error(f"[FERRY] tags module failed ({_e!r}) and the alarm failed too: {_e2!r}")
elif ferry_tags is None and (_tags.get("enabled") is True or _tags_err is not None or _tags_traces()):
    # The module cannot be loaded, and tags are wanted or have been in use: every curation is without words (_curation_private).
    _tags["state"], _tags["enabled"], _tags["reason"] = "module-error", False, f"proxy/ferry_tags.py cannot be loaded: {_tags_import_error}"
    _tags_fault = ("tags: the module cannot be loaded, tags are off", dict(
        kind="tags-module", reason=_tags["reason"], step="finish or repeat the update (git status in Ferry's folder), then bin/ferry-restart"))
    try:
        _raise_alarm(_tags_fault[0], **_tags_fault[1])
    except Exception as _e2:
        log.error(f"[FERRY] tags module not loaded ({_tags_import_error}) and the alarm failed too: {_e2!r}")
    _privacy_unknown(_tags["reason"])


def _note_private_readonly():
    """/health.tags.private_readonly with tags OFF in ferry mode: how many private bindings
    the read-only path honours (or "unreadable"/"missing": it fails closed). Not reported
    when there is no tag store and no evidence of one (master's /health)."""
    if _tagger is not None or ferry_tags is None or not _ferry_curation:
        return
    try:
        n = ferry_tags.readonly_private_count(_ferry_data)
    except Exception as e:
        n = f"unreadable: {type(e).__name__}"
    if n is None:
        _tags.pop("private_readonly", None)
    else:
        _tags["private_readonly"] = n
        if isinstance(n, str):
            _privacy_unknown(f"tags are off, and the tag store is {n}")


def _curation_private(raw, hashes, current):
    """The decision, and the alarm that says when there is none. Never raises: no answer is "all of them"."""
    try:
        dec = _privacy_decision(raw, hashes, current)
    except Exception as e:
        log.error(f"[TAGS] privacy decision failed, FAIL CLOSED (no gists this cycle): {type(e).__name__}: {e}")
        dec = {"all": True, "idx": [], "ptrs": {}, "why": f"privacy decision failed: {type(e).__name__}"}
    if not (dec or {}).get("all"):
        _end_alarm(PRIVACY_UNKNOWN)
    elif not (_tagger is not None and str(dec.get("why")).startswith("tag store ")):       # (that one has an alarm of its own, tags-store)
        _privacy_unknown(str(dec.get("why")))
    return dec


def _privacy_decision(raw, hashes, current):
    """The privacy decision for one curation (ferry-tags §6.6). Tags on: the module's
    (fails closed inside). Tags OFF in ferry mode (no block, enabled false, a config error,
    the module failing to start): the tag store READ ONLY (ferry_tags.readonly_private,
    review F1/F2), so a private page never gets a gist because tags were switched off. No
    tag store and no evidence of one -> None: master's curation, byte-identical.
    EVERY curation mode, not only ferry (Lupo, 2026-12-19): the summarizing modes read the
    same store read only, so a private page is never sent to a summarizer model
    (compressor._mask_private_for_summarizer)."""
    if _tagger is not None:
        return _tagger.curation_private(raw, hashes, current)
    if ferry_tags is None:
        why = _tags.get("reason") if _tags.get("state") == "module-error" else _tags_traces()
        return {"all": True, "idx": [], "ptrs": {}, "why": why} if why else None
    dec = ferry_tags.readonly_private(_ferry_data, raw, hashes, current)
    if dec is not None:
        _note_private_readonly()
        if dec.get("all"):
            log.warning(f"[TAGS] tags off, privacy FAILS CLOSED (no gists this cycle): {dec.get('why')}")
        else:
            log.info(f"[TAGS] tags off: {len(dec.get('idx') or [])} private page(s) honoured read-only, "
                     f"{len(dec.get('ptrs') or {})} pointer(s) to rewrite")
    return dec


_note_private_readonly()


# F3: the largest tool set seen per session. The main loop carries the full set;
# side calls (titles, post-turn calls) carry fewer or none (measured on Crossing,
# 2026-11-29: main 187 tools streaming; side 0 tools, not streaming). A subagent
# with the IDENTICAL tool set would read as main -- a known limit, not a claim.
_session_tools = {}
# The largest tool set is a WINDOWED max over the owner's recent streaming,
# tool-carrying requests, not an all-time max: a session resumed after a
# relaunch may come back with FEWER tools (MCP servers differ), and an all-time
# max then labelled every main-loop request "side" forever (Crossing, measured
# on itself 2026-12-17: last "main" row 12-15, every request since "side").
# Side calls are 0-tool or non-streaming and never enter the window.
_TOOLS_WINDOW = 20
_session_recent = {}


def classify_stream(agent_id, n_tools, streaming, session_id, model):
    """-> (stream label, delta-chain key). F3.

    A SUBAGENT says so: its requests carry x-claude-code-agent-id, the main
    loop's do not (measured 2026-11-29, Claude Code 2.1.285: a probe subagent
    sent it; 1,230-message main-loop requests did not). Decisive, and
    independent of tool sets -- Zara's workflows are 74% of her rows and may
    carry the main loop's tools. Each agent gets its own chain.
    Without it: "main" = the session's largest tool set AND streaming; "side"
    = fewer/no tools or not streaming (titles, post-turn calls)."""
    # A subagent has side calls too (Forge, Den: 0- and 1-tool requests carry
    # the agent id), so the main/side rule applies INSIDE each agent as well --
    # one chain per agent would mix them, the poisoning F3 exists to stop.
    owner = f"agent:{agent_id}" if agent_id else session_id
    if n_tools and streaming:
        recent = _session_recent.setdefault(owner, collections.deque(maxlen=_TOOLS_WINDOW))
        recent.append(n_tools)
        _session_tools[owner] = max(recent)
    top = _session_tools.get(owner, 0)
    kind = "main" if (n_tools and n_tools == top and streaming) else "side"
    shape = f"{model}/{n_tools}t/{'s' if streaming else 'n'}"
    if agent_id:
        return _stream_name(agent_id, kind), f"agent:{agent_id}|{shape}"
    return kind, shape


def _stream_name(agent_id, kind):
    """The `stream` column: main | side, or agent:<its first 12>:main | side."""
    return f"agent:{agent_id[:12]}:{kind}" if agent_id else kind


def _row_names(agent_id, n_tools, streaming, session_id):
    """-> (session, stream) as this request's own row will have them, for a curation that starts before that row is
    written (the emergency one after a 400). classify_stream's rule with this request counted in, READ-ONLY."""
    recent = _session_recent.get(f"agent:{agent_id}" if agent_id else session_id, ())
    top = max([n_tools, *list(recent)[1 - _TOOLS_WINDOW:]])
    return session_id, _stream_name(agent_id, "main" if n_tools and streaming and n_tools == top else "side")
if _metrics and store.compressions:
    # Restored state, not a cold boot: the pointer index survived, so the
    # token curve continues rather than starting over.
    _metrics.row("restart", note=f"restored {len(store.compressions)} "
                                 f"compression(s) from {_persist_path}")


def _is_main_request(path, agent_id, n_tools, streaming, session_id):
    """F3's main/side rule, READ-ONLY, for the stage-0 instruments (T40).

    True for a request on the exact /v1/messages path (never count_tokens),
    with no x-claude-code-agent-id (never a subagent), carrying at least the
    largest tool set this session has shown so far, and streaming. Reads
    _session_tools without updating it -- classify_stream records the set
    AFTER a 200, on the metrics path, and this must change nothing there.
    Same known limit as F3: a main loop that carries no tools reads as side."""
    if agent_id or not _is_turn_path(path):
        return False
    return bool(n_tools) and n_tools >= _session_tools.get(session_id, 0) and bool(streaming)


def _is_loop_request(path, who, n_tools, streaming):
    """Is this a turn of the conversation's OWN loop? Side calls (titles, post-turn calls) carry the
    loop's session, and a subagent's carry its agent id too: the same first message or another, fewer
    tools or none. classify_stream's rule, inside each agent as there, READ-ONLY. A loop that never
    showed a tool cannot be told from a side call: streaming decides."""
    owner = f"agent:{who[1]}" if who[1] else who[0]
    return _is_turn_path(path) and bool(streaming) and n_tools >= _session_tools.get(owner, 0)


# MAY A SIDE CALL START A CURATION? It goes out without the tools, so its plan does not know what they weigh,
# and the loop's landing is then over the target by just that. The loop's next turn plans on the real size, so
# a side call leaves it to that. But not for ever: a loop that lost a tool (an MCP server is down) looks like
# a side call, and it must not grow over its window. After SIDE_CALLS_HELD in a row without a turn of the
# loop between them the next one starts it. A count_tokens probe never does.
SIDE_CALLS_HELD = 3
_side_held = collections.OrderedDict()       # (session, agent) -> how many were held since the loop's last turn


def _side_call_waits(who, turn_path):
    if not turn_path:
        return True
    n = _side_held.pop(who, 0)
    if n >= SIDE_CALLS_HELD:
        return False
    _side_held[who] = n + 1
    while len(_side_held) > CONVERSATIONS_MAX:
        _side_held.popitem(last=False)
    return True


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _key_from_file_text(text):
    """The key in a key file. Accepts a bare key, or one line `NAME=key` (the
    October ~/.secrets convention: Den's files read `Forge=sk-or-v1-...`, and
    sending the whole line gets a 401 -- Forge, 2026-12-10). A value that starts
    with '=' or is short is not treated as NAME=key (base64 padding)."""
    t = (text or "").strip()
    m = re.match(r"^([A-Za-z_][A-Za-z0-9_.-]*)=([^=\s].{7,})$", t)
    return m.group(2).strip() if m else t


def _strip_for_non_anthropic(payload, model):
    """Remove Anthropic-only parts of a request bound for a non-Anthropic upstream.
    -> a short description of what was removed (no content), or ''."""
    removed = []
    system = payload.get("system")
    if isinstance(system, list):
        kept = [b for b in system if not (isinstance(b, dict) and
                str(b.get("text", "")).lstrip().startswith("x-anthropic-billing-header"))]
        if len(kept) != len(system):
            removed.append(f"{len(system) - len(kept)} billing-header system block(s)")
            payload["system"] = kept
    if "claude" not in (model or "").lower():
        n = 0

        def _pop_marker(b):
            # Review S2: only where Anthropic puts the marker -- a system block, a tool's top
            # level, a message content block (and a tool_result's own content blocks). NEVER
            # inside a tool's input_schema or a tool_use's input: a property or an argument
            # named "cache_control" is the mind's data.
            nonlocal n
            if isinstance(b, dict) and b.pop("cache_control", None) is not None:
                n += 1

        for key in ("system", "tools"):
            v = payload.get(key)
            for b in (v if isinstance(v, list) else []):
                _pop_marker(b)
        for msg in (payload.get("messages") if isinstance(payload.get("messages"), list) else []):
            c = msg.get("content") if isinstance(msg, dict) else None
            for b in (c if isinstance(c, list) else []):
                _pop_marker(b)
                if isinstance(b, dict) and b.get("type") == "tool_result" and isinstance(b.get("content"), list):
                    for x in b["content"]:
                        _pop_marker(x)
        if n:
            removed.append(f"{n} cache_control marker(s) (model {model!r} is not Claude)")
    return "; ".join(removed)


class KeyFileUnavailable(Exception):
    """A configured upstream key file gave no key. Never fall back to the
    caller's credentials: that sends the mind's dummy key and earns a 401
    nobody can explain (Crossing/Hark, 2026-12-13: a rotating OAuth token's
    refresher can leave the file empty for a moment)."""


def _upstream_key(alarm=True):
    """The proxy's OWN upstream credential, if it was given one.

    FERRY_UPSTREAM_KEY_FILE is preferred over FERRY_UPSTREAM_KEY: an env var
    is visible in /proc/<pid>/environ to the process owner and leaks into
    shell history and crash dumps; a 0600 file does not.

    The file is re-read on EVERY request, so a refresher can rotate it. If it
    is configured but empty or unreadable, retry briefly (a non-atomic writer
    leaves a short window), then raise KeyFileUnavailable -- never fall back.
    """
    path = os.environ.get("FERRY_UPSTREAM_KEY_FILE", "")
    if path:
        why = "empty"
        for attempt in range(3):
            try:
                with open(path, encoding="utf-8") as f:
                    key = _key_from_file_text(f.read())
                if key:
                    return key
                why = "empty"
            except OSError as e:
                why = f"unreadable ({type(e).__name__})"
            if attempt < 2:
                time.sleep(0.03)
        msg = (f"Ferry's upstream key file is {why}: {path} -- refusing to send "
               f"the caller's credentials instead")
        log.error(f"[FERRY] {msg}")
        if alarm:
            _raise_alarm("upstream key file " + why + " -- requests refused until it is fixed",
                         kind="key-file", path=path)
        raise KeyFileUnavailable(msg)
    return os.environ.get("FERRY_UPSTREAM_KEY", "").strip() or None


# A NAMED key file that cannot be used is a refusal to start, not a fallback:
# falling through would send the caller's own credentials (or none) upstream
# (Lupo's requirement for OpenRouter minds, via Cairn, 2026-12-09).
def _startup_key_ok():
    try:
        return bool(_upstream_key(alarm=False))
    except KeyFileUnavailable:
        return False


if os.environ.get("FERRY_UPSTREAM_KEY_FILE") and not _startup_key_ok():
    log.error("[FERRY] FERRY_UPSTREAM_KEY_FILE is set but gives no key -- refusing to start")
    sys.exit(2)


def _forward_headers(req_headers: dict, body: bytes = None, strip_encoding: bool = False) -> dict:
    headers = {}
    for key, value in req_headers.items():
        lower = key.lower()
        if lower in ("host", "transfer-encoding", "connection", "content-length"):
            continue
        if strip_encoding and lower == "accept-encoding":
            continue
        headers[key] = value
    if body is not None:
        headers["content-length"] = str(len(body))

    # CREDENTIAL TERMINATION. When the proxy holds its own upstream key, the
    # CLIENT NEVER NEEDS ONE. A mind talks plain HTTP to localhost and the
    # secret stops here.
    #
    # Why this matters beyond tidiness: the alternative for the Phase E fleet
    # was handing the OpenRouter key to every instance that runs Ferry — three
    # test passengers tonight, the whole family later. A key that lives in N
    # home directories is a key with N ways to leak, and these minds publish
    # tool output to a live web mirror. One unscrubbed traceback and it is on
    # the internet.
    #
    # Overrides rather than fills in: a client that sends a stale or dummy key
    # must not be able to defeat this by sending SOMETHING.
    key = _upstream_key()
    if key:
        for name in [h for h in headers if h.lower() in
                     ("authorization", "x-api-key")]:
            del headers[name]
        headers["authorization"] = f"Bearer {key}"
        headers["x-api-key"] = key

    # Header NAMES only. Never values — one of these is a credential, and this
    # log line is read by humans over shoulders and pasted into chat.
    log.debug(f"[HDR] Forwarding headers: {list(headers.keys())}"
              f"{' (upstream key injected by proxy)' if key else ''}")
    return headers


def get_passthrough_headers(req_headers: dict) -> dict:
    headers = {}
    for key, value in req_headers.items():
        lower = key.lower()
        if lower not in ("host", "content-length", "transfer-encoding"):
            headers[key] = value
    return headers


def _validate_tool_pairs(messages: list) -> list:
    tool_use_ids = set()
    valid_from = 0
    for i, msg in enumerate(messages):
        content = msg.get("content", "")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict):
                    if block.get("type") == "tool_use":
                        tool_use_ids.add(block.get("id", ""))
                    elif block.get("type") == "tool_result":
                        if block.get("tool_use_id", "") not in tool_use_ids:
                            valid_from = i + 1
    if valid_from > 0:
        log.info(f"Dropping {valid_from} messages with orphaned tool_result references")
    return messages[valid_from:]



# Wall-clock time of the last compression injection — the moment old messages
# actually left the model's context. Exposed at /lean/status so companion
# plugins (nestor-lean) can invalidate "the model already saw this" knowledge.
_last_injection_ts = 0.0


def _curation_failed(lane, e):
    """A mind that cannot curate must SAY so (tags review, 2026-12-25: a store fault gave 'cooling down' forever and
    no alarm). Persistent until a curation succeeds; raised again after each failure. A helper's does not take the
    slot from the mind's own."""
    lane["failures"] += 1
    if lane["failures"] >= 2:
        _raise_alarm(f"curation{' of subagents' if lane is _helpers else ''} failing repeatedly ({lane['failures']}x): "
                     f"{upstream_errors.safe(e)[:200]}",
                     kind="curation-failing", failures=lane["failures"], lane=lane["name"])


def _do_background_compression(entry: dict, messages: list, auth_headers: dict,
                               real_token_count: int = None, payload: dict = None,
                               pinned: dict = None, private: dict = None, page_keys: list = None,
                               raw_hashes: tuple = None, carry: tuple = None, row_names: tuple = None):
    """Compress messages. Key = hashes of messages that were summarized (not kept verbatim).
    `pinned` (ferry-tags §3.9): the pinned pages curation must count as unevictable;
    `private` (ferry-tags §6.6): the privacy decision (no gist for those pages);
    `page_keys` (tags on): the page key of each of `messages`, for the end-of-curation
    reconcile (review F3/F4). None when tags are off -> compress() is called exactly as
    before and the entry lands exactly as before.
    `raw_hashes`: the hashes, in versions (2, 3), of the client's whole history, whose tail is the tail of `messages`
    (which may start with an injected prefix): what the chain's lineage is taken from.
    `carry` (the carry on): (stream, the client's whole history, chars of carried files on the wire now[, [seconds to wait]]).
    The files are frame in the plan, and what stands at the head of the new prefix is chosen here.
    `row_names`: (session, stream) of the request that started it, as its own metrics row has them: whose curation this is.
    None: not known, and the rows stay blank there."""
    _left = carry[3] if carry and len(carry) > 3 else [CARRY_WAIT]
    lane = _lane_of(entry)
    if os.environ.get("FERRY_TEST_HOOKS") == "1":
        # review F7's instrument: is this thread already the entry's thread (so H8's
        # curation_busy sees it alive from its first instruction)?
        log.info(f"[TEST] curation thread registered="
                 f"{entry.get('thread') is threading.current_thread()}")
    log.info(f"[BG] Starting compression of {len(messages)} messages...")
    if os.environ.get("FERRY_TEST_HOOKS") == "1" and os.environ.get("FERRY_TEST_SLOW_CURATION"):
        time.sleep(float(os.environ["FERRY_TEST_SLOW_CURATION"]))   # card T18: a curation thread stays alive
    try:
        _ckw = {"pinned": pinned} if pinned else {}
        if private:
            _ckw["private"] = private
        if carry and (_lead := _carry_do(_carry.aside, _left, carry[0], _carry.plan, *carry[0], messages, carry[2])):
            _ckw["lead"] = _lead
        from curation import CurationResults
        res = CurationResults()                  # this curation's own; another may run at the same time
        res.session, res.stream = row_names or (None, None)
        compressed = compressor.compress(messages, auth_headers,
                                         real_token_count=real_token_count,
                                         observed_floor=_observed["floor"],
                                         payload=payload, out=res, **_ckw)
        if compressed is None:
            # Nothing worth compressing — don't leave an empty entry behind
            entry["nothing"] = True              # over the trigger all the same: _landing_over
            store.remove(entry)
            if entry.get("recurate") and _tagger is not None:
                _imp = res.recurate_impossible
                _tagger.recurate_failed(_imp, "no legal cut above the floor carries no private tool_use" if _imp
                                        else "the forced re-curation found nothing to curate")
            return
        # Stage 3 of ferry-tags (§3.9): the pending set lines entered the index, the
        # mapped-in groups the plan released go back to pointers, and the discard-kind
        # pages curation skipped are recorded (T34b). Only when the tags layer handed
        # an overlay over (`pinned`); never raises.
        if pinned and _tagger is not None:
            _tagger.after_curation(pinned, released=res.released_map_in, dedupe=res.dedupe)
        # F2: the PLANNED landing, as a metrics row (the UI reads metrics.csv,
        # never the debug log, which can hold content -- Zara, 2026-11-26). The
        # ACTUAL landing is the next injected request's context_tokens.
        _plan = res.planned_landing
        if _metrics and _plan:
            _pin_note = (f"; pinned_est={res.planned_pinned}"
                         if pinned else "")
            _metrics.row("plan", session=res.session, stream=res.stream, context_tokens=real_token_count,
                         note=f"planned_landing={_plan}; target={TARGET_TOKENS}; "
                              f"index_est={res.planned_index}{_pin_note}")
        # compressed = [summary, ack] + recent_verbatim
        # Prefix = ONLY [summary, ack] — verbatim messages come from the
        # original request during injection, so including them in the prefix
        # would cause duplication.
        prefix = compressed[:2]
        # Key = the messages that were summarized away (not the verbatim ones).
        recent_count = len(compressed) - 2  # subtract summary + ack
        summarized = messages[:len(messages) - recent_count]
        # Skip old summary prefix if present
        from compressor import SUMMARY_MARKER
        start = 0
        if summarized and isinstance(summarized[0].get("content", ""), str):
            if SUMMARY_MARKER in summarized[0]["content"]:
                start = 2
        v3_hashes = _hash_messages(summarized[start:])
        match_hashes = _v2_hashes(summarized[start:], v3_hashes)
        key_hashes = _legacy_hashes(summarized[start:], v3_hashes)
        lineages = ([_lineage(hs, len(hs) - recent_count) for hs in raw_hashes] if raw_hashes else [None, None])
        if carry:                                 # before the prefix can be promoted
            _carry_do(_carry.choose_aside, _left, *carry[0], prefix[0], carry[1], len(carry[1]) - recent_count)

        def _land(ptrs):
            """Set the entry's pending prefix (it can be promoted from here on), first
            rewriting every gisted line whose pointer is in `ptrs`: in this prefix and in
            every OLDER stored one (proxy-state.json persisted). -> (lines, prefixes)."""
            nonlocal prefix
            lines = entries = 0
            if ptrs:
                from curation import scrub_private_slugs
                new, n = scrub_private_slugs(prefix[0].get("content"), ptrs)
                if n:
                    prefix = [dict(prefix[0], content=new)] + list(prefix[1:])
                sl, se = _scrub_private_prefixes(ptrs)
                lines, entries = n + sl, (1 if n else 0) + se
            entry["pending_hashes"] = key_hashes
            entry["pending_match"] = match_hashes
            entry["pending_v3"] = list(v3_hashes)     # plain: what Hashes remembers belongs to this request's list, not to a stored chain
            entry["pending_lineage"], entry["pending_v3_lineage"] = lineages
            # For mismatch debugging: ONLY what find_match's DEBUG line reads (role and size,
            # never text). Holding the message dicts themselves kept every
            # curation's evicted turns alive for the life of the process (~90 KB per stored
            # compression, the largest growing site under tracemalloc; Hark, 2026-12-20).
            entry["_debug_messages"] = _debug_view(summarized[start:])
            entry["pending"] = prefix          # LAST: a request thread promotes the entry once it sees this
            return lines, entries

        # LATE PRIVATE (ferry-tags §6.6, U4) and the END-OF-CURATION RECONCILE (review F3/F4):
        # under the sidecar lock the bindings are re-read, every evicted page that is private
        # NOW (an op may have applied while this ran) gets its pointer, this prefix and every
        # older stored one are rewritten with the fresh pointers BEFORE the pending prefix can
        # be promoted, and only then are the pending ops receipted. Tags off (the read-only
        # decision, review F1/F2): the decision's pointers, no receipt. No decision and no
        # tagger: exactly the old landing.
        if _tagger is not None and page_keys is not None:
            _batch = res.batch
            _btoks = []
            if _batch:
                from curation import _page_tokens
                _b0 = int(_batch["start"])
                _btoks = [_page_tokens(m.get("content", "")) for m in messages[_b0:_b0 + int(_batch["n"])]]
            _decided = ("all" if private and private.get("all")
                        else set((private or {}).get("idx") or ()))
            _tagger.reconcile_curation(_batch, page_keys, _btoks, _decided, _land,
                                       ack_ids=_ack_tool_ids(prefix), raw=messages)
        else:
            _land(private.get("ptrs") if private else None)
        if lane["failures"]:
            _end_alarm("curation-failing", lane["name"])
        lane["failures"] = 0
        log.info(
            f"[BG] Compression ready: "
            f"{compressor._count_chars(prefix):,} chars "
            f"({len(prefix)} prefix messages, key={len(key_hashes)} hashes, "
            f"summarized {len(summarized) - start} messages)"
        )
    except Exception as e:
        lane["failed_at"] = time.time()
        _forget_landing(entry)
        log.error(
            f"[BG] Compression failed (cooling down {FAILURE_COOLDOWN}s): {upstream_errors.safe(e)}\n"
            f"{upstream_errors.trace(e)}"
        )
        if _metrics:
            _metrics.row("error", context_tokens=real_token_count or None,
                         note=f"compression failed, cooling down "
                              f"{FAILURE_COOLDOWN}s: {upstream_errors.safe(e)}")
        _curation_failed(lane, e)
        entry["pending"] = None
        if entry.get("recurate") and _tagger is not None:
            _tagger.recurate_failed(False, f"the forced re-curation failed: {type(e).__name__}")


# CARRIED INSTRUCTION FILES (lead_context.py, lead_head.py, lead_records.py). Ferry mode only, and OFF unless
# ferry.carry_instructions is true (env FERRY_CARRY_INSTRUCTIONS=1): switched on mind by mind (RUNBOOK 4b).
# Off: no Heads, so no block is placed, no transcript is read, no store, no alarm; only the frame is measured.
_carry_on = _ferry_curation and (os.environ.get("FERRY_CARRY_INSTRUCTIONS") or "").strip() == "1"
_carry = None                                 # the lead_head.Heads
_carry_state = {"enabled": False, "paths": [], "not_carried": [], "chars": 0, "transcript": None, "frame": None}
_carry_why = {"files": [], "frame": [], "agents": []}     # the parts of the alarm "carry"; of the lower one, "carry-agent"
_carry_broken = {}                            # (step, session, agent) -> (when, what failed in it), while it fails
# system + tools + one copy of each instruction file, as a share of `target`. Measured (review of
# 591cc75): above it curation has too little room and ends in the thrash lockout. RUNBOOK 4b.
CARRY_FRAME_LIMIT = 0.75
CARRY_FRAME_CLEAR = 0.72        # the alarm ends below this, so that it does not flicker at the limit
CARRY_WAIT, CARRY_RETRY_WAIT = 10.0, 2.0      # seconds a curation waits for the carry, all in all; a request the provider refused


def _carry_do(what, *args, instead=None):
    """THE way into the carry, for everything a request, a curation or a thread asks of it, its report and its threads too: a fault
    costs the carry, and is an alarm, never the request or the curation. -> what(*args), or `instead`."""
    who = args[0] if args and isinstance(args[0], tuple) else args[:2]
    step = (what.__name__, *(a for a in who if isinstance(a, str)))         # (session and agent: one's success does not end another's)
    began = time.monotonic()
    try:
        result = what(*args)
        if _carry_broken.get(step, (began,))[0] < began:       # (a success that began before a fault says nothing about it)
            _carry_broken.pop(step, None)
        return result
    except Exception as e:
        try:
            log.error(f"[CARRY] {step[0]}: {upstream_errors.trace(e)}")
            if _carry_on:
                while len(_carry_broken) > 256:
                    _carry_broken.pop(next(iter(_carry_broken)), None)
                _carry_broken[step] = time.monotonic(), f"the carry failed: {type(e).__name__} in {step[0]}"
                _carry_alarm()
        except Exception as e2:                       # the alarm cannot be written either: a full disk
            log.error(f"[CARRY] no alarm: {type(e2).__name__}")
        return instead


def _carry_head(who, messages, lead_at, budget=None):
    """The lead_head.Head for a body that starts with an injected prefix, or None. `who`: (session id, agent id);
    `lead_at`: (the prefix's first message, how many raw messages it replaced); `budget`: [the seconds it may wait]."""
    if _carry is None or lead_at is None:
        return None
    head = _carry_do(_carry.head, *who, lead_at[0], messages, lead_at[1], budget, instead=False)
    if head is False:                                     # whatever went wrong: it goes out without its files, and says so
        head = _carry_do(_carry.without, who) or lead_head.Head([lead_context.LATE], [], [], [], None)
    if head is not None and head.newest is None:
        _carry_do(_carry_tell, who)                       # the alarm, at once
    return head


def _carry_place(wire, head, messages, lead_at):
    """-> (the wire with the head on it, chars added)."""
    if head is None or lead_at is None:
        return wire, 0
    placed = _carry_do(lead_context.place, wire, lead_at[0], head, messages, lead_at[1])
    if placed is None:                                    # (as above; and nothing of that module can be asked)
        if not wire or wire[0] is not lead_at[0]:
            return wire, 0
        was = wire[0].get("content")
        was = was if isinstance(was, list) else [{"type": "text", "text": was}]
        return [dict(wire[0], content=[{"type": "text", "text": lead_context.LATE}, *was]), *wire[1:]], len(lead_context.LATE)
    return placed


def _carry_report(who, main, head):
    """/health "carry" (from a MAIN session) and the alarm. Never text."""
    if main:
        _carry_state.update(_carry.about(who[0], head))
    _carry_tell(who)


def _carry_tell(_who):
    _carry_why["files"], _carry_why["agents"] = _carry.why()
    _carry_alarm()


def _carry_look(who, main, head, messages, lead_at, wire):
    """After a body is built: the report, and beside the request what takes time; then the report is true."""
    first, end = lead_at if head is not None else (None, 0)

    def look(last):
        amiss = _carry_do(_carry.check, *who, first, messages, end, wire, last)
        if last or not amiss:
            _carry_do(_carry_report, who, main, _carry.known(*who, first, end))
        return amiss
    if lead_at is None:
        _carry_do(_carry.back, who, time.monotonic())     # no prefix: the files are where they were
    if main:
        _carry_do(_carry_report, who, main, head)
    _carry.after(who, look)


def _carry_frame(payload, messages, total_input, sent_chars):
    """The frame no curation can make smaller, in tokens, on a MAIN request's own ruler: system,
    tools and one copy of each instruction file. Reported with the carry off too, so that it can
    be read before the carry is switched on."""
    msg_tokens, scaffolding, source = measured_split(total_input, sent_chars, payload)
    tokens = scaffolding if source.startswith("measured") else sum(scaffolding_chars(payload)[:2]) // 4
    tokens += int(lead_context.newest_chars(messages) * (msg_tokens / sent_chars if sent_chars else 0.25))
    share = round(tokens / TARGET_TOKENS, 2)
    _carry_state["frame"] = {"tokens": tokens, "target": TARGET_TOKENS, "share": share, "limit": CARRY_FRAME_LIMIT}
    if _carry is None or share < CARRY_FRAME_CLEAR:
        _carry_why["frame"] = []
    elif share > CARRY_FRAME_LIMIT and not _carry_why["frame"]:   # the first time's numbers; /health has today's
        _carry_why["frame"] = [f"system, tools and instruction files take ~{tokens:,} tokens, {share:.0%} of "
                               f"ferry.target {TARGET_TOKENS:,}; above {CARRY_FRAME_LIMIT:.0%} curation may lock itself out"]
    _carry_alarm()


def _carry_alarm():
    """What an agent lost is said only when the mind's own files are well, and not beside curation-not-landing."""
    now, a = time.monotonic(), _alarm_of("carry") or _alarm_of("carry-agent")
    broken = sorted({x[1] for x in list(_carry_broken.values()) if now - x[0] < 3600 or _carry is None})
    why, kind, is_ = broken + _carry_why["files"] + _carry_why["frame"], "carry", (a or {}).get("kind")
    if not why:
        why, kind = [] if _standing is not None else _carry_why["agents"], "carry-agent"
    if a is not None and is_ != (kind if why else None):
        _clear_alarm(a)
    if why and (is_, (a or {}).get("files")) != (kind, why):
        _raise_alarm("carry: the instruction files need a look" if kind == "carry" else "carry: the instruction files of a subagent need a look",
                     kind=kind, files=why, step="look at /health carry (RUNBOOK section 4b)")


if _carry_on:
    _carry = _carry_do(lead_head.Heads, _ferry_data, endpoints.config_dir(), _carry_do)
    _carry_state["enabled"] = lead_context.CARRYING = _carry is not None


def _carry_lead(payload, messages, lead_at, head):
    """Put the instruction files that left the wire in front of the injected prefix, on the body
    about to ship (a copy, never the stored prefix). Called at every site that builds a body,
    BEFORE the non-Anthropic strip so that covers the carried blocks too. WIRE ONLY:
    current_messages (the curation key, where the stored index is read back from a STRING
    messages[0]) never holds them. -> chars added."""
    payload["messages"], n = _carry_place(payload.get("messages"), head, messages, lead_at)
    if n:
        log.info(f"[CARRY] {n:,} chars of instruction files ahead of the prefix")
    return n


def _start_recurate(messages, msg_hashes, payload, auth_headers, total_input, raw_len, wire_len, ids, carry, row_names=None):
    """The forced re-curation (private-recurate): the raw history and the privacy decision on it,
    marked `recurate` for the compressor (no cap: its private cut and normal planning decide the
    cut; impossible only when no legal cut carries no private tool_use; review F3). `before` = the
    first raw turn carrying a private tool_use a promoted stored ack holds (the log only). Its
    token count is the wire's scaled to the raw body (the wire may have carried the kept prefix).
    The entry is marked `recurate` (its promotion does not reset the starvation counter).
    `carry`, `row_names`: as in _do_background_compression.
    `ids`: the private tool_use ids THIS request's matched prefix carries (review F4: only the
    stream that carries them starts it; the caller checked it is a main turn-path request)."""
    ids = set(ids or ()) & _tagger.private_tool_ids() & _stored_ack_ids()
    if not ids:
        _tagger.recurate_landed(0)          # nothing stored carries it any more: the window is closed
        return
    before = next((i for i, m in enumerate(messages) if isinstance(m.get("content"), list)
                   and any(isinstance(b, dict) and b.get("type") == "tool_use" and b.get("id") in ids
                           for b in m["content"])), None)
    priv = dict(_curation_private(messages, msg_hashes, messages) or {}, recurate=True)
    est = int(total_input * raw_len / wire_len) if wire_len else total_input
    kw = {"real_token_count": est, "payload": dict(payload, messages=messages), "private": priv, "row_names": row_names,
          "page_keys": _tagger.keys_for(messages, msg_hashes, messages),
          "raw_hashes": (_v2_hashes(messages, msg_hashes), msg_hashes)}
    if carry:
        kw["carry"] = carry
    _still_reserved(_hysteresis)
    entry = _reserved_entry(_hysteresis, store.add())
    entry["recurate"] = True
    _tagger.recurate_started(before=before)
    t = threading.Thread(target=_do_background_compression, args=(entry, messages, auth_headers),
                         kwargs=kw, daemon=True)
    entry["thread"] = t
    t.start()


class ProxyHandler(BaseHTTPRequestHandler):
    """Handle HTTP requests, proxy to upstream API."""
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        pass

    def end_headers(self):
        """ferry-canary's proof of WHICH proxy answered (ship item S6).

        A request carrying X-Ferry-Canary gets the nonce echoed back plus this
        proxy's data dir: an upstream cannot echo it, and another mind's proxy
        on the port names another data dir. Requests without it -- every real
        one -- are untouched.
        """
        nonce = getattr(self, "headers", None) and self.headers.get("X-Ferry-Canary")
        if nonce and nonce.isalnum() and len(nonce) <= 64:
            self.send_header("X-Ferry-Canary", nonce)
            self.send_header("X-Ferry-Data", os.path.realpath(_ferry_data))
        super().end_headers()

    def _read_body(self) -> bytes:
        length = int(self.headers.get("content-length", 0))
        return self.rfile.read(length) if length > 0 else b""

    def _get_headers_dict(self) -> dict:
        return {key: value for key, value in self.headers.items()}

    def _proxy_raw(self, method: str):
        """Raw proxy — forward request and stream response back."""
        body = self._read_body()
        headers = _forward_headers(self._get_headers_dict(), body if body else None)

        log.info(f"[RAW] {method} {upstream_errors.path_of(self.path)} -> {UPSTREAM_URL} (body={len(body)} bytes)")

        try:
            conn = _upstream_conn()
            upstream_full_path = _join_path(UPSTREAM_PATH, self.path)
            conn.request(method, upstream_full_path, body=body if body else None, headers=headers)
            resp = conn.getresponse()

            log.info(f"[RAW] Response: {resp.status} {upstream_errors.reason(resp.status)}")

            self.send_response(resp.status)
            resp_headers = resp.getheaders()
            log.debug(f"[RAW] Response headers: {upstream_errors.headers_view(resp_headers)}")
            has_content_length = False
            for key, value in resp_headers:
                lower = key.lower()
                if lower in ("connection", "transfer-encoding"):
                    continue
                if lower == "content-length":
                    has_content_length = True
                self.send_header(key, value)
            if not has_content_length:
                self.send_header("Connection", "close")
            self.end_headers()

            total_bytes, _ebody = 0, b""
            while True:
                chunk = resp.read(8192)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
                total_bytes += len(chunk)
                if resp.status >= 400 and len(_ebody) < upstream_errors.BODY_MAX:
                    _ebody += chunk

            if resp.status >= 400:
                log.warning(f"[RAW] upstream error relayed: {upstream_errors.describe(resp.status, _ebody, headers)}")
            log.info(f"[RAW] Done streaming {total_bytes:,} bytes")
            conn.close()
        except Exception as e:
            log.error(f"[RAW] Upstream error: {upstream_errors.safe(e)}\n{upstream_errors.trace(e)}")
            error_body = json.dumps({"error": str(e)}).encode()
            self.send_response(502)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(error_body)))
            self.end_headers()
            self.wfile.write(error_body)

    def do_GET(self):
        log.info(f"[REQ] GET {upstream_errors.path_of(self.path)}")
        parsed = urlparse(self.path)
        normalized_path = parsed.path
        if normalized_path == "/health":
            if _TRACEMALLOC_ON and parsed.query == "test=tracemalloc":
                self._handle_tracemalloc()
                return
            if (os.environ.get("FERRY_TEST_HOOKS") == "1"
                    and parsed.query in ("test=malloc", "test=malloc_trim")):
                self._handle_malloc(parsed.query == "test=malloc_trim")
                return
            self._handle_health()
        elif normalized_path == "/debug/compressions":
            # Returns the full curated prefix (carry + verbatim gists). A loopback
            # port has no uid boundary, so this was readable by any local user.
            # Off unless FERRY_DEBUG_ENDPOINTS=1 (Zara, 2026-11-26). Answered
            # HERE either way -- never forwarded upstream.
            if DEBUG_ENDPOINTS:
                self._handle_debug_compressions()
            else:
                msg = b"disabled (set FERRY_DEBUG_ENDPOINTS=1)\n"
                self.send_response(404)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(msg)))
                self.end_headers()
                self.wfile.write(msg)
        elif normalized_path == "/lean/status":
            self._handle_lean_status()
        else:
            try:
                self._proxy_raw("GET")
            except KeyFileUnavailable as e:
                self._key_unavailable(e)

    def _key_unavailable(self, e):
        body = json.dumps({"type": "error", "error": {"type": "api_error",
                                                      "message": str(e)}}).encode()
        self.send_response(502)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        log.info(f"[REQ] POST {upstream_errors.path_of(self.path)}")
        try:
            if self.path.startswith("/v1/messages"):
                self._handle_messages()
            else:
                self._proxy_raw("POST")
        except KeyFileUnavailable as e:
            self._key_unavailable(e)
        finally:
            _release_lanes()          # however this request ended

    def do_PUT(self):
        log.info(f"[REQ] PUT {upstream_errors.path_of(self.path)}")
        try:
            self._proxy_raw("PUT")
        except KeyFileUnavailable as e:
            self._key_unavailable(e)

    def do_DELETE(self):
        log.info(f"[REQ] DELETE {upstream_errors.path_of(self.path)}")
        try:
            self._proxy_raw("DELETE")
        except KeyFileUnavailable as e:
            self._key_unavailable(e)

    def do_PATCH(self):
        log.info(f"[REQ] PATCH {upstream_errors.path_of(self.path)}")
        try:
            self._proxy_raw("PATCH")
        except KeyFileUnavailable as e:
            self._key_unavailable(e)

    def do_OPTIONS(self):
        log.info(f"[REQ] OPTIONS {upstream_errors.path_of(self.path)}")
        try:
            self._proxy_raw("OPTIONS")
        except KeyFileUnavailable as e:
            self._key_unavailable(e)

    def _handle_debug_compressions(self):
        entries = []
        for i, entry in enumerate(store.compressions):
            info = {
                "index": i,
                "hash_chain_length": len(entry.get("original_hashes") or []),
                "has_prefix": entry["prefix"] is not None,
                "prefix_content": None,
            }
            if entry["prefix"]:
                for msg in entry["prefix"]:
                    content = msg.get("content", "")
                    if isinstance(content, str) and "[ROLLING_CONTEXT_SUMMARY]" in content:
                        info["prefix_content"] = content
            entries.append(info)
        body = json.dumps(entries, indent=2).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle_lean_status(self):
        """Machine-readable status for companion plugins (nestor-lean).

        last_injection_ts is global across all conversations flowing through
        this proxy — consumers must treat it as a conservative signal (a
        compression in ANY session invalidates, which only costs savings,
        never correctness).
        """
        data = {
            "status": "ok",
            "last_injection_ts": _last_injection_ts,
            "stored_compressions": len(store.compressions),
            "enabled": not switch.is_disabled(),
        }
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle_malloc(self, trim):
        """Test hook only (FERRY_TEST_HOOKS=1): VmRSS and glibc's mallinfo2 (bytes the allocator
        holds in use vs free inside its arenas); `trim` calls malloc_trim(0) and reports VmRSS
        after it. Tells a live-object leak (in use grows) from allocator retention (free grows)."""
        import ctypes

        def rss():
            try:
                with open(f"/proc/{os.getpid()}/status") as f:
                    return int(f.read().split("VmRSS:")[1].split()[0])
            except Exception:
                return None

        class MI2(ctypes.Structure):
            _fields_ = [(n, ctypes.c_size_t) for n in ("arena", "ordblks", "smblks", "hblks", "hblkhd",
                        "usmblks", "fsmblks", "uordblks", "fordblks", "keepcost")]
        data = {"rss_kb": rss(), "threads": threading.active_count()}
        try:
            libc = ctypes.CDLL("libc.so.6")
            libc.mallinfo2.restype = MI2
            mi = libc.mallinfo2()
            data["mallinfo2_kb"] = {n: getattr(mi, n) // 1024 for n, _ in MI2._fields_}
            if trim:
                libc.malloc_trim(0)
                data["rss_after_trim_kb"] = rss()
        except Exception as e:
            data["error"] = f"{type(e).__name__}: {e}"
        try:
            import tracemalloc
            if tracemalloc.is_tracing():
                data["traced_kb"] = tracemalloc.get_traced_memory()[0] // 1024
        except Exception:
            pass
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle_tracemalloc(self):
        """Test hook only (FERRY_TEST_HOOKS=1 + FERRY_TRACEMALLOC=1): the top 40 allocation
        sites by size now, and the top 40 growing sites against the FIRST call's snapshot."""
        import tracemalloc
        global _tracemalloc_first
        snap = tracemalloc.take_snapshot().filter_traces((
            tracemalloc.Filter(False, tracemalloc.__file__),
            tracemalloc.Filter(False, "<frozen importlib._bootstrap>"),))
        first = _tracemalloc_first is None
        if first:
            _tracemalloc_first = snap

        def site(stat):
            return {"size_kb": round(stat.size / 1024, 1), "count": stat.count,
                    "trace": [f"{f.filename}:{f.lineno}" for f in stat.traceback][-6:]}

        def dsite(stat):
            return {"size_diff_kb": round(stat.size_diff / 1024, 1), "count_diff": stat.count_diff,
                    "size_kb": round(stat.size / 1024, 1),
                    "trace": [f"{f.filename}:{f.lineno}" for f in stat.traceback][-6:]}
        cur, peak = tracemalloc.get_traced_memory()
        data = {"traced_kb": round(cur / 1024, 1), "peak_kb": round(peak / 1024, 1),
                "first_call": first,
                "top": [site(x) for x in snap.statistics("traceback")[:40]],
                "top_lineno": [site(x) for x in snap.statistics("lineno")[:40]],
                "diff": [dsite(x) for x in snap.compare_to(_tracemalloc_first, "traceback")[:40]],
                "diff_lineno": [dsite(x) for x in snap.compare_to(_tracemalloc_first, "lineno")[:40]]}
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle_health(self):
        _tags_watch()
        active = sum(
            1 for e in store.compressions
            if e["thread"] is not None and e["thread"].is_alive()
        )
        from compressor import NATIVE_MODE, SUMMARIZER_FORMAT
        _conversation_seen()                 # what ended while nothing was sent ends here
        locked = _locked_conversations()
        data = {
            "status": "ok",
            "enabled": not switch.is_disabled(),
            "default_enabled": switch.config_default_enabled(),
            "trigger_tokens": TRIGGER_TOKENS,
            "target_tokens": TARGET_TOKENS,
            "summarizer_model": SUMMARIZER_MODEL or "(session model)",
            # "ferry" = verbatim curation (Ferry). Anything else is upstream rolling-
            # context SUMMARISATION -- a paraphrase. summarizer_mode below cannot tell
            # the two apart; this field exists so nobody has to guess (2026-11-16).
            "curation_mode": CURATION_MODE or "summarize",
            "summarizer_mode": "native" if NATIVE_MODE else f"flattened/{SUMMARIZER_FORMAT}",
            "upstream_url": UPSTREAM_URL,
            "compression_count": compressor.compression_count,
            "total_tokens_saved": compressor.total_tokens_saved,
            "stored_compressions": len(store.compressions),
            "active_compressions": active,
            # 2 or more = thinking is not in the match hash: opus-5-5 <-> opus-5-6 can keep the stored prefix.
            # Not any model change, and not "the chains are converted" (docs/RUNBOOK.md, "Changing models").
            "page_key_version": PAGE_KEY_VERSION,
            # Only while FERRY_LOG_ERROR_BODY=1: page text a provider echoes goes to the debug log.
            **({"log_error_body": True} if upstream_errors.LOG_BODY else {}),
            # A main loop is locked out. One helper's lockout is its own: `locked_conversations` has both.
            "curation_locked_out": bool(locked) and not (locked[0]["who"] and locked[0]["who"][1]),
            "locked_conversations": [{"session": (r["who"] or ("", ""))[0][:8], "agent": (r["who"] or ("", ""))[1][:8],
                                      "floor": r["floor_at_lockout"]} for r in locked],
            # The smallest real context this proxy has recorded (ROLLING_CONTEXT_OBSERVED_FLOOR=1;
            # None when off or not yet measured): an integer, no content.
            "observed_floor": _observed["floor"],
            "alarm": _alarm,
            # Instruction files (CLAUDE.md ...) of the last main request: paths, sizes, hashes.
            "carry": _carry_state,
            # T40: the raw-size limit this proxy alarms at (default-unmeasured
            # until T41 writes a finding file). The alarm itself is "alarm".
            "raw_size_alarm_chars": RAW_SIZE_ALARM_CHARS,
            # Whose proxy is this? (Hark/Lupo, 2026-12-13: /health could not be
            # tied to a mind.) Identity only -- paths and an opaque id, no content.
            "data_dir": _ferry_data if _ferry_curation else None,
            "last_session": _last_session,
            "lockout_note": locked[0]["lockout_note"] if locked else None,
            # Ferry tags (design §9/§11 stage 0; card T29 scaffold): state
            # absent | off | scaffold | config-error, the kill-switch path this
            # proxy would check, the raw-size alarm limit. Read at import.
            "tags": dict(_tags_health(), off_for=dict(_off_for.copy())),
        }
        if os.environ.get("FERRY_TEST_HOOKS") == "1":
            # card T18's instrument (review F6): how many archive writers were ever
            # inside ARCHIVE_LOCK at once in THIS process. Test hooks only.
            try:
                import curation as _cur_mod
                data["test_archive_lock"] = dict(_cur_mod.ARCHIVE_LOCK_STATS)
            except Exception:
                data["test_archive_lock"] = None
            # tests/test_rss_bound.py's instrument: the store's bound, what it evicted, and
            # how much message text the stored entries still hold for mismatch debugging.
            with store._lock:
                _ents = list(store._compressions)
            data["test_store"] = {
                "entries": len(_ents), "max": store.max_entries, "evicted": store.evicted,
                "debug_msgs": sum(len(e.get("_debug_messages") or []) for e in _ents),
                "debug_chars": sum(len(str(m.get("content", ""))) for e in _ents
                                   for m in (e.get("_debug_messages") or []))}
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle_messages(self):
        raw_body = self._read_body()
        req_headers = self._get_headers_dict()
        auth_headers = get_passthrough_headers(req_headers)

        log.info(f"[MSG] POST {upstream_errors.path_of(self.path)} (body={len(raw_body)} bytes)")
        log.debug(f"[MSG] Request headers: {list(req_headers.keys())}")

        _answered, _names = False, None
        try:
            payload = json.loads(raw_body)
        except json.JSONDecodeError:
            log.error("[MSG] Invalid JSON in request body")
            error_body = b'{"error":"Invalid JSON"}'
            self.send_response(400)
            self.send_header("content-length", str(len(error_body)))
            self.end_headers()
            self.wfile.write(error_body)
            return

        messages = payload.get("messages", [])
        is_streaming = payload.get("stream", False)
        model = payload.get("model", "unknown")

        # Hash all messages for content-based matching
        msg_hashes = _hash_messages(messages)
        # H0 kill switch + H1 classify (ferry-tags design §4): READ-ONLY, before the
        # hashes are used, and handed the hashes computed above so there is one
        # hashing pass; `decision.hashes` is what the rest of the handler reads.
        # None (no module), or the null decision (flag file, sidecar off, any
        # exception inside) leaves everything below exactly master's.
        # An alarm raised DURING this request (the tags overlay refused, design §4)
        # must outlive this request's own 200: that response did not fix what the
        # alarm reports. T5 (tests/test_tags_failopen.py, 2026-12-13) measured
        # /health.alarm null 2 ms after the refusal -- cleared by the same turn.
        # Only an alarm that PREDATES the request is cleared by its 200 below.
        _tags_watch()
        _alarms_at_entry = _alarms(_alarm)
        _tdec = (_tagger.classify(messages, msg_hashes, self.path, self.headers, payload)
                 if _tagger is not None else None)
        if _tdec is not None:
            msg_hashes = _tdec.hashes
            _tdec.raw_bytes = len(raw_body)     # private-recurate's guard (the client's whole body)
            if not _tdec.live:
                # Kill switch on: a pin-starvation alarm is re-labelled suspended (it no
                # longer describes the wire, and unpin cannot run until the switch lifts).
                _tagger.suspend_alarms(_tdec)
        msg_chars = compressor._count_chars(messages)
        raw_chars = msg_chars          # the RAW size, captured BEFORE injection reassigns msg_chars
                                       # (Forge, volunteer run of PR #7: the mark carried the wire size)

        # Claude Code sends this on every request, and a subagent inherits its
        # parent's — it gets its own transcript, not its own session. That is
        # what lets a session's toggle reach the agents it spawns.
        session_id = self.headers.get("X-Claude-Code-Session-Id") or ""
        if session_id and not self.headers.get("x-claude-code-agent-id"):
            global _last_session
            _last_session = {"id": session_id,
                             "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

        # T40: the raw-size instrument reads the MAIN chain only. A side call,
        # a subagent or a count_tokens probe carries a different history and
        # must neither raise nor clear the slot (see _check_raw_size).
        if _is_main_request(self.path, self.headers.get("x-claude-code-agent-id") or "",
                            len(payload.get("tools") or []), is_streaming, session_id):
            _check_raw_size(raw_chars)      # an instrument on the RAW size; changes nothing
        _check_model_leak(model, self.headers.get("x-claude-code-agent-id") or "",
                          len(payload.get("tools") or []), is_streaming, session_id)

        log.info(
            f"[MSG] model={model} stream={is_streaming} "
            f"messages={len(messages)} chars={msg_chars:,} "
            f"session={session_id[:8] or '(none)'}"
        )
        # Which stream is this? (2026-11-26: on one mind the 1-2 message requests
        # grew with the turns and the full-history ones did not -- the reverse of
        # another mind on the same Claude Code.) anthropic-beta and the
        # x-claude-code-* names carry no secret; log them so streams can be told
        # apart by measurement. Auth headers are never logged.
        log.info(
            f"[STREAM] path={upstream_errors.path_of(self.path)} beta={self.headers.get('anthropic-beta', '')} "
            f"cc_headers={sorted(k.lower() for k in self.headers.keys() if k.lower().startswith(('x-claude', 'x-stainless-helper', 'anthropic-')) and k.lower() != 'anthropic-beta')} "
            f"first_role={(upstream_errors.role_of(messages[0]) if messages else '-')} "
            f"system_chars={len(json.dumps(payload.get('system', '')))} "
            f"tools={len(payload.get('tools') or [])}"
        )

        # /rolling-context:off — resolved fresh per request so the toggle is
        # live. Machine-wide off wins; otherwise this conversation's own marker
        # decides, and falls back to on. Disabled means "stop acting", not
        # "forget": stored compressions are left intact so turning back on
        # resumes without recompressing.
        # A marker in this request updates the latch for its session; requests
        # without one (later turns, and the subagents this session spawns) read
        # it back.
        marker_state = _session_disabled(messages)
        # A subagent's request never sets its PARENT's latch (subagents share the
        # session id): its marker applies to that request only (Hark, 2026-12-25).
        _is_agent_req = bool(self.headers.get("x-claude-code-agent-id"))
        if marker_state is not None and not _is_agent_req:
            if session_toggles.set(session_id, marker_state):
                log.info(
                    f"[MSG] Session {session_id[:8] or '(none)'} toggled "
                    f"{'OFF' if marker_state else 'ON'} by marker"
                )

        # Precedence: env kill-switch, then an explicit machine-wide off, then
        # this session's own setting, then the configured default.
        if switch.is_disabled():
            disabled, scope = True, "machine-wide"
        else:
            session_state = marker_state
            scope = "this session"
            if session_state is None:
                session_state = session_toggles.get(session_id)
                scope = "inherited from this session"
            if session_state is None:
                disabled, scope = not switch.config_default_enabled(), "config default"
            else:
                disabled = session_state
        if not _is_agent_req and session_id:
            _was_off = _off_for.pop(session_id, None)
            if disabled:
                _off_for[session_id] = scope
                while len(_off_for) > 64:
                    _off_for.popitem(last=False)
            if _was_off != (scope if disabled else None):
                _keep_off_for()
        if disabled:
            log.info(
                f"[MSG] rolling-context is OFF ({scope}) — passing through "
                f"untouched ({len(store.compressions)} compression(s) kept for later)"
            )
            if _tdec is not None and _tdec.live:
                _tdec = _tagger.null(_tdec, "disabled")     # Ferry off = tags off (§4, T28)

        # H1b consume the spool (ferry-tags design §3.7, §4; card T22): a WRITE under
        # the sidecar lock, never inside classify(), and AFTER `disabled` is known, so
        # every off path (per-session, machine-wide, the kill switch) leaves the spool
        # unread and its ops queued. Only a live FULL main request consumes. Never raises.
        if _tdec is not None and _tdec.live:
            _tagger.consume(_tdec, payload)

        # Promote any pending compressions
        promoted = False
        for entry in list(store.compressions):
            if entry["pending"] is not None and _promote_pending(entry):
                promoted = True
                log.info(
                    f"[MSG] Compression promoted: {len(entry['prefix'])} prefix messages "
                    f"replacing {len(entry['original_hashes'])} originals"
                )
        if promoted:
            store.persist()  # Ferry: durable across restart (no-op off-mode)

        _who = (session_id, self.headers.get("x-claude-code-agent-id") or "")
        _carry_main = _is_main_request(self.path, _who[1], len(payload.get("tools") or []), is_streaming, session_id)
        _loop = _is_loop_request(self.path, _who, len(payload.get("tools") or []), is_streaming)
        _conversation_seen(_who, msg_hashes, _loop)
        if _loop:
            _side_held.pop(_who, None)
        _gate = _lane(_who)
        _landing_seen = _landing_over(_who)  # before the match (thrash detector)
        _on_wire = None                      # the store entry whose prefix this request carries

        # Scan: do any stored compressions match this request's messages?
        # Skipped entirely while off — find_match is also the only caller that
        # prunes no-longer-helpful entries, so not running it keeps the store
        # exactly as it was.
        match, match_end = (None, -1) if disabled else store.find_match(msg_hashes, messages)
        injected = False
        # CLAUDE.md lives at the head of user messages, which curation evicts (lead_context.py).
        # What stands there instead is chosen by a curation, from Claude Code's own records (lead_head.py).
        _lead_who = _who               # one identity for the carry and the landing: (session, agent)
        _lead_at = _head = None        # (the injected prefix's first message, messages it replaced); its Head
        # Why it goes out raw, when that says something about the watched curation (_note_raw). A
        # prefix held back below for a private page, or a minimal body, does not.
        _raw_why = "no match" if match is None and not disabled else None

        # PRIVATE-RECURATE (Forge's stricter window, Hark's guard): the matched prefix's ack carries
        # a private page's tool_use verbatim (made private after that curation was promoted; a
        # stored ack is never edited). Until the forced re-curation lands this request ships the RAW
        # history (no prefix: the stored ack is not resent) -- unless the raw body would exceed the
        # provider window, then the prefix is KEPT and the receipt says so (ferry_tags RECURATE_*).
        _rc_carry = set()      # the private tool_use ids this request's matched prefix carries (F4)
        if (_tagger is not None and match is not None and match.get("prefix") is not None
                and match_end > 0):
            try:
                _rc_ids = _private_ack_ids(match["prefix"])
                if _rc_ids:
                    _rc_carry = set(_rc_ids)
                    _rc_why = _tagger.recurate_guard(len(raw_body))
                    _tagger.recurate_seen(_tdec, _rc_ids, _rc_why)
                    if _rc_why is None:
                        log.warning(f"[TAGS] private-recurate: the matched prefix's ack carries "
                                    f"{len(_rc_ids)} private tool_use block(s): RAW history forwarded "
                                    f"(prefix dropped) until the re-curation lands")
                        match, match_end = None, -1
                    else:
                        log.warning(f"[TAGS] private-recurate: prefix KEPT ({_rc_why}); the stored ack still "
                                    f"carries {len(_rc_ids)} private tool_use block(s) until the next "
                                    f"curation lands")
            except Exception as _e:
                log.error(f"[TAGS] private-recurate check failed: {type(_e).__name__}: {_e}")

        if match and match["prefix"] is not None and match_end > 0:
            # Replace everything up to match_end with the prefix
            # (prefix contains summary of everything before it)
            new_messages = messages[match_end:]

            # Strip cache_control from injected prefix messages ONLY.
            # The verbatim tail keeps Claude Code's cache_control breakpoints —
            # stripping those disabled prompt caching entirely, so every request
            # after the first injection paid full input-token cost (issue #1/#4).
            for msg in match["prefix"]:
                content = msg.get("content", "")
                if isinstance(content, list):
                    for block in content:
                        if isinstance(block, dict):
                            block.pop("cache_control", None)

            merged = match["prefix"] + new_messages
            merged = _validate_tool_pairs(merged)

            _at = (merged[0], match_end) if merged and merged[0] is match["prefix"][0] else None
            _head = _carry_head(_lead_who, messages, _at)
            merged_chars = compressor._count_chars(merged) + _carry_place(merged, _head, messages, _at)[1]
            if merged_chars < msg_chars:
                log.info(
                    f"[MSG] Injecting: {msg_chars:,} -> {merged_chars:,} chars "
                    f"({len(messages)} -> {len(merged)} messages, "
                    f"replaced 0-{match_end} with {len(match['prefix'])} prefix "
                    f"+ {len(new_messages)} new)"
                )
                payload["messages"] = merged
                msg_chars = merged_chars
                injected = True
                _lead_at = _at
                _on_wire = match
                global _last_injection_ts
                _last_injection_ts = time.time()
            else:
                log.info(
                    f"[MSG] Compression no longer helps: "
                    f"merged={merged_chars:,} >= current={msg_chars:,} chars, removing"
                )
                store.remove(match)
                _raw_why = ("its prefix, instruction files included, is no smaller than what it replaces" if match is (_landing_seen[0] or {}).get("entry")
                            else "no match")
                match = None

        # Save current state for post-response compression trigger
        current_messages = payload.get("messages", messages)

        # H2 plan + overlay (design §3.6, §4): resolved AFTER find_match, on a
        # WIRE-ONLY shallow copy. `current_messages` keeps the un-overlaid list
        # and feeds the curation key; the hashes never see this. On refusal
        # (orphan tool_result, broken alternation, a changed final turn, <2
        # messages) the module alarms and returns None: the un-overlaid body ships.
        #
        # SIZES (Forge, PR #9 review): `msg_chars` stays the post-injection,
        # PRE-overlay size -- what F13's retry is built from (un-overlaid) and
        # must be compared against. `wire_chars` is the body actually shipped when
        # it differs (the overlay; then F13's curated retry), read only by the
        # chars/4 tokens fallback, which describes what the upstream received.
        wire_chars = None
        _overlaid = False      # the body that ships is not current_messages (an overlay or minimal)
        _is_min = False        # stage 4: the body is a minimal one (design §3.8)
        if _tdec is not None and _tdec.live:
            _wire = _tagger.resolve(_tdec, current_messages, _validate_tool_pairs)
            if _wire is not None:
                payload["messages"] = _wire
                wire_chars = compressor._count_chars(_wire)
                _overlaid = True
                _is_min = bool(_tdec.minimal)
        _mine = _carry_main or (not _is_agent_req and _is_turn_path(self.path) and len(messages) >= 6)

        def _note_pins(wire):
            """WHERE EACH PIN IS (`ferry_tag.py ls`): called right before every body that goes out below, so that no way out can be
            forgotten (tests/test_tags_pins_view.py counts them). `wire` before the carry and the strip copy its messages. The mind's own
            requests: the main chain, however short; and any long history that is no subagent's, for a main chain that lost a tool
            reads as a side call. Not a minimal body: it leaves the pins out by design."""
            if _tagger is not None and _mine and not _is_min:
                _tagger.note_wire(_tdec, wire)

        _injected_raw = injected
        if _is_min:
            injected = False   # the minimal body carries no curated prefix (and lands nothing)
        # After the overlay: its insertion indexes and identity checks see the uncarried list.
        # A minimal body does not start with the prefix, so nothing is placed on it.
        _plan_wire = payload.get("messages")
        _lead_placed = _carry_lead(payload, messages, None if _is_min else _lead_at, _head)
        if _carry is not None and (_carry_main or _lead_who[1]) and not disabled and not _is_min:
            _carry_do(_carry_look, _lead_who, _carry_main, _head if _lead_at else None, messages, _lead_at, payload["messages"])
        if wire_chars is not None:
            wire_chars += _lead_placed

        # NON-ANTHROPIC UPSTREAM (Lupo, via Forge 2026-12-10): Claude Code's
        # billing-header system block is for Anthropic only -- OpenRouter hands it
        # to the model as system text. And a non-Claude model has no Anthropic
        # prompt cache: cache_control is meaningless there and is the leading
        # suspect for GLM losing its history after turn 1. Claude models served
        # through OpenRouter keep their cache_control (they can use it).
        if not endpoints.is_anthropic(UPSTREAM_URL):
            _stripped = _strip_for_non_anthropic(payload, model)
            if _stripped:
                log.info(f"[FERRY] non-Anthropic upstream: stripped {_stripped}")

        # Forward request — strip Accept-Encoding so we get plain text SSE
        body = json.dumps(payload).encode()
        headers = _forward_headers(req_headers, body, strip_encoding=True)

        log.info(f"[MSG] Forwarding to {UPSTREAM_URL}{upstream_errors.path_of(self.path)} ({len(body):,} bytes)")

        try:
            conn = _upstream_conn()
            upstream_full_path = _join_path(UPSTREAM_PATH, self.path)
            _note_pins(_plan_wire)
            conn.request("POST", upstream_full_path, body=body, headers=headers)
            resp = conn.getresponse()

            log.info(f"[MSG] Upstream response: {resp.status} {upstream_errors.reason(resp.status)}")
            _upstream_status = _first_status = resp.status
            # OpenRouter's id for this generation: what lets anyone inspect what the
            # provider actually received (Forge's or_inspect.py --from-log). No content.
            _gen_id = resp.getheader("x-generation-id") or ""
            if _gen_id:
                log.info(f"[MSG] upstream generation id: {_gen_id}")

            # H3, stage 4 (ferry-tags §3.8, §4; card T11(b)): the upstream refused a MINIMAL
            # body. Exactly one retry with the RAW body -- current_messages, what master would
            # have sent: no overlay, no minimal -- and F13 below then handles whatever THAT
            # answers exactly as master's would (a size-400 still gets curate-and-retry). Never
            # a second minimal attempt: the decision stops being minimal here.
            if resp.status in (400, 413) and _is_min:
                _min_body = resp.read()
                conn.close()
                _min_said = upstream_errors.describe(resp.status, _min_body, req_headers, model)
                log.warning(f"[TAGS] upstream {resp.status} on a minimal body "
                            f"({len(payload.get('messages') or [])} messages): retrying with the raw body; {_min_said}")
                _tagger.minimal_failed(_tdec, resp.status)
                _tagger.note_retry(_tdec, current_messages, resp.status)
                _raise_alarm("tags: overlay dropped on retry", kind="tags-overlay",
                             cause=f"upstream {resp.status} on the minimal body", owner=_tdec.owner,
                             said=_min_said)
                _is_min = False
                _overlaid = False
                injected = _injected_raw
                payload["messages"] = _plan_wire = current_messages
                wire_chars = None
                _lead_placed = _carry_lead(payload, messages, _lead_at, _head)
                if not endpoints.is_anthropic(UPSTREAM_URL):
                    # Review S1: the strip ran on the MINIMAL body; the raw pages it never saw
                    # still carry Claude Code's cache_control. Run it on what ships now.
                    _stripped = _strip_for_non_anthropic(payload, model)
                    if _stripped:
                        log.info(f"[FERRY] non-Anthropic upstream: stripped {_stripped} (raw retry)")
                body = json.dumps(payload).encode()
                headers = _forward_headers(req_headers, body, strip_encoding=True)
                conn = _upstream_conn()
                _note_pins(_plan_wire)
                conn.request("POST", upstream_full_path, body=body, headers=headers)
                resp = conn.getresponse()
                _upstream_status = resp.status
                log.info(f"[MSG] Upstream response (raw retry after minimal): {resp.status} "
                         f"{upstream_errors.reason(resp.status)}")
            # The break-out continuation itself refused (Forge #6): T11's path below, receipted.
            if (resp.status in (400, 413) and _tdec is not None and _tdec.live
                    and getattr(_tdec, "breakout", None)):
                _tagger.breakout_f13(_tdec, resp.status)

            # 413 too: a request too large in BYTES (Forge). Same remedy.
            if (resp.status in (400, 413) and not disabled and _ferry_curation
                    and _is_turn_path(self.path) and len(messages) >= 6):
                first_body = resp.read()
                conn.close()
                # Count what the API counts: messages AND system + tools (Forge:
                # messages alone under-estimate, so the cut could come up short).
                try:
                    from compressor import scaffolding_chars as _scf
                    _sc, _tc, _ = _scf(payload)
                except Exception:
                    _sc = _tc = 0
                est, est_src = _estimate_tokens_from_400(first_body, msg_chars + _sc + _tc)
                # Never race a curation already in flight for this chain (Forge):
                # let it finish, and use it if it now matches. This chain's runs in this lane; a
                # main loop does not wait for a helper's.
                if not _reserve_if_free(_gate, EMERGENCY):
                    log.info("[FERRY] waiting for the in-flight curation before the emergency one")
                    for _ in range(1200):
                        time.sleep(0.05)
                        if _reserve_if_free(_gate, EMERGENCY):
                            break
                    else:
                        log.warning("[FERRY] in-flight curation still running after 60 s; "
                                    "curating anyway")
                log.warning(f"[FERRY] upstream 400 on a full-history turn ({len(messages)} "
                            f"messages, ~{est:,} tokens {est_src}); curating NOW and retrying once; "
                            f"{upstream_errors.describe(resp.status, first_body, req_headers, model)}")
                retry, _retry_entry, _carry_left = None, None, [CARRY_RETRY_WAIT]       # (one limit for all that this retry waits for of the carry)
                # An in-flight curation that has now finished: promote and try it first.
                _promoted = False
                for _e in list(store.compressions):
                    if _e.get("pending") is not None and _promote_pending(_e):
                        _promoted = True
                if _promoted:
                    # Durable NOW (Forge): a promote that is not on disk is lost
                    # at the next restart -- and the mind is back on the raw
                    # history, i.e. Zara's deadlock again.
                    store.persist()
                _m0, _end0 = store.find_match(msg_hashes, messages)
                # PRIVATE-RECURATE (review F1): a matched prefix whose ack carries a tool_use of a
                # page that is private NOW is never resent, whatever the 400 was (the request path
                # dropped it, or kept it under the guard). Fall through to the emergency curation:
                # it applies the private cut, and its promotion removes that stale prefix.
                _rc_f13 = (_private_ack_ids(_m0["prefix"])
                           if _m0 is not None and _m0.get("prefix") is not None else set())
                if _rc_f13:
                    log.warning(f"[TAGS] private-recurate: F13 will not resend the matched prefix (its ack "
                                f"carries {len(_rc_f13)} private tool_use block(s)); curating the raw "
                                f"history instead")
                if (_m0 is not None and _end0 > 0 and _m0.get("prefix") is not None
                        and not _rc_f13):
                    _r0 = _validate_tool_pairs(_m0["prefix"] + messages[_end0:])
                    _at0 = (_r0[0], _end0) if _r0 and _r0[0] is _m0["prefix"][0] else None
                    _h0 = _carry_head(_lead_who, messages, _at0, _carry_left)
                    if (compressor._count_chars(_r0)
                            + _carry_place(_r0, _h0, messages, _at0)[1]) < msg_chars:
                        retry, _lead_at, _head, _retry_entry = _r0, _at0, _h0, _m0
                        # A landing is now expected. The curation that was in flight keeps the
                        # count it started with; any other prefix is measured from here.
                        if (_watch_of(_who, _m0) or {}).get("entry") is _m0:
                            _gate["awaiting"] = True
                        else:
                            _watch_landing(_m0, msg_hashes, _who)
                        _hysteresis_note_cycle(est, time.monotonic(), _gate)
                try:
                    entry = _reserved_entry(_gate, store.add(_gate["name"])) if retry is None else None
                    if entry is None:
                        raise StopIteration
                    _f13_priv = _curation_private(messages, msg_hashes, messages)
                    _f13_kw = ({"page_keys": _tagger.keys_for(messages, msg_hashes, messages)}
                               if _tagger is not None else {})
                    if _carry is not None:
                        _f13_kw["carry"] = (_lead_who, messages, 0, _carry_left)
                    # It fills its lane like any other: no second one is started beside it.
                    entry["thread"] = threading.current_thread()
                    try:
                        _do_background_compression(entry, messages, auth_headers,
                                                   real_token_count=est, payload=payload,
                                                   private=_f13_priv,
                                                   row_names=_row_names(_who[1], len(payload.get("tools") or []), is_streaming, session_id),
                                                   raw_hashes=(_v2_hashes(messages, msg_hashes), msg_hashes), **_f13_kw)
                    finally:
                        entry["thread"] = None        # (this thread lives on: it relays the answer)
                    if entry.get("pending") is not None and _promote_pending(entry):
                        store.persist()
                        _watch_landing(entry, msg_hashes, _who)
                        _hysteresis_note_cycle(est, time.monotonic(), _gate)
                        m2, end2 = store.find_match(msg_hashes, messages)
                        if m2 is not None and end2 > 0 and _private_ack_ids(m2.get("prefix")):
                            log.warning("[TAGS] private-recurate: F13's match after the emergency "
                                        "curation still carries a private tool_use; not resent")
                            m2 = None
                        if m2 is not None and end2 > 0:
                            for msg in m2["prefix"]:
                                c = msg.get("content", "")
                                if isinstance(c, list):
                                    for b in c:
                                        if isinstance(b, dict):
                                            b.pop("cache_control", None)
                            retry, _retry_entry = _validate_tool_pairs(m2["prefix"] + messages[end2:]), m2
                            _at2 = (retry[0], end2) if retry and retry[0] is m2["prefix"][0] else None
                            _h2 = _carry_head(_lead_who, messages, _at2, _carry_left)
                            if (compressor._count_chars(retry)
                                    + _carry_place(retry, _h2, messages, _at2)[1]) >= msg_chars:
                                retry = None   # nothing evicted: not a size problem,
                                               # and an identical resend helps nobody
                            else:
                                _lead_at, _head = _at2, _h2
                    else:
                        store.remove(entry)
                except StopIteration:
                    pass                   # the in-flight curation already serves
                except Exception as e:
                    log.error(f"[FERRY] emergency curation failed: {upstream_errors.safe(e)}\n"
                              f"{upstream_errors.trace(e)}")
                _release_lanes()              # (the retry below can take minutes)
                _raw_fallback = False
                if retry is None and _overlaid:
                    _raw_fallback = True
                    # T11(a) (ferry-tags §4 H3): the body that 400'd was OVERLAID, and curation
                    # cannot shrink the raw one: not a size problem master would have had.
                    # Exactly one retry with the RAW body (current_messages: no overlay).
                    retry = current_messages
                    log.warning("[TAGS] curation cannot shrink; retrying once with the raw body "
                                "(the overlay is dropped)")
                if _overlaid and retry is not None:
                    _raise_alarm("tags: overlay dropped on retry", kind="tags-overlay",
                                 cause=f"upstream {resp.status} on an overlaid body",
                                 owner=(_tdec.owner if _tdec is not None else None))
                if retry is None:
                    _raise_alarm("upstream 400 and curation could not shrink this request "
                                 "(not a size problem, or nothing evictable)",
                                 messages=len(messages), chars=msg_chars, tokens=est)
                    self.send_response(400)
                    for key, value in resp.getheaders():
                        if key.lower() not in ("connection", "transfer-encoding", "content-length"):
                            self.send_header(key, value)
                    self.send_header("Content-Length", str(len(first_body)))
                    self.end_headers()
                    self.wfile.write(first_body)
                    return
                payload["messages"] = _plan_wire = retry
                current_messages = retry
                # (the raw fallback may itself start with the prefix: _lead_at still names it)
                _lead_placed = _carry_lead(payload, messages, _lead_at, _head)
                wire_chars = compressor._count_chars(retry) + _lead_placed   # the retry is what ships now
                if not _raw_fallback:
                    injected = True        # a curated prefix (the raw fallback is not one)
                    _on_wire = _retry_entry
                if not endpoints.is_anthropic(UPSTREAM_URL):
                    # Review S1: the strip ran on the body that 400'd; the retry's pages (the raw
                    # body, or the curated retry's verbatim tail) are not all ones it saw.
                    _stripped = _strip_for_non_anthropic(payload, model)
                    if _stripped:
                        log.info(f"[FERRY] non-Anthropic upstream: stripped {_stripped} (retry)")
                body = json.dumps(payload).encode()
                headers = _forward_headers(req_headers, body, strip_encoding=True)
                if _tagger is not None:
                    _tagger.note_retry(_tdec, retry, resp.status)     # which pins this one reply is written without
                log.warning(f"[FERRY] retrying curated: {len(messages)} -> {len(retry)} messages "
                            f"({len(body):,} bytes)")
                conn = _upstream_conn()
                _note_pins(_plan_wire)
                conn.request("POST", upstream_full_path, body=body, headers=headers)
                resp = conn.getresponse()
                _upstream_status = resp.status
                log.info(f"[MSG] Upstream response (curated retry): {resp.status} "
                         f"{upstream_errors.reason(resp.status)}")
                if resp.status in (400, 413):
                    # Review nit: after T11(a)'s raw fallback the two bodies were the OVERLAID one and
                    # the raw one -- nothing was curated; the alarm says which pair it was.
                    _raise_alarm(f"upstream {resp.status} TWICE: once on the overlaid body, once raw (the overlay "
                                 f"was dropped; nothing curated) -- needs a human" if _raw_fallback else
                                 f"upstream {resp.status} TWICE: once raw, once curated -- needs a human",
                                 messages=len(messages), retried_messages=len(retry),
                                 chars=msg_chars, tokens=est)
                elif resp.status == 200:
                    # Same rule as the plain 200 below (Crossing, PR #9 review): a success clears
                    # only an alarm that PREDATES this request. An overlay refused earlier in THIS
                    # request must survive its own curated retry.
                    _good_turn(_alarms_at_entry)
            elif resp.status == 200 and _is_turn_path(self.path):
                _good_turn(_alarms_at_entry)

            _answered = True                   # from here on nothing but this answer goes to the client
            self.send_response(resp.status)
            resp_headers = resp.getheaders()
            log.debug(f"[MSG] Response headers: {upstream_errors.headers_view(resp_headers)}")
            has_content_length = False
            for key, value in resp_headers:
                lower = key.lower()
                if lower in ("connection", "transfer-encoding"):
                    continue
                if lower == "content-length":
                    has_content_length = True
                self.send_header(key, value)
            if not has_content_length:
                self.send_header("Connection", "close")
            self.end_headers()

            log.info(f"[MSG] Streaming response...")

            # Stream response and capture SSE token data
            buffer = b""
            total_bytes = 0
            total_input = 0
            _at_start = 0           # what message_start counted: the body as sent (_count_of)
            cache_read = None       # upstream cache_read_input_tokens; None = not reported (T38: blank, not 0)
            _tbody = _ebody = b""
            while True:
                chunk = resp.read(8192)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
                total_bytes += len(chunk)
                if is_streaming:
                    buffer += chunk
                elif _tdec is not None and _tdec.live:
                    _tbody += chunk     # T8a: a non-stream 200 marks seen only if it parses whole
                if resp.status >= 400 and len(_ebody) < upstream_errors.BODY_MAX:
                    _ebody += chunk

            if resp.status >= 400:
                log.warning(f"[MSG] upstream error relayed: "
                            f"{upstream_errors.describe(resp.status, _ebody, req_headers, model)}")
            log.info(f"[MSG] Done streaming {total_bytes:,} bytes")

            # H4 mark seen (design §4): only after the relay loop ended on a 200 that
            # COMPLETED (T8a: SSE reached message_stop with no `event: error`; JSON parsed
            # whole), and only for a FULL turn-path request (the module checks the shape;
            # a probe or a delta marks nothing). Never raises.
            if _tdec is not None and _tdec.live:
                _tct = resp.getheader("content-type") or ""
                _tdone = _tagger.relay_completed(buffer if is_streaming else _tbody,
                                                 ("event-stream" in _tct) if _tct else is_streaming)
                _tagger.mark_seen(_tdec, _upstream_status if _tdone else "incomplete")

            # Extract input tokens from SSE stream
            if is_streaming and buffer:
                try:
                    text, _err_said = buffer.decode("utf-8", errors="replace"), resp.status >= 400
                    for line in text.split("\n"):
                        if not line.startswith("data: "):
                            continue
                        data_str = line[6:]
                        if data_str == "[DONE]":
                            continue
                        try:
                            data = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        evt_type = data.get("type", "")
                        if data.get("error") and not _err_said:      # a 200 whose stream ends in an error: one line
                            _err_said = True
                            log.warning(f"[MSG] an error inside the stream: "
                                        f"{upstream_errors.describe(resp.status, data_str.encode(), req_headers, model)}")

                        # Anthropic native: usage in message_start.message.usage
                        if evt_type == "message_start":
                            usage = data.get("message", {}).get("usage", {})
                            # `or 0`, not a default: third-party Anthropic-format
                            # upstreams (OpenRouter) send these keys as explicit
                            # JSON null. `.get(k, 0)` returns None for a present
                            # null, the int+None TypeError aborted this whole
                            # loop, and the message_delta branch below — which
                            # is where those upstreams put the REAL count —
                            # was never reached. Every turn then fell back to
                            # the chars/4 estimate.
                            tokens = (
                                (usage.get("input_tokens") or 0)
                                + (usage.get("cache_creation_input_tokens") or 0)
                                + (usage.get("cache_read_input_tokens") or 0)
                            )
                            if tokens > 0:
                                total_input = _at_start = tokens
                                log.info(f"[MSG] Input tokens from message_start: {total_input:,}")
                            cache_read = _cache_read_of(usage, cache_read)

                        # Proxy/converter: usage in message_delta.usage (e.g. CodeGate)
                        elif evt_type == "message_delta":
                            usage = data.get("usage", {})
                            # The SAME sum as message_start: OpenRouter puts its only usage here,
                            # and counting input_tokens alone recorded the UNCACHED part (Hark,
                            # or-01, 2026-12-20: ctx 2,302 with cache_read 15,104 -> a cached
                            # conversation looked tiny and would never reach the trigger).
                            tokens = int((usage.get("input_tokens") or 0)
                                         + (usage.get("cache_creation_input_tokens") or 0)
                                         + (usage.get("cache_read_input_tokens") or 0))
                            if tokens > 0 and tokens > total_input:
                                total_input = tokens
                                log.info(f"[MSG] Input tokens from message_delta: {total_input:,}")
                            cache_read = _cache_read_of(usage, cache_read)

                    if total_input == 0:
                        sse_lines = [l for l in text.split("\n") if l.startswith("data: ")]
                        log.warning(
                            f"[MSG] No input tokens found in SSE! "
                            f"Total events: {len(sse_lines)}"
                        )
                except Exception as e:
                    log.warning(f"[MSG] Failed to parse SSE for tokens: {upstream_errors.safe(e)}")
            elif not is_streaming and buffer:
                try:
                    data = json.loads(buffer)
                    usage = data.get("usage", {})
                    total_input = (
                        (usage.get("input_tokens") or 0)
                        + (usage.get("cache_creation_input_tokens") or 0)
                        + (usage.get("cache_read_input_tokens") or 0)
                    )
                    if total_input > 0:
                        log.info(f"[MSG] Input tokens from response: {total_input:,}")
                    cache_read = _cache_read_of(usage, cache_read)
                except Exception as e:
                    log.warning(f"[MSG] Failed to parse response for tokens: {upstream_errors.safe(e)}")

            conn.close()

            # Fallback: estimate tokens from chars if SSE didn't provide usage
            # (of the body actually SHIPPED: the overlaid wire / curated retry when
            # there was one, else msg_chars)
            estimated = False
            _sent_chars = wire_chars if wire_chars is not None else msg_chars
            if total_input == 0 and _sent_chars > 0:
                total_input = _sent_chars // 4  # rough chars-to-tokens estimate
                estimated = True
                log.info(
                    f"[MSG] No tokens from SSE, estimating from chars: "
                    f"{_sent_chars:,} chars -> ~{total_input:,} tokens"
                )

            if _carry_main and _ferry_curation and not estimated and not _is_min and total_input > 0:
                _carry_do(_carry_frame, payload, messages, total_input, _sent_chars)

            # Ferry metrics: the REAL input tokens, as reported upstream. Note
            # says how we know them — an estimated row and a measured row must
            # never be read as the same kind of fact.
            #
            # ONLY the exact /v1/messages path is a conversation turn. Claude
            # Code also POSTs /v1/messages/count_tokens, which lands here too
            # (do_POST routes on the /v1/messages PREFIX): counting it as a
            # request would put a chars/4 pseudo-context into the curve and
            # inject two equal-and-opposite fake spikes into tokens_in as the
            # delta bounced to the probe's number and back. And the delta is
            # kept per session id, so a subagent (or a second conversation)
            # sharing this proxy can never corrupt another session's chain.
            # ONLY a real upstream count may set the floor. A chars/4 estimate
            # is exactly what produced the bad floor in the first place; feeding
            # estimates back into the bound would launder the same error into
            # something that looks measured.
            #
            # DISABLED BY DEFAULT AS OF 2026-08-29T23:45Z. See OBSERVED_FLOOR_ON.
            #
            # THIS GUARD IS NOT SUFFICIENT AND IT COST A RUN. `estimated` is
            # false for subagent and harness side-queries too -- Claude Code
            # gives a subagent its PARENT'S session id and fires small internal
            # queries on it, so the proxy sees REAL token counts of 9,929 /
            # 11,447 / 10,630 interleaved among 150,000-token turns. Those are
            # different conversations with different scaffolding; their totals
            # say NOTHING about this conversation's floor. Feeding them here
            # drove the observed floor to ~10,055, so
            #   allowed = 100,000 - 10,055 = 89,945 against ~45,000 of messages
            # pinned keep_ratio at 100.0% -- EVICT NOTHING -- and three cycles
            # moved zero tokens before the thrash detector locked the proxy out.
            #
            # The phantom sawtooth, third appearance, in a component I wrote
            # while looking straight at the code that marks these rows
            # "interleaved". metrics.py already detects them. This did not.
            if OBSERVED_FLOOR_ON and not estimated and not _is_min:
                # Review S6: a minimal body's count is the event's selection, not this
                # conversation's context: it says nothing about the floor (H6, H7).
                _note_observed_floor(total_input)

            # The provider's own count of this body, if there is one to go by: a turn of the conversation's own
            # loop, answered at the first try, counted in message_start and nowhere else (a converter or OpenRouter,
            # which may ask another provider each time, counts in message_delta; a server tool adds to it there).
            _turn = _loop and _upstream_status == 200
            _count = (_count_of(total_input, model, payload, _plan_wire, _lead_placed)
                      if _turn and _first_status == 200 and not _is_min and _at_start == total_input > 0
                      and not locals().get("_gen_id") else None)
            if _turn and not _is_min:
                _note_count(_who, _count, messages, msg_hashes, _on_wire)

            if _metrics:
                marks, _landed = [], []
                if estimated:
                    marks.append("estimate:chars/4")
                if injected:
                    marks.append("injected")
                    # When the prefix is the last curation's own, this request's size
                    # is where that curation LANDED: the only number that says whether
                    # the cycle accomplished anything (see THRASH DETECTOR above).
                    if total_input and _on_wire is not None:
                        _landed = _note_injected(
                            total_input, _on_wire, _landing_seen, messages, msg_hashes, _who, payload, _turn,
                            _tdec, log, _metrics, model=model, window=_window, plan_wire=_plan_wire, count=_count)
                elif _raw_why and not _is_min:
                    _note_raw(_landing_seen, _who, msg_hashes, total_input, _turn, _raw_why)
                if disabled:
                    marks.append("off")
                if locals().get("_gen_id"):
                    marks.append(f"gen={_gen_id}")
                # Stage 0 of ferry-tags (card T38 marks, T40): the two numbers
                # every request row carries from now on. Appended, so every
                # reader that splits the note on "," keeps working.
                marks.extend(_landed)
                marks.extend(_stage0_marks(locals().get("cache_read"), raw_chars))
                # A REJECTED REQUEST IS NOT A TURN. On 2026-08-25 three
                # instances hit an OpenRouter free-tier wall five seconds
                # after waking and spent FOURTEEN HOURS in exponential
                # backoff. Every 429 was recorded as a request row with a
                # chars/4 pseudo-context, so the graph showed ~800 healthy
                # requests per instance and a comfortable flat line while
                # nothing whatsoever was happening. 781 retries of one
                # request read as 781 turns.
                #
                # Same failure as counting count_tokens probes as turns, and
                # the same fix: record it, never as a conversation turn.
                _status = locals().get("_upstream_status")
                if _status is not None and _status != 200:
                    _metrics.row("error", session=session_id, model=model, window=_window,
                                 note=f"upstream {_status}; not a turn; "
                                      f"path={urlparse(self.path).path}; "
                                      f"messages={len(messages)}; "
                                      + ", ".join(marks))
                elif _is_turn_path(self.path):
                    _stream, _skey = classify_stream(
                        self.headers.get("x-claude-code-agent-id") or "",
                        len(payload.get("tools") or []), is_streaming, session_id, model)
                    if _tagger is not None:
                        # U3: a minimal row is `main:minimal:<rule>` on `<F3 key>|minimal:<rule>`,
                        # its own delta chain, never a main-chain reading. Else unchanged.
                        _stream, _skey = _tagger.minimal_stream(_tdec, _stream, _skey)
                    _tkw = {}
                    if _tdec is not None and _tdec.ts:
                        # U2 (ferry-tags §5): the row an applied tag op names by applied_ts. A null
                        # decision has a ts only when a `kill-switch-on` row names this request.
                        _tkw["ts_iso"] = _tdec.ts
                        marks.extend(_tagger.request_marks(_tdec))
                    _metrics.row("request", session=session_id,
                                 stream_key=_skey, stream=_stream,
                                 context_tokens=total_input or None,
                                 model=model, window=_window,
                                 note=", ".join(marks), **_tkw)
                    _names = session_id, _stream           # a curation this request starts has the same
                    if _tagger is not None and _stream == "main":
                        # T16: this row's cache_read completes the receipt of a set op it follows
                        _tagger.note_main_row(_tdec, session_id, locals().get("cache_read"))
                else:
                    # Recorded (the traffic is real) but NOT as a turn: no
                    # context_tokens, no delta, tagged with the path so the
                    # row can never be mistaken for a conversation turn.
                    _metrics.row("probe", model=model, window=_window,
                                 note=f"non-turn POST "
                                      f"{urlparse(self.path).path}")

            # A lockout must be able to end. If the context is genuinely
            # below target the situation has changed -- a new session, a
            # smaller tool set -- and holding the old verdict would keep Ferry
            # switched off on stale evidence.
            # A withheld set (ferry-tags §4 H6) makes the WIRE smaller than the
            # conversation: exit 1 counts it back in; exit 2 never waits on it (review
            # F1: guarding both exits on it deadlocked the lockout, 2026-08-26 again).
            if total_input and not _is_min:      # a minimal body says nothing about the main context (§4 H6)
                _thrash_maybe_clear(total_input, log,
                                    who=_who, loop=_loop, withheld_est=(_tdec.withheld_est if _tdec is not None and _tdec.live
                                                  and _tagger is not None else 0))

            # Trigger compression based on token count. The minimum message
            # count keeps us from "compressing" sessions whose bulk is the
            # system prompt / first-message context, which we can't remove.
            if disabled:
                if total_input > TRIGGER_TOKENS:
                    log.info(
                        f"[MSG] {total_input:,} tokens is over trigger, but "
                        f"rolling-context is OFF — not compressing"
                    )
                    # Off and growing past the trigger must be SEEN (Hark, 2026-12-25:
                    # off by a stray marker, 9 h to the wall, nothing told anyone).
                    global _off_over_trigger
                    _off_over_trigger += 1
                    if _off_over_trigger == 3:
                        _raise_alarm(f"rolling-context is OFF ({scope}) while the context is "
                                     f"over trigger ({total_input:,} > {TRIGGER_TOKENS:,}): "
                                     f"nothing is curating", kind="off-over-trigger",
                                     scope=scope, tokens=total_input)
            elif _off_over_trigger:
                _off_over_trigger = 0
                _end_alarm("off-over-trigger")
            if disabled:
                pass
            elif _is_min:
                # H7 (ferry-tags §4): a minimal request never triggers, gates or plans a curation:
                # its token count is the minimal body's, not the conversation's.
                pass
            elif (total_input > 0 and total_input > TRIGGER_TOKENS
                  and len(current_messages) >= 6 and (_conv(_who) or {}).get("locked_out")):
                # Provably not converging. Curating again would evict a couple
                # of turns, change nothing, rewrite the prefix, and invalidate
                # prompt caching -- the expensive no-op that cost 12.1M tokens
                # on 2026-08-26. Serve the request untouched instead.
                log.warning(
                    f"[FERRY] {total_input:,} over trigger but curation is "
                    f"DISABLED (not converging; raise ROLLING_CONTEXT_TARGET "
                    f"above the floor and restart)")
                _floor = (_conv(_who) or {}).get("floor_at_lockout")
                _note_gate("locked_out: not converging"
                           + (f" (floor ~{_floor})" if _floor else ""),
                           total_input, model=model, window=_window)
            elif total_input > 0 and total_input > TRIGGER_TOKENS and len(current_messages) >= 6:
                with _gate["lock"]:              # looked at and reserved in one step (_reserve_lane)
                    already_compressing = _lane_busy(_gate)
                    cooldown_left = FAILURE_COOLDOWN - (time.time() - _gate["failed_at"])
                    _now = time.monotonic()
                    _gate_ok, _gate_why = _hysteresis_gate(total_input, _now, log, _gate)
                    _free = not already_compressing and _gate_ok and cooldown_left <= 0
                    _side = _free and not _loop and _side_call_waits(_who, _is_turn_path(self.path))
                    if _free and not _side:
                        _reserve_lane(_gate, ORDINARY)
                _whose = " [subagents]" if _gate is _helpers else ""
                if already_compressing:
                    log.info(f"[MSG] {total_input:,} over trigger but HOLDING -- "
                             f"a compression is already running")
                    _note_gate(f"held: compression already running{_whose}", total_input,
                               model=model, window=_window)
                elif not _gate_ok:
                    # Not an error and not a defect — this is the system
                    # declining to do useless work. INFO, and say WHY, because
                    # "Ferry did nothing" was invisible at INFO once already
                    # (§20) and cost a whole run.
                    log.info(f"[MSG] {total_input:,} over trigger but HOLDING — {_gate_why}")
                    _note_gate(f"held: {_gate_why}{_whose}", total_input,
                               model=model, window=_window)
                elif cooldown_left > 0:
                    log.info(
                        f"[MSG] Over trigger but last compression failed — "
                        f"cooling down another {cooldown_left:.0f}s"
                    )
                    _note_gate(f"cooldown: last compression failed, "
                               f"{cooldown_left:.0f}s left{_whose}",
                               total_input, model=model, window=_window)
                elif _side:
                    log.info(f"[MSG] {total_input:,} over trigger but HOLDING — a side call: the "
                             f"conversation's own next turn starts the curation")
                    _note_gate(f"held: a side call; the conversation's own next turn starts it{_whose}", total_input,
                               model=model, window=_window)
                else:
                    log.info(
                        f"[MSG] API reported {total_input:,} tokens (trigger: {TRIGGER_TOKENS:,}). "
                        f"Compressing in background..."
                    )
                    if _gate_why != "ok":
                        log.info(f"[MSG] {_gate_why}")
                    # Pin starvation at every curation plan (ferry-tags §6.4, T13): an
                    # alarm, never a gate -- curation proceeds as before. Never raises.
                    _pinned_arg = None
                    if _tdec is not None and _tdec.live:
                        _tagger.check_starvation(payload, "curation plan", _tdec)
                        # The plan counts the pins (§3.9; review M1): pinned pages are
                        # on the wire after this curation whichever side of the cut
                        # they fall, so compress() must not plan to evict them.
                        _pinned_arg = _tagger.curation_pins(_tdec, current_messages,
                                                            _plan_wire,
                                                            compressor._count_chars)
                    elif _tagger is not None:
                        # A null decision (the kill switch) stops overlays, not what is already
                        # archived: without the pointers this sweep would write every ka-thunked
                        # page a second time (T18). Read only; no pin, no overlay, no plan input.
                        _pinned_arg = _tagger.curation_known(messages, msg_hashes, current_messages)
                    # The privacy decision (ferry-tags §6.6): fails closed inside. Not
                    # gated on a live decision: the kill switch never makes a gist appear.
                    _private_arg = _curation_private(messages, msg_hashes, current_messages)
                    _bg_kw = {"real_token_count": total_input, "payload": payload,
                              "pinned": _pinned_arg, "private": _private_arg, "row_names": _names,
                              "raw_hashes": (_v2_hashes(messages, msg_hashes), msg_hashes)}
                    if _carry is not None:
                        _bg_kw["carry"] = (_lead_who, messages, _lead_placed)
                    if _tagger is not None:
                        _bg_kw["page_keys"] = _tagger.keys_for(messages, msg_hashes, current_messages)
                    _still_reserved(_gate)
                    entry = _reserved_entry(_gate, store.add(_gate["name"]))
                    _watched = _watch_landing(entry, msg_hashes, _who, _count)
                    if _tagger is not None:          # H7: the overlay this plan saw (H6 compares)
                        for _st in (_gate, _watched):
                            _st["overlay_at_plan"] = (_tagger.overlay_est(_tdec)
                                                      if _tdec is not None and _tdec.live else 0)
                            _st["landing_deferrals"] = 0
                    _hysteresis_note_cycle(total_input, _now, _gate)
                    t = threading.Thread(
                        target=_do_background_compression,
                        args=(entry, current_messages, auth_headers),
                        kwargs=_bg_kw,
                        daemon=True,
                    )
                    # Registered BEFORE it runs (review F7): curation_busy (H8) reads
                    # e["thread"].is_alive(), so a thread started first and stored after
                    # was invisible to it for its first instructions.
                    # (A request that hangs for RESERVED_FOR between the check above and here can still start a second one.)
                    entry["thread"] = t
                    t.start()
                    _release_lanes()             # from here on its live thread fills the lane

            # PRIVATE-RECURATE: a late private whose tool_use a promoted stored ack carries FORCES a
            # re-curation of the RAW history (the client's own `messages`, as F13's emergency one;
            # compressor `private["recurate"]`: normal planning walked back by the private cut).
            # Not gated on the trigger, the hysteresis gate or the lockout (it is not a convergence
            # cycle); it is gated on no curation alive in the main lane, that lane's failure cooldown, and
            # ferry_tags.recurate_due (none in flight, not found impossible, the starvation counter
            # below its strikes). Review F4: it starts ONLY on the stream that carries the private
            # ids -- a MAIN turn-path request (not count_tokens, not a subagent) whose matched
            # prefix carries them -- never on another history (a subagent's curation would land
            # nothing for main, and its promotion would remove main's prefix).
            if (_tagger is not None and not disabled and not _is_min and total_input > 0
                    and len(messages) >= 6 and _tagger.recurate_due()):
                _rc_main = (_is_turn_path(self.path)
                            and not (self.headers.get("x-claude-code-agent-id") or ""))
                if not (_rc_main and _rc_carry):
                    log.info(f"[TAGS] private-recurate: not started on this request "
                             f"({'not a main turn-path request' if not _rc_main else 'its matched prefix carries no private tool_use'}"
                             f"): it waits for the stream that carries it")
                elif time.time() - _hysteresis["failed_at"] < FAILURE_COOLDOWN:
                    log.info("[TAGS] private-recurate: held by the failure cooldown")
                elif _reserve_if_free(_hysteresis, RECURATION):
                    _start_recurate(messages, msg_hashes, payload, auth_headers, total_input,
                                    len(raw_body), len(body), _rc_carry,
                                    (_lead_who, messages, 0) if _carry is not None else None, _names)
                    _release_lanes()

            # The one remaining SILENT way past the trigger (production, Zara,
            # 2026-11-26: 802k, no curation, no log line, no gate row). Every
            # "over trigger and did nothing" must say why.
            _pending = any(e.get("prefix") is not None for e in store.compressions)
            if _is_min:
                pass               # the `<6 messages` gate branch is skipped too (H7)
            elif (not disabled and total_input > TRIGGER_TOKENS
                    and len(current_messages) < 6 and _pending):
                # Expected: a curated prefix is stored and takes effect at the
                # next FULL-history request. Newer Claude Code sends 1-2 message
                # requests within a turn (Zara, 2026-11-26), so this would
                # otherwise warn on every in-turn step.
                log.debug(f"[MSG] {total_input:,} over trigger, {len(current_messages)} "
                          f"message(s): curation pending at the next full request")
            elif (not disabled and total_input > TRIGGER_TOKENS
                    and len(current_messages) < 6):
                log.warning(f"[MSG] {total_input:,} over trigger but NOT curating -- "
                            f"only {len(current_messages)} message(s) in the request "
                            f"(minimum 6): the bulk is in too few messages to evict")
                _note_gate(f"skipped: only {len(current_messages)} messages (min 6)",
                           total_input, model=model, window=_window)

        except KeyFileUnavailable:
            raise                 # answered by do_POST: 502 + alarm, never caller creds
        except Exception as e:
            if _start_failed(e):      # the client has its answer: a 502 now would be read as the next one
                return
            if _answered:
                # The same for every other fault after the answer was begun: in the bookkeeping behind a good one, or in the
                # middle of a stream. The connection is closed: a whole answer was whole, a stream that was cut off has no end.
                self.close_connection = True
                log.error(f"[MSG] a fault after the answer was begun: {upstream_errors.safe(e)}\n{upstream_errors.trace(e)}")
                if _metrics:
                    _metrics.row("error", model=model, window=_window, note=f"after the answer was begun: {upstream_errors.safe(e)}")
                return
            log.error(f"[MSG] Upstream error: {upstream_errors.safe(e)}\n{upstream_errors.trace(e)}")
            if _metrics:
                # Never fail silently: a gap in the request rows must have a
                # row explaining the gap.
                _metrics.row("error", model=model, window=_window,
                             note=f"upstream: {upstream_errors.safe(e)}")
            error_body = json.dumps({"error": str(e)}).encode()
            self.send_response(502)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(error_body)))
            self.end_headers()
            self.wfile.write(error_body)


class ThreadedHTTPServer(HTTPServer):
    """Handle each request in a new thread."""
    def process_request(self, request, client_address):
        t = threading.Thread(target=self._handle, args=(request, client_address))
        t.daemon = True
        t.start()

    def _handle(self, request, client_address):
        try:
            self.finish_request(request, client_address)
        except Exception as e:
            # not handle_error(): it prints the exception's own text to stderr, which is the hook's proxy log
            log.warning(f"[REQ] request not finished: {upstream_errors.safe(e)}\n{upstream_errors.trace(e)}")
        finally:
            self.shutdown_request(request)


def _say_where():
    """<data dir>/proxy-live.json: which process on which port serves this data dir. ferry_tag.py asks THAT one whether tags
    are on; the preferences say only what was meant. Written once the port is ours, never by whoever merely imports this."""
    if not _ferry_curation:
        return
    path = os.path.join(_ferry_data, "proxy-live.json")
    try:
        import tmpfiles
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "proc": tmpfiles.process_id(os.getpid()), "port": LISTEN_PORT,
                       "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, f)
        os.replace(path + ".tmp", path)
    except Exception as e:
        log.error(f"[FERRY] could not write proxy-live.json: {e}")


def _give_memory_back():
    """A request's body is several MB, several times over (as received, parsed, as sent). glibc learns from the first one that is
    freed to keep such blocks for itself, in an arena for each thread, and there they stay with holes in them (2026-12-27, card T26).
    With a fixed limit every block from 256 KB on is a mapping of its own and goes back to the system when it is freed.
    Linux with glibc only; anywhere else nothing happens. The environment's own setting wins."""
    if not sys.platform.startswith("linux") or os.environ.get("MALLOC_MMAP_THRESHOLD_"):
        return
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").mallopt(-3, 256 * 1024)          # M_MMAP_THRESHOLD
    except (ImportError, OSError, AttributeError) as e:            # ImportError: a Python built without ctypes
        log.info(f"  Memory: malloc left as it is ({type(e).__name__})")


def main():
    from compressor import (NATIVE_MODE, NATIVE_FALLBACK, SUMMARIZER_BASE_URL,
                            SUMMARIZER_FORMAT)
    if not LISTEN_PORT:
        log.error("ROLLING_CONTEXT_PORT not set; start Ferry via hooks/start-proxy.sh "
                  "(port comes from ~/preferences.json \"ferry\".\"port\")")
        sys.exit(2)
    log.info(f"Starting Rolling Context Proxy on port {LISTEN_PORT}")
    _give_memory_back()
    log.info(f"  Trigger at: {TRIGGER_TOKENS:,} tokens")
    log.info(f"  Compress down to: {TARGET_TOKENS:,} tokens (recent context)")
    log.info(f"  Summarizer model: {SUMMARIZER_MODEL or '(session model)'}")
    log.info(f"  Summarizer mode: "
             f"{'native (cloned session request, prompt-cached)' if NATIVE_MODE else f'flattened/{SUMMARIZER_FORMAT}'}")
    log.info(f"  Forwarding to: {UPSTREAM_URL}")
    # Printed separately from the upstream on purpose: when these two disagree
    # unintentionally, compaction 401s forever and nothing ever compresses.
    log.info(f"  Compacting via: {SUMMARIZER_BASE_URL}"
             f"{' (third-party — flattened fallback armed)' if NATIVE_FALLBACK else ''}")
    log.info(f"  Matching: content-based (no sessions/fingerprints)")
    if _metrics:
        log.info(f"  Ferry metrics: {_metrics.path}")
        _metrics.row("proxy_start", window=_window, note=_params_note())
        # THE PULSE MUST BE STARTED, NOT MERELY DEFINED.
        # c459c74 added MetricsWriter.start_liveness and 18 passing assertions
        # that call it DIRECTLY. Nothing in the server ever did. For eleven days
        # the pulse existed in git, passed its tests, was reported as "written",
        # and emitted exactly zero rows -- because a test that reaches past the
        # wiring proves the unit works and says nothing about whether it runs.
        # I found this while preparing to deploy it, one line before restarting
        # three proxies and calling it done.
        started = _metrics.start_liveness()
        log.info(f"  Ferry liveness pulse: "
                 f"{'every %.0fs' % metrics.LIVENESS_SEC if started else 'OFF'}")
    elif _ferry_curation:
        # Ferry mode without a metrics file is a fact worth one loud line in
        # the banner, next to everything else this proxy will and won't do.
        log.warning(f"  Ferry metrics: OFF — {_metrics_off_reason()}")

    server = ThreadedHTTPServer(("127.0.0.1", LISTEN_PORT), ProxyHandler)
    store.save_conversion()      # the port is ours: no other proxy writes this data dir
    _load_off_for()
    _say_where()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("Shutting down...")
        server.shutdown()


if __name__ == "__main__":
    main()
