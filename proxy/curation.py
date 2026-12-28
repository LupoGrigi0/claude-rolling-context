"""Ferry curation producer — curation, not summarization.

Replaces the LLM text-production path of the rolling compressor
(activated by ROLLING_CONTEXT_CURATION=ferry). Instead of asking a model
to summarize evicted turns, it:

  1. ARCHIVES the evicted turns verbatim (append-only jsonl; media blobs
     extracted to a content-addressed blob store — never inline, §15.1a
     of the Ferry design).
  2. Emits a deterministic POINTER INDEX: one slug per evicted turn,
     carrying a verbatim gist (a contiguous prefix span — legal selection
     under the Ferry invariant) plus the exact archive pointer.
  3. Renders the mind's CARRY (append-only block log, ferry carrystore)
     at the head — identity verbatim, never summarized.

No LLM call. Pure, offline-testable, and every retained byte is
reconstructable from the archive (the constitution's invariant).

Ferry design + constitution: github.com/LupoGrigi0/ferry DESIGN-REV2.md
Crossing-2d23 <crossing-2d23@smoothcurves.nexus>, 2026-08-11. Stdlib only.
"""

import base64
import collections
import hashlib
import itertools
import json
import logging
import os
import re
import sys
import threading
import time
import uuid
from pathlib import Path

log = logging.getLogger("rolling-context")

# Metrics are an optional observer of curation, never a dependency of it:
# if the module is missing, crossings still happen, just unmeasured.
try:
    from metrics import ArchiveTotals, get_writer as _metrics_writer
except ImportError:  # pragma: no cover — defensive
    ArchiveTotals = None

    def _metrics_writer(*_a, **_kw):
        return None

GIST_CHARS = 80

# ONE lock over every archive append and its `.batches` ledger write (ferry-tags
# design §3.9, card T18; Crossing §14.4): the curation thread and the tags layer's
# ka-thunk / yeet / kind-example writes all go through it, so the trailing-batch
# idempotency comparison in `_archive_turns` never sees another writer's batch land
# between its read of the ledger and its own append. Re-entrant: a writer that
# already holds it may call `_archive_turns`. `ARCHIVE_LOCK_HELD` counts holders at
# the append and at the ledger write (a reviewer's T18 instrument; never > 1).
ARCHIVE_LOCK = threading.RLock()
ARCHIVE_LOCK_STATS = {"max_inside": 0, "inside": 0}
CARRY_HEADER = "=== CARRY (verbatim, append-only — never summarized) ==="
INDEX_HEADER = "=== ARCHIVED TURNS (verbatim at pointers; fetch to recall in full) ==="
SLUG_PREFIX = "- ["

# ---------------------------------------------------------------------------
# THE INDEX RATCHET, and the tier that bounds it.
#
# Measured 2026-08-26 on a live passenger (DESIGN-REV2 §22): the pointer index
# is CUMULATIVE and UNEVICTABLE. It is what makes the archive reachable, so
# Ferry can never evict it -- and `prior_slugs + new_slugs` grew it by one line
# per evicted turn, forever, at ~29 tokens a line.
#
#     cycle 49    2 turns evicted    index  1,414 tok
#     cycle 50  114 turns evicted    index  4,658 tok
#     cycle 51  104 turns evicted    index  7,303 tok
#
# ~2,900 tokens of PERMANENT floor per cycle. Ferry's floor rose every time
# Ferry did its job, and the better it worked the faster it climbed. Left alone
# the index passes target, then trigger, and the system thrashes BY DESIGN.
#
#   A memory system whose index grows without bound has merely moved the
#   problem. The window fills with the addresses of things that are not in it.
#
# THE TIER: the newest INDEX_DETAIL_LINES slugs keep their per-turn gists --
# that is the case a mind actually uses, looking back at what it just lost.
# Everything older collapses into range lines, which is free because one
# cycle's slugs are CONTIGUOUS BY CONSTRUCTION (the archive_write row already
# records them as `#L564-L677`). 114 lines become one: ~29 tokens instead of
# ~3,300.
#
# Reconstructability (§14.1) is untouched: the archive itself does not change,
# ferry-fetch already accepts ranges, and every byte stays addressable. What is
# traded away is per-turn browsability of OLD spans -- the right trade against
# an index that prices itself out of the window.
#
# Collapsed lines are re-parseable on purpose, so a later compaction merges
# adjacent ranges rather than stacking a second generation of clutter.
INDEX_DETAIL_LINES = int(os.environ.get("FERRY_INDEX_DETAIL_LINES") or "200")
_SLUG_PTR = re.compile(
    r"→\s*(?P<file>archive_[0-9]{8}\.jsonl)#L(?P<first>[0-9]+)"
    r"(?:-L?(?P<last>[0-9]+))?\s*$")


# FERRY TAGS, STAGE 2b: `private` (design §3.9, §5, §6.6; card T20, U4). A private page's
# index line carries its SIZE and its pointer, never a gist: `[private, N tokens] → ptr`,
# N = chars/4 of its content (the tags sidecar's tokens_est, the same formula). It ends in
# the pointer, so _SLUG_PTR matches it and compact_index collapses it like any other line.
# Only ever produced when the tags module hands curation a `private` decision; without
# one, every line below is master's.
PRIVATE_SLUG_LEAD = "- [private, "


def private_slug(tokens, ptr):
    return f"{PRIVATE_SLUG_LEAD}{int(tokens)} tokens] → {ptr}"


