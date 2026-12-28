"""Ferry metrics collector — append-only CSV, one row per event.

The proxy already KNOWS everything worth measuring (real token counts from
message_start, evicted turns, archive growth). This module only writes it
down. It measures nothing on its own, and it is never allowed to break the
thing it is measuring: every write is wrapped, an IO failure logs and the
proxy carries on.

The contract (fixed — the visualizer builds to this exact header):

  ts_iso,event,cycle,context_tokens,tokens_in,tokens_evicted,archive_lines,
  archive_bytes,carry_chars,model,window,note

BLANK IS NOT ZERO. An unknown numeric field is written as an empty string,
never 0 — otherwise "we didn't measure it" and "it really was zero" become
the same pixel on a chart, and the chart lies.

Only active in curation mode (see get_writer): default upstream mode never
constructs a writer, so its behaviour is unchanged. FERRY_DATA names the
directory; with it unset we fall back to ~/ferry-data, the same fallback
curation.py and the proxy's state store already use — a supported config
must not silently lose its instrumentation.

Stdlib only. Crossing-2d23 <crossing-2d23@smoothcurves.nexus>, 2026-08-22.
"""

import csv
import io
import logging
import os
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path

log = logging.getLogger("rolling-context")

# The header IS the contract. Order matters; do not reorder without moving
# the visualizer in the same commit.
HEADER = [
    "ts_iso", "event", "cycle", "context_tokens", "tokens_in",
    "tokens_evicted", "archive_lines", "archive_bytes", "carry_chars",
    "model", "window", "note",
    # SEQ IS APPENDED, NEVER INSERTED. Zara's proposal put it at position 1;
    # that would shift every positional reader by one -- ferry-watch's
    # `$2=="request"` would silently start matching the sequence number, and
    # nothing would report it. Appending means old readers keep working
    # untouched and old rows simply have no seq, which reads as blank rather
    # than as zero. The cost is that seq is not adjacent to ts_iso. That is
    # a formatting preference; not breaking six live readers is not.
    "seq",
    # F3 (Zara, 2026-11-28): WHICH stream a row belongs to. Appended, like seq.
    # session = Claude Code's X-Claude-Code-Session-Id (an opaque id, no content).
    # stream  = "main" (the session's full tool set, streaming) or "side"
    #           (fewer tools / not streaming: titles, post-turn calls, probes),
    #           with "agent:<its first 12>:" ahead for a subagent.
    # curation, archive_write and plan rows have those of the request that started
    # the curation (since 2026-12-28; blank before, and where it is not known).
    "session", "stream",
]
HEADER_LINE = ",".join(HEADER)

# "request" means ONE conversation turn through /v1/messages — the thing the
# context-growth curve is drawn from. "probe" is any other POST the proxy
# happens to see on a sibling path (/v1/messages/count_tokens is the common
# one): recorded so the traffic is not invisible, but deliberately carrying no
# context_tokens and never touching a delta chain, because it is not a turn.
# "gate" is a curation that was WANTED and DECLINED: the proxy was over
# trigger and chose not to act. It exists because hysteresis works by not
# working, so a healthy hold and a broken trigger are the same absence on a
# graph -- and an absence is the shape of evidence that has fooled us twice
# ("Ferry did nothing" invisible at INFO, §20; zero fetches that were a
# permission error). A decline must leave a positive trace with its reason.
# It carries context_tokens and note ONLY: no cycle, no tokens_evicted --
# blank is not zero, and a 0 in tokens_evicted means something far worse.
# "tag" (ferry-tags DESIGN §5 "Receipts in metrics"; card T38): one row per
# STATE CHANGE of a tag op, paired with one receipt line in tags.receipts.jsonl.
# The fields ride in `note` as "k=v; k=v" (TAG_FIELDS below); no new column.
# Declared at stage 0 so the contract pin in tests/test_metrics.py moves ONCE,
# on purpose; nothing in the proxy writes a tag row until stage 2.
EVENTS = ("proxy_start", "request", "probe", "curation", "archive_write",
          "fetch", "restart", "error", "gate", "alive", "plan", "alarm", "tag")