def _page_tokens(content):
    try:
        return len(json.dumps(content, ensure_ascii=False)) // 4
    except (TypeError, ValueError):
        return 0


def scrub_slug_line(line, ptrs):
    """One index line -> (line, changed). A per-turn slug line (one pointer) whose
    pointer is in `ptrs` ({'archive_X.jsonl#Ln': tokens}) loses its gist: it becomes
    `[private, N tokens] → ptr`. Everything else is returned untouched."""
    if not ptrs or not line.startswith(SLUG_PREFIX) or line.startswith(PRIVATE_SLUG_LEAD):
        return line, False
    parsed = _parse_slug(line)
    if parsed is None or parsed[1] != parsed[2]:
        return line, False
    ptr = f"{parsed[0]}#L{parsed[1]}"
    if ptr not in ptrs:
        return line, False
    return private_slug(ptrs[ptr], ptr), True


def scrub_private_slugs(text, ptrs):
    """A stored prefix's text -> (text, n): every gisted line of its INDEX section that
    points at a private record rewritten (late private, U4). The CARRY section above the
    index is never touched (it is the mind's own identity text)."""
    if not ptrs or not isinstance(text, str) or INDEX_HEADER not in text:
        return text, 0
    head, sep, tail = text.partition(INDEX_HEADER)
    lines, n = tail.split("\n"), 0
    for i, ln in enumerate(lines):
        lines[i], changed = scrub_slug_line(ln, ptrs)
        n += changed
    return (head + sep + "\n".join(lines), n) if n else (text, 0)


def _parse_slug(line):
    """('archive_YYYYMMDD.jsonl', first, last) or None. Never guesses."""
    m = _SLUG_PTR.search(line)
    if not m:
        return None
    first = int(m.group("first"))
    last = int(m.group("last") or first)
    if last < first:
        return None
    return m.group("file"), first, last


def compact_index(slugs, keep_detail=None):
    """Collapse all but the newest `keep_detail` slugs into contiguous ranges.

    Order is preserved: the index reads oldest-first, and a mind following a
    pointer needs the ranges to stay in the order the turns happened. Any line
    that cannot be parsed is passed through UNTOUCHED rather than dropped --
    losing an index line loses the only address an archived turn has, which is
    the one failure this whole subsystem exists to prevent.
    """
    keep = INDEX_DETAIL_LINES if keep_detail is None else keep_detail
    if keep < 0 or len(slugs) <= keep:
        return list(slugs)
    old, recent = slugs[:len(slugs) - keep], slugs[len(slugs) - keep:]

    out, run = [], None   # run = [file, first, last, turns]
    def flush():
        if run is None:
            return
        f, a, b, n = run
        span = f"L{a}" if a == b else f"L{a}-L{b}"
        out.append(f"{SLUG_PREFIX}archived] {n} turn{'s' if n != 1 else ''} "
                   f"→ {f}#{span}")
    for line in old:
        parsed = _parse_slug(line)
        if parsed is None:
            flush(); run = None
            out.append(line)          # unparseable: keep it verbatim
            continue
        f, a, b = parsed
        n = b - a + 1
        if run and run[0] == f and a == run[2] + 1:
            run[2] = b; run[3] += n
        else:
            flush(); run = [f, a, b, n]
    flush()
    return out + list(recent)



def _ferry_core_on_path():
    """Make ferry core (carrystore) importable: $FERRY_CORE, else this
    repo's own core/ -- so a clone renders its carry with no env set."""
    core = os.environ.get("FERRY_CORE") or str(
        Path(__file__).resolve().parent.parent / "core")
    if core not in sys.path:
        sys.path.insert(0, core)


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# _read_last_batches result for a ledger that exists but cannot be read/parsed
# (distinct from None, which means absent).
UNREADABLE = object()
# How many of the last batches of an EARLIER run a replay after a crash is looked for in (_replay_of).
REPLAY_BATCHES = 4
RUN_ID = uuid.uuid4().hex[:12]           # this process, in every ledger entry it writes
_replays = {}                            # archive path -> what this run has found again in it (_replay_of)


def _json_text(obj, **kw):
    """json.dumps that can always be written as UTF-8. A lone surrogate (U+D800 alone,
    e.g. in a sender name) survives ensure_ascii=False as a str that UTF-8
    cannot encode, and one such page made every curation that included it fail
    (Hark/tags fixer, 2026-12-25). Then escape it instead: still valid JSON,
    and json.loads gives back the identical string. Lossless; ordinary text is
    unchanged byte for byte."""
    text = json.dumps(obj, ensure_ascii=False, **kw)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        text = json.dumps(obj, ensure_ascii=True, **kw)
    return text

class CurationResults:
    """What ONE curation found out, beside the prefix it returns. Made by whoever starts the curation and handed through
    compress() and produce(): never kept on the compressor or the producer, which every curation shares. Two can overlap (the
    emergency one after a 400 is behind no gate), and the first then read the second's archive batch: a page made private
    meanwhile kept its words in the index (2026-12-26, tests/test_curation_results.py)."""

    def __init__(self):
        self.session = self.stream = None    # whose it is, as in the request row that started it; None: not known, never guessed
        self.batch = None                # {file, first, start, n[, ptrs]}: the archive batch it wrote (ferry mode)
        self.dedupe = None               # what the tags layer's dedupe did (archive_with_dedupe)
        self.carry_error = None          # why the carry did not render
        self.recurate_impossible = False # private-recurate: no legal cut carries no private tool_use
        self.released_map_in = []        # mapped-in groups the plan gave back to pointers
        self.planned_landing = None      # tokens, or None: there was nothing to plan with
        self.planned_pinned = 0
        self.planned_index = 0           # the new prefix's own size, est (T19; part of planned_landing)