TAG_EVENT = "tag"
# The note fields of a tag row, in the order they are written (DESIGN §5; the
# brief's spelling: op_id and one provenance string; the receipts test, T38
# proper, fixes the final spelling -- this tuple is the one place to edit).
TAG_FIELDS = ("op", "op_id", "owner", "applied_ts", "applied_at_ord",
              "withheld_est", "mapped_in_est", "outcome", "provenance")


def tag_note(**fields):
    """Render a tag row's note: "k=v; k=v" in TAG_FIELDS order ("; " is the
    joiner _raise_alarm uses). None fields are omitted; 0 is written as 0.
    A field name outside TAG_FIELDS raises ValueError: a typo'd receipt
    field must fail at the call site, not vanish into a warning."""
    bad = [k for k in fields if k not in TAG_FIELDS]
    if bad:
        raise ValueError(f"tag_note: not a tag field: {bad} (contract: {', '.join(TAG_FIELDS)})")
    return "; ".join(f"{k}={fields[k]}" for k in TAG_FIELDS
                     if k in fields and fields[k] is not None)


def tag_row(writer, session=None, stream=None, **fields):
    """Write ONE tag row through `writer` (a MetricsWriter) and return its note.
    Raises ValueError if "tag" is not in EVENTS (checked at call time against
    the module global, so dropping the event from the contract fails loudly
    here instead of writing an off-contract row behind a log warning), or if a
    field is not in TAG_FIELDS. The row carries session/stream like a request
    row and nothing in the numeric columns: it never enters a delta chain."""
    if TAG_EVENT not in EVENTS:
        raise ValueError(f"tag_row: '{TAG_EVENT}' is not a contract event (EVENTS={EVENTS})")
    note = tag_note(**fields)
    writer.row(TAG_EVENT, session=session, stream=stream, note=note)
    return note

# LIVENESS PULSE. Interval in seconds; 0 or negative disables it.
#
# WHY THIS EXISTS. On 2026-09-04 Zara-c207, building the observation surface,
# was designing a state matrix over activity x health -- both axes computed
# from rows in this file. ferry's trace at that moment: 10,944 request rows
# and ELEVEN probe rows, with the 7.6h and 3.2h silences containing NOTHING.
#
#   A dead proxy and an idle mind produce byte-identical output: no rows.
#
# So a dead Ferry would render as "at rest, fine" -- the most reassuring cell
# on the page built to detect Ferry failing. And both silences over three
# hours in that trace were FAILURES; every routine gap was under the load
# cadence. Prolonged silence is not rest. It is the only signature a dead
# writer can produce, precisely because a dead writer produces nothing.
#
# The pulse makes an absent row mean something. It is the heartbeat.sh
# argument applied to the file: a claim that nothing happened is false unless
# something is alive to make it. ferry-watch says that sentence in every quiet
# report; the file it reads could not.
#
# 300s is under the ~30-minute load cadence, so a routine gap is covered
# several times over and a genuinely dead writer is obvious within one gap.
LIVENESS_SEC = float(os.environ.get("ROLLING_CONTEXT_LIVENESS_SEC") or 300)


def _should_pulse(now, last_write, interval):
    """Pure predicate, so the rule is testable without waiting on a thread.

    SUPPRESSION IS THE POINT: a pulse that fires during busy traffic is noise,
    and a monitor you learn to skim is already broken regardless of whether
    its output is correct.

    Clock skew is treated as "wrote recently" rather than allowed to produce a
    negative elapsed time -- a guard whose failure mode is a burst of rows is
    worse than one that stays quiet for an interval.
    """
    try:
        if not interval or interval <= 0:
            return False
        if last_write is None:
            return True
        return (now - last_write) >= interval
    except Exception:
        return False

# After this many consecutive failures we stop logging (a metrics disk that
# went read-only would otherwise flood the proxy log line-for-line).
_MAX_ERROR_LOGS = 3