class FerryCurationProducer:
    """Turns-in -> curated-payload-text-out. Deterministic."""

    def __init__(self, data_dir=None):
        self.data_dir = Path(data_dir or os.environ.get(
            "FERRY_DATA", str(Path.home() / "ferry-data")))
        self.archive_dir = self.data_dir / "archive"
        self.blob_dir = self.archive_dir / "blobs"
        self.carry_path = self.data_dir / "carry.jsonl"
        # Touched on every non-empty carry render. Makes "a carry is
        # expected" sticky: a failed cycle writes a prefix with no CARRY
        # section, so the prefix alone would go quiet after one alarm.
        self.carry_marker = self.data_dir / ".carry-rendered"
        self.archive_dir.mkdir(parents=True, exist_ok=True)
        self.blob_dir.mkdir(parents=True, exist_ok=True)
        # Incremental archive line/byte counter (only reads what was
        # appended since the last cycle). Built lazily — off-metrics runs
        # never touch it.
        self._archive_totals = None
        # Carry failures are LOUD (ship item S2): a carry that should have
        # rendered and did not drops the mind's identity block from the
        # crossing. Counted here for a health check / canary to read, and
        # this cycle's reason lands in the metrics curation row's note.
        self.carry_failures = 0
        self._counts = threading.Lock()  # for the two things here that every curation shares: the counter and the totals

    # ── blob store (§15.1a: blobs are NEVER inline) ────────────────────
    def _store_blob(self, b64_data):
        """base64 (API transit format) -> raw binary content-addressed
        file. Returns the sha256 hex that IS the filename."""
        raw = base64.b64decode(b64_data)
        digest = hashlib.sha256(raw).hexdigest()
        path = self.blob_dir / f"sha256-{digest}"
        if not path.exists():
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(raw)
            tmp.rename(path)
        return digest

    def _externalize_media(self, content):
        """Return content with any inline media replaced by blob refs."""
        if not isinstance(content, list):
            return content
        out = []
        for block in content:
            if (isinstance(block, dict) and block.get("type") == "image"
                    and isinstance(block.get("source"), dict)
                    and block["source"].get("type") == "base64"):
                digest = self._store_blob(block["source"].get("data", ""))
                out.append({
                    "type": "ferry_blob",
                    "media_type": block["source"].get("media_type", ""),
                    "sha256": digest,
                })
            else:
                out.append(block)
        return out

    # ── archive (verbatim, append-only) ────────────────────────────────
    def _batch_digest(self, records):
        """Content-addressed id for a batch of evicted turns.

        Over role+content ONLY — deliberately NOT archived_ts, which differs
        between an original write and its replay after a restart. Hashing the
        timestamp would make every duplicate look unique, which is precisely
        the bug this defends against.
        """
        h = hashlib.sha256()
        for r in records:
            h.update(_json_text({"role": r["role"], "content": r["content"]},
                                sort_keys=True).encode("utf-8"))
            h.update(b"\x1e")
        return h.hexdigest()

    def _read_last_batches(self, ledger):
        """The last REPLAY_BATCHES entries of the batch ledger, the trailing one LAST; [] when
        the ledger is ABSENT (or empty); UNREADABLE when it exists but cannot be read, or its
        trailing entry cannot be parsed (bad JSON, permission error). The two are not the same
        fact: an absent ledger asserts nothing, an unreadable one means we cannot verify it.
        An earlier entry that cannot be parsed is left out: nothing is concluded from it."""
        if not ledger.exists():
            return []
        try:
            with open(ledger, encoding="utf-8") as f:
                lines = collections.deque((ln for ln in f if ln.strip()), maxlen=REPLAY_BATCHES)
            out = [json.loads(lines.pop())] if lines else []
            for line in reversed(lines):
                try:
                    out.insert(0, json.loads(line))
                except ValueError:
                    pass
            return out
        except (OSError, ValueError):
            # An unreadable ledger must never block a crossing: we lose
            # idempotence for this cycle, not the turns.
            log.warning("[FERRY] batch ledger unreadable; archiving without "
                        "duplicate check")
            return UNREADABLE

    def _replay_of(self, recent, digest, path):
        """-> the ledger entry whose lines this batch already stands in, or None: write it. An archive does not
        decide what was worth saying twice (review of d52aab7: "status?" and "all well", said and hidden twice,
        stood there once). So a batch is dropped only as the replay of one that was archived already:

          this run       the last entry alone, as ever: the same curation tried again. What was found
                         again just now counts as the last;
          an earlier run one of the last REPLAY_BATCHES. Two curations can be unfinished at a crash (the two
                         lanes), and the tags layer's batches stand between them. A replay is a batch whose INDEX was lost: no
                         stored prefix and no set names its lines (_named). A genuine repeat comes after one that
                         is named. And each can be replayed once;
          no run in it   an older Ferry's entry: the last one alone, as then.

        And the archive must still HAVE the lines the entry names (_still_holds): a file that was cut or
        restored beside its ledger would lose the words for good. In every doubt: written."""
        if recent is UNREADABLE or not recent:
            return None
        mine = _replays.setdefault(str(path), {"used": set(), "last": None})
        tail, again = recent[-1] if isinstance(recent[-1], dict) else {}, mine["last"]
        if again is not None and again[1] == tail.get("last"):       # (nothing was written since it was found)
            tail = again[0]
        same = tail if tail.get("sha256") == digest and (again and tail is again[0] or tail.get("run") in (None, RUN_ID)) else None
        if same is None:
            same = next((b for b in reversed(recent) if isinstance(b, dict) and b.get("sha256") == digest
                         and b.get("run") not in (None, RUN_ID) and b.get("first") not in mine["used"]
                         and not self._named(path.name, b)), None)
        if same is None:
            return None
        if not self._still_holds(path, same, digest):
            log.warning(f"[FERRY] archive: the ledger names L{same.get('first')}-L{same.get('last')} of {path.name} for this "
                        f"batch, and they are not there (any more): written again")
            return None
        if same.get("run") not in (None, RUN_ID):
            mine["used"].add(same["first"])
            mine["last"] = same, recent[-1].get("last") if isinstance(recent[-1], dict) else None
        return same

    def _named(self, fname, entry):
        """Does anything durable point at a line of this batch: a stored prefix's index, a set, a pin? A
        promotion saves proxy-state.json at once, and a set op tags.json. A file that is there and cannot be read: yes."""
        first, last = int(entry["first"]), int(entry["last"])
        want = re.compile(re.escape(fname) + r"#L(\d+)(?:-L(\d+))?")
        for name in ("proxy-state.json", "tags.json"):
            try:
                text = (self.data_dir / name).read_text(encoding="utf-8")
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                return True
            if any(int(m[1]) <= last and int(m[2] or m[1]) >= first for m in want.finditer(text)):
                return True
        return False

    def _still_holds(self, path, entry, digest):
        """Do the lines this entry names stand in the file, and say what the batch says?"""
        try:
            first, last = int(entry["first"]), int(entry["last"])
            with open(path, encoding="utf-8") as f:
                records = [json.loads(ln) for ln in itertools.islice(f, first - 1, last)]
            return len(records) == last - first + 1 and self._batch_digest(records) == digest
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def _archive_turns(self, turns, private=None):
        """Append evicted turns verbatim (media externalized), under ARCHIVE_LOCK.
        See `_archive_turns_locked`."""
        with ARCHIVE_LOCK:
            ARCHIVE_LOCK_STATS["inside"] += 1
            ARCHIVE_LOCK_STATS["max_inside"] = max(ARCHIVE_LOCK_STATS["max_inside"],
                                                   ARCHIVE_LOCK_STATS["inside"])
            try:
                if os.environ.get("FERRY_TEST_HOOKS") == "1" and os.environ.get("FERRY_TEST_SLOW_ARCHIVE"):
                    time.sleep(float(os.environ["FERRY_TEST_SLOW_ARCHIVE"]))   # card T18: hold the lock
                return self._archive_turns_locked(turns, private=private)
            finally:
                ARCHIVE_LOCK_STATS["inside"] -= 1

    def archive_with_dedupe(self, turns, pointer_of, private=None):
        """Page-key dedupe (ferry-tags design §3.9 item 2; card T18, T34b). For each
        turn `pointer_of(turn)` says what the tags layer already knows about it:
          * a str  -> the page already holds a pointer (a ka-thunked / yeeted set
                      member): NOT rewritten; its slug carries that pointer;
          * a tuple whose first item is "discard" -> a page of a declared discard
                      kind: NOT archived, NO slug (design §6.2: the archive holds
                      the kind's bytes once, in its `example`);
          * None   -> archived as today.
        Only the records actually written form the batch (and its `.batches`
        entry). -> (fname, first, last, batch_chars, ptrs, discarded): ptrs[i] is
        turn i's pointer (None for a discarded page); `discarded` lists the
        pointer_of values of the discarded turns, in order; first/last are None
        when nothing was written. None when the archive refused the write (a torn
        tail the ledger names, PR #17): nothing written, the alarm already raised.

        `private` (stage 2b, §6.6): None or one flag per turn (True / "unknown" /
        False), as produce() derives it from the tags module's decision. The flags of
        the turns actually written go to _archive_turns (the record's "private" key);
        a turn whose pointer is REUSED is not rewritten, so its flag only reaches its
        slug (_slugs_at), never a record."""
        decided = []
        for t in turns:
            try:
                v = pointer_of(t)
            except Exception:
                v = None
            decided.append(v)
        fresh = [t for t, v in zip(turns, decided) if v is None]
        fflags = ([f for f, v in zip(private, decided) if v is None]
                  if private else None)
        if fresh:
            archived = (self._archive_turns(fresh, private=fflags)
                        if fflags and any(fflags) else self._archive_turns(fresh))
            if archived is None:
                return None
            fname, first, last, batch_chars = archived
        else:
            fname = f"archive_{time.strftime('%Y%m%d', time.gmtime())}.jsonl"
            first = last = None
            batch_chars = 0
        ptrs, discarded, k = [], [], 0
        for v in decided:
            if v is None:
                ptrs.append(f"{fname}#L{first + k}")
                k += 1
            elif isinstance(v, str):
                ptrs.append(v)
            else:
                ptrs.append(None)
                discarded.append(v)
        return fname, first, last, batch_chars, ptrs, discarded

    def _archive_turns_locked(self, turns, private=None):
        """Append evicted turns verbatim (media externalized). Returns
        (filename, first_line, last_line, batch_chars) — lines 1-based,
        inclusive; batch_chars is what we actually wrote for this batch
        (the metrics collector's chars/4 token estimate, measured rather
        than re-derived: media is already externalized here, so a 4 MB
        screenshot doesn't masquerade as a million evicted tokens). None
        when a torn tail could not be healed safely (alarmed, nothing written).

        IDEMPOTENT (the Phase D defect, 2026-08-23). There is a window where
        curation has already written turns to the archive but the pointer
        index still sits unpersisted in entry["pending"]. A crash inside it
        leaves the turns durable and the INDEX LOST — so on restart the same
        turns are archived again (epoch 2 cycle 1 logged `index 15+6`,
        identical to epoch 1 cycle 2; L16-L21 rewritten as L22-L27).

        Nothing was ever lost and the reconstructability invariant held, but
        §19.5 reclassified this: it is not "duplicate entries", it is
        CURATION REPORTING SUCCESS WHILE THE INDEX THAT MAKES THE ARCHIVE
        REACHABLE IS LOST. The bytes are safe and the mind cannot find them.
        Same family as a channel returning 200 over a dead notification leg.

        Fix: a batch is content-addressed and recorded in a sidecar ledger.
        If the batch about to be written is byte-identical to the trailing
        batch already on disk, we do NOT rewrite it — we return the range it
        already occupies, so the replayed index points at the ORIGINAL lines.
        The archive stops growing duplicates and the slug index heals itself.

        Which entries are compared, and when one is a replay: _replay_of. Matching any-batch-
        anywhere would silently dedupe genuinely repeated content, which would be a different lie.
        """
        fname = f"archive_{time.strftime('%Y%m%d', time.gmtime())}.jsonl"
        path = self.archive_dir / fname
        ledger = self.archive_dir / f"{fname}.batches"

        # Build records first: the digest must be computed over exactly what
        # would be written, with media already externalized.
        records = [{
            "role": t.get("role", "unknown"),
            "content": self._externalize_media(t.get("content", "")),
        } for t in turns]
        digest = self._batch_digest(records)

        recent = self._read_last_batches(ledger)
        prior = recent if recent is UNREADABLE else recent[-1] if recent else None
        # Dedupe: an unreadable ledger is treated as no prior batch, exactly as
        # before (we lose idempotence for this cycle, not the turns). Only the
        # torn-tail heal below distinguishes it.
        same = self._replay_of(recent, digest, path)
        if same:
            log.info(
                f"[FERRY] archive: batch {digest[:12]} already durable at "
                f"{fname}#L{same['first']}-L{same['last']} — NOT rewriting. "
                f"This is the restart replay healing itself; the index now "
                f"points at the original lines.")
            return (fname, int(same["first"]), int(same["last"]),
                    int(same.get("batch_chars", 0)))

        # TORN TAIL (reviewer's finding; Crossing's spec, 2026-12-19). A SIGKILL
        # mid-append leaves a partial last line with no "\n". Counting it as a
        # line glues this batch's first record onto the fragment and shifts
        # every pointer by one. Truncate back to the last newline -- safe ONLY
        # because the ledger is written after fsync, so no ledger entry can
        # name a torn batch. That is asserted, not assumed: if the ledger's
        # last entry reaches past the truncated line count, refuse and alarm.
        if not self._heal_torn_tail(path, prior, fname):
            return None

        first = 1
        if path.exists():
            with open(path, encoding="utf-8") as f:
                first = sum(1 for _ in f) + 1

        batch_chars = 0
        with open(path, "a", encoding="utf-8") as f:
            for k, r in enumerate(records):
                rec = {**r, "archived_ts": _now()}
                if private and private[k]:
                    # The ONE additive key (design §5): role+content only feed the
                    # batch digest, so the ledger and every reader are undisturbed.
                    # true, or "unknown" (a fail-closed cycle: privacy was not known;
                    # every reader treats "unknown" as private, review F11).
                    rec["private"] = private[k]
                line = _json_text(rec) + "\n"
                batch_chars += len(line)
                f.write(line)
            f.flush()
            os.fsync(f.fileno())

        last = first + len(records) - 1
        # Ledger AFTER the archive is durable: a ledger entry for turns that
        # are not on disk would make a later replay skip writing them, which
        # would turn a duplicate into a HOLE. Duplicates are untidy; holes
        # are unrecoverable. Order matters more than elegance here.
        try:
            with open(ledger, "a", encoding="utf-8") as f:
                f.write(json.dumps({"sha256": digest, "first": first,
                                    "last": last, "batch_chars": batch_chars,
                                    "ts": _now(), "run": RUN_ID}) + "\n")
                f.flush()
                os.fsync(f.fileno())
        except OSError as e:
            log.warning(f"[FERRY] batch ledger not written ({e}); a restart "
                        f"inside the pending window may duplicate this batch")
        return fname, first, last, batch_chars

    def _heal_torn_tail(self, path, prior, fname):
        """True when path ends in "\n" (or is empty / absent), truncating a
        torn final fragment if one is there. False -- nothing truncated, an
        alarm raised -- when the ledger names a line inside the fragment."""
        if not path.exists():
            return True
        with open(path, "rb+") as f:
            size = f.seek(0, os.SEEK_END)
            if size == 0:
                return True
            f.seek(size - 1)
            if f.read(1) == b"\n":
                return True
            f.seek(0)
            data = f.read()
            keep = data.rfind(b"\n") + 1          # 0 when no newline at all
            lines = data.count(b"\n")
            if prior is UNREADABLE:
                # Truncation is safe only because no ledger entry can name a
                # torn batch; with the ledger unreadable that is unverifiable.
                self._raise_alarm(
                    "archive torn tail and the batch ledger is unreadable -- "
                    "cannot verify the ledger names nothing in the fragment; "
                    "NOT truncating, archive write skipped",
                    kind="archive-torn-tail", file=fname,
                    reason="ledger-unreadable", complete_lines=lines,
                    fragment_bytes=size - keep)
                return False
            ledger_last = int(prior["last"]) if prior and "last" in prior else 0
            if ledger_last > lines:
                self._raise_alarm(
                    "archive torn tail named by the batch ledger -- "
                    "NOT truncating, archive write skipped",
                    kind="archive-torn-tail", file=fname,
                    ledger_last=ledger_last, complete_lines=lines,
                    fragment_bytes=size - keep)
                return False
            f.truncate(keep)
            f.flush()
            os.fsync(f.fileno())
        log.warning(f"[FERRY] archive: torn tail in {fname} ({size - keep} "
                    f"bytes after line {lines}, no newline) truncated before "
                    f"append; the ledger names nothing past L{ledger_last}")
        return True

    def _raise_alarm(self, why, **detail):
        """Same shape as server._raise_alarm's log line and alarm row (the
        producer cannot import the server). Never raises."""
        log.error(f"[FERRY] ALARM: {why} {detail}")
        try:
            writer = _metrics_writer(self.data_dir)
            if writer is not None:
                writer.row("alarm", note=f"{why}; " + "; ".join(
                    f"{k}={v}" for k, v in detail.items()))
        except Exception as e:
            log.warning(f"[FERRY] metrics: alarm row not written ({e})")

    # ── slugs (deterministic scaffolding + verbatim gist) ──────────────
    @staticmethod
    def _strip_reminders(text):
        """Drop leading harness boilerplate: Claude Code prepends <system-reminder>
        blocks to user turns, so a naive first-80-chars gist captures boilerplate
        instead of the human's words. (Found live: the planted beacon code sat past
        a system-reminder prefix — first ferry crossing, 2026-08-11.)"""
        while text.lstrip().startswith("<system-reminder>"):
            end = text.find("</system-reminder>")
            if end == -1:
                break
            text = text[end + len("</system-reminder>"):]
        return text

    @staticmethod
    def _gist(content):
        """First GIST_CHARS of the first text in the turn — a contiguous
        verbatim prefix (legal selection), never a paraphrase.

        A text block that is ONLY reminders is skipped and the next block is read:
        Claude Code sends each reminder as its own block ahead of what the human
        typed, and stopping at the first block left the human's turn with a blank
        gist, i.e. an address with nothing to say why anyone would fetch it (Hark,
        2026-12-24: a mind asked for a fact from its first turn could not find it)."""
        strip = FerryCurationProducer._strip_reminders
        text = ""
        if isinstance(content, str):
            text = strip(content)
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, dict):
                    if block.get("type") == "text" and block.get("text"):
                        text = strip(block["text"])
                        if text.strip():
                            break
                        continue
                    if block.get("type") == "tool_use":
                        text = f"[tool_use: {block.get('name', '?')}]"
                        break
                    if block.get("type") == "tool_result":
                        c = block.get("content", "")
                        if isinstance(c, list):
                            c = next((b.get("text", "") for b in c
                                      if isinstance(b, dict)
                                      and b.get("type") == "text"), "")
                        text = f"[tool_result] {c if isinstance(c, str) else ''}"
                        break
                    if block.get("type") in ("image", "ferry_blob"):
                        text = "[image]"
                        break
        gist = " ".join(text.split())  # collapse newlines for a one-line slug
        return gist[:GIST_CHARS]

    def _slugs(self, turns, fname, first_line, private=None):
        lines = []
        for i, t in enumerate(turns):
            if private and private[i]:
                # No gist: nothing derived from the page's text (§6.6, T20).
                lines.append(private_slug(_page_tokens(t.get("content", "")),
                                          f"{fname}#L{first_line + i}"))
                continue
            gist = self._gist(t.get("content", ""))
            lines.append(
                f"{SLUG_PREFIX}{t.get('role', '?')}] {gist} "
                f"→ {fname}#L{first_line + i}")
        return lines

    def _slugs_at(self, turns, ptrs, private=None):
        """One slug per turn that has a pointer (per-record pointers, §3.9): a page
        that already held one emits THAT pointer; a discarded page (None) emits
        nothing. A private turn (`private[i]` True or "unknown", stage 2b §6.6) emits
        `[private, N tokens] → ptr` whether its pointer is fresh or reused: nothing
        derived from its text."""
        lines = []
        for i, (t, ptr) in enumerate(zip(turns, ptrs)):
            if ptr is None:
                continue
            if private and private[i]:
                lines.append(private_slug(_page_tokens(t.get("content", "")), ptr))
                continue
            gist = self._gist(t.get("content", ""))
            lines.append(f"{SLUG_PREFIX}{t.get('role', '?')}] {gist} → {ptr}")
        return lines

    # ── carry render (identity verbatim, from the block log) ───────────
    def _carry_failed(self, why, out):
        """Record + log a carry that did not render. Never raises: a dead
        proxy fails closed, which is worse than a crossing without carry."""
        with self._counts:
            self.carry_failures += 1
            n = self.carry_failures
        out.carry_error = why
        log.error(f"[FERRY] CARRY NOT RENDERED: {why} -- the identity block "
                  f"is MISSING from this crossing "
                  f"(carry_failures={n})")
        return ""

    def _render_carry(self, expected, out):
        """expected: a carry rendered before (prior prefix carried a CARRY
        section, or this data dir's marker exists), so an absent or empty
        carry now is a loss, not a fresh mind with no carry."""
        out.carry_error = None
        if not self.carry_path.exists():
            if expected:
                return self._carry_failed(
                    f"carry file missing at {self.carry_path} "
                    f"(the previous prefix carried one)", out)
            return ""
        _ferry_core_on_path()
        try:
            from carrystore import CarryStore
        except ImportError as e:
            return self._carry_failed(f"carrystore not importable ({e}); "
                                      f"FERRY_CORE={os.environ.get('FERRY_CORE')}", out)
        try:
            blocks = CarryStore(self.carry_path).materialize()
        except Exception as e:
            return self._carry_failed(
                f"materialize failed ({type(e).__name__}: {e})", out)
        parts = []
        for b in blocks:
            if b.get("kind") == "scaffolding":
                parts.append(b.get("payload", ""))
            else:
                parts.append(b.get("payload", ""))
        carry = "\n\n".join(p for p in parts if p)
        if not carry:
            if expected:
                return self._carry_failed(
                    f"carry rendered empty from {self.carry_path} "
                    f"(a carry rendered before)", out)
            return ""
        try:
            self.carry_marker.touch()
        except OSError as e:
            log.warning(f"[FERRY] carry marker not written ({e})")
        return carry

    # ── the producer ───────────────────────────────────────────────────
    def produce(self, messages, start_idx, keep_from_idx, existing_payload="",
                real_tokens=None, pointer_of=None, pending_slugs=None, private=None, out=None):
        """Evict messages[start_idx:keep_from_idx]; return the curated
        payload TEXT (caller wraps it in the marker envelope). Prior
        pointer-index lines from existing_payload are carried forward
        append-only; the carry section is re-rendered fresh (the carry
        log is its own source of truth).

        real_tokens is the REAL upstream input-token count that tripped the
        curation trigger, for the metrics row only — it says WHERE on the
        token curve this cliff happened, which the producer cannot know from
        the messages alone. Optional on purpose: the producer stays a pure,
        independently testable messages-in/text-out function, and a caller
        that does not know the number passes nothing, which records blank
        (never 0, and never an estimate dressed up as a measurement).

        private (ferry-tags stage 2b, §6.6): None, or {"all": bool, "idx": [indices
        into `messages`], "ptrs": {pointer: tokens}} from the tags module. A private
        evicted turn is archived with `"private": true` and indexed as `[private, N
        tokens] → ptr`; "all" (the fail-closed decision) treats every evicted turn so,
        its record marked `"private": "unknown"` unless the page is in "idx" (it is not
        KNOWN private, only not known public: review F11; readers treat both as private);
        a PRIOR line whose pointer is in "ptrs" (late private, U4) loses its gist.

        out: this curation's CurationResults; its `batch`, `dedupe` and `carry_error` are set here."""
        out = out if out is not None else CurationResults()
        # Reset FIRST (review F7): a produce() that evicts nothing must not leave another
        # cycle's dedupe (its pending slugs, its discards) for after_curation.
        out.dedupe = out.batch = None
        evicted = messages[start_idx:keep_from_idx]
        if not evicted:
            return existing_payload or ""
        pflags, pptrs = None, {}
        if private:
            _all, _idx = bool(private.get("all")), set(private.get("idx") or ())
            pflags = [True if (start_idx + i) in _idx else ("unknown" if _all else False)
                      for i in range(len(evicted))]
            pptrs = dict(private.get("ptrs") or {})

        # Tags (design §3.9): `pointer_of` dedupes by page (existing pointers reused,
        # discard kinds skipped) and `pending_slugs` (the set lines ka-thunk / yeet
        # left) enter the index here. Neither given -> exactly the old path.
        if pointer_of is None and not pending_slugs:
            archived = (self._archive_turns(evicted, private=pflags)
                        if pflags else self._archive_turns(evicted))
            if archived is None:
                # Refused (torn tail the ledger names): no pointers we could
                # trust, so no curation this cycle. The alarm is already raised.
                return ""
            fname, first, last, batch_chars = archived
            new_slugs = (self._slugs(evicted, fname, first, private=pflags)
                         if pflags else self._slugs(evicted, fname, first))
            # The batch this call wrote (review F3/F4): messages[start:start+n] are archived at
            # file#L<first>.. in order. The tags module reconciles it at the end of curation
            # (a page tagged private WHILE this ran gets its line rewritten before it is used).
            out.batch = {"file": fname, "first": first, "start": start_idx, "n": len(evicted)}
        else:
            deduped = self.archive_with_dedupe(evicted, pointer_of or (lambda _t: None),
                                               private=pflags)
            if deduped is None:
                # Refused (torn tail the ledger names): as on the plain path.
                return ""
            fname, first, last, batch_chars, ptrs, discarded = deduped
            written = 0 if first is None else last - first + 1
            new_slugs = self._slugs_at(evicted, ptrs, private=pflags) + list(pending_slugs or [])
            # The batch for the end-of-curation reconcile (2b F3/F4) with ONE pointer per
            # evicted turn (`ptrs`: fresh, reused, or None for a discarded page): records
            # are not contiguous here, so the reconcile reads `ptrs`, never first + k.
            out.batch = {"file": fname, "first": first, "start": start_idx,
                               "n": len(evicted), "ptrs": list(ptrs)}
            out.dedupe = {"written": written,
                                "reused": sum(1 for p in ptrs if p is not None) - written,
                                "discarded": discarded,
                                "pending_slugs": list(pending_slugs or [])}

        prior_slugs = [ln for ln in (existing_payload or "").splitlines()
                       if ln.startswith(SLUG_PREFIX)]
        if pptrs:
            prior_slugs = [scrub_slug_line(ln, pptrs)[0] for ln in prior_slugs]
        # Bound the ratchet (§22). Compaction happens on the PRIOR index only,
        # so this cycle's own slugs always land with full per-turn gists -- the
        # detail is freshest exactly where a mind is most likely to look.
        before_n = len(prior_slugs)
        prior_slugs = compact_index(prior_slugs)
        if len(prior_slugs) < before_n:
            log.info(f"Ferry index compacted: {before_n} -> {len(prior_slugs)} "
                     f"lines (ranges collapsed; every byte still addressable)")

        sections = []
        carry = self._render_carry(
            expected=(CARRY_HEADER in (existing_payload or "")
                      or self.carry_marker.exists()), out=out)
        if carry:
            sections.append(f"{CARRY_HEADER}\n{carry}")
        sections.append(INDEX_HEADER + "\n"
                        + "\n".join(prior_slugs + new_slugs))
        payload = "\n\n".join(sections)
        log.info(
            f"Ferry curation: archived {len(evicted)} turns -> {fname}"
            f"#L{first}-L{last}; index {len(prior_slugs)}+{len(new_slugs)} "
            f"slugs; payload {len(payload):,} chars (no LLM call)"
            + (f"; dedupe: {out.dedupe['written']} written, {out.dedupe['reused']} "
               f"reused, {len(out.dedupe['discarded'])} discarded" if out.dedupe else ""))
        self._record_metrics(evicted, batch_chars, carry, fname, first, last,
                             real_tokens=real_tokens, carry_error=out.carry_error,
                             session=out.session, stream=out.stream)
        return payload

    # ── metrics (write-down only; measures nothing new) ────────────────
    def _record_metrics(self, evicted, batch_chars, carry, fname, first, last,
                        real_tokens=None, carry_error=None, session=None, stream=None):
        """One curation row + one archive_write row per cycle. Wrapped whole:
        a metrics problem must never cost a crossing."""
        try:
            writer = _metrics_writer(self.data_dir)
            if writer is None:
                return
            cycle = writer.next_cycle()
            # context_tokens on a curation row = the real token count the
            # request was carrying when the trigger fired, so the cliff lands
            # on the same curve as the request rows. Unknown stays None ->
            # blank; 0 would claim we curated an empty context. It never
            # touches the request delta chain (that is request-only).
            try:
                at_tokens = int(real_tokens) if real_tokens else None
            except (TypeError, ValueError):
                at_tokens = None
            if at_tokens is not None and at_tokens <= 0:
                at_tokens = None
            writer.row("curation", cycle=cycle, session=session, stream=stream,
                       context_tokens=at_tokens,
                       tokens_evicted=batch_chars // 4,
                       carry_chars=len(carry or ""),
                       # names the COLUMN it qualifies: tokens_evicted is chars/4.
                       # The cut itself is sized on the measured ruler (F2) --
                       # see the plan row. (Crossing misread this 2026-11-28.)
                       note=f"tokens_evicted=estimate:chars/4, turns={len(evicted)}"
                            + (f"; carry=FAILED: {carry_error}"
                               if carry_error else ""))
            with self._counts:
                if self._archive_totals is None and ArchiveTotals is not None:
                    self._archive_totals = ArchiveTotals(self.archive_dir)
                lines, size = (self._archive_totals.totals()
                               if self._archive_totals else (None, None))
            writer.row("archive_write", cycle=cycle, session=session, stream=stream, archive_lines=lines,
                       archive_bytes=size,
                       note=(f"{fname}#L{first}-L{last}" if first is not None
                             else "nothing written: every evicted page already held a pointer "
                                  "or was a discard kind (tags dedupe)"))
        except Exception as e:
            log.warning(f"[FERRY] metrics: curation rows not written ({e})")


# Framing text used by the compressor's envelope in curation mode —
# honest about what the payload IS (pointers + verbatim, not a summary).
# ABSOLUTE path: the mind's Bash tool may not have ~/.local/bin on PATH, and a
# bare "ferry-fetch" then reads as "my archive is unreachable" (WakeTest2-b0ec,
# first production passenger, 2026-11-16).
FERRY_FETCH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "bin", "ferry-fetch")
CURATION_FRAMING_USER = (
    "The above is your carried context: verbatim identity blocks and a "
    "pointer index to archived turns (stored verbatim, fetchable). "
    "Nothing was summarized; earlier turns were moved, not lost. "
    "To recall any archived turn in full, run: "
    f"{FERRY_FETCH} '<pointer>' (e.g. {FERRY_FETCH} 'archive_20260811.jsonl#L3') "
    "via your Bash tool. Continue from where we left off."
)
CURATION_FRAMING_ACK = (
    "I have my carried context — identity verbatim, and the pointer index "
    "to the archived turns, which I can recall in full with ferry-fetch "
    "when needed. Continuing."
)