# How many Claude Code sessions we keep a previous-context number for. One
# proxy serves a conversation plus the subagents it spawns; the cap keeps a
# long-lived proxy from growing a dict forever. Evicting a session only costs
# one blank tokens_in if it comes back — blank, never a fabricated delta.
_MAX_SESSIONS = 64


def _now():
    # Second precision + Z, same shape curation.py stamps into the archive,
    # so archive records and metric rows can be joined by eye. Deliberately
    # NOT sub-second: fromisoformat() on 3.10 and older chokes on "Z" plus
    # fractional seconds, and the visualizer must stay stdlib-parseable.
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _fmt(value):
    """Render one field. None/'' -> blank (never 0). Everything else str()."""
    if value is None:
        return ""
    if isinstance(value, float):
        # 4192.0 in a token column reads as a bug; keep whole numbers whole.
        return str(int(value)) if value.is_integer() else repr(value)
    return str(value)


def _csv_line(values):
    """Encode one row with the stdlib writer so commas, quotes and newlines
    in `note` are escaped the way every CSV reader expects."""
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerow(values)
    return buf.getvalue()


class MetricsWriter:
    """Append-only CSV sink. Thread-safe, flush-per-row, never raises.

    The proxy curates on a background thread while it serves requests, so
    two threads land in row() at once; the lock is what keeps a curation row
    from being spliced into the middle of a request row.
    """

    def __init__(self, path):
        self.path = str(path)
        self._last_write = None      # set by row(); None until the first write
        self._pulse = None           # the liveness thread, if started
        self._lock = threading.RLock()
        # session id -> last context_tokens, for the request-to-request delta.
        # PER SESSION on purpose: one proxy carries a conversation and every
        # subagent it spawns, and a single global "previous context" turns two
        # interleaved streams into a saw of equal-and-opposite fake spikes.
        self._session_context = OrderedDict()
        self._cycle = 0
        self._seq = 0
        self.rows_written = 0
        self.errors = 0
        # Constructing the writer creates the file with its header, so a
        # session that never curates still leaves a readable (if empty) log.
        try:
            self._upgrade_header()
            self._ensure_header()
            self._seed_counters()
        except Exception as err:          # unwritable path, bad dir, ...
            self._note_error(err)

    # ── internals ──────────────────────────────────────────────────────
    def _upgrade_header(self):
        """An existing file written under an OLDER header (a strict prefix of
        HEADER) gets its header line rewritten, atomically, before any new row.
        Otherwise rows carry columns the header does not name, and every
        name-based reader drops them silently. Data rows are untouched; old rows
        simply have the new columns blank. Never raises.

        Hardened per Forge's review (2026-11-29), because this is the one path
        that rewrites a file ANOTHER process appends to (ferry-fetch, O_APPEND,
        no lock): a row appended between our read and the rename would land in
        the old inode and vanish. So re-stat before the rename and retry if the
        file moved; fsync the temp file and the directory so a power cut cannot
        leave a short file; and say so when a header is not ours."""
        try:
            for _attempt in range(3):
                st = os.stat(self.path)
                with open(self.path, encoding="utf-8", newline="") as f:
                    first = f.readline().rstrip("\r\n")
                    if not first:
                        return
                    old = first.split(",")
                    if old == HEADER:
                        return
                    if old != HEADER[:len(old)]:
                        log.warning(f"[FERRY] metrics: {self.path} has a header that is not "
                                    f"Ferry's ({len(old)} columns); left as is -- new rows "
                                    f"will not match it by name")
                        return
                    rest = f.read()
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8", newline="") as f:
                    f.write(HEADER_LINE + "\n" + rest)
                    f.flush()
                    os.fsync(f.fileno())
                os.chmod(tmp, st.st_mode & 0o777)
                now = os.stat(self.path)
                if (now.st_size, now.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
                    os.unlink(tmp)        # someone appended meanwhile: start over
                    continue
                os.replace(tmp, self.path)
                try:
                    dfd = os.open(os.path.dirname(self.path) or ".", os.O_RDONLY)
                    try:
                        os.fsync(dfd)
                    finally:
                        os.close(dfd)
                except OSError:
                    pass                  # e.g. Windows: no directory fsync
                log.info(f"[FERRY] metrics: header upgraded ({len(old)} -> {len(HEADER)} columns)")
                return
            log.warning(f"[FERRY] metrics: {self.path} kept changing during the header "
                        f"upgrade; left on the old header for now (next start retries)")
        except FileNotFoundError:
            pass
        except Exception as err:
            self._note_error(err)

    def _ensure_header(self):
        """Write the header iff the file is absent or empty.

        Re-stat'ed on EVERY row instead of latched once: a log-rotated (or
        hand-deleted) metrics.csv otherwise reopens headerless, and the
        first data row after the rotation gets eaten as the header by every
        CSV reader on earth. One stat per row is cheap; a silently
        swallowed measurement is not."""
        try:
            if os.path.getsize(self.path) > 0:
                return
        except OSError:
            pass  # missing (or unstattable) — we are about to create it
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(self.path, "a", encoding="utf-8", newline="") as f:
            if f.tell() == 0:
                f.write(HEADER_LINE + "\n")
                f.flush()

    def _seed_counters(self):
        """Continue the cycle numbering across a proxy restart. Cheap: the
        metrics file is one short line per event, read once at boot."""
        try:
            with open(self.path, encoding="utf-8", newline="") as f:
                for rec in csv.reader(f):
                    if len(rec) >= 3 and rec[1] == "curation" and rec[2]:
                        try:
                            self._cycle = max(self._cycle, int(rec[2]))
                        except ValueError:
                            pass
                    # SEQ MUST SURVIVE A RESTART OR IT MANUFACTURES THE VERY
                    # GAP IT EXISTS TO DETECT: a counter reset to 0 makes every
                    # post-restart row look like a loss. Same file, same pass,
                    # same precedent as the cycle counter above.
                    if len(rec) >= 13 and rec[12]:
                        try:
                            self._seq = max(self._seq, int(rec[12]))
                        except ValueError:
                            continue
        except (OSError, csv.Error):
            return

    def _note_error(self, err):
        self.errors += 1
        if self.errors <= _MAX_ERROR_LOGS:
            log.warning(f"[FERRY] metrics write failed ({self.path}): {err}"
                        + (" — further metrics errors suppressed"
                           if self.errors == _MAX_ERROR_LOGS else ""))

    # ── api ────────────────────────────────────────────────────────────
    def next_cycle(self):
        """1-based curation cycle counter, shared by the curation and
        archive_write rows of the same cycle."""
        with self._lock:
            self._cycle += 1
            return self._cycle

    def row(self, event, session=None, stream_key=None, **fields):
        """Append one row. Unknown fields stay blank. Never raises.

        `session` is the Claude Code session id (X-Claude-Code-Session-Id).
        It is NOT a CSV column: it only selects which delta chain a request
        row belongs to. Callers that don't know it share one chain, which is
        exactly the pre-session behaviour.
        """
        try:
            with self._lock:
                # The pulse suppresses itself when anything else is writing.
                # Stamped for EVERY event, including the pulse's own row, so a
                # healthy proxy emits at most one alive row per silent interval.
                self._last_write = time.time()
                if session:
                    fields.setdefault("session", session)
                if event == "request":
                    # Chains are per STREAM, not per session: a session's main
                    # loop and its side calls share an id, and one poisoning the
                    # other's baseline is what labelled curated main-loop
                    # requests "interleaved" (Zara, 2026-11-28).
                    self._apply_delta(fields, (session or "") + "|" + (stream_key or ""))
                # SEQ: assigned inside the lock, immediately before the row
                # is built, so it is monotonic and gap-free per writer. A gap
                # in this column means a row was LOST -- the one thing a
                # reader could never previously distinguish from nothing
                # having happened. (Zara, 2026-09-09, from Messenger's
                # "a silent loss is not a hole, it is the absence of a hole".)
                self._seq += 1
                fields["seq"] = self._seq
                values = [fields.get("ts_iso") or _now(), event] + [
                    _fmt(fields.get(name)) for name in HEADER[2:]]
                if event not in EVENTS:
                    # Written anyway — losing a row is worse than an
                    # off-contract event name — but say so, loudly.
                    log.warning(f"[FERRY] metrics: off-contract event "
                                f"'{event}' (contract: {', '.join(EVENTS)})")
                unknown = [k for k in fields if k not in HEADER]
                if unknown:
                    # A typo'd field name silently disappearing is how a
                    # measurement gets lost for a week. Say so, keep going.
                    log.warning(f"[FERRY] metrics: ignoring unknown field(s) "
                                f"{unknown} on {event} row")
                self._ensure_header()
                # A lone surrogate (a ring's sender cut inside an emoji) is written escaped: raising
                # here would lose the row and leave the gap in `seq` that means a lost row.
                with open(self.path, "a", encoding="utf-8", errors="backslashreplace", newline="") as f:
                    f.write(_csv_line(values))
                    f.flush()   # an unflushed metric during a crash is a
                                # lost measurement
                self.rows_written += 1
        except Exception as err:
            self._note_error(err)

    def _apply_delta(self, fields, session=None):
        """tokens_in = growth since this STREAM's previous request. Blank when
        the delta is genuinely unknown — first request, first after a restart,
        or an interleaved stream (below). Unknown is blank; it is never 0.

        THE PHANTOM SAWTOOTH (found by Lupo reading a live graph, 2026-08-23;
        flagged HIGH by the round-2 adversarial pass and unfixed until now):
        keying by session id is NOT enough. Claude Code gives a subagent its
        PARENT'S session id, and fires its own small side-queries (session
        title generation) on that same id. So a 20k parent turn and a 512-token
        side-query land on one chain and the graph draws a cliff and a wall
        that never happened — 20,000 down, 20,000 up, both fiction.

        A graph that draws a drop nobody experienced is exactly the instrument
        this project refuses to ship. So:

        A DROP MUST BE EXPLAINED BY A CURATION. Context shrinks for exactly one
        legitimate reason — a curation cycle evicted turns. If context fell and
        the cycle counter has NOT advanced since this chain's previous request,
        the two rows are not consecutive turns of one conversation. We do not
        know this row's delta, so it stays BLANK.

        And critically: an unexplained row DOES NOT UPDATE THE CHAIN. The
        subagent's 512 must not become the parent's baseline, or the parent's
        next real turn reports a 20k surge that also never happened. Poisoning
        the chain is how one phantom becomes two.
        """
        ctx = fields.get("context_tokens")
        if ctx in (None, ""):
            return
        try:
            ctx = int(ctx)
        except (TypeError, ValueError):
            return
        key = session or ""
        previous = self._session_context.get(key)

        if previous is not None:
            prev_ctx, prev_cycle = previous
            # A drop on a request the proxy itself INJECTED a curated prefix into
            # is explained by definition -- whatever ran on this chain since the
            # curation. The cycle test alone failed when the main loop kept
            # growing on uncurated server-held state between a curation and its
            # landing (Zara, 2026-11-26: 816k -> 837k, then the curated 390k
            # read as "unexplained" and every landing was labelled interleaved).
            # A whole MARK, not a substring (Forge): marks are joined ", ".
            injected = "injected" in [m.strip() for m in
                                      re.split(r"[,;]", fields.get("note") or "")]
            if ctx < prev_ctx and self._cycle == prev_cycle and not injected:
                # Unexplained shrink: an interleaved stream on a shared
                # session id. Blank, say so, and leave the chain alone.
                log.info(
                    f"[FERRY] metrics: unexplained context drop "
                    f"{prev_ctx:,} -> {ctx:,} with no curation between "
                    f"(session {key[:8] or '(none)'}); tokens_in left BLANK "
                    f"and the delta chain preserved — this is an interleaved "
                    f"stream (subagent or harness side-query), not a turn.")
                # MARK THE ROW, do not just blank its delta. Blanking stops
                # the fake cliff in tokens_in, but context_tokens is still
                # PLOTTED — so 63 subagent conversations landed on the same
                # axis as 3 real turns and the line read as violent noise
                # around a conversation that was in fact growing smoothly
                # (69,239 -> 129,278). Lupo saw the graph, said "this doesn't
                # match my mental model of a context window," and was right:
                # the instrument was drawing several different minds as one.
                # A reader cannot separate them unless we say which is which.
                note = fields.get("note") or ""
                fields["note"] = (note + "; " if note else "") + "interleaved"
                return
            if fields.get("tokens_in") is None:
                fields["tokens_in"] = ctx - prev_ctx

        self._session_context[key] = (ctx, self._cycle)
        self._session_context.move_to_end(key)
        while len(self._session_context) > _MAX_SESSIONS:
            self._session_context.popitem(last=False)


    def start_liveness(self, interval=None):
        """Emit an `alive` row after each silent `interval`. Idempotent.

        Returns True if a pulse thread is running for this writer.

        The thread is a daemon and never raises into the proxy: a liveness
        signal that can crash the thing it reports on is worse than none. It
        wakes more often than the interval so that a write mid-interval
        correctly pushes the next pulse out rather than being missed.
        """
        iv = LIVENESS_SEC if interval is None else float(interval)
        if not iv or iv <= 0:
            return False
        if self._pulse is not None and self._pulse.is_alive():
            return True

        def _loop():
            tick = max(0.05, min(iv / 4.0, 30.0))
            while True:
                try:
                    time.sleep(tick)
                    if _should_pulse(time.time(), self._last_write, iv):
                        self.row("alive", note=f"liveness pulse; "
                                              f"interval={iv:.0f}s; "
                                              f"silence is not rest")
                except Exception:
                    # Never let the pulse take the proxy down with it.
                    try:
                        time.sleep(tick)
                    except Exception:
                        return

        t = threading.Thread(target=_loop, name="ferry-liveness", daemon=True)
        t.start()
        self._pulse = t
        return True


class ArchiveTotals:
    """lines + bytes across <FERRY_DATA>/archive/archive_*.jsonl.

    "Where the tokens went". Each call only reads the bytes appended to each
    file since the last call (whole-file re-reads would make every curation
    cycle slower than the one before it), so the totals grow monotonically
    while the archive does — but they describe the files that exist NOW: a
    file that is rotated away or deleted stops counting, because a total that
    includes bytes nobody can fetch any more is a lie.
    """

    def __init__(self, archive_dir):
        self.archive_dir = Path(archive_dir)
        self._lock = threading.Lock()
        self._seen = OrderedDict()   # name -> (bytes_counted, lines_counted)

    def totals(self):
        """Returns (lines, bytes), or (None, None) if the archive can't be
        read — blank in the CSV, never a fake zero.

        A missing or unreadable archive directory is "cannot know", NOT zero:
        an empty archive dir really does hold 0 lines, and those two facts
        must never render as the same point on a chart."""
        try:
            with self._lock:
                if not self.archive_dir.is_dir():
                    # Missing (or not a directory, or its parent is unreadable
                    # so we cannot even tell) — unknown, therefore blank.
                    log.warning(f"[FERRY] metrics: archive totals unknown — "
                                f"{self.archive_dir} is not a readable "
                                f"directory")
                    return None, None
                # os.listdir, NOT Path.glob: glob swallows the PermissionError
                # from an unreadable directory and hands back an empty
                # iterator, which would come out as a confident (0, 0) for an
                # archive we could not read a single byte of.
                names = sorted(os.listdir(self.archive_dir))
                files = [self.archive_dir / n for n in names
                         if n.startswith("archive_") and n.endswith(".jsonl")]
                # Prune: a file that no longer exists must stop contributing.
                # Without this, rotation or cleanup leaves the totals quoting
                # bytes that are gone — overstated, and monotonic only because
                # we refused to look.
                present = {path.name for path in files}
                for name in [n for n in self._seen if n not in present]:
                    del self._seen[name]
                for path in files:
                    try:
                        size = path.stat().st_size
                    except OSError:
                        # Rotated away between the glob and the stat: it is no
                        # longer part of the archive, so it is no longer part
                        # of the total. Not an error, and not a guess.
                        self._seen.pop(path.name, None)
                        continue
                    offset, lines = self._seen.get(path.name, (0, 0))
                    if size < offset:
                        # Truncated/replaced under us — recount rather than
                        # report a total we can no longer justify.
                        offset, lines = 0, 0
                    if size > offset:
                        with open(path, "rb") as f:
                            f.seek(offset)
                            while True:
                                chunk = f.read(1 << 20)
                                if not chunk:
                                    break
                                lines += chunk.count(b"\n")
                        self._seen[path.name] = (size, lines)
                    else:
                        self._seen[path.name] = (offset, lines)
                total_bytes = sum(v[0] for v in self._seen.values())
                total_lines = sum(v[1] for v in self._seen.values())
                return total_lines, total_bytes
        except Exception as err:
            log.warning(f"[FERRY] metrics: archive totals unavailable: {err}")
            return None, None


# ── process-wide access ────────────────────────────────────────────────
# server.py and curation.py must share ONE writer: the cycle counter, the
# token delta and the row lock all live in it.
_writers = {}
_writers_lock = threading.Lock()


def metrics_enabled():
    """Metrics are a Ferry feature: curation mode, nothing else required.
    Default upstream mode never even builds a writer.

    FERRY_DATA is NOT part of the gate. `ROLLING_CONTEXT_CURATION=ferry` with
    FERRY_DATA unset is a supported config — curation and the proxy state
    store both fall back to ~/ferry-data — and a supported config that
    silently loses its instrumentation is a bug, not a feature."""
    curation = (os.environ.get("ROLLING_CONTEXT_CURATION") or "").lower()
    return curation == "ferry"


def data_dir():
    """The Ferry data directory: $FERRY_DATA, else ~/ferry-data. Same rule as
    curation.py and server.py — one directory, decided in one way."""
    return os.environ.get("FERRY_DATA") or str(Path.home() / "ferry-data")


def disabled_reason():
    """Why metrics are off, as one human sentence, or None when they are on.
    The startup banner prints this: 'no metrics' must never be a silence."""
    if metrics_enabled():
        return None
    curation = os.environ.get("ROLLING_CONTEXT_CURATION") or "(unset)"
    return (f"ROLLING_CONTEXT_CURATION={curation} (metrics are a Ferry "
            f"curation-mode feature; set ROLLING_CONTEXT_CURATION=ferry)")


def _canonical(path):
    """Absolute, ~-expanded, symlink-resolved. Used as the writer CACHE KEY so
    server.py and curation.py naming the same physical file two different ways
    (~/ferry-data vs /home/x/ferry-data vs a symlink) get ONE writer — two
    writers means two locks, two cycle counters and two delta chains on one
    file, which is how a cycle number ends up used twice."""
    return os.path.realpath(os.path.abspath(os.path.expanduser(str(path))))


def get_writer(dir_=None):
    """Shared MetricsWriter for dir_ (default: $FERRY_DATA, else ~/ferry-data),
    or None when metrics are off. Keyed by the resolved path so a test that
    repoints FERRY_DATA gets its own writer instead of a stale one, and so two
    spellings of one path can never get two writers."""
    if not metrics_enabled():
        return None
    base = str(dir_) if dir_ else data_dir()
    path = os.path.abspath(os.path.expanduser(os.path.join(base,
                                                           "metrics.csv")))
    key = _canonical(path)
    with _writers_lock:
        writer = _writers.get(key)
        if writer is None:
            writer = MetricsWriter(path)
            _writers[key] = writer
        return writer
