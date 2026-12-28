#!/usr/bin/env python3
"""Ferry P1 / Context Observatory v0.3 -- a per-mind context page (data layer).

Runs as its OWN process, never inside the proxy: a bug here must never break
the mind's connection. Read-only toward Ferry's data. Python 3 stdlib only.

Endpoints (all JSON carries "schema" and "server_version"; see API.md):
  GET /                    -> index.html
  GET /tabs/<file>, /<x>.js -> static ES modules / css for the v0.3 tabs
  GET /api/v1/meta         -> sources, set-points, declared window, health, schema canary
  GET /api/v1/series       -> metrics.csv as main stream / other streams / events / curations
  GET /api/v1/witness      -> per-call context from the Claude Code transcript (usage numbers only)
  GET /api/v1/events       -> v0.3: one record per transcript event since the last compaction boundary
  GET /api/v1/event/<seq>  -> v0.3: the content of ONE event (never for private events)
  GET /api/v1/window       -> v0.3: the current window composition
  GET /api/v1/archive      -> v0.3: Ferry archive summary + index gists (never archive bodies)
  GET /api/v1/voice        -> v0.3: deterministic Tier A voice metrics per event
  GET /api/v1/tags         -> v0.6: Ferry's tags (/tags/view, else ferry_tag.py ls --json, else /health "tags"), pins joined to transcript lines
  GET /api/v1/filters      -> v0.7: Ferry's rules (shape only), kinds, the main chain against each minimal lane

No authentication: per-mind tools rely on the fleet-wide HACS authentication planned after Independence V2.

PRIVACY (decision D-01):
  * The v0.2 witness reads only usage numbers, timestamps, requestId, model,
    type and isSidechain.
  * The v0.3 event layer decodes each transcript line in memory, copies out
    SIZES, types, ids and deterministic numbers, and drops the decoded object.
    Content is never held in the cache and never logged; it is re-read from
    disk, one line, only when /api/v1/event/<seq> is asked for a non-private
    event. Private events (diary, private_PIA) are opaque everywhere: type
    "private", size only, no content, no metrics.
  * v2 (ship card 60, P1-P6): the mind declares private and safe paths, a mode
    (withhold = default-deny, or show) and single private events in its own
    ~/preferences.json "observatory" block. Fail closed; retroactive. See README
    "Declaring private paths".
"""

import argparse
import bisect
import csv
import gzip
import io
import re
import ipaddress
import json
import os
try:
    import pwd          # POSIX only. Windows has no pwd (and no os.getuid): the server died
except ImportError:     # at import there (a Windows box, 2026-11-30). Privacy there is the profile ACL,
    pwd = None          # the same rule as the proxy's bbf610f hotfix.
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

SCHEMA = "ferry-p1.v2"           # v0.2 endpoints (meta, series, witness): unchanged shape
SCHEMA3 = "ferry-observatory.v3"  # v0.3 endpoints (events, event, window, archive, voice)
SERVER_VERSION = "0.8.3"
HERE = os.path.dirname(os.path.abspath(__file__))

# The metrics.csv contract this UI was written against (proxy/metrics.py).
EXPECTED_COLUMNS = [
    "ts_iso", "event", "cycle", "context_tokens", "tokens_in", "tokens_evicted",
    "archive_lines", "archive_bytes", "carry_chars", "model", "window", "note", "seq",
]
# v0.5: columns Ferry added later (F3, 2026-11). Understood when present, never required:
#   stream  -- which call this request was: "main" (the mind's own loop), "side", "agent:<id>:main", ...
#   session -- Claude Code session id. Read for nothing yet; listed so it is not called "unknown".
OPTIONAL_COLUMNS = ["session", "stream", "raw_chars"]   # raw_chars: the body size the Filters tab estimates from
# How a request row is put on the main chain, in order of authority:
#   1. the `stream` column, when the row has one: main iff stream == "main";
#   2. otherwise (older rows, older Ferry): the v0.2 rule -- note without "interleaved", minus side calls.
FLAG_STREAM_MAIN = 32       # this chain point is on the chain because Ferry's stream column said "main"
KNOWN_EVENTS = {
    "proxy_start", "request", "probe", "curation", "archive_write", "fetch",
    "restart", "error", "gate", "alive",
}
# tokens_evicted is chars/4. Measured on this mind: tool results ran
# 2.60-2.80 chars/token (n=67), so chars/4 undercounts by 4/2.80 .. 4/2.60.
EVICT_HALO = (4 / 2.80, 4 / 2.60)
WITNESS_COMPARE_WINDOW_S = 120
GAP_SEAM_S = 600                 # a gap between events longer than this is a seam (spec: 10 min)
SHRINK_FRACTION = 0.75           # a main-chain reading below 75% of the previous one is a "shrink"
SHRINK_MIN_TOKENS = 20000
# What a classified shrink is CALLED, on every surface. Never "not Ferry": an unmatched shrink is a shrink
# nobody has explained, which is not a positive claim about who made it (a first real curation, 2026-12-09).
SHRINK_LABELS = {
    "ferry": "Ferry",
    "compaction": "compaction",
    "unexplained": "unexplained drop",
    "unknown": "cause unknown (could not look)",     # metrics.csv not readable: no curation rows to join
}
# D-07: a main-chain JUMP next to a model change. A new model may tokenize the same history differently.
# A label only: no claim of size, no claim it was the tokenizer.
MODEL_JUMP_FRACTION = 1.05       # the later reading at least 5% above the earlier ...
MODEL_JUMP_MIN_TOKENS = 5000     # ... and at least this many tokens higher
MODEL_JUMP_LABEL = "model changed \u2014 tokenizer may count differently"

# Event-note keys that are NOT content. Notes in metrics.csv are written by
# Ferry from fixed templates (reasons, pointers, parameters), never message text.


def parse_ts(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def iso(t):
    if t is None:
        return None
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_int(s):
    """Blank is not zero: '' -> None."""
    if s is None or s == "":
        return None
    try:
        return int(s)
    except ValueError:
        try:
            return int(float(s))
        except ValueError:
            return None


def parse_params(note):
    """'mode=ferry, trigger=800000, ...' -> dict. Unknown keys are kept."""
    out = {}
    for part in (note or "").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def note_flags(note):
    parts = [p.strip() for p in (note or "").replace(";", ",").split(",") if p.strip()]
    return set(parts)


# ---------------------------------------------------------------- metrics.csv

class MetricsSource:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.own = None                       # OwnView (main ties it): whose curations the rows are
        self._key = None
        self._parsed = None

    def load(self):
        """Returns parsed dict; cached on (mtime, size)."""
        with self.lock:
            try:
                st = os.stat(self.path)
            except FileNotFoundError:
                return {"state": "absent", "path": self.path}
            except OSError as e:
                return {"state": "unreadable", "path": self.path, "error": type(e).__name__}
            key = (st.st_mtime_ns, st.st_size, st.st_ino)
            if key == self._key and self._parsed is not None:
                return self._parsed
            try:
                with open(self.path, "rb") as f:
                    raw = f.read()
            except OSError as e:
                return {"state": "unreadable", "path": self.path, "error": type(e).__name__}
            torn = False
            if raw and not raw.endswith(b"\n"):
                # The proxy may be mid-write. Drop the partial line and say so.
                cut = raw.rfind(b"\n")
                raw = raw[: cut + 1] if cut >= 0 else b""
                torn = True
            text = raw.decode("utf-8", errors="replace")
            reader = csv.reader(io.StringIO(text, newline=""))
            header = next(reader, None)
            rows = []
            short_rows = 0
            if header:
                for rec in reader:
                    if not rec:
                        continue
                    if len(rec) < len(header):
                        short_rows += 1
                        rec = rec + [""] * (len(header) - len(rec))
                    rows.append(dict(zip(header, rec)))
            parsed = {
                "state": "ok" if header else "empty",
                "path": self.path,
                "bytes": st.st_size,
                "mtime": st.st_mtime,
                "header": header or [],
                "rows": rows,
                "torn_last_line": torn,
                "short_rows": short_rows,
            }
            self._key = key
            self._parsed = parsed
            return parsed


# A run of fewer than this many consecutive non-interleaved request rows of a
# model that differs from its neighbours is a SIDE CALL (e.g. Claude Code's
# haiku title/summary calls), not the mind's chain and not a model change.
# Measured 2026-11-26: every haiku run on the non-interleaved stream was exactly
# 2 rows (5 runs, 10 rows); the transcript's main loop shows 0 haiku calls.
SIDE_CALL_MAX_RUN = 2
FLAG_ESTIMATE, FLAG_INJECTED, FLAG_OFF, FLAG_SIDE, FLAG_SIDE_PROVISIONAL = 1, 2, 4, 8, 16


def split_chain(nonint, model_of):
    """Split non-interleaved request points into (chain, side_calls).

    Runs of consecutive same-model rows. A run longer than SIDE_CALL_MAX_RUN is
    the chain. A short run is a side call when its model differs from the chain
    model around it (nearest earlier long run, else the next one); a side-call
    run at the TAIL is marked provisional, because a real model
    switch also starts as a short run. With no chain run yet, everything is
    chain (nothing to compare against)."""
    runs = []
    for p in nonint:
        m = model_of(p)
        if runs and runs[-1][0] == m:
            runs[-1][1].append(p)
        else:
            runs.append([m, [p]])
    if not any(len(r[1]) > SIDE_CALL_MAX_RUN for r in runs):
        return list(nonint), []
    long_idx = [i for i, r in enumerate(runs) if len(r[1]) > SIDE_CALL_MAX_RUN]
    chain, side = [], []
    for i, (m, ps) in enumerate(runs):
        if len(ps) > SIDE_CALL_MAX_RUN:
            chain.extend(ps)
            continue
        # The chain model here = the nearest earlier long run's model (else the next one's).
        # A short run OF the chain model is chain (e.g. 2 opus rows between side calls).
        before = [j for j in long_idx if j < i]
        ref = runs[before[-1]][0] if before else runs[long_idx[0]][0]
        if m == ref:
            chain.extend(ps)
        else:
            tail = i == len(runs) - 1
            for p in ps:
                p[4] |= FLAG_SIDE | (FLAG_SIDE_PROVISIONAL if tail else 0)
                side.append(p)
    return chain, side


def request_stream(r):
    """Ferry's own stream label for a request row (F3), or None when the column is absent or blank."""
    v = (r.get("stream") or "").strip()
    return v[:64] if v else None


def classify_gate(note):
    head = (note or "").split(":", 1)[0].strip()
    if head in ("held", "locked_out", "cooldown", "skipped"):
        return head
    return "other"


def build_series(m, since=None, max_points=4000, witness=None, own=None):
    """/api/v1/series. `own`: the curation table (curation_table): whose each row is, and the one count. `witness`: the transcript's main-loop readings [(t, ctx)], or None when there is
    no usable transcript; it is the second witness for each curation's next-main / curated request."""
    rows = m["rows"]
    header = m["header"]
    unknown_cols = [c for c in header if c not in EXPECTED_COLUMNS and c not in OPTIONAL_COLUMNS]
    has_stream = "stream" in header
    models = []
    model_idx = {}

    def midx(name):
        if name not in model_idx:
            model_idx[name] = len(models)
            models.append(name)
        return model_idx[name]

    main, other = [], []
    events = []
    proxy_starts = []
    by_event = {}
    window_vals = {}
    window_blank = 0
    seqs = []
    no_seq_by_event = {}
    blank_ctx_requests = 0
    est_main = est_other = 0
    unparseable_ts = 0
    stream_nonmain = {}

    for i, r in enumerate(rows):
        ev = r.get("event", "")
        by_event[ev] = by_event.get(ev, 0) + 1
        t = parse_ts(r.get("ts_iso"))
        if t is None:
            unparseable_ts += 1
            continue
        w = r.get("window", "")
        if w == "":
            window_blank += 1
        else:
            window_vals[w] = window_vals.get(w, 0) + 1
        s = to_int(r.get("seq"))
        if s is None:
            no_seq_by_event[ev] = no_seq_by_event.get(ev, 0) + 1
        else:
            seqs.append(s)
        note = r.get("note", "")
        extra = {c: r.get(c, "") for c in unknown_cols if r.get(c, "") != ""}

        if ev == "request":
            flags = note_flags(note)
            ctx = to_int(r.get("context_tokens"))
            if ctx is None:
                blank_ctx_requests += 1
            fl = 0
            if "estimate:chars/4" in flags:
                fl |= 1
            if "injected" in flags:
                fl |= 2
            if "off" in flags:
                fl |= 4
            stream = request_stream(r)
            pt = [t, ctx, midx(r.get("model", "")), s, fl, extra or None, stream]
            if stream is not None:
                # v0.5: Ferry's stream column decides, when the row carries one.
                if stream == "main":
                    pt[4] |= FLAG_STREAM_MAIN
                    main.append(pt)
                else:
                    other.append(pt)
                    stream_nonmain[stream] = stream_nonmain.get(stream, 0) + 1
            # R2 (no stream label): main stream = request rows whose note does NOT contain "interleaved".
            elif "interleaved" in note:
                other.append(pt)
            else:
                main.append(pt)
            continue

        e = {
            "t": t, "type": ev, "seq": s, "known": ev in KNOWN_EVENTS,
            "note": note,
        }
        for col in ("cycle", "context_tokens", "tokens_evicted", "archive_lines",
                    "archive_bytes", "carry_chars"):
            v = to_int(r.get(col))
            if v is not None:
                e[col] = v
        if r.get("model"):
            e["model"] = r["model"]
        if ev == "gate":
            e["kind"] = classify_gate(note)
        if ev == "curation" and "tokens_evicted" in e:
            e["evicted_halo"] = [round(e["tokens_evicted"] * EVICT_HALO[0]),
                                 round(e["tokens_evicted"] * EVICT_HALO[1])]
        if extra:
            e["extra"] = extra
        if ev == "proxy_start":
            proxy_starts.append({"t": t, "seq": s, "params": parse_params(note),
                                 "window": w or None})
        events.append(e)

    # Side calls: short runs of another model on the non-interleaved stream. Rows that Ferry's own
    # stream column put on "main" are not second-guessed by the model-run rule.
    nonint_total = len(main)
    labelled = [p for p in main if p[4] & FLAG_STREAM_MAIN]
    unlabelled, side = split_chain([p for p in main if not p[4] & FLAG_STREAM_MAIN], lambda p: models[p[2]])
    main = sorted(labelled + unlabelled, key=lambda p: (p[0], p[3] or 0))
    est_main = sum(1 for p in main if p[4] & FLAG_ESTIMATE)
    est_other = sum(1 for p in other if p[4] & FLAG_ESTIMATE)
    side_by_model = {}
    for p in side:
        side_by_model[models[p[2]]] = side_by_model.get(models[p[2]], 0) + 1

    # Model changes on the CHAIN only (D-07). Side calls are not a model switch.
    model_changes = []
    prev = None
    for p in main:
        name = models[p[2]]
        if prev is not None and name != prev:
            model_changes.append({"t": p[0], "seq": p[3], "from": prev, "to": name})
        prev = name

    whose = {(r["t"], r["cycle"]): r for r in (own or {}).get("rows") or ()}
    curations = build_curations(events, main, other, side, models, witness=witness, whose=whose)

    # lines another conversation wrote: that they are there, never where (no pointer to ask for)
    owner = {c: r["owner"] for (_, c), r in whose.items()}
    for e in events:
        if e["type"] in ("archive_write", "curation") and owner.get(e.get("cycle")) in ("helper", "unclear"):
            e["owner"] = owner[e["cycle"]]
            if e["type"] == "archive_write":
                e["note"] = _PTR_RANGE.sub("(%s lines: no pointer)" % ("a helper's" if e["owner"] == "helper" else "unplaced"), e["note"])
    for c in curations:
        if c["owner"] in ("helper", "unclear") and c["archive"]:
            c["archive"]["pointer"] = None

    # Unknown-column values (R7: shown, not dropped): last few non-blank per column.
    unknown_samples = {}
    for c in unknown_cols:
        vals = [{"seq": to_int(r.get("seq")), "event": r.get("event"), "value": r.get(c)}
                for r in rows if r.get(c, "") != ""]
        unknown_samples[c] = {"nonblank": len(vals), "last": vals[-5:]}

    # seq completeness: "N missing of M".
    seq_info = {"rows_with_seq": len(seqs), "rows_without_seq_by_event": no_seq_by_event}
    if seqs:
        lo, hi = min(seqs), max(seqs)
        present = set(seqs)
        missing = [x for x in range(lo, hi + 1) if x not in present]
        dupes = len(seqs) - len(present)
        seq_info.update({"min": lo, "max": hi, "expected": hi - lo + 1,
                         "missing": len(missing), "missing_first": missing[:50],
                         "duplicates": dupes})

    requests_total = len(main) + len(other) + len(side)
    missing_cols = [c for c in EXPECTED_COLUMNS if c not in header]
    out = {
        "schema": SCHEMA,
        "generated_at": time.time(),
        "source": {k: m.get(k) for k in ("state", "bytes", "mtime", "torn_last_line", "short_rows")},
        "ferry_format": {
            "versioned": False,
            "basis": "metrics.csv carries no format version; checked by its header against "
                     "the %d columns this UI was written for" % len(EXPECTED_COLUMNS),
            "matches": not unknown_cols and not missing_cols,
            "unknown_columns": unknown_cols, "missing_columns": missing_cols,
        },
        "columns": {"header": header, "expected": EXPECTED_COLUMNS,
                    "unknown": unknown_cols, "unknown_samples": unknown_samples,
                    "missing": missing_cols},
        "counts": {
            "rows": len(rows), "by_event": by_event,
            "requests": requests_total, "main": len(main), "other_streams": len(other),
            "not_interleaved": nonint_total,
            "side_calls": len(side), "side_calls_by_model": side_by_model,
            "side_calls_provisional": sum(1 for p in side if p[4] & FLAG_SIDE_PROVISIONAL),
            "side_call_rule": "a run of <= %d consecutive non-interleaved request rows of a model "
                              "different from its neighbours" % SIDE_CALL_MAX_RUN,
            "injected": sum(1 for p in main + other + side if p[4] & FLAG_INJECTED),
            "main_by_stream_column": sum(1 for p in main if p[4] & FLAG_STREAM_MAIN),
            "main_by_note_rule": sum(1 for p in main if not p[4] & FLAG_STREAM_MAIN),
            "non_main_by_stream_column": stream_nonmain,
            "estimate_rows_main": est_main, "estimate_rows_other": est_other,
            "blank_context_requests": blank_ctx_requests,
            "unparseable_ts": unparseable_ts,
            "unknown_event_types": sorted({e["type"] for e in events if not e["known"]}),
        },
        "seq": seq_info,
        "window_column": {"blank": window_blank, "total": len(rows), "values": window_vals},
        "models": models,
        "main_chain_rule": {
            "stream_column": has_stream,
            "rule": ("a request row is on the main chain iff its stream column is \"main\"; rows with a blank "
                     "stream fall back to: note without \"interleaved\", minus side calls" if has_stream else
                     "no stream column: note without \"interleaved\", minus side calls (runs of <= %d rows "
                     "of another model)" % SIDE_CALL_MAX_RUN),
            "point_format": "[t, ctx or null, model index, seq, flags, unknown columns or null, stream label or null]",
            "flags": {"estimate": FLAG_ESTIMATE, "injected": FLAG_INJECTED, "off": FLAG_OFF, "side": FLAG_SIDE,
                      "side_provisional": FLAG_SIDE_PROVISIONAL, "stream_main": FLAG_STREAM_MAIN},
        },
        "model_changes": model_changes,
        "proxy_starts": proxy_starts,
        "curations": curations,
        "curation_counts": (own or {}).get("counts"),
        "witness_rule": witness_rule(witness),
        "last_row": None,
        "downsampled": {},
    }
    if rows:
        lr = rows[-1]
        out["last_row"] = {"ts": lr.get("ts_iso"), "t": parse_ts(lr.get("ts_iso")),
                           "event": lr.get("event"), "seq": to_int(lr.get("seq"))}

    if since is not None:
        main = [p for p in main if p[0] >= since]
        other = [p for p in other if p[0] >= since]
        side = [p for p in side if p[0] >= since]
        events = [e for e in events if e["t"] >= since]
    main, dm = downsample(main, max_points)
    other, do = downsample(other, max_points)
    if dm:
        out["downsampled"]["main"] = dm
    if do:
        out["downsampled"]["other_streams"] = do
    out["main"] = main
    out["other_streams"] = other
    out["side_calls"] = side
    out["events"] = events
    return out


WITNESS_MATCH_TOKENS = 1000      # a transcript reading "is" a Ferry row: within W s and within
WITNESS_MATCH_FRACTION = 0.01    # max(1000 tokens, 1%) -- Ferry counts the request, the transcript the reply


def witness_rule(witness):
    return {
        "available": witness is not None,
        "witness": "the transcript's main-loop usage (non-sidechain, one per requestId)",
        "match": "a transcript main-loop reading within %d s and within max(%d tokens, %d%%) of the Ferry row"
                 % (WITNESS_COMPARE_WINDOW_S, WITNESS_MATCH_TOKENS, int(WITNESS_MATCH_FRACTION * 100)),
        "verdicts": {
            "witnessed": "the transcript's main loop has a matching call",
            "not_witnessed": "the transcript's main loop has NO matching call near it",
            "outside_witness_span": "the row is before or after everything the transcript covers",
            "no_witness": "no usable transcript (not configured, absent or unreadable)",
        },
    }


def witness_verdict(p, witness):
    """Is Ferry row p (t, ctx) seen on the transcript's main loop? Returns {verdict, nearest}."""
    if p is None:
        return None
    if witness is None:
        return {"verdict": "no_witness"}
    W = WITNESS_COMPARE_WINDOW_S
    if not witness or p[0] < witness[0][0] - W or p[0] > witness[-1][0] + W:
        return {"verdict": "outside_witness_span"}
    ts = [w[0] for w in witness]
    lo, hi = bisect.bisect_left(ts, p[0] - W), bisect.bisect_right(ts, p[0] + W)
    near = None
    for k in range(lo, hi):
        w = witness[k]
        if p[1] is not None and abs(w[1] - p[1]) <= max(WITNESS_MATCH_TOKENS, WITNESS_MATCH_FRACTION * p[1]):
            if near is None or abs(w[0] - p[0]) < abs(near[0] - p[0]):
                near = w
    if near is not None:
        return {"verdict": "witnessed", "witness": {"t": near[0], "ctx": near[1]}}
    return {"verdict": "not_witnessed"}


def build_curations(events, main, other, side=(), models=(), witness=None, whose=None):
    """EVERY curation row, whoever's it is (the Ferry tab lists Ferry's own rows): `owner` and `status` say which are this
    mind's. `whose`: {(t, cycle): row of curation_table}. R1: 'did Ferry curate?' and 'did the main stream shrink?' are different questions.

    `main` is the CHAIN: non-interleaved request rows minus side calls (see
    split_chain). A side call (e.g. a 13k haiku request) can never answer
    "did it shrink?".

    For each curation event:
      chain_model        -- model of the last chain reading before the event
      trigger_ctx        -- context_tokens on the curation row (the count that tripped it)
      next_main          -- first chain reading after the event
      curated_request    -- first 'injected' request after the event (and before the next
                            curation) that is on the main chain: stream == "main" when the row
                            carries Ferry's stream column; otherwise (no label) the v0.2 rule --
                            model is chain_model, on any stream (Ferry may itself mark it
                            interleaved). Candidates are counted.
      injected_non_main  -- v0.5: injected rows whose stream column says NOT main (a side call,
                            an agent): "injected into a non-main call", never relief. Count + first.
      witness            -- v0.5: for next_main, curated_request and the first non-main injection,
                            does the transcript's main loop agree? (see witness_rule)
      witness_disagreements -- the cases where Ferry's label and the transcript disagree
      last_main_before_curated -- last chain reading strictly before the curated request
      next_main_after_curated  -- first chain reading strictly after the curated request,
                            or the curated request itself if it IS on the chain
      main_shrank        -- next_main_after_curated.ctx < last_main_before_curated.ctx
                            (null if either is not yet seen, or if their models differ:
                            verdict_blocked says why -- never compare across a model change)
    """
    def key(p):
        return (p[0], p[3] or 0)

    allreq = sorted(list(main) + list(other) + list(side), key=key)
    archive_by_cycle = {}
    for e in events:
        if e["type"] == "archive_write" and "cycle" in e:
            archive_by_cycle[e["cycle"]] = e
    out = []
    curs = [e for e in events if e["type"] == "curation"]
    valued_main = [p for p in main if p[1] is not None]
    latest_main = valued_main[-1] if valued_main else None

    def pt(p):
        return None if p is None else {"t": p[0], "ctx": p[1], "seq": p[3],
                                       "estimate": bool(p[4] & FLAG_ESTIMATE)}

    whose = whose or {}
    owner = [(whose.get((c["t"], c.get("cycle"))) or {}).get("owner") for c in curs]
    for i, c in enumerate(curs):
        # until the next curation of the same conversation: a helper's in between ends nothing
        nxt_cur_t = next((x["t"] for j, x in enumerate(curs[i + 1:], i + 1) if owner[i] is None or owner[j] == owner[i]), None)
        w = whose.get((c["t"], c.get("cycle"))) or {}
        ck = (c["t"], c.get("seq") or 0)
        before_c = [p for p in valued_main if key(p) < ck]
        chain_model = models[before_c[-1][2]] if before_c and models else None
        nm = next((p for p in valued_main if key(p) > ck), None)
        inj = [p for p in allreq if key(p) > ck and p[4] & FLAG_INJECTED
               and (nxt_cur_t is None or p[0] < nxt_cur_t)]
        labelled = lambda p: len(p) > 6 and p[6] is not None
        non_main = [p for p in inj if labelled(p) and p[6] != "main"]
        cands = [p for p in inj if (labelled(p) and p[6] == "main")
                 or (not labelled(p) and (chain_model is None or models[p[2]] == chain_model))]
        cands_other_model = sum(1 for p in inj if not labelled(p)
                                and chain_model is not None and models[p[2]] != chain_model)
        cr = cands[0] if cands else None
        nmc = lb = None
        cr_on_main = False
        if cr is not None:
            ckr = key(cr)
            lb = next((p for p in reversed(valued_main) if key(p) < ckr), None)
            if any(p is cr for p in main):
                nmc, cr_on_main = cr, True
            else:
                nmc = next((p for p in valued_main if key(p) > ckr), None)
        trig = c.get("context_tokens")
        shrank = delta = delta_trig = None
        blocked = None
        if nmc is not None and lb is not None and models and models[nmc[2]] != models[lb[2]]:
            # D-07: a model change between the two readings confounds the comparison.
            blocked = "model changed between the two readings: %s -> %s" % (models[lb[2]], models[nmc[2]])
        if nmc is not None and nmc[1] is not None:
            if lb is not None and blocked is None:
                delta = nmc[1] - lb[1]
                shrank = nmc[1] < lb[1]
            if trig is not None and blocked is None:
                delta_trig = nmc[1] - trig
        aw = archive_by_cycle.get(c.get("cycle"))
        turns = parse_params(c.get("note", "")).get("turns")
        nmain0 = non_main[0] if non_main else None
        wv = {"next_main": witness_verdict(nm, witness),
              "curated_request": witness_verdict(cr, witness),
              "first_injected_non_main": witness_verdict(nmain0, witness)}
        disagree = []
        for k, what in (("curated_request", "Ferry put this curated request on the main chain"),
                        ("next_main", "Ferry put this reading on the main chain")):
            if wv[k] and wv[k]["verdict"] == "not_witnessed":
                disagree.append({"field": k, "ferry": what, "transcript": "no matching main-loop call within %d s" % WITNESS_COMPARE_WINDOW_S})
        if wv["first_injected_non_main"] and wv["first_injected_non_main"]["verdict"] == "witnessed":
            disagree.append({"field": "first_injected_non_main",
                             "ferry": "Ferry's stream column says %s (not main)" % nmain0[6],
                             "transcript": "a matching main-loop call exists"})
        out.append({
            "cycle": c.get("cycle"), "t": c["t"], "seq": c.get("seq"),
            "owner": w.get("owner"), "owner_by": w.get("owner_by"), "status": w.get("status"), "n": w.get("n"),
            "chain_model": chain_model,
            "trigger_ctx": trig,
            "evicted_estimate": c.get("tokens_evicted"),
            "evicted_halo": c.get("evicted_halo"),
            "turns": to_int(turns) if turns else None,
            "carry_chars": c.get("carry_chars"),
            "archive": None if aw is None else {
                "pointer": aw.get("note"), "lines": aw.get("archive_lines"),
                "bytes": aw.get("archive_bytes"), "seq": aw.get("seq")},
            "next_main": pt(nm),
            "curated_request": pt(cr),
            "curated_request_candidates": len(cands),
            "injected_rows_other_model": cands_other_model,
            "curated_request_on_main": cr_on_main,
            "curated_request_basis": (None if cr is None else
                                      "stream column: main" if (len(cr) > 6 and cr[6] == "main") else
                                      "no stream label: note + side-call rule"),
            "injected_non_main": len(non_main),
            "first_injected_non_main": None if nmain0 is None else dict(pt(nmain0), stream=nmain0[6]),
            "witness": wv,
            "witness_disagreements": disagree,
            "last_main_before_curated": pt(lb),
            "next_main_after_curated": pt(nmc),
            "main_shrank": shrank,
            "verdict_blocked": blocked,
            "next_main_after_curated_model": models[nmc[2]] if nmc is not None and models else None,
            "delta_vs_last_main_before": delta,
            "delta_vs_trigger": delta_trig,
            "latest_main": pt(latest_main),
        })
    return out


def downsample(points, max_points):
    """Keep first/min/max/last per time bucket. Never invents a value."""
    if max_points <= 0 or len(points) <= max_points:
        return points, None
    nb = max(1, max_points // 4)
    t0, t1 = points[0][0], points[-1][0]
    span = (t1 - t0) or 1
    buckets = {}
    for p in points:
        b = min(nb - 1, int((p[0] - t0) / span * nb))
        buckets.setdefault(b, []).append(p)
    keep = []
    for b in sorted(buckets):
        ps = buckets[b]
        valued = [p for p in ps if p[1] is not None]
        sel = {id(ps[0]): ps[0], id(ps[-1]): ps[-1]}
        if valued:
            mn = min(valued, key=lambda p: p[1])
            mx = max(valued, key=lambda p: p[1])
            sel[id(mn)] = mn
            sel[id(mx)] = mx
        keep.extend(sorted(sel.values(), key=lambda p: p[0]))
    return keep, {"from": len(points), "to": len(keep), "method": "first/min/max/last per time bucket"}


# ---------------------------------------------------------------- transcript

class WitnessSource:
    """Incremental, line-by-line reader. Copies out numbers; drops everything else."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self._reset()

    def _reset(self):
        self.ino = None
        self.offset = 0
        self.pending = b""
        self.calls = {}          # requestId -> [t, ctx, model]
        self.compactions = []    # timestamps of compact_boundary system records (numbers only)
        self.c = {"lines": 0, "parse_errors": 0, "assistant_records": 0,
                  "sidechain_excluded": 0, "no_usage": 0, "no_request_id": 0,
                  "duplicate_request_id_records": 0, "synthetic_excluded": 0,
                  "bad_timestamp": 0, "not_decoded": 0,
                  "usage_without_input_fields": 0, "usage_partial_fields": 0}

    def update(self):
        if not self.path:
            return {"state": "not_configured"}
        with self.lock:
            try:
                st = os.stat(self.path)
            except FileNotFoundError:
                return {"state": "absent"}
            except OSError as e:
                return {"state": "unreadable", "error": type(e).__name__}
            if self.ino != st.st_ino or st.st_size < self.offset:
                self._reset()
                self.ino = st.st_ino
            if st.st_size > self.offset:
                try:
                    with open(self.path, "rb") as f:
                        f.seek(self.offset)
                        while True:
                            chunk = f.read(1 << 20)
                            if not chunk:
                                break
                            self.offset += len(chunk)
                            buf = self.pending + chunk
                            lines = buf.split(b"\n")
                            self.pending = lines.pop()
                            for line in lines:
                                self._line(line)
                except OSError as e:
                    return {"state": "unreadable", "error": type(e).__name__}
            return {"state": "ok", "bytes": st.st_size, "mtime": st.st_mtime,
                    "partial_tail_bytes": len(self.pending)}

    def _line(self, line):
        if not line.strip():
            return
        self.c["lines"] += 1
        if b'"compact_boundary"' in line and b'"usage"' not in line:
            self._boundary(line)
            return
        # Byte-level pre-filter: only assistant records with usage AND a requestId can
        # contribute. Lines without all three markers are never decoded at all.
        if b'"usage"' not in line or b'"requestId"' not in line or b'"assistant"' not in line:
            self.c["not_decoded"] += 1
            return
        try:
            o = json.loads(line)
        except ValueError:
            self.c["parse_errors"] += 1
            return
        try:
            if not isinstance(o, dict) or o.get("type") != "assistant":
                return
            self.c["assistant_records"] += 1
            if o.get("isSidechain"):
                self.c["sidechain_excluded"] += 1
                return
            msg = o.get("message")
            usage = msg.get("usage") if isinstance(msg, dict) else None
            if not isinstance(usage, dict):
                self.c["no_usage"] += 1
                return
            model = msg.get("model") if isinstance(msg.get("model"), str) else ""
            if model == "<synthetic>":
                self.c["synthetic_excluded"] += 1
                return
            rid = o.get("requestId")
            if not isinstance(rid, str) or not rid:
                self.c["no_request_id"] += 1
                return
            if rid in self.calls:
                self.c["duplicate_request_id_records"] += 1
                return
            t = parse_ts(o.get("timestamp") if isinstance(o.get("timestamp"), str) else None)
            if t is None:
                self.c["bad_timestamp"] += 1
                return
            # Blank is not zero: no input field at all -> ctx None (counted, not drawn);
            # some missing -> the sum is a LOWER BOUND and is flagged partial.
            ctx, present = 0, 0
            for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"):
                v = usage.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    ctx += int(v)
                    present += 1
            partial = 0
            if present == 0:
                ctx = None
                self.c["usage_without_input_fields"] += 1
            elif present < 3:
                partial = 1
                self.c["usage_partial_fields"] += 1
            self.calls[rid] = [t, ctx, model, partial]
        finally:
            del o  # nothing but the numbers above outlives this line

    def _boundary(self, line):
        """A compact_boundary system record: keep its timestamp only."""
        try:
            o = json.loads(line)
        except ValueError:
            self.c["parse_errors"] += 1
            return
        try:
            if isinstance(o, dict) and o.get("type") == "system" and o.get("subtype") == "compact_boundary" \
                    and not o.get("isSidechain"):
                t = parse_ts(o.get("timestamp") if isinstance(o.get("timestamp"), str) else None)
                if t is not None:
                    self.compactions.append(t)
                    self.c["compact_boundaries"] = self.c.get("compact_boundaries", 0) + 1
                    return
            self.c["not_decoded"] += 1      # mentioned the word; not a boundary record
        finally:
            del o

    def snapshot(self):
        with self.lock:
            pts = sorted(self.calls.values(), key=lambda p: p[0])
            return pts, dict(self.c)

    def boundaries(self):
        with self.lock:
            return sorted(self.compactions)


def ferry_chain(m):
    """The same chain / side-call / other split the series uses, as plain tuples."""
    nonint, models, idx = [], [], {}
    era_start = None
    for r in m["rows"]:
        t = parse_ts(r.get("ts_iso"))
        if t is None:
            continue
        if era_start is None:
            era_start = t
        if r.get("event") != "request":
            continue
        stream = request_stream(r)
        if stream is not None and stream != "main":
            continue                      # v0.5: Ferry's stream column says not main
        if stream is None and "interleaved" in r.get("note", ""):
            continue
        name = r.get("model", "")
        if name not in idx:
            idx[name] = len(models)
            models.append(name)
        nonint.append([t, to_int(r.get("context_tokens")), idx[name], to_int(r.get("seq")),
                       FLAG_STREAM_MAIN if stream == "main" else 0])
    labelled = [p for p in nonint if p[4] & FLAG_STREAM_MAIN]
    chain, side = split_chain([p for p in nonint if not p[4] & FLAG_STREAM_MAIN], lambda p: models[p[2]])
    chain = sorted(labelled + chain, key=lambda p: (p[0], p[3] or 0))
    chain = [(p[0], p[1], p[3], models[p[2]]) for p in chain]
    side = [(p[0], p[1], p[3], models[p[2]]) for p in side]
    return chain, side, era_start


def classify_shrinks(readings, curs, comps=(), metrics_state="ok", veto=None):
    """THE shrink classifier. Witness, Tide (through /witness) and Events all read this one table.

    readings: main-chain readings [(t, ctx, model)], ctx not None, any order.
    curs:     Ferry's curation rows, THIS mind's own (curation_table): dicts with "t", "cycle", "target".
    veto:     veto(t, ctx) True = Ferry itself says that request did not carry its prefix (so no curation landed there).
    comps:    compact_boundary timestamps.
    A drop = consecutive same-model readings, the later more than SHRINK_MIN_TOKENS lower. A drop a curation
    explains is a shrink whatever its size (a curation landing above target can take off less than a quarter);
    any other drop is listed only when it also has the SHAPE: the later below SHRINK_FRACTION of the earlier.
    Its kind, in order:
      ferry       a curation row has ts in (t_prev, t]; or else, when no compaction boundary is in (t_prev, t],
                  the most recent curation after the previous shrink and at or before t that no earlier
                  shrink has matched (Ferry's curated prefix lands only on the next full-history request,
                  which can be many minutes after the curation row)
      compaction  a compact_boundary falls in (t_prev, t]
      unknown     metrics.csv could not be read: we could not look for curation rows
      unexplained otherwise
    Each shrink carries curation_ts / cycle of the matched curation, and the landing against that
    curation's target (landed_vs_target > 0 = above target)."""
    rd = sorted((r for r in readings if r[1] is not None), key=lambda r: r[0])
    curs = sorted(curs or (), key=lambda c: c["t"])
    comps = sorted(comps or ())
    used = set()
    out = []
    prev_shrink_t = None
    for a, b in zip(rd, rd[1:]):
        if a[2] != b[2] or not a[1] - b[1] > SHRINK_MIN_TOKENS:
            continue
        shaped = b[1] < SHRINK_FRACTION * a[1]
        t_prev, t = a[0], b[0]
        comp = any(t_prev < x <= t for x in comps)
        lo = prev_shrink_t if prev_shrink_t is not None else float("-inf")
        cands = [i for i, c in enumerate(curs) if i not in used and lo < c["t"] <= t]
        inside = [i for i in cands if curs[i]["t"] > t_prev]
        match = None
        if inside:
            match = inside[-1]
        elif cands and not comp:
            match = cands[-1]
        if match is not None and veto is not None and veto(t, b[1]):
            match = None
        if match is None and not shaped:
            continue                         # a modest drop nothing explains: not a shrink
        if match is not None:
            kind = "ferry"
            used.add(match)
        elif comp:
            kind = "compaction"
        elif metrics_state != "ok":
            kind = "unknown"
        else:
            kind = "unexplained"
        c = curs[match] if match is not None else None
        target = c.get("target") if c else None
        out.append({"t": t, "t_prev": t_prev, "from": a[1], "to": b[1], "kind": kind,
                    "label": SHRINK_LABELS[kind],
                    "curation_ts": c["t"] if c else None, "cycle": c.get("cycle") if c else None,
                    "target": target,
                    "landed_vs_target": None if target is None else b[1] - target})
        prev_shrink_t = t
    return out


def model_change_jumps(readings):
    """D-07: model changes on the main chain, each with the JUMP (if any) within +-1 request of it.
    readings: [(t, ctx, model)] sorted by t (ctx may be None)."""
    out = []
    for i in range(1, len(readings)):
        if readings[i][2] == readings[i - 1][2]:
            continue
        jump = None
        for j in (i - 1, i, i + 1):          # the pairs (j-1, j): one request before, at, and after the change
            if j < 1 or j >= len(readings):
                continue
            a, b = readings[j - 1], readings[j]
            if a[1] is None or b[1] is None:
                continue
            if b[1] >= MODEL_JUMP_FRACTION * a[1] and b[1] - a[1] >= MODEL_JUMP_MIN_TOKENS:
                jump = {"t": b[0], "t_prev": a[0], "from": a[1], "to": b[1]}
                break
        out.append({"t": readings[i][0], "from": readings[i - 1][2], "to": readings[i][2], "jump": jump,
                    "label": MODEL_JUMP_LABEL if jump else None})
    return out


def shrink_table(wsrc, msrc):
    """The classified main-chain shrinks over the WHOLE transcript (never range-filtered: a shrink's match
    depends on the shrink before it). None when there is no usable transcript."""
    rd = witness_readings_m(wsrc)
    if rd is None:
        return None
    return curations_of(msrc, wsrc)["shrinks"]


def witness_readings_m(wsrc):
    """[(t, ctx, model)] main-loop readings with a value; None when there is no usable transcript."""
    try:
        if wsrc is None or wsrc.update().get("state") != "ok":
            return None
        pts, _ = wsrc.snapshot()
    except Exception:
        return None
    return [(p[0], p[1], p[2]) for p in pts if p[1] is not None]


def witness_readings(wsrc):
    """The transcript's main-loop readings as [(t, ctx)], sorted; None when there is no usable transcript."""
    try:
        if wsrc.update().get("state") != "ok":
            return None
        pts, _ = wsrc.snapshot()
    except Exception:          # never echo data; the series still answers without its second witness
        return None
    return [(p[0], p[1]) for p in pts if p[1] is not None]


def build_witness(wsrc, msrc, rng="ferry"):
    st = wsrc.update()
    out = {
        "schema": SCHEMA, "generated_at": time.time(), "source": st,
        "alignment": "timestamp only: the transcript and metrics.csv share no key "
                     "(metrics.csv has no requestId column). Witness time = the first "
                     "assistant record's timestamp for that requestId.",
        "privacy": "Lines are decoded only if they contain \"usage\", \"requestId\" and \"assistant\". "
                   "From those, only usage numbers, timestamp, requestId (for de-duplication, not served), "
                   "model, type and isSidechain are copied out. No message content is stored, "
                   "logged or served.",
        "definition": "context = input_tokens + cache_creation_input_tokens + cache_read_input_tokens "
                      "from message.usage on main-loop (non-sidechain) assistant records, "
                      "de-duplicated by requestId. None of the three present = blank (not 0); "
                      "some missing = partial, a lower bound.",
        "points_format": "[t, ctx or null, model index, partial 0/1]",
        "range": rng,
        "points": [], "models": [], "model_changes": [], "counts": {}, "compare": None,
        "metrics_state": msrc.load().get("state"),     # curations_relief needs metrics.csv: not "ok" = could not look
    }
    if st.get("state") != "ok":
        return out
    pts, counts = wsrc.snapshot()
    out["counts"] = dict(counts, unique_calls=len(pts))

    m = msrc.load()
    main, side, era_start = ([], [], None)
    if m.get("state") == "ok":
        main, side, era_start = ferry_chain(m)
    out["ferry_era_start"] = era_start
    if rng == "ferry" and era_start is not None:
        pts = [p for p in pts if p[0] >= era_start]
    out["counts"]["in_range"] = len(pts)
    out["counts"]["in_range_blank"] = sum(1 for p in pts if p[1] is None)
    out["counts"]["in_range_partial"] = sum(1 for p in pts if p[3])

    models, idx = [], {}
    for p in pts:
        if p[2] not in idx:
            idx[p[2]] = len(models)
            models.append(p[2])
        out["points"].append([p[0], p[1], idx[p[2]], p[3]])
    out["models"] = models
    # D-07: model changes, each with a jump within +-1 request of it (labelled, never sized as a cause)
    out["model_changes"] = model_change_jumps([(p[0], p[1], p[2]) for p in pts])
    out["model_jump_rule"] = ("within one main-chain request of a model change, a reading at least %d%% and %d "
                              "tokens above the one before it" % (round((MODEL_JUMP_FRACTION - 1) * 100),
                                                                 MODEL_JUMP_MIN_TOKENS))
    # v0.6.2: ONE classifier for every main-chain shrink (classify_shrinks), shared with /events. Ferry's
    # curation rows are joined here; "felt it" = the first shrink attributed to that curation.
    table = shrink_table(wsrc, msrc) or []
    cur = curations_of(msrc, wsrc)
    out["curation_counts"] = cur["counts"]
    out["curations_relief"] = curation_relief(
        own_curations(cur),
        [{"ts": p[0], "ctx": p[1], "first": None, "model": p[2]} for p in pts if p[1] is not None],
        shrinks=table)
    comps = wsrc.boundaries()
    if rng == "ferry" and era_start is not None:
        comps = [t for t in comps if t >= era_start]
        table = [sh for sh in table if sh["t"] >= era_start]
    out["compactions"] = [{"t": t} for t in comps]
    out["shrinks"] = table
    out["shrinks_rule"] = ("consecutive same-model main-chain readings where the later is more than %d tokens lower: "
                           "every such drop a Ferry curation explains, and any other drop where the later is also "
                           "below %d%% of the earlier" % (SHRINK_MIN_TOKENS, int(SHRINK_FRACTION * 100)))
    out["shrinks_kinds"] = {
        "ferry": "a Ferry curation row in (t_prev, t], or the most recent unmatched curation since the previous "
                 "shrink (the curated prefix lands on the next full-history request); curation_ts names it",
        "compaction": "a compact_boundary record in (t_prev, t]",
        "unexplained": "no curation row and no compaction boundary explains it (NOT a claim about who made it)",
        "unknown": "metrics.csv could not be read, so curation rows could not be looked for",
    }

    # Comparison against Ferry's CHAIN rows. Two different checks, both value-honest:
    #  (a) headline: does an IDENTICAL Ferry chain value exist within +-W s? (a check, not a join)
    #  (b) nearest same-model chain row in time: its difference (pairing can be wrong when
    #      calls are seconds apart -- counted separately, never reconciled).
    if main and era_start is not None:
        W = WITNESS_COMPARE_WINDOW_S
        era_pts = [p for p in pts if p[0] >= era_start]
        valued = [p for p in era_pts if p[1] is not None]
        same = differ = none = coincide = 0
        differ_but_coincide = 0
        nonmatch_deltas = []
        unmatched = []
        mt = [x[0] for x in main]
        for p in valued:
            lo = bisect.bisect_left(mt, p[0] - W)
            hi = bisect.bisect_right(mt, p[0] + W)
            win = [main[k] for k in range(lo, hi) if main[k][1] is not None]
            has_identical = any(c[1] == p[1] for c in win)
            if has_identical:
                coincide += 1
            cands = [c for c in win if c[3] == p[2]]
            near = min(cands, key=lambda c: abs(c[0] - p[0])) if cands else None
            if near is None:
                none += 1
            elif near[1] == p[1]:
                same += 1
            else:
                differ += 1
                if has_identical:
                    differ_but_coincide += 1
            if not has_identical:
                row = {"t": p[0], "witness": p[1], "partial": bool(p[3]),
                       "ferry": None if near is None else near[1],
                       "ferry_t": None if near is None else near[0],
                       "ferry_seq": None if near is None else near[2],
                       "dt": None if near is None else round(near[0] - p[0], 1)}
                unmatched.append(row)
                if near is not None:
                    nonmatch_deltas.append(abs(p[1] - near[1]))
        wt = [p[0] for p in valued]
        ferry_unwitnessed = []
        for f in main:
            j = bisect.bisect_left(wt, f[0] - W)
            if not (j < len(wt) and wt[j] <= f[0] + W):
                ferry_unwitnessed.append({"t": f[0], "ferry": f[1], "seq": f[2]})
        # Second witness for the side-call rule: does the transcript's main loop show a
        # call of the side call's model near it? (Expected: no.)
        side_witnessed = 0
        for s in side:
            lo = bisect.bisect_left(wt, s[0] - W)
            hi = bisect.bisect_right(wt, s[0] + W)
            if any(valued[k][2] == s[3] for k in range(lo, hi)):
                side_witnessed += 1
        nonmatch_deltas.sort()
        out["compare"] = {
            "window_s": W,
            "against": "Ferry chain rows (stream == \"main\" when labelled; else not interleaved, not side calls)",
            "witness_points_in_ferry_era": len(era_pts),
            "witness_blank_in_ferry_era": len(era_pts) - len(valued),
            "no_identical_within_window": len(valued) - coincide,
            "identical_within_window": coincide,
            "median_abs_delta_no_identical": nonmatch_deltas[len(nonmatch_deltas) // 2] if nonmatch_deltas else None,
            "max_abs_delta_no_identical": nonmatch_deltas[-1] if nonmatch_deltas else None,
            "nearest_identical": same, "nearest_differs": differ,
            "nearest_differs_but_identical_elsewhere": differ_but_coincide,
            "no_ferry_row": none,
            "ferry_main_rows": len(main),
            "ferry_main_rows_without_witness": len(ferry_unwitnessed),
            "ferry_unwitnessed": ferry_unwitnessed[-50:],
            "ferry_side_calls": len(side),
            "ferry_side_calls_with_same_model_witness_call": side_witnessed,
            "disagreements": unmatched[-50:],
        }
    return out


# ================================================================ v0.3 data layer
#
# The transcript as a list of EVENTS on the live leaf chain since the last
# compaction boundary, each with a token size ("weigh the truck"), provenance,
# context before/after, and a private flag (D-01). See API.md.

CHARS_PER_TOKEN = 2.7            # research/02 s5: tool results n=67 median 2.72, visible output n=68 median 2.62
TRUNC_TOOL = 20000               # /event: tool inputs and results are cut here (spec)
TRUNC_TEXT = 100000              # /event: any other text is cut here (a guard, not a spec number)
CONV_TYPES = ("user", "assistant", "attachment", "system")
HACS_READ_TOOLS = {
    "mcp__hacs__drain_events", "mcp__hacs__read_message", "mcp__hacs__get_message",
    "mcp__hacs__list_my_messages", "mcp__hacs__do_i_have_new_messages",
    "mcp__hacs__xmpp_get_message", "mcp__hacs__xmpp_get_messages",
    "mcp__hacs__list_project_messages",
}
AGENT_TOOLS = {"Agent", "Task", "Workflow"}
# Attachments that LOG something rather than put it on the wire (research/02 s7-8): weight 0.
NOWIRE_ATTACHMENTS = {"prompt_snapshot", "thinking_drop", "hook_permission_decision",
                      "command_permissions", "credential_org"}
WIRE_SYSTEM_SUBTYPES = {"local_command"}   # other system records are bookkeeping
# Names are config, not code (v0.4): main() overwrites these from flags/env. The defaults are the
# values v0.3 hardcoded, so classification is unchanged when nothing is configured.
HUMAN_WEB_MARK = ""   # --web-mark / FERRY_UI_WEB_MARK; empty = the web-bridge feature is off
HUMAN_MATCH = ""      # --human-match: a doorbell whose from= contains this is the human's; empty = off
# v0.3 -> v0.4 type-id aliases (the zara-*/lupo-* table) were served for one version and removed in v0.5.
EVENT_TYPES = [
    "human-terminal", "human-web", "doorbell", "peer", "hacs-message-read",
    "task-notification", "system", "mind-text-final", "mind-text-narration", "mind-thinking",
    "tool-call:<name>", "tool-result", "agent-return", "compact-summary", "ferry-index", "other",
    "private",
]
SPEAKERS = ["mind", "human", "other-minds", "tools", "system", "ferry"]


# D-01 + spec 43 D.1 (Lodestone, 2026-11-30). A diary can be written by a Write of a small script whose CONTENT
# is the entry, then a Bash that runs it: no tool name says "diary". So the TOOL INPUT (Write content, Bash
# command, Edit text, any path) is searched too, for the HACS diary calls and the diary paths.
# Still NOT caught (the known gap, said on the page): a call whose RESULT reads diary text back
# (a Read or a shell cat of a file not named like a diary).
DIARY_CALLS = ("add_diary_entry", "get_diary", "recover_context")
_DIARY_PATH_RE = re.compile(r"diary\.md|diary-[^\s\"'/\\]*\.py|private_pia")
PRIVATE_RULE = ("private by name or diary call: a tool whose name contains diary or recover_context, or whose "
                "input (Write content, Bash command, Edit text, any path) contains add_diary_entry, get_diary, "
                "recover_context, diary.md, diary-*.py or private_PIA; and the result of such a call. "
                "Content can still be private: diary text read back by a call that names none of these is not caught.")


def private_tool(name, input_json):
    """D-01 / D.1: a tool call is private when its name contains 'diary' or a diary call name, or its input
    (Write content, Bash command, Edit text, and any path) contains a diary call name, diary.md, a
    diary-*.py script, or private_PIA."""
    n = (name or "").lower()
    s = (input_json or "").lower()
    if "diary" in n or any(c in n for c in DIARY_CALLS):
        return True
    return any(c in s for c in DIARY_CALLS) or bool(_DIARY_PATH_RE.search(s))


def _result_text_len(content):
    """Chars of a tool_result's content, and the number of images in it."""
    if isinstance(content, str):
        return len(content), 0
    n = imgs = 0
    if isinstance(content, list):
        for b in content:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text" and isinstance(b.get("text"), str):
                n += len(b["text"])
            elif b.get("type") == "image":
                imgs += 1
            else:
                n += len(json.dumps(b.get("content", ""), ensure_ascii=False)) if "content" in b else 0
    return n, imgs


# ---------------------------------------------------------------- declared privacy (v2 ship card P1-P6)
#
# The mind declares, in its OWN ~/preferences.json:
#   "observatory": {"default": "withhold" | "show", "safe_paths": [...], "private_paths": [...],
#                   "private_events": [seq, ...]}
# withhold (default-deny): an event that touches any path is private UNLESS every path it touches is
#   under a safe path. Events that touch no path (conversation text, thinking) keep the rules above.
# show: the v1 behaviour, plus private_paths.
# private_paths ALWAYS win over safe_paths. Matching is by path COMPONENTS (~/client-a never covers ~/client-a-work),
# after ~ / $HOME expansion, relative-to-cwd resolution and lexical normalisation, and against the symlink-
# resolved form too (private if ANY form is under a private path; safe only if EVERY form is under a safe one).
# No block (or no file) = show. A block that is present and invalid, or a file that cannot be read or parsed (or
# is not a regular file), FAILS CLOSED: every event that has a path or a command is withheld, and so is every
# result or gist that names an absolute or ~ path; the page says so (the reason gives counts, never a key).
# WHO fails closed (privacy_policy): a mind that declared privacy stays fail-closed; a mind that never declared it
# does not go blank on a transient parse error. Fail closed if --privacy-required (then a missing file or block is
# withheld too, from startup), or if this server has EVER read a valid "observatory" block since it started.
# Otherwise an unreadable/invalid file shows, and the page says PRIVACY_SHOW_MESSAGE (state "degraded").
# What a call touches (fix round, PRIV-VERIFY.md): the cwd a command or a path-less Grep/Glob acts on without naming
# it; each cd within one command line; globs (any private path the pattern could name); file:// URLs; options glued
# to a path (-f/x, --opt=/x); brace sets. In withhold, a directory that holds a private path is not safe to walk.
# Archive lines record no cwd: a call the transcript has keeps the transcript's verdict, any other relative call is
# private while anything is declared; a call and its result are linked across archive files; hand-marked text
# events reach the archive's text lines (by content, else by position between tool-id anchors, else the stretch).
# Retroactive: the rules are re-read whenever preferences.json changes (inode, mtime, ctime, size), and every cache
# built under the old rules is dropped (the transcript and the archive are re-weighed from scratch).

OBS_KEYS = ("default", "safe_paths", "private_paths", "private_events")
OBS_MODES = ("withhold", "show")
PRIVACY_FAIL_MESSAGE = "privacy rules could not be read — withholding"
PRIVACY_SHOW_MESSAGE = "privacy rules could not be read; this mind has no declared privacy, showing"
PATH_KEYS = {"file_path", "path", "notebook_path", "directory", "dir", "cwd", "filename", "file", "paths",
             "file_paths", "source", "destination", "target_path"}
# tools that search a directory TREE; with no path they search the cwd
TREE_TOOLS = {"Grep", "Glob", "LS"}
_WIN_ABS = re.compile(r"^[A-Za-z]:[\\/]")
_GLOBCH = re.compile(r"[*?\[]")
_SH_SPLIT = re.compile(r"[\s;|&<>()`'\"=,{}]+")
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_FILE_URL = re.compile(r"file://(?:localhost)?(?=/)", re.I)
_FILE_LIKE = re.compile(r"^[\w.-]+\.[A-Za-z0-9]{1,8}$")
_MENTION = re.compile(r"(?:~|\$HOME|\$\{HOME\}|[A-Za-z]:\\|/)[^\s'\"`<>|;&(){},]*")
# a RELATIVE path named in a result (client-a/scan.txt:12: ...), resolved against the record's cwd
_REL_MENTION = re.compile(r"(?<![\w~$/.:@-])(?:\.{1,2}/|[\w][\w.-]*/)[^\s'\"`<>|;&(){},:]*")
_GLUED = re.compile(r"(~|/|\$HOME|\$\{HOME\})")
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_RESULT_SCAN = 4 << 20            # chars of one tool result scanned for paths it names
# A shell command whose every simple command is one of these touches no file (and not its cwd) unless it names
# a path. Anything else is taken to act on its cwd when it names no path (ls, git log -p, cat secrets, make).
PURE_CMDS = frozenset("echo printf true false : date sleep whoami id uname hostname uptime exit export unset "
                      "seq expr nproc wait jobs clear tput sync alias unalias type which hash return break "
                      "continue shift read".split())
WRAPPER_CMDS = frozenset("sudo env time nohup nice exec command builtin stdbuf ionice chrt doas".split())
CD_CMDS = frozenset(("cd", "pushd", "popd"))
CWD_UNKNOWN = object()            # an archive line: the cwd it ran in is not recorded


def _home():
    return os.path.expanduser("~")


def _expand(p, home):
    """~ and $HOME expanded; backslashes as slashes. Returns (string, is_windows)."""
    p = p.strip()
    win = bool(_WIN_ABS.match(p))
    p = p.replace("\\", "/")
    for pre in ("${HOME}", "$HOME"):
        if p == pre or p.startswith(pre + "/"):
            p = home + p[len(pre):]
    if p == "~" or p.startswith("~/"):
        p = home + p[1:]
    return p, win


def _fold(parts):
    out = []
    for c in parts:
        if c in ("", "."):
            continue
        if c == "..":
            if out:
                out.pop()
            continue
        out.append(c)
    return out


def path_comps(p, base=None, home=None):
    """A path as a tuple of components (absolute, lexically normalised), or None when it cannot be placed.
    Windows paths start with the lower-cased drive ('c:') and are compared case-insensitively."""
    if not isinstance(p, str) or not p.strip():
        return None
    home = home if home is not None else _home()
    s, win = _expand(p, home)
    if win:
        return tuple([s[:2].lower()] + [c.lower() for c in _fold(s[2:].split("/"))])
    if s.startswith("~"):
        return None                       # ~otheruser: another account's home, not placed
    if not s.startswith("/"):
        if base is None:
            return None
        b = base if isinstance(base, tuple) else path_comps(base, None, home)
        if b is None:
            return None
        if b and b[0].endswith(":"):     # a Windows cwd
            return tuple(_fold(list(b) + [c.lower() for c in s.split("/")]))
        return tuple(_fold(list(b) + s.split("/")))
    return tuple(_fold(s.split("/")))


def _under(p, root):
    return len(p) >= len(root) and p[:len(root)] == root


_REAL = {}


def _forms(c):
    """The lexical form and the symlink-resolved form (POSIX, cached)."""
    if c is None:
        return ()
    if c and c[0].endswith(":"):
        return (c,)
    r = _REAL.get(c)
    if r is None:
        if len(_REAL) > 50000:
            _REAL.clear()
        try:
            r = tuple(_fold(os.path.realpath("/" + "/".join(c)).split("/")))
        except (OSError, ValueError):
            r = c
        _REAL[c] = r
    return (c,) if r == c else (c, r)


def strip_file_url(s):
    """file:///x and file://localhost/x name the local path /x; any other URL is not a path."""
    return _FILE_URL.sub("", s)


def _braces(s, cap=64):
    """Shell brace expansion of {a,b} sets (not nested ranges), at most cap results."""
    m = re.search(r"\{([^{}]*,[^{}]*)\}", s)
    if not m:
        return [s]
    out = []
    for alt in m.group(1).split(","):
        for x in _braces(s[:m.start()] + alt + s[m.end():], cap):
            out.append(x)
            if len(out) >= cap:
                return out
    return out


def glob_could_match(pc, root):
    """Could the component pattern pc name root itself, a path under root, or a directory above it?
    (fnmatch per component; ** matches any number of components.)"""
    import fnmatch
    for i, pat in enumerate(pc):
        if pat == "**":
            return True
        if i >= len(root):
            return True                   # the pattern goes below root: every match there is under it
        if not fnmatch.fnmatchcase(root[i], pat):
            return False
    return True                           # the pattern names root or a directory above it


def glob_expand(pc, budget=2000):
    """The existing paths a component pattern matches (POSIX, level by level, no **), or None if over budget."""
    import fnmatch
    if pc and pc[0].endswith(":"):
        return None
    cur = [()]
    for part in pc:
        if part == "**":
            return None
        if not _GLOBCH.search(part):
            cur = [c + (part,) for c in cur]
            continue
        nxt = []
        for c in cur:
            try:
                with os.scandir("/" + "/".join(c)) as it:
                    for e in it:
                        budget -= 1
                        if budget < 0:
                            return None
                        if fnmatch.fnmatchcase(e.name, part) and (part.startswith(".") or not e.name.startswith(".")):
                            nxt.append(c + (e.name,))
            except OSError:
                continue
        cur = nxt
        if not cur:
            return []
    return cur


_ISDIR = {}


def _isdir(c):
    if not c or c[0].endswith(":"):
        return False
    r = _ISDIR.get(c)
    if r is None:
        if len(_ISDIR) > 50000:
            _ISDIR.clear()
        r = _ISDIR[c] = os.path.isdir("/" + "/".join(c))
    return r


class PrivacyRules:
    """One reading of the mind's declaration. Immutable; a new one is built when the file changes."""

    def __init__(self, state="absent", mode="show", fail_closed=False, why=None, safe=(), private=(),
                 events=(), key=None, home=None):
        self.state, self.mode, self.fail_closed, self.why = state, mode, fail_closed, why
        self.home = home if home is not None else _home()
        self.safe = [f for c in safe for f in _forms(c)]
        self.private = [f for c in private for f in _forms(c)]
        self.n_safe, self.n_private = len(safe), len(private)
        self.events = frozenset(events)
        self.key = key

    # -- matching
    def is_private_path(self, c):
        return any(_under(f, r) for f in _forms(c) for r in self.private)

    def is_safe_path(self, c):
        fs = _forms(c)
        return bool(fs) and all(any(_under(f, r) for r in self.safe) for f in fs) and not self.is_private_path(c)

    def holds_private(self, c):
        """A private path lies strictly BELOW c (a tree walk of c reaches it)."""
        return any(len(r) > len(f) and _under(r, f) for f in _forms(c) for r in self.private)

    def is_safe_touch(self, c, tree):
        """withhold: safe if under a safe path, not private, and -- when the call may walk c as a tree (a
        directory, a cwd, a search root; tree None = decide by whether c is a directory now; False = the call only
        enters it, like cd) -- no private path lies inside it."""
        if not self.is_safe_path(c):
            return False
        walks = _isdir(c) if tree is None else tree
        return not (walks and self.holds_private(c))

    def glob_private(self, pc):
        return any(glob_could_match(pc, r) for r in self.private)

    def tool_private(self, name, inp, cwd=None):
        """Is a tool call private under the declaration? (The by-name rule, private_tool, is separate.)
        cwd is the record's cwd; CWD_UNKNOWN for an archive line, which records none."""
        if self.state in ("absent", "no_block", "degraded") and not self.fail_closed:
            return False
        tp = tool_paths(name, inp, cwd, self.home)
        if self.fail_closed:
            return tp.any                 # a rule that cannot be read withholds everything it might cover
        if any(self.is_private_path(c) for c, _ in tp.touch) or any(self.is_private_path(c) for c in tp.mention):
            return True
        if any(self.glob_private(g) for g in tp.globs):
            return True
        if tp.rel_unknown and (self.private or self.mode == "withhold"):
            return True                   # a relative path (or the cwd itself) with no cwd to place it in
        if self.mode == "withhold":
            if tp.opaque or any(not self.is_safe_touch(c, tree) for c, tree in tp.touch):
                return True
        return False

    def text_private(self, text, cwd=None):
        """Does a text (a tool result, an index gist) NAME a path under a private path? When the rules failed
        closed: does it name ANY absolute or ~ path (fail closed is never less strict than working rules)."""
        if not isinstance(text, str) or not text:
            return False
        if not self.fail_closed and not self.private:
            return False
        t = strip_file_url(text[:_RESULT_SCAN])
        base = (path_comps(cwd, None, self.home) if isinstance(cwd, str) and cwd
                else path_comps(self.home, None, self.home))
        for m in _MENTION.finditer(t):
            tok = m.group(0).rstrip(".:,")
            if "://" in t[max(0, m.start() - 3):m.start() + 3]:
                continue
            c = path_comps(tok, base, self.home)
            if c is None:
                continue
            if self.fail_closed and (len(c) >= 2 or tok.startswith("~")):
                return True
            if not self.fail_closed and self.is_private_path(c):
                return True
        if self.fail_closed or base is None:
            return False
        for m in _REL_MENTION.finditer(t):
            c = path_comps(m.group(0).rstrip(".:,"), base, self.home)
            if c is not None and self.is_private_path(c):
                return True
        return False

    def describe(self):
        d = {"state": self.state, "mode": self.mode, "fail_closed": self.fail_closed,
             "declared": {"safe_paths": self.n_safe, "private_paths": self.n_private,
                          "private_events": len(self.events)},
             "source": "the mind's own ~/preferences.json, block \"observatory\" (counts only; the paths are not served)",
             "rule": ("withhold: every event that touches a path is private unless every path it touches is under a "
                      "safe path; private paths always win" if self.mode == "withhold" else
                      "show: private by name or diary call, plus the declared private paths and events")}
        if getattr(self, "default_from", None) == "ferry-tags":
            d["default"] = ("withhold: this mind declared no privacy, and its Ferry has tags on, so the page withholds "
                            "by default (a declaration in ~/preferences.json \"observatory\" changes it)")
        if self.fail_closed:
            d["message"] = PRIVACY_FAIL_MESSAGE
            d["why"] = self.why
        elif self.state == "degraded":
            d["degraded"] = True
            d["message"] = PRIVACY_SHOW_MESSAGE
            d["why"] = self.why
        return d


def _shell_tokens(cmd):
    toks = set(t for t in _SH_SPLIT.split(cmd) if t)
    try:
        import shlex
        for t in shlex.split(cmd, posix=True):
            toks.add(t)
            if "=" in t:
                toks.add(t.split("=", 1)[1])
    except ValueError:
        pass
    return toks


def shell_segments(cmd):
    """The simple commands of a command line, in order, as word lists; None when it cannot be split."""
    import shlex
    try:
        lx = shlex.shlex(cmd.replace("\n", " ; "), posix=True, punctuation_chars=True)
        lx.whitespace_split = True
        toks = list(lx)
    except ValueError:
        return None
    segs, cur, sep = [], [], None
    for t in toks:
        if t and set(t) <= set("();|&<>"):
            if "<" in t or ">" in t:
                cur.append(t)             # a redirection stays inside its command
                continue
            if cur:
                segs.append(Segment(cur, sep))
                cur, sep = [], t
            elif sep is None or t in "()":
                sep = t if (sep is None or t in "()") else sep
        else:
            cur.append(t)
    if cur:
        segs.append(Segment(cur, sep))
    return segs


class Segment(list):
    """One simple command's words. .sep is the operator before it (None first; ( or ) when a subshell starts or
    ends there); .piped when it reads the previous command's output (after a |)."""

    def __init__(self, words, sep=None):
        super().__init__(words)
        self.sep = sep
        self.piped = sep in ("|", "|&")


def _command_word(words):
    """(index of the command name, name) after assignments and wrappers (sudo, env, nohup, timeout N...)."""
    i = 0
    while i < len(words):
        w = words[i]
        if _ASSIGN.match(w):
            i += 1
            continue
        b = os.path.basename(w)
        if b in WRAPPER_CMDS:
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 1
            continue
        if b == "timeout":
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 1
            i += 1                        # the duration
            continue
        return i, b
    return None, None


def _is_pathy(t):
    return ("/" in t or "\\" in t or t.startswith("~") or t in (".", "..")
            or bool(_FILE_LIKE.match(t)) or bool(_WIN_ABS.match(t)))


def _option_path(t):
    """An option glued to a path (-tf/x, -I~/inc, --file=/x): the path part, or None."""
    if "=" in t:
        return t.split("=", 1)[1] or None
    m = _GLUED.search(t)
    return t[m.start():] if (m and m.start() > 0) else None


def implicit_cwd(name, args):
    """Does a simple command act on its cwd without naming it? Any command outside PURE_CMDS that names no path."""
    if name is None or name in PURE_CMDS or name in CD_CMDS:
        return False
    return not any(_is_pathy(a) or (a.startswith("-") and _option_path(a)) for a in args)


def follow_cd(segs, base, home):
    """The directories each simple command may be running in: [bases of segment 0, bases of segment 1, ...].
    A cd/pushd changes them for what follows: after `cd X &&` the next command runs in X only; after `cd X ;`
    (the cd may have failed) in X or the old cwd. With a subshell anywhere, cwds only accumulate (conservative).
    None in a list = a cwd that cannot be placed (cd -, cd $X, or no cwd recorded)."""
    sub = any(sg.sep in ("(", ")") for sg in segs)
    cur, out = [base], []
    for k, words in enumerate(segs):
        out.append(list(cur))
        i, name = _command_word(words)
        if name not in ("cd", "pushd", "popd"):
            continue
        args = [a for a in words[i + 1:] if not a.startswith("-") or a == "-"]
        tgt = args[0] if args else "~"
        new = []
        for b in cur:
            if name == "popd" or tgt == "-" or "`" in tgt or "$" in tgt.replace("${HOME}", "").replace("$HOME", ""):
                nb = None
            elif b is None and _is_rel(tgt):
                nb = None
            else:
                nb = path_comps(tgt, b, home)
            if nb not in new:
                new.append(nb)
        nxt = segs[k + 1].sep if k + 1 < len(segs) else None
        cur = new if (nxt == "&&" and not sub) else cur + [b for b in new if b not in cur]
    return out


def _is_rel(s):
    s = s.strip()
    return not (s.startswith(("/", "~", "$HOME", "${HOME}")) or _WIN_ABS.match(s))


class ToolPaths:
    """What one tool call touches.
    touch: (components, tree) for every path the call acts on -- tree when it may walk it as a directory tree;
    mention: every other token that resolves to a path (bare words, paths named in text fields): checked ONLY
             against private paths;
    globs: component patterns (wildcards kept), checked for any private path they could name;
    opaque: a word that cannot be evaluated ($VAR, `...`): withheld in withhold mode;
    rel_unknown: a relative path, or the cwd itself, with no cwd to place it in (an archive line);
    any: the call has a path or a command at all (what a failed-closed rule withholds)."""

    def __init__(self):
        self.touch, self.mention, self.globs = [], [], []
        self.opaque = self.rel_unknown = self.any = False


def tool_paths(name, inp, cwd, home):
    tp = ToolPaths()
    if cwd is CWD_UNKNOWN:
        base = None
    else:
        base = path_comps(cwd, None, home) if isinstance(cwd, str) and cwd else path_comps(home, None, home)

    def add(touch, s, bases, tree=None):
        if not isinstance(s, str) or not s.strip():
            return
        s = strip_file_url(s.strip())
        if _URL.match(s):
            return
        for s1 in _braces(s):
            for b in bases:
                if b is None and _is_rel(s1):
                    if touch:
                        tp.rel_unknown = True
                    continue
                if _GLOBCH.search(s1):
                    pc = path_comps(s1, b, home)
                    if pc is None:
                        if touch:
                            tp.opaque = True
                        continue
                    tp.globs.append(pc)
                    fixed = []
                    for part in pc:
                        if _GLOBCH.search(part):
                            break
                        fixed.append(part)
                    (tp.touch.append((tuple(fixed), True)) if touch else tp.mention.append(tuple(fixed)))
                    for m in glob_expand(pc) or ():
                        (tp.touch.append((m, None)) if touch else tp.mention.append(m))
                    continue
                c = path_comps(s1, b, home)
                if c is not None:
                    (tp.touch.append((c, tree)) if touch else tp.mention.append(c))
                elif touch:
                    tp.opaque = True

    def token(t, bases, tree=None):
        if t.startswith("-"):
            t = _option_path(t)
            if not t:
                return
        if _URL.match(t) and not t.lower().startswith("file://"):
            return
        if "$" in t.replace("${HOME}", "").replace("$HOME", "") or "`" in t:
            tp.opaque = True
            return
        add(_is_pathy(t) or t.lower().startswith("file://"), t, bases, tree)

    def command(cmd):
        tp.any = True
        segs = shell_segments(cmd)
        if segs is None:                      # cannot be split: every token, against the cwd; opaque
            tp.opaque = True
            for t in _shell_tokens(cmd):
                token(t, [base])
            return
        per = follow_cd(segs, base, home)
        for words, bases in zip(segs, per):
            i, nm = _command_word(words)
            for w in words:                   # each word, and the pieces of a quoted string (python -c "...")
                if set(w) <= set("<>&0123456789"):
                    continue
                for t in _shell_tokens(w):
                    token(t, bases, False if nm in CD_CMDS else None)
            if i is None:
                continue
            args = words[i + 1:]
            # the cwd a command acts on without naming it (ls, git log -p, cat secrets), after any cd
            if not words.piped and implicit_cwd(nm, args):
                for b in bases:
                    if b is None:
                        tp.rel_unknown = True
                    else:
                        tp.touch.append((b, True))
                for a in args:              # bare words of a command that acts on its cwd: paths under it
                    if a.startswith("-") or "$" in a or "`" in a or _URL.match(a) or set(a) <= set("<>&0123456789"):
                        continue
                    add(True, a, [b for b in bases if b is not None])

    def walk(v, key=None):
        if isinstance(v, dict):
            for k, x in v.items():
                walk(x, k)
        elif isinstance(v, list):
            for x in v:
                walk(x, key)
        elif isinstance(v, str):
            if key == "command":
                command(v)
            elif key in PATH_KEYS:
                tp.any = True
                add(True, v, [base], tree=True if name in TREE_TOOLS else None)
            elif key == "pattern" and name == "Glob":
                pass                          # below, against the Glob's own path
            else:
                t = strip_file_url(v[:_RESULT_SCAN])
                for m in _MENTION.finditer(t):
                    tok = m.group(0).rstrip(".:,")
                    if "://" in t[max(0, m.start() - 3):m.start() + 3]:
                        continue
                    tp.any = True
                    add(False, tok, [base])
    d = inp if isinstance(inp, dict) else {}
    walk(inp if inp is not None else {})
    if name in TREE_TOOLS:
        p = d.get("path")
        root = base
        if isinstance(p, str) and p.strip():
            root = None if (base is None and _is_rel(p)) else path_comps(p, base, home)
        elif base is not None:
            tp.any = True
            tp.touch.append((base, True))     # no path: the tool searches its cwd
        else:
            tp.any = tp.rel_unknown = True
        if name == "Glob" and isinstance(d.get("pattern"), str):
            tp.any = True
            if root is None:
                if _is_rel(d["pattern"]):
                    tp.rel_unknown = True
                else:
                    add(True, d["pattern"], [None])
            else:
                add(True, d["pattern"], [root])
    return tp


def _decl_path(s, home):
    """A declared path -> components, or raise ValueError (the rule cannot be evaluated)."""
    if not isinstance(s, str) or not s.strip():
        raise ValueError("a declared path must be a non-empty string")
    t = s.strip()
    for tail in ("/**", "/*", "/"):
        if t.endswith(tail) and len(t) > len(tail):
            t = t[:-len(tail)]
            break
    if _GLOBCH.search(t):
        raise ValueError("a wildcard inside a declared path cannot be evaluated (only a trailing /** is accepted)")
    c = path_comps(t, None, home)
    if c is None:
        raise ValueError("a declared path must be absolute or start with ~ (relative paths cannot be placed)")
    return c


def unknown_keys_reason(unknown):
    """The fail-closed reason for keys that are not ours. Counts only: a mind may have written a PATH as a key,
    and the reason is served on /meta, /events, /archive and the page."""
    return ("%d unknown key(s) in \"observatory\" (only default, safe_paths, private_paths, private_events are "
            "read; a misspelt key would protect nothing)" % len(unknown))


def prefs_key(st, home):
    """The cache key of one reading of preferences.json. ctime too: an in-place edit with the old mtime and size
    restored (cp -p, touch -r) still changes the ctime."""
    return (st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size, home)


def read_prefs(path, limit):
    """Read at most limit bytes of a REGULAR file, never blocking (a FIFO or a device fails closed, it does not
    hang every request)."""
    import stat as _stat
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0))
    try:
        if not _stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not a regular file")
        chunks, n = [], 0
        while n < limit:
            b = os.read(fd, min(1 << 16, limit - n))
            if not b:
                break
            chunks.append(b)
            n += len(b)
        return b"".join(chunks)
    finally:
        os.close(fd)


def parse_observatory(raw, home=None, key=None):
    """preferences.json bytes -> PrivacyRules. Never raises: anything wrong fails closed."""
    home = home if home is not None else _home()

    def closed(why, state="invalid"):
        return PrivacyRules(state=state, mode="withhold", fail_closed=True, why=why, key=key, home=home)
    try:
        d = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as e:
        return closed("preferences.json is not valid JSON (%s)" % type(e).__name__)
    if not isinstance(d, dict):
        return closed("preferences.json is not a JSON object")
    if "observatory" not in d:
        return PrivacyRules(state="no_block", key=key, home=home)
    b = d["observatory"]
    if not isinstance(b, dict):
        return closed("\"observatory\" is not an object")
    unknown = [k for k in b if k not in OBS_KEYS]
    if unknown:
        return closed(unknown_keys_reason(unknown))
    mode = b.get("default", "withhold")
    if mode not in OBS_MODES:
        return closed("\"default\" must be \"withhold\" or \"show\"")
    lists = {}
    for k in ("safe_paths", "private_paths"):
        v = b.get(k, [])
        if not isinstance(v, list):
            return closed("\"%s\" must be a list of paths" % k)
        try:
            lists[k] = [_decl_path(x, home) for x in v]
        except ValueError as e:
            return closed("%s: %s" % (k, e))
    ev = b.get("private_events", [])
    if not isinstance(ev, list) or not all(isinstance(x, int) and not isinstance(x, bool) and x > 0 for x in ev):
        return closed("\"private_events\" must be a list of positive event seq numbers")
    return PrivacyRules(state="ok", mode=mode, safe=lists["safe_paths"], private=lists["private_paths"],
                        events=ev, key=key, home=home)


def privacy_policy(r, required, seen):
    """Who fails closed. r: the rules as read from the file; required: --privacy-required; seen: this server has
    read a valid "observatory" block at some point since it started (r itself included).
    A mind that declared privacy (required, or seen) stays fail-closed; a mind that never declared it is shown,
    with the page saying the rules could not be read (state "degraded")."""
    if r.fail_closed:
        if required:
            return PrivacyRules(state=r.state, mode="withhold", fail_closed=True, key=r.key, home=r.home,
                                why="%s (--privacy-required)" % r.why)
        if seen:
            return PrivacyRules(state=r.state, mode="withhold", fail_closed=True, key=r.key, home=r.home,
                                why="%s (this mind declared privacy earlier, since the server started)" % r.why)
        return PrivacyRules(state="degraded", mode="show", fail_closed=False, key=r.key, home=r.home,
                            why="%s (no \"observatory\" block has been read since the server started)" % r.why)
    if required and r.state in ("absent", "no_block"):
        return PrivacyRules(state=r.state, mode="withhold", fail_closed=True, key=r.key, home=r.home,
                            why=("preferences.json %s (--privacy-required)"
                                 % ("is absent" if r.state == "absent" else "has no \"observatory\" block")))
    return r


class PrivacySource:
    """The mind's preferences.json, re-read whenever it changes. get() -> PrivacyRules.
    required (--privacy-required): any rule that cannot be read, or no rule at all, withholds. Without it, a rule
    that cannot be read withholds only once a valid block has been seen (privacy_policy)."""

    def __init__(self, path, required=False):
        self.path = path
        self.required = bool(required)
        self.seen_block = False
        self.lock = threading.Lock()
        self._key, self._rules = None, None

    def get(self):
        with self.lock:
            home = _home()
            if not self.path:
                key = ("not_configured", home)
            else:
                try:
                    st = os.stat(self.path)
                    key = prefs_key(st, home)
                except FileNotFoundError:
                    key = ("absent", home)
                except OSError as e:
                    key = ("stat-error", type(e).__name__, home)
            if key == self._key and self._rules is not None:
                return self._rules
            if key[0] in ("not_configured", "absent"):
                r = PrivacyRules(state="absent", key=key, home=home)
            elif key[0] == "stat-error":
                r = PrivacyRules(state="unreadable", mode="withhold", fail_closed=True, key=key, home=home,
                                 why="preferences.json could not be examined (%s)" % key[1])
            else:
                try:
                    raw = read_prefs(self.path, (1 << 20) + 1)
                    if len(raw) > (1 << 20):
                        r = PrivacyRules(state="invalid", mode="withhold", fail_closed=True, key=key, home=home,
                                         why="preferences.json is larger than 1 MiB")
                    else:
                        r = parse_observatory(raw, home, key)
                except OSError as e:
                    r = PrivacyRules(state="unreadable", mode="withhold", fail_closed=True, key=key, home=home,
                                     why="preferences.json could not be read (%s)" % type(e).__name__)
            if r.state == "ok":
                self.seen_block = True
            r = privacy_policy(r, self.required, self.seen_block)
            self._key, self._rules = key, r
            return r


NO_RULES = PrivacyRules(state="absent", key=("none",))


class _NoRules:
    def get(self):
        return NO_RULES


# ---- P6: the knowledge map's ingest gate (the map itself is not built yet; this is the gate it must call)
MAP_NEVER_NAMES = {"diary.md", "private_pia", ".claude", ".ssh", ".gnupg", ".aws", ".netrc", ".pgpass",
                   ".git-credentials", ".env", "id_rsa", "id_ed25519", "id_ecdsa", "credentials",
                   "credentials.json", "preferences.json", "memory-books", "keepsakes", "gestalt.md",
                   "handoffs", "wake", "mail"}
_MAP_NEVER_RE = re.compile(r"diary|private_pia|credential|secret|token|passw|\.pem$|\.key$|\.p12$|\.pfx$|^\.env\.",
                           re.I)


def map_ingest_allowed(path, rules):
    """(allowed, reason) for one file the knowledge map wants to read. An ALLOW-list: only files under a declared
    safe path (in both modes), never under a private path, never a diary / private_PIA / credential / a mind's
    own private stores (built in), never anything when the rules failed closed."""
    if rules.fail_closed:
        return False, "rules failed closed"
    c = path_comps(path, None, rules.home)
    if c is None:
        return False, "not placeable"
    if rules.is_private_path(c):
        return False, "declared private"
    if not rules.is_safe_path(c):
        return False, "not under a safe path (allow-list)"
    home = path_comps(rules.home, None, rules.home) or ()
    for f in _forms(c):
        below = f[len(home):] if (home and _under(f, home)) else f     # the account's own home name is not judged
        for part in below:
            if part.lower() in MAP_NEVER_NAMES or _MAP_NEVER_RE.search(part):
                return False, "built-in never-list"
    return True, "safe path"


def map_ingest_files(rules, limit=100000):
    """Every file the map may ingest: a walk of the safe paths only (symlinks not followed), each file gated."""
    out = []
    if rules.fail_closed:
        return out
    seen = set()
    for root in rules.safe:
        top = "/" + "/".join(root) if not (root and root[0].endswith(":")) else None
        if top is None or top in seen or not os.path.isdir(top):
            continue
        seen.add(top)
        for d, dirs, files in os.walk(top, followlinks=False):
            dirs.sort()
            for fn in sorted(files):
                p = os.path.join(d, fn)
                if os.path.islink(p):
                    continue
                if map_ingest_allowed(p, rules)[0] and p not in out:
                    out.append(p)
                    if len(out) >= limit:
                        return out
    return out


def _record_text(o):
    """The plain text of a user / assistant record (in memory only, hashed then dropped)."""
    msg = o.get("message") if isinstance(o.get("message"), dict) else {}
    ct = msg.get("content")
    if isinstance(ct, str):
        return ct
    if isinstance(ct, list):
        return "\n".join(b["text"] for b in ct
                         if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))
    return ""


def _result_text(content):
    """The text of a tool_result, in memory only (scanned for paths it names, then dropped)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b["text"] for b in content
                         if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))
    return ""


# ---------------------------------------------------------------- voice (Tier A, deterministic, D-09)

VOICE_LEXICON_VERSION = "voice-lex-1"
HEDGES = {"maybe", "perhaps", "possibly", "probably", "might", "seems", "seem", "seemed",
          "appears", "appear", "apparently", "likely", "unlikely", "suggest", "suggests",
          "somewhat", "roughly", "approximately", "arguably", "presumably", "guess", "think",
          "believe", "unclear", "uncertain", "fairly", "rather", "tentatively", "sort", "kind"}
# "sort"/"kind" count only in "sort of"/"kind of" (handled in code).
BOOSTERS = {"clearly", "obviously", "certainly", "definitely", "always", "never", "really",
            "absolutely", "undoubtedly", "indeed", "surely", "exactly", "completely", "totally",
            "entirely", "truly", "very", "extremely", "must"}
MODALS = {"can", "could", "may", "might", "must", "shall", "should", "will", "would", "ought",
          "can't", "couldn't", "won't", "wouldn't", "shouldn't", "mustn't"}
PRON_I = {"i", "me", "my", "mine", "myself", "i'm", "i've", "i'd", "i'll"}
PRON_WE = {"we", "us", "our", "ours", "ourselves", "we're", "we've", "we'd", "we'll"}
PRON_YOU = {"you", "your", "yours", "yourself", "yourselves", "you're", "you've", "you'd", "you'll"}
_RE_FENCE = re.compile(r"```.*?(```|$)", re.S)
_RE_INLINE = re.compile(r"`[^`\n]*`")
_RE_URL = re.compile(r"https?://\S+|\S+@\S+\.\S+")
_RE_TAG = re.compile(r"<[^>\n]{0,400}>")
_RE_WORD = re.compile(r"[a-z]+(?:'[a-z]+)?")
_RE_SENT = re.compile(r"(?<=[.!?])\s+|\n+")
VOICE_MIN_WORDS = 100
MATTR_W = 50


def voice_metrics(text):
    """Deterministic Tier A metrics. Same text -> same numbers. No model in the loop.
    Preprocessing: drop fenced code, inline code, URLs/emails, <tags>; lowercase;
    curly apostrophes -> '. Words = [a-z]+('[a-z]+)?. Sentences split on
    [.!?] + whitespace, and on newlines (bullets and lines are sentences)."""
    t = (text or "").replace("’", "'").replace("‘", "'")
    t = _RE_FENCE.sub(" ", t)
    t = _RE_INLINE.sub(" ", t)
    t = _RE_URL.sub(" ", t)
    t = _RE_TAG.sub(" ", t)
    low = t.lower()
    words = _RE_WORD.findall(low)
    n = len(words)
    sents = [s for s in _RE_SENT.split(low) if _RE_WORD.search(s)]
    ns = len(sents)
    out = {"n_words": n, "n_sentences": ns, "valid": n >= VOICE_MIN_WORDS}
    if n == 0:
        out.update({k: None for k in ("mattr", "mean_sentence_len", "question_rate", "hedge_density",
                                      "booster_density", "i_rate", "we_rate", "you_rate",
                                      "modal_density")})
        return out
    if n >= MATTR_W:
        counts = {}
        for w in words[:MATTR_W]:
            counts[w] = counts.get(w, 0) + 1
        types = len(counts)
        tot = types
        for k in range(MATTR_W, n):
            a, b = words[k], words[k - MATTR_W]
            counts[a] = counts.get(a, 0) + 1
            if counts[a] == 1:
                types += 1
            counts[b] -= 1
            if counts[b] == 0:
                types -= 1
            tot += types
        mattr = tot / ((n - MATTR_W + 1) * MATTR_W)
    else:
        mattr = len(set(words)) / n      # window longer than the text: plain TTR (and n<100 -> invalid)
    hedges = 0
    for k, w in enumerate(words):
        if w in ("sort", "kind"):
            if k + 1 < n and words[k + 1] == "of":
                hedges += 1
        elif w in HEDGES:
            hedges += 1
    per100 = 100.0 / n
    out.update({
        "mattr": round(mattr, 4),
        "mean_sentence_len": round(n / ns, 2) if ns else None,
        "question_rate": round(sum(1 for s in sents if s.rstrip().endswith("?")) / ns, 4) if ns else None,
        "hedge_density": round(hedges * per100, 3),
        "booster_density": round(sum(1 for w in words if w in BOOSTERS) * per100, 3),
        "i_rate": round(sum(1 for w in words if w in PRON_I) * per100, 3),
        "we_rate": round(sum(1 for w in words if w in PRON_WE) * per100, 3),
        "you_rate": round(sum(1 for w in words if w in PRON_YOU) * per100, 3),
        "modal_density": round(sum(1 for w in words if w in MODALS) * per100, 3),
    })
    return out


# ---------------------------------------------------------------- transcript events

class TranscriptEvents:
    """Incremental, line-by-line reader. For each conversation record it keeps a
    small dict of SIZES, ids, types and (for voice registers) deterministic
    numbers -- never content. Derived views are cached on (inode, mtime, size)."""

    def __init__(self, path, privacy=None):
        self.path = path
        self.lock = threading.Lock()
        self.view_lock = threading.RLock()     # the own view is asked with it held, and takes it itself
        self.privacy = privacy or _NoRules()
        self.rules = NO_RULES
        self.rules_key = None
        self.ferry = None         # FerryMarks: Ferry's private marks (M1); None = not asked (tests, no Ferry)
        self.pk = None            # PageKeyModule: the mind's own Ferry clone's page keys
        self._reset()

    def _reset(self):
        self.ino = None
        self.offset = 0
        self.pending = b""
        self.seq = 0
        self.recs = []            # light records, file order
        self.by_uuid = {}
        self.tools = {}           # tool_use id -> (name, private)
        self.last_prompt_leaf = None
        self.c = {"lines": 0, "parse_errors": 0, "conversation_records": 0}
        self._dkey = None
        self._derived = None
        self.sessions = set()      # the session ids its records carry (whose recorded history is this one's)
        self._jkey = None          # page keys over the chain (join_maps), cached on the derive key + the module
        self._jmaps = None
        self._okey = None          # the Ferry overlay last applied, for (derive key, marks, module)
        self._fp_tids = frozenset()
        self._fp_lines = frozenset()
        self._fp_hashes = (frozenset(), ())
        self.ferry_state = {"state": "off", "why": "Ferry's marks were not asked for"}

    # -- reading
    def update(self):
        if not self.path:
            return {"state": "not_configured"}
        # Retroactive (P4): a change to the declaration re-weighs the whole transcript under the new rules;
        # nothing decided under the old rules survives it.
        rules = self.privacy.get()
        if rules.key != self.rules_key:
            self._reset()
            self.rules, self.rules_key = rules, rules.key
        try:
            st = os.stat(self.path)
        except FileNotFoundError:
            return {"state": "absent"}
        except OSError as e:
            return {"state": "unreadable", "error": type(e).__name__}
        if self.ino != st.st_ino or st.st_size < self.offset:
            self._reset()
            self.ino = st.st_ino
        if st.st_size > self.offset:
            try:
                with open(self.path, "rb") as f:
                    f.seek(self.offset)
                    while True:
                        chunk = f.read(1 << 20)
                        if not chunk:
                            break
                        base = self.offset - len(self.pending)
                        self.offset += len(chunk)
                        buf = self.pending + chunk
                        pos = 0
                        while True:
                            nl = buf.find(b"\n", pos)
                            if nl < 0:
                                break
                            self.seq += 1
                            self._line(self.seq, base + pos, buf[pos:nl])
                            pos = nl + 1
                        self.pending = buf[pos:]
            except OSError as e:
                return {"state": "unreadable", "error": type(e).__name__}
        return {"state": "ok", "bytes": st.st_size, "mtime": st.st_mtime,
                "lines": self.seq, "partial_tail_bytes": len(self.pending),
                "key": (st.st_ino, st.st_mtime_ns, st.st_size, self.rules_key)}

    def _line(self, seq, off, raw):
        if not raw.strip():
            return
        self.c["lines"] += 1
        try:
            o = json.loads(raw)
        except ValueError:
            self.c["parse_errors"] += 1
            return
        try:
            if not isinstance(o, dict):
                return
            t = o.get("type")
            if t == "last-prompt":
                if isinstance(o.get("leafUuid"), str):
                    self.last_prompt_leaf = o["leafUuid"]
                return
            if t not in CONV_TYPES or not isinstance(o.get("uuid"), str):
                return
            self.c["conversation_records"] += 1
            self._cwd = o.get("cwd") if isinstance(o.get("cwd"), str) else None
            r = {"seq": seq, "off": off, "ln": len(raw), "rt": t, "u": o["uuid"],
                 "p": o.get("parentUuid"), "lp": o.get("logicalParentUuid"),
                 "side": bool(o.get("isSidechain")),
                 "ts": parse_ts(o.get("timestamp")) if isinstance(o.get("timestamp"), str) else None,
                 "chars": 0, "w": 0.0, "private": False, "type": "other", "speaker": "system",
                 "wire": True}
            if isinstance(o.get("sessionId"), str) and not r["side"]:
                self.sessions.add(o["sessionId"])
            if t == "assistant":
                self._assistant(o, r)
            elif t == "user":
                self._user(o, r)
            elif t == "system":
                sub = o.get("subtype")
                r["sub"] = sub if isinstance(sub, str) else None
                r["type"], r["speaker"] = "system", "system"
                if sub in WIRE_SYSTEM_SUBTYPES and isinstance(o.get("content"), str):
                    r["chars"] = len(o["content"])
                else:
                    r["wire"] = False
                r["w"] = float(r["chars"])
            else:  # attachment
                a = o.get("attachment") if isinstance(o.get("attachment"), dict) else {}
                at = a.get("type") if isinstance(a.get("type"), str) else "unknown"
                r["att"] = at
                r["type"], r["speaker"] = "attachment", "system"
                rend = o.get("rendered", a.get("rendered"))
                if isinstance(rend, list):
                    r["chars"] = sum(len(x.get("content", "")) for x in rend
                                     if isinstance(x, dict) and isinstance(x.get("content"), str))
                elif at in NOWIRE_ATTACHMENTS:
                    r["chars"], r["wire"] = 0, False
                else:
                    r["chars"] = len(json.dumps(a, ensure_ascii=False))
                r["w"] = float(r["chars"])
            if seq in self.rules.events:          # P5: marked private by hand, by its seq
                r["private"] = True
                if not r.get("tids") and t in ("user", "assistant"):
                    r["th"] = text_hash(_record_text(o))      # to find it among Ferry's archive lines
                r.pop("voice", None)
                for tid in r.get("tids", ()):
                    if tid in self.tools:
                        self.tools[tid] = (self.tools[tid][0], True)
            r["opriv"] = r["private"]             # the Observatory's own verdict; Ferry's marks are laid over it
            self.recs.append(r)
            self.by_uuid[r["u"]] = r
        finally:
            del o   # nothing but sizes, ids and numbers outlives this line

    def _assistant(self, o, r):
        msg = o.get("message") if isinstance(o.get("message"), dict) else {}
        r["speaker"] = "mind"
        r["rid"] = o.get("requestId") if isinstance(o.get("requestId"), str) else None
        r["mid"] = msg.get("id") if isinstance(msg.get("id"), str) else None
        r["model"] = msg.get("model") if isinstance(msg.get("model"), str) else ""
        r["stop"] = msg.get("stop_reason") if isinstance(msg.get("stop_reason"), str) else None
        r["synthetic"] = r["model"] == "<synthetic>"
        usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else None
        ctx = None
        if usage:
            vals = [usage.get(k) for k in ("input_tokens", "cache_creation_input_tokens",
                                           "cache_read_input_tokens")]
            vals = [int(v) for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
            ctx = sum(vals) if vals else None
            ot = usage.get("output_tokens")
            r["out"] = int(ot) if isinstance(ot, (int, float)) and not isinstance(ot, bool) else None
        r["ctx"] = ctx
        blocks = msg.get("content") if isinstance(msg.get("content"), list) else []
        kinds = []
        tids = []
        chars = 0
        texts = []
        for b in blocks:
            if not isinstance(b, dict):
                continue
            bt = b.get("type")
            kinds.append(bt)
            if bt == "text" and isinstance(b.get("text"), str):
                chars += len(b["text"])
                texts.append(b["text"])
            elif bt == "tool_use":
                name = b.get("name") if isinstance(b.get("name"), str) else "?"
                inp = json.dumps(b.get("input", {}), ensure_ascii=False)
                chars += len(name) + len(inp)
                priv = private_tool(name, inp) or self.rules.tool_private(name, b.get("input"), self._cwd)
                tid = b.get("id")
                if isinstance(tid, str):
                    tids.append(tid)
                    self.tools[tid] = (name, priv)
                r["tool"] = name
                if priv:
                    r["private"] = True
        r["block"] = kinds[0] if kinds else None
        r["chars"] = chars
        r["w"] = float(chars)
        r["tids"] = tids
        if r["block"] == "tool_use":
            r["type"] = "tool-call:" + r.get("tool", "?")
        elif r["block"] == "thinking":
            r["type"] = "mind-thinking"
        elif r["block"] == "text":
            r["type"] = "mind-text"       # final vs narration resolved per call at derive time
            if not r["private"]:
                r["voice"] = voice_metrics("\n".join(texts))
        if r["synthetic"]:
            r["type"], r["speaker"] = "other", "system"

    def _user(self, o, r):
        msg = o.get("message") if isinstance(o.get("message"), dict) else {}
        ct = msg.get("content")
        og = o.get("origin") if isinstance(o.get("origin"), dict) else {}
        kind = og.get("kind")
        if o.get("isCompactSummary"):
            r["type"], r["speaker"] = "compact-summary", "system"
            r["chars"] = len(ct) if isinstance(ct, str) else len(json.dumps(ct, ensure_ascii=False))
            r["w"] = float(r["chars"])
            return
        if isinstance(ct, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in ct):
            tids, names, chars, imgs, priv = [], [], 0, 0, False
            for b in ct:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_result":
                    tid = b.get("tool_use_id")
                    n, i = _result_text_len(b.get("content"))
                    chars += n
                    imgs += i
                    if self.rules.text_private(_result_text(b.get("content")), self._cwd):
                        priv = True                # the result NAMES a declared-private path
                    if isinstance(tid, str):
                        tids.append(tid)
                        nm, pv = self.tools.get(tid, (None, False))
                        names.append(nm)
                        priv = priv or pv
                elif b.get("type") == "text" and isinstance(b.get("text"), str):
                    chars += len(b["text"])
            name = next((nm for nm in names if nm), None)
            r["tids"], r["tool"], r["images"] = tids, name, imgs
            r["chars"], r["w"], r["private"] = chars, float(chars), priv
            if name in HACS_READ_TOOLS:
                r["type"], r["speaker"] = "hacs-message-read", "other-minds"
            elif name in AGENT_TOOLS:
                r["type"], r["speaker"] = "agent-return", "other-minds"
            else:
                r["type"], r["speaker"] = "tool-result", "tools"
            return
        if isinstance(ct, str):
            s = ct
        elif isinstance(ct, list):
            s = "\n".join(b.get("text", "") for b in ct
                          if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))
            r["images"] = sum(1 for b in ct if isinstance(b, dict) and b.get("type") == "image")
        else:
            s = ""
        r["chars"] = len(s)
        r["w"] = float(r["chars"])
        meta = bool(o.get("isMeta"))
        voice_text = None
        if kind == "human":
            r["type"], r["speaker"] = "human-terminal", "human"
            voice_text = s
        elif kind == "peer" or s.startswith("<cross-session-message"):
            if HUMAN_WEB_MARK and HUMAN_WEB_MARK in s:
                r["type"], r["speaker"] = "human-web", "human"
                voice_text = _RE_TAG.sub(" ", s.split(HUMAN_WEB_MARK, 1)[1])
            else:
                r["type"], r["speaker"] = "peer", "other-minds"
        elif kind == "channel" or s.startswith("<channel "):
            r["type"] = "doorbell"
            m = re.match(r'<channel [^>]*?from="([^"]*)"', s)
            r["speaker"] = "human" if (m and HUMAN_MATCH and HUMAN_MATCH in m.group(1).lower()) else "other-minds"
        elif kind == "task-notification" or s.startswith("<task-notification>"):
            r["type"], r["speaker"] = "task-notification", "system"
        elif s.startswith(("<command-", "<local-command", "<system-reminder", "[Request interrupted")):
            r["type"], r["speaker"] = "system", "system"
        elif not meta and kind is None and s and not s.startswith("<"):
            # Pre-2.1.241 records carry no origin: a plain, non-meta string is typed by the human.
            r["type"], r["speaker"] = "human-terminal", "human"
            voice_text = s
        else:
            r["type"], r["speaker"] = "other", "system"
        if voice_text is not None:
            r["voice"] = voice_metrics(voice_text)

    # -- derived view
    def derive(self):
        """Returns the cached derived view (events, readings, intervals) for the
        current (inode, mtime, size), with Ferry's private marks laid over every record (M1)."""
        # asked OUTSIDE the lock: Ferry's /health, /tags/view or `ls --json` may take seconds
        marks = self.ferry.get() if self.ferry is not None else None
        mod = self.pk.get() if (self.pk is not None and marks is not None and marks.get("state") == "ok"
                                 and (marks.get("groups") or marks.get("pages"))) else None
        with self.lock:
            st = self.update()
            if st.get("state") != "ok":
                return st, None
            key = st["key"]
            if key != self._dkey or self._derived is None:
                self._derived = self._derive()
                self._dkey = key
                self._okey = None
            self._overlay(st, self._derived, marks, mod)
            return st, self._derived

    # -- Ferry's private marks (M1, the real-data check 2026-12-26)
    def join_maps(self, d, mod):
        """Ferry page keys over the live chain since the boundary. Three readings of that history (one message per
        record; assistant blocks merged per message.id; neighbouring user records merged too), each under every key version the clone offers (current
        first). -> ([(version, basis, keys, rows, index)], error). rows[i] = the records of message i; index: key
        -> i. Keys and line numbers only; the text read to hash is dropped at once. Call with self.lock held."""
        fns = tuple(mod.get("fns") or ())
        jkey = (self._dkey, tuple(id(f) for _, f in fns))
        if jkey == self._jkey and self._jmaps is not None:
            return self._jmaps
        recs = [r for r in d["chain"] if r["rt"] in ("user", "assistant")]
        turns = self._turn_records(d)
        body = {}
        try:
            with open(self.path, "rb") as f:
                for r in sorted({id(x): x for x in recs + turns}.values(), key=lambda r: r["off"]):
                    f.seek(r["off"])
                    o = json.loads(f.read(r["ln"]))
                    m = o.get("message") if isinstance(o.get("message"), dict) else {}
                    body[id(r)] = {"role": m.get("role", r["rt"]), "content": m.get("content", ""),
                                   "_id": m.get("id") if isinstance(m.get("id"), str) else None}
                    del o, m
        except (OSError, ValueError):
            self._jkey, self._jmaps = None, None          # looked at again next time
            return [], "a transcript line could not be read", len(recs), {}
        msgs = [dict(body[id(r)]) for r in recs]
        merged = _merged_messages(recs, msgs)
        readings = {
            "record": [({"role": m["role"], "content": m["content"]}, [r]) for r, m in zip(recs, msgs)],
            "merged": [({"role": m["role"], "content": m["content"]}, rs) for r, m, rs in merged],
            "wire": _wire_messages(merged),
        }
        maps, err, units = [], None, {}
        try:
            # a message that is one line is the same page in all three readings: hashed once, for every key version at once
            alone = page_hashes(fns, [m for m, _ in readings["record"]])
            line = {rs[0]["seq"]: i for i, (_, rs) in enumerate(readings["record"])}
            hashes = {"record": alone}
            for basis in ("merged", "wire"):
                rows = readings[basis]
                more = [i for i, (_, rs) in enumerate(rows) if len(rs) > 1]
                at = {i: j for j, i in enumerate(more)}
                extra = page_hashes(fns, [rows[i][0] for i in more])
                hashes[basis] = [[extra[v][at[i]] if i in at else alone[v][line[rs[0]["seq"]]] for i, (_, rs) in enumerate(rows)]
                                 for v in range(len(fns))]
            for v, (ver, _fn) in enumerate(fns):
                for basis in ("record", "merged", "wire"):
                    n, keys = {}, []
                    for h in hashes[basis][v]:                   # `<hash>.<n>`: the n-th page with these words in this reading
                        n[h] = n.get(h, 0) + 1
                        keys.append("%s.%d" % (h, n[h]))
                    rows = [rs for _, rs in readings[basis]]
                    maps.append((ver, basis, keys, rows, {k: i for i, k in enumerate(keys)}))
                    for h, rs in zip(hashes[basis][v], rows):
                        units.setdefault(h, set()).add(tuple(r["seq"] for r in rs))
            guesses = _wire_guesses(turns, body)
            for hs in page_hashes(fns, [{"role": role, "content": content} for role, content, _ in guesses]):
                for h, (_, _, seqs) in zip(hs, guesses):
                    units.setdefault(h, set()).add(seqs)
            del guesses
        except Exception as e:  # never echo content; the caller withholds everything
            maps, err, units = [], type(e).__name__, {}
        del msgs, merged, readings, body
        self._jkey, self._jmaps = jkey, (maps, err, len(recs), units)
        return self._jmaps

    def _turn_records(self, d):
        """Every user / assistant record since the boundary, side BRANCHES included (each parallel tool result hangs
        under its own call, so all but one of them are off the leaf chain), subagents' records not."""
        b = d["boundary"]["seq"] if d.get("boundary") else 0
        return [r for r in self.recs if r["seq"] > b and not r["side"] and r["rt"] in ("user", "assistant") and not r.get("synthetic")]

    @staticmethod
    def _turn_starts(recs):
        """The line numbers at which a turn begins: a message to the mind that does not continue a tool round. Never
        more starts than Ferry sees (a message that lands beside a tool result is part of that turn), so a turn here
        is never SHORTER than Ferry's."""
        starts, pending, mid, last = [], set(), None, None
        for r in recs:
            tids = r.get("tids") or ()
            if r["rt"] == "assistant":
                if r.get("mid") is None or r.get("mid") != mid:
                    pending, mid = set(), r.get("mid")
                pending |= set(tids)
                last = "assistant"
            elif tids:
                pending -= set(tids)
                last = "result"
            else:
                if last is None or (last == "assistant" and not pending):
                    starts.append(r["seq"])
                last = "result" if last == "result" else "user"
        return starts

    def _overlay(self, st, d, marks, mod):
        """Lay Ferry's private marks over every record: a record of a group Ferry holds private is private here
        too, on every tab. Tags on but the marks unreadable (Ferry down, no ls --json, exit 4, an unloadable
        page-key module, a private group that cannot be placed): EVERY record is private, size only."""
        msig = None if marks is None else marks.get("sig")
        okey = (st.get("key"), msig, None if mod is None else (mod.get("state"), tuple(id(f) for _, f in mod.get("fns") or ())))
        if okey == self._okey:
            return
        recs = self.recs
        marks = marks or {"state": "off"}
        fs = {k: marks.get(k) for k in ("state", "why", "enabled_by", "via")}
        fp = set()
        closed_why = marks.get("why") if marks.get("state") == "closed" else None
        if marks.get("state") == "ok" and (marks.get("groups") or marks.get("pages")):
            fs.update(groups=len(marks.get("groups") or ()), pages=len(marks.get("pages") or ()))
            if mod is None or mod.get("state") != "ok":
                closed_why = ("Ferry holds private pages, and the page keys that place them could not be computed (%s)"
                              % ((mod or {}).get("reason") or "no page-key module"))
            else:
                maps, err, _n, units = self.join_maps(d, mod)
                if not maps or err:
                    closed_why = "Ferry holds private pages, and the page keys that place them could not be computed (%s)" % err
                else:
                    fp, n = self._place_marks(d, units, marks)
                    fs.update(n)
                    if n["lost"]:
                        closed_why = ("%s Ferry holds could not be located in this conversation, and Ferry's own record of "
                                      "it could not be read, so any event could be %s"
                                      % ("a private page" if n["lost"] == 1 else "%d private pages" % n["lost"],
                                         "it" if n["lost"] == 1 else "one of them"))
        if closed_why is not None:
            fs.update(state="closed", why=closed_why)
            fp = {r["seq"] for r in recs}
        for r in recs:
            priv = r["opriv"] or r["seq"] in fp
            r["fprivate"] = r["seq"] in fp and not r["opriv"]
            if priv and not r.get("tids") and r["rt"] in ("user", "assistant") and not r.get("th"):
                try:                              # to find it among Ferry's archive lines (P5's matcher)
                    o = json.loads(self.read_line(r["off"], r["ln"]))
                    r["th"] = text_hash(_record_text(o))
                    del o
                except (OSError, ValueError):
                    pass
            r["private"] = priv
        self._fp_tids = frozenset(t for r in recs if r["fprivate"] for t in r.get("tids", ()))
        self._fp_lines = frozenset(marks.get("lines") or ())
        own = marks.get("store_groups") or {}
        self._fp_hashes = (frozenset(_khash(k) for k in [*(marks.get("pages") or ()), *(g.get("key") for g in marks.get("groups") or ()),
                                                         *(k for ks in own.values() for k in ks)] if isinstance(k, str)),
                           tuple((mod or {}).get("fns") or ()))
        fs["records_withheld"] = sum(1 for r in recs if r["fprivate"])
        self.ferry_state = fs
        self._okey = None if self._jkey is None and mod is not None else okey      # an unread line: look again

    def _place_marks(self, d, units, marks):
        """-> (the line numbers Ferry holds private, counts). Ferry marks whole TURNS, so one page found makes its whole
        turn private: every call, every result (side branches too), every block. A page is found by its key's hash (the
        same words are the same words, whatever the ordinal). One that is not:
          by_place   Ferry's own record of this conversation (tags.view.json) has it: it lies between its neighbours
                     there, and everything from the one to the other is withheld;
          elsewhere  that record does not have it: another conversation's page, or from before a /compact. Said on the page;
          lost       there is no such record: it could be anything. The caller withholds everything."""
        recs = self._turn_records(d)
        starts = self._turn_starts(recs)
        turn = lambda seq: bisect.bisect_right(starts, seq)
        hit, c = set(), {"here": 0, "by_place": 0, "elsewhere": 0, "lost": 0}
        ids = self.sessions | ({os.path.splitext(os.path.basename(self.path))[0]} if self.path else set())
        views = [v for v in marks.get("views") or () if v["session"] in ids]

        guessed = {}                            # hash -> the turns it could be

        def by_place(h):
            """The turns with a line strictly between the pages before and after it in Ferry's record. None there (a page
            the transcript has no line for: a reminder inside a turn): both neighbours' turns."""
            found = set()
            for v in views:
                hs = v["hashes"]
                for p, x in enumerate(hs):
                    if x != h:
                        continue
                    near = lambda js: next((next(iter(units[hs[j]])) for j in js if len(units.get(hs[j]) or ()) == 1), None)
                    before, after = near(range(p - 1, -1, -1)), near(range(p + 1, len(hs)))
                    lo, hi = max(before) if before else 0, min(after) if after else float("inf")
                    if lo >= hi:                # not in one order here (a rewind): everything from the one to the other
                        lo, hi = min(after) - 1, max(before) + 1
                    found |= ({turn(r["seq"]) for r in recs if lo < r["seq"] < hi}
                              or {turn(q) for q in (before or ()) + (after or ())} or {turn(r["seq"]) for r in recs})
            return found

        def place(keys):
            """One mark (a page; or a pinned group: any of its keys)."""
            hs = {_khash(k) for k in keys if isinstance(k, str)}
            got = [h for h in hs if units.get(h)]
            for h in got:
                for seqs in units[h]:
                    hit.update(turn(q) for q in seqs)
            for h in hs.difference(got):       # each page by itself: a group may hold pages of a shape not known here
                t = guessed[h] if h in guessed else by_place(h)
                if t:
                    guessed[h] = t
                    got.append(h)
            c["here" if got else "elsewhere" if views and hs else "lost"] += 1
        own = marks.get("store_groups") or {}
        said = set()
        for g in marks.get("groups") or ():
            ks = [g.get("key"), *(own.get(g.get("key")) or ())]
            said.update(ks)
            place(ks)
        for k in marks.get("pages") or ():      # every private page that is not of a pin placed above
            if k not in said:
                place([k])
        # said on the page only when the turn is not known from another page of it
        c["by_place"] = sum(1 for t in guessed.values() if not t <= hit)
        for t in guessed.values():
            hit |= t
        b = d["boundary"]["seq"] if d.get("boundary") else 0
        fp = {r["seq"] for r in self.recs if r["seq"] > b and turn(r["seq"]) in hit}
        tids = {t for r in self.recs if r["seq"] in fp for t in r.get("tids") or ()}
        mids = {r["mid"] for r in self.recs if r["seq"] in fp and r.get("mid")}
        for r in self.recs:                     # a call and its result are never parted, wherever the lines stand
            if r.get("mid") in mids or not tids.isdisjoint(r.get("tids") or ()):
                fp.add(r["seq"])
        return fp, c

    def ferry_lines(self):
        """The archive lines [(file, line)] Ferry's private pages point at."""
        return self._fp_lines

    def ferry_hashes(self):
        """(the hashes of the keys of Ferry's private pages, the clone's page-key functions): an archive line IS a page
        as it went out, so its own key says whether it is one of them."""
        return self._fp_hashes

    def ferry_status(self):
        """What the page may say about Ferry's marks: a state, a reason, counts. Never a key or a line."""
        return dict(self.ferry_state)

    def _derive(self):
        recs = self.recs
        # 1. Leaf: the last conversation record in file order that is not a sidechain.
        leaf = next((r for r in reversed(recs) if not r["side"]), None)
        chain = []
        boundary = None
        seen = set()
        cur = leaf
        while cur is not None and cur["u"] not in seen:
            seen.add(cur["u"])
            if cur["rt"] == "system" and cur.get("sub") == "compact_boundary":
                boundary = cur
                break
            chain.append(cur)
            nxt = cur["p"] or cur["lp"]
            cur = self.by_uuid.get(nxt) if isinstance(nxt, str) else None
        chain.reverse()
        lp_on_chain = None
        if self.last_prompt_leaf:
            lp_on_chain = any(r["u"] == self.last_prompt_leaf for r in chain)
        chain = [r for r in chain if not r["side"]]

        # 2. Calls (one per requestId) on the chain; final vs narration per call.
        calls = {}
        for r in chain:
            if r["rt"] != "assistant" or not r.get("rid"):
                continue
            c = calls.setdefault(r["rid"], {"rid": r["rid"], "first": r["seq"], "ts": r["ts"],
                                            "ctx": None, "model": r["model"], "stop": None,
                                            "out": None, "synthetic": r["synthetic"],
                                            "vis": 0, "think": []})
            if r["ctx"] is not None and c["ctx"] is None:
                c["ctx"] = r["ctx"]
            if r.get("out") is not None:
                c["out"] = r["out"]
            if r["stop"]:
                c["stop"] = r["stop"]
            if r["block"] == "thinking":
                c["think"].append(r)
            else:
                c["vis"] += r["chars"]
        for c in calls.values():
            # Thinking text is not in the file (signature only). Its weight = the call's
            # output tokens minus its visible output, in chars at CHARS_PER_TOKEN.
            if c["think"] and c["out"] is not None:
                est = max(0.0, c["out"] - c["vis"] / CHARS_PER_TOKEN) * CHARS_PER_TOKEN
                for t in c["think"]:
                    t["w"] = est / len(c["think"])
            for t in c["think"]:
                t["thinking_weight"] = "output_tokens - visible/2.7" if c["out"] is not None else "none"
        for r in chain:
            if r["type"] == "mind-text":
                c = calls.get(r.get("rid"))
                stop = c["stop"] if c else r["stop"]
                if stop == "end_turn":
                    r["etype"] = "mind-text-final"
                elif stop == "tool_use":
                    r["etype"] = "mind-text-narration"
                else:
                    r["etype"] = "other"
            else:
                r["etype"] = r["type"]

        readings = sorted((c for c in calls.values() if not c["synthetic"] and c["ctx"] is not None),
                          key=lambda c: c["first"])
        firsts = [c["first"] for c in readings]

        # 3. Weigh the truck: each record belongs to the interval that ends at the
        #    first reading whose call STARTS after it.
        groups = {}
        for r in chain:
            k = bisect.bisect_right(firsts, r["seq"])
            groups.setdefault(k, []).append(r)
        intervals = []
        for k in sorted(groups):
            rs = groups[k]
            prev = readings[k - 1] if k > 0 else None
            nxt = readings[k] if k < len(readings) else None
            W = sum(r["w"] for r in rs)
            iv = {"k": k, "prev": prev, "next": nxt, "W": W, "n": len(rs), "kind": None,
                  "unattributed": 0.0}
            if prev is not None and nxt is not None:
                delta = nxt["ctx"] - prev["ctx"]
                iv["delta"] = delta
                if prev["model"] != nxt["model"]:
                    iv["kind"] = "model-change"
                elif delta < 0:
                    iv["kind"] = "shrink"
                elif W <= 0:
                    iv["kind"] = "no-weight"
                    iv["unattributed"] = float(delta)
                else:
                    iv["kind"] = "measured"
            elif prev is None and nxt is not None:
                iv["kind"] = "before-first-reading"
            else:
                iv["kind"] = "after-last-reading"
            # token sizes
            if iv["kind"] == "measured":
                for r in rs:
                    r["tokens"] = iv["delta"] * r["w"] / W
                    r["prov"] = "measured-share"
            else:
                for r in rs:
                    r["tokens"] = r["w"] / CHARS_PER_TOKEN
                    r["prov"] = "estimate:2.7"
            # running context
            if iv["kind"] == "before-first-reading":
                run = nxt["ctx"] - sum(r["tokens"] for r in rs)
            else:
                run = prev["ctx"] if prev is not None else None
            for r in rs:
                r["ctx_before"] = run
                run = None if run is None else run + r["tokens"]
                r["ctx_after"] = run
            iv["end_run"] = run
            intervals.append(iv)

        return {"chain": chain, "boundary": boundary, "leaf": leaf, "calls": calls,
                "readings": readings, "intervals": intervals,
                "last_prompt_leaf_on_chain": lp_on_chain,
                "counts": dict(self.c)}

    def tools_snapshot(self):
        """tool_use id -> (name, private), as the transcript judged it (with each record's cwd), with Ferry's
        private marks laid over it (call derive() first)."""
        with self.lock:
            self.update()
            out = dict(self.tools)
            closed = self.ferry_state.get("state") == "closed"
            for tid, (nm, pv) in out.items():
                if closed or tid in self._fp_tids:
                    out[tid] = (nm, True)
            return out

    def ferry_closed(self):
        return self.ferry_state.get("state") == "closed"

    def read_line(self, off, ln):
        with open(self.path, "rb") as f:
            f.seek(off)
            return f.read(ln)


# ---------------------------------------------------------------- Ferry archive

class ArchiveSource:
    """Reads ~/ferry-data/archive/*.jsonl and proxy-state.json IN MEMORY to compute
    sizes, roles, tool ids and private flags. Serves numbers, pointers and the
    index gists Ferry itself wrote into its prefix -- never archive bodies."""

    RE_ONE = re.compile(r"^- \[(\w+)\] (.*) → (archive_\d{8}\.jsonl)#L(\d+)\s*$")
    RE_FETCH = re.compile(r"(/[^\s'\"`()]+/bin/ferry-fetch)\b")
    RE_RANGE = re.compile(r"^- \[archived\] (\d+) turn\(s\) → (archive_\d{8}\.jsonl)#L(\d+)-L(\d+)\s*$")

    def __init__(self, data_dir, privacy=None):
        self.privacy = privacy or _NoRules()
        self.dir = os.path.join(data_dir, "archive")
        self.state_path = os.path.join(data_dir, "proxy-state.json")
        self.lock = threading.Lock()
        self._files = {}     # name -> (key, summary)
        self._hashes = {}    # name -> (key, [page-key hashes per line])
        self._state = (None, None)
        self._chains = None
        self.own = None                       # OwnView (main ties it): whose lines and chains these are

    def _file(self, name):
        path = os.path.join(self.dir, name)
        st = os.stat(path)
        rules = self.privacy.get()
        key = (st.st_ino, st.st_mtime_ns, st.st_size, rules.key)     # a rule change re-reads every file (P4)
        old = self._files.get(name)
        if old and old[0] == key:
            return old[1]
        lines = []
        roles = {}
        tool_ids = set()
        priv_ids = set()
        ts_min = ts_max = None
        parse_errors = 0
        with open(path, "rb") as f:
            for n, raw in enumerate(f, 1):
                try:
                    o = json.loads(raw)
                except ValueError:
                    parse_errors += 1
                    lines.append({"line": n, "role": None, "chars": 0, "kinds": [], "private": False,
                                  "tids": [], "res_ids": [], "calls": [], "p_text": False, "p_ferry": False, "th": None})
                    continue
                role = o.get("role") if isinstance(o.get("role"), str) else None
                roles[role] = roles.get(role, 0) + 1
                ct = o.get("content")
                chars, kinds, tids, res_ids, priv = 0, [], [], [], False
                calls, p_text, texts = [], False, []
                if isinstance(ct, str):
                    chars = len(ct)
                    kinds = ["str"]
                    texts.append(ct)
                elif isinstance(ct, list):
                    for b in ct:
                        if not isinstance(b, dict):
                            continue
                        bt = b.get("type")
                        kinds.append(bt)
                        if bt == "text" and isinstance(b.get("text"), str):
                            chars += len(b["text"])
                            texts.append(b["text"])
                        elif bt == "tool_use":
                            nm = b.get("name") if isinstance(b.get("name"), str) else ""
                            inp = json.dumps(b.get("input", {}), ensure_ascii=False)
                            chars += len(inp)
                            # an archive line records no cwd: judged with the cwd unknown here; build_archive
                            # uses the transcript's own verdict (with its cwd) when the call is in the transcript
                            p_name = private_tool(nm, inp)
                            p_nocwd = rules.tool_private(nm, b.get("input"), CWD_UNKNOWN)
                            if isinstance(b.get("id"), str):
                                tids.append(b["id"])
                                calls.append((b["id"], p_name, p_nocwd))
                            if p_name or p_nocwd:
                                priv = True
                                if isinstance(b.get("id"), str):
                                    priv_ids.add(b["id"])
                        elif bt == "tool_result":
                            c, _ = _result_text_len(b.get("content"))
                            chars += c
                            if rules.text_private(_result_text(b.get("content"))):
                                priv = p_text = True
                            if isinstance(b.get("tool_use_id"), str):
                                res_ids.append(b["tool_use_id"])
                t = parse_ts(o.get("archived_ts")) if isinstance(o.get("archived_ts"), str) else None
                if t is not None:
                    ts_min = t if ts_min is None else min(ts_min, t)
                    ts_max = t if ts_max is None else max(ts_max, t)
                tool_ids.update(tids)
                tool_ids.update(res_ids)
                lines.append({"line": n, "role": role, "chars": chars, "kinds": sorted(set(k for k in kinds if k)),
                              "private": priv, "tids": tids, "res_ids": res_ids, "calls": calls,
                              "p_text": p_text, "p_ferry": o.get("private") not in (None, False), "th": text_hash("\n".join(texts)) if (texts and not tids
                                                                                      and not res_ids) else None})
                del o
        for ln in lines:                       # a result of a private call is private
            if any(i in priv_ids for i in ln["res_ids"]) or ln["p_ferry"]:
                ln["private"] = True
        batches = []
        bpath = path + ".batches"
        try:
            with open(bpath, "rb") as f:
                for raw in f:
                    try:
                        b = json.loads(raw)
                    except ValueError:
                        continue
                    batches.append({"first": b.get("first"), "last": b.get("last"),
                                    "batch_chars": b.get("batch_chars"), "ts": b.get("ts")})
        except FileNotFoundError:
            batches = None
        summ = {"name": name, "bytes": st.st_size, "mtime": st.st_mtime, "lines": lines,
                "roles": roles, "tool_ids": tool_ids, "archived_ts_min": ts_min,
                "archived_ts_max": ts_max, "parse_errors": parse_errors, "batches": batches}
        self._files[name] = (key, summ)
        return summ

    def line_hashes(self, name, fns):
        """[the page hashes of each line, one per key version] or None (unreadable). Cached on the file and the functions."""
        path = os.path.join(self.dir, name)
        try:
            st = os.stat(path)
            key = (st.st_ino, st.st_mtime_ns, st.st_size, tuple(id(f) for _, f in fns))
            with self.lock:
                old = self._hashes.get(name)
            if not old or old[0] != key:
                rows, held, size = [], [], 0

                def flush():
                    for (n, _), *hs in zip(held, *page_hashes(fns, [m for _, m in held])):
                        rows[n] = frozenset(hs)
                    held.clear()
                with open(path, "rb") as f:
                    for raw in f:
                        rows.append(frozenset())
                        try:
                            o = json.loads(raw)
                            held.append((len(rows) - 1, {"role": o.get("role", ""), "content": o.get("content", "")}))
                            del o
                        except (ValueError, AttributeError):
                            continue
                        size += len(raw)
                        if size > 1 << 20 or len(held) >= 300:        # 1 MB of text at a time
                            flush()
                            size = 0
                flush()
                old = (key, rows)
                with self.lock:
                    self._hashes[name] = old
            return old[1]
        except Exception:  # never echo content
            return None

    def lines_of(self, name, hashes, fns):
        """The line numbers of an archive file that hold one of these pages (by page key; a file that cannot be read or
        hashed: every line)."""
        rows = self.line_hashes(name, fns)
        if rows is None:
            return range(1, 1 + max((x["line"] for x in self._files[name][1]["lines"]), default=0)) if name in self._files else ()
        return [n for n, h in enumerate(rows, 1) if not hashes.isdisjoint(h)]

    def _load_state(self):
        with open(self.state_path, "rb") as f:
            d = json.load(f)
        return [e for e in d if isinstance(e, dict)] if isinstance(d, list) else []

    @staticmethod
    def _hashes_of(e):
        """One stored chain's page hashes: the newest key version it has in full (an older Ferry's has `original_hashes` alone)."""
        n = len(e.get("original_hashes") or ())
        hs = next((e[k] for k in ("v3_hashes", "match_hashes", "original_hashes")
                   if isinstance(e.get(k), list) and (len(e[k]) == n or not n)), [])
        return [h for h in hs if isinstance(h, str)]

    def chains(self):
        """The chains Ferry stores, oldest first, of EVERY conversation: {state, key, entries: [[page hashes]]}. Hashes only."""
        with self.lock:
            try:
                st = os.stat(self.state_path)
            except FileNotFoundError:
                return {"state": "not-yet-created", "key": None, "entries": []}
            except OSError as e:
                return {"state": "unreadable", "key": type(e).__name__, "error": type(e).__name__, "entries": []}
            key = (st.st_ino, st.st_mtime_ns, st.st_size)
            if self._chains and self._chains["key"] == key:
                return self._chains
            try:
                entries = [self._hashes_of(e) for e in self._load_state()]
            except (OSError, ValueError) as e:
                return {"state": "unreadable", "key": key, "error": type(e).__name__, "entries": []}
            self._chains = {"state": "ok", "key": key, "bytes": st.st_size, "mtime": st.st_mtime, "entries": entries}
            return self._chains

    def prefix(self, i):
        """What Ferry puts in place of the turns chain `i` took out: its size, and the index lines (Ferry's gists). The words
        are read here only, and only for the chain the caller names: never "the newest" (it is often a helper's)."""
        ch = self.chains()
        if ch["state"] != "ok":
            return {k: ch[k] for k in ("state", "error") if k in ch}
        with self.lock:
            if self._state[0] == (ch["key"], i):
                return self._state[1]
            out = {"state": "ok", "bytes": ch["bytes"], "mtime": ch["mtime"], "compressions": len(ch["entries"]),
                   "entries": [], "ranges": [], "unparsed_lines": 0, "prefix_chars": 0}
            if i is None:
                out["state"] = "no-own-chain" if ch["entries"] else "ok"
                self._state = ((ch["key"], i), out)
                return out
            try:
                last = self._load_state()[i]
            except (OSError, ValueError, IndexError) as e:
                return {"state": "unreadable", "error": type(e).__name__}
            # Ferry may have written the file since the chains were judged: entry i is then perhaps somebody else's
            if self._hashes_of(last) != ch["entries"][i]:
                return {"state": "unreadable", "error": "changed while it was read"}
            pre = last.get("prefix") if isinstance(last.get("prefix"), list) else []
            out["original_hashes"] = len(ch["entries"][i])
            for m in pre:
                c = m.get("content") if isinstance(m, dict) else None
                if isinstance(c, str):
                    out["prefix_chars"] += len(c)
                elif isinstance(c, list):
                    out["prefix_chars"] += len(json.dumps(c, ensure_ascii=False))
            cmds = {}
            for m in pre:
                c = m.get("content") if isinstance(m, dict) else None
                c = c if isinstance(c, str) else (json.dumps(c, ensure_ascii=False) if isinstance(c, list) else "")
                for x in self.RE_FETCH.findall(c):
                    cmds[x] = cmds.get(x, 0) + 1
            if cmds:
                out["fetch_cmd"] = max(cmds.items(), key=lambda kv: kv[1])[0]
            u = pre[0].get("content") if pre and isinstance(pre[0], dict) else None
            if isinstance(u, str):
                in_index = False
                for line in u.split("\n"):
                    if line.startswith("=== ARCHIVED TURNS"):
                        in_index = True
                        continue
                    if line.startswith("==="):
                        in_index = False
                        continue
                    if not in_index or not line.startswith("- ["):
                        continue
                    m = self.RE_RANGE.match(line)
                    if m:
                        out["ranges"].append({"file": m.group(2), "from": int(m.group(3)),
                                              "to": int(m.group(4)), "n": int(m.group(1))})
                        continue
                    m = self.RE_ONE.match(line)
                    if m:
                        out["entries"].append({"file": m.group(3), "line": int(m.group(4)),
                                               "role": m.group(1), "gist": m.group(2)})
                    else:
                        out["unparsed_lines"] += 1
            self._state = ((ch["key"], i), out)
            return out

    def files(self):
        """{state, key, files}: every archive file's summary (whoever's lines they are)."""
        with self.lock:
            try:
                names = sorted(n for n in os.listdir(self.dir)
                               if re.match(r"^archive_\d{8}\.jsonl$", n))
            except FileNotFoundError:
                return {"state": "not-yet-created", "key": None, "files": []}
            except OSError as e:
                return {"state": "unreadable", "key": type(e).__name__, "error": type(e).__name__, "files": []}
            files = []
            for n in names:
                try:
                    files.append(self._file(n))
                except OSError as e:
                    files.append({"name": n, "state": "unreadable", "error": type(e).__name__})
            return {"state": "ok", "key": tuple((f["name"], self._files[f["name"]][0] if "lines" in f else f["error"]) for f in files), "files": files}

    def load(self):
        """The archive as this mind may see it: the files, the own view, and the prefix of ITS chain."""
        out = self.files()
        v = own_view(self) or {"state": "could-not-tell", "why": "whose curations these are was not asked", "chains": [], "lines": {},
                               "active": None, "cut": None, "stored": len(self.chains()["entries"])}
        own = [i for i, c in enumerate(v["chains"]) if c["verdict"] == "own"]
        shown = v["active"] if v["active"] is not None else own[-1] if own else None
        out.update(own=v, shown=shown, prefix=self.prefix(shown))
        return out


# ---------------------------------------------------------------- whose curation is it

# Ferry stores the curations of every conversation that goes through it: the mind's own loop and each helper (subagent)
# it starts. Nothing in proxy-state.json or in the archive says whose they are, so it is read from the CONTENT: a chain
# (the hashes of the messages one curation took out) is the mind's own when its messages run through THIS transcript in
# order, up to its last one. Measured 2026-12-28 on one mind (5 own chains, 21 helper histories): of the messages that can
# decide, the transcript holds 98-100% of an own chain's (67-86% when the archive is gone and the roles are not known:
# `system` messages are in no transcript line) and 0% of a helper's. The threshold stands between, nearer to the own side: a wrong "own" shows
# another's words, a wrong "not own" shows none.
OWN_SHARE = 0.5
OTHER_SHARE = 0.1                # at or below: another conversation's. Between the two: undecided (nothing is served)
OWN_MIN_ANCHORS = 3              # fewer deciding messages: every one of them must be found
OWN_END = 8                      # the end decides again: a helper FORKED from this conversation shares its beginning


_SAMPLE = [{"role": "user", "content": "a"}, {"role": "user", "content": [{"type": "text", "text": "a"}]}, {"role": "user", "content": "a"},
           {"role": "user", "content": [{"type": "text", "text": "<system-reminder>x</system-reminder>"}, {"type": "text", "text": "b"}]},
           {"role": "assistant", "content": [{"type": "thinking", "thinking": "t", "signature": "s"}, {"type": "text", "text": "a"}]},
           {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "i", "content": [{"type": "text", "text": "<system-reminder>x</system-reminder>"}]}]},
           {"role": "system", "content": ""}]
_AT_ONCE = {}                    # the page-key functions (their ids) -> one function for all of them, or None


def page_hashes(fns, messages):
    """[the page hashes of `messages` under each key version of `fns`]. Ferry's pagekey.py hashes every page anew for each version;
    from one list of today's hashes it makes the older ones by reading only the pages that can differ. That way is used when
    the clone's module has it AND gives its own answers for a sample (an older or another pagekey.py: function by function)."""
    k = tuple(id(f) for _, f in fns)
    known = _AT_ONCE.get(k)
    if known is None:
        _AT_ONCE.clear()                    # one clone at a time; the functions are kept alive with the entry (an id is not reused)
        g = getattr(fns[0][1], "__globals__", {}) if fns else {}
        need = [getattr(f, "__name__", None) for _, f in fns]
        now, older = g.get("hash_messages"), {"page_keys_v2": g.get("v2_hashes"), "legacy_page_keys": g.get("legacy_hashes")}
        at_once = None
        if callable(now) and all(n == "page_keys" or callable(older.get(n)) for n in need):
            def at_once(ms):
                h = now(ms)
                return [list(h if n == "page_keys" else older[n](ms, h)) for n in need]
            try:
                if at_once(_SAMPLE) != [[_khash(x) for x in f(_SAMPLE)] for _, f in fns]:
                    at_once = None
            except Exception:  # another shape of module: the slow way answers
                at_once = None
        known = _AT_ONCE[k] = (at_once, tuple(fns))
    at_once = known[0]
    out = at_once(messages) if at_once else [[_khash(x) for x in f(messages)] for _, f in fns]
    if any(len(h) != len(messages) for h in out):
        raise ValueError("a key list of the wrong length")
    return out


class OwnPages:
    """Page hash -> the lines that hold that page, over the WHOLE transcript (before a /compact too), subagents' records
    not. Built once, then only for what was added: a stretch that ends where a new message begins and no call is open is
    never read again. Hashes and line numbers only; at most a few hundred records' text is in memory at a time."""
    PIECE = 300

    def __init__(self, tev):
        self.tev = tev
        self._reset(None, None)

    def _reset(self, recs, fkey):
        self.recs, self.fkey = recs, fkey
        self.n = 0                    # records looked at
        self.done = 0                 # records before this index are in `sealed`
        self.sealed, self.tail = {}, {}
        self.blank = frozenset()
        self.uses, self.results = {}, {}            # tool id -> the line of the call / of its result
        self.ends = {}                              # hash -> (last line, lines) of each place, by line: made when asked, for what is said again and again

    def update(self, fns):
        """-> an error (a type name) or None. Call with tev.view_lock held, after tev.derive()."""
        recs, fkey = self.tev.recs, tuple(id(f) for _, f in fns)
        if self.recs is not recs or self.fkey != fkey or len(recs) < self.n:
            self._reset(recs, fkey)
            self.blank = frozenset(_khash(k) for _, f in fns for role in ("user", "assistant", "system")
                                   for c in ("", [], [{"type": "text", "text": ""}]) for k in f([{"role": role, "content": c}]))
        if len(recs) == self.n:
            return None
        self.ends = {}
        piece, cuts, pending, mids = [], [], set(), set()
        for i in range(self.done, len(recs)):
            r = recs[i]
            if r["side"] or r["rt"] not in ("user", "assistant") or r.get("synthetic"):
                continue
            tids = r.get("tids") or ()
            if r["rt"] == "assistant":
                far = len(piece) - (cuts[-1][1] if cuts else 0) > 4 * self.PIECE        # a call nobody answered stays open
                if piece and (not pending or far) and r.get("mid") not in mids:
                    cuts.append((i, len(piece)))
                    mids, pending = set(), set()
                mids.add(r.get("mid"))
                pending |= set(tids)
                for t in tids:
                    self.uses.setdefault(t, r["seq"])
            else:
                pending -= set(tids)
                for t in tids:
                    self.results.setdefault(t, r["seq"])
            piece.append(r)
        try:
            with open(self.tev.path, "rb") as f:
                a = 0
                for k, (i, n) in enumerate(cuts):
                    if n - a >= self.PIECE or k == len(cuts) - 1:
                        self._hash(f, piece[a:n], fns, self.sealed)
                        a, self.done = n, i
                self.tail = {}
                self._hash(f, piece[a:], fns, self.tail)
        except Exception as e:  # never echo content
            self._reset(None, None)
            return type(e).__name__
        self.n = len(recs)
        return None

    @staticmethod
    def _hash(f, recs, fns, into):
        body = {}
        for r in recs:
            f.seek(r["off"])
            o = json.loads(f.read(r["ln"]))
            m = o.get("message") if isinstance(o.get("message"), dict) else {}
            body[id(r)] = {"role": m.get("role", r["rt"]), "content": m.get("content", ""),
                           "_id": m.get("id") if isinstance(m.get("id"), str) else None}
            del o, m
        msgs = [dict(body[id(r)]) for r in recs]
        merged = _merged_messages(recs, msgs)
        rows = [(m["role"], m["content"], (r["seq"],)) for r, m in zip(recs, msgs)]
        rows += [(m["role"], m["content"], tuple(x["seq"] for x in rs)) for _, m, rs in merged if len(rs) > 1]
        rows += [(m["role"], m["content"], tuple(x["seq"] for x in rs)) for m, rs in _wire_messages(merged) if len(rs) > 1]
        one = {r["seq"]: m["content"] for r, m in zip(recs, msgs)}               # a line alone, as it stands, is read already
        rows += [x for x in _wire_guesses(recs, body) if not (len(x[2]) == 1 and x[1] == one.get(x[2][0]))]
        for hs in page_hashes(fns, [{"role": role, "content": c} for role, c, _ in rows]):
            for h, (_, _, seqs) in zip(hs, rows):
                seqs = tuple(sorted(seqs))
                have = into.setdefault(h, [])
                # the same page read two ways (a line; a line with its neighbours) is one place, not a repetition
                j = next((j for j in range(len(have) - 1, max(-1, len(have) - 9), -1) if not set(have[j]).isdisjoint(seqs)), None)
                if j is None:
                    have.append(seqs)
                elif len(seqs) > len(have[j]):
                    have[j] = seqs

    def places(self, h):
        """Every place of this page: tuples of line numbers, in order."""
        a, b = self.sealed.get(h), self.tail.get(h)
        return a + b if a and b else a or b or ()

    def after(self, h, line):
        """The first place of this page that ends after `line`, or None. A heartbeat is said some thousand times, in the transcript
        and in every chain: looked up by line, never walked (47 s for one mind with 86 chains, 2026-12-28)."""
        e = self.ends.get(h)
        if e is None:
            at = sorted((max(p), p) for p in self.places(h))
            e = self.ends[h] = ([x for x, _ in at], [p for _, p in at])
        i = bisect.bisect_right(e[0], line)
        return e[1][i] if i < len(e[1]) else None


def judge_chain(items, pages):
    """Is this run of messages part of the transcript behind `pages`? items: [(hashes, role or None, call ids, result ids)]
    in order. -> {verdict: own | other | undecided, share, deciding, found, last (line of the last message found), at:
    {index: lines}, end (index of the last deciding message found)}.
    A message decides when it is once in the chain and at most once in the transcript: what is said again and again proves
    nothing, and a `system` message is in no transcript line. A call or a result is also found by its id."""
    seen = {}
    for hs, _, _, _ in items:
        for h in hs:
            seen[h] = seen.get(h, 0) + 1
    kind, where = [], {}
    for i, (hs, role, uses, results) in enumerate(items):
        if role == "system" or not pages.blank.isdisjoint(hs):
            kind.append("skip")
            continue
        got = next((p for p in (pages.places(h) for h in hs) if p), ())
        if not got:
            q = [pages.uses[t] for t in uses if t in pages.uses] or [pages.results[t] for t in results if t in pages.results]
            if q:
                got = (tuple(sorted(q)),)
        again = any(seen[h] > 1 for h in hs)
        kind.append("again" if got and (again or len(got) > 1) else "foreign" if again else "decides")
        if got:
            where[i] = got
    # the longest run in order (patience): each deciding message has one place
    ends, idx, par, order = [], [], {}, [i for i, k in enumerate(kind) if k == "decides" and i in where]
    for i in order:
        q = max(where[i][0])
        k = bisect.bisect_left(ends, q)
        par[i] = idx[k - 1] if k else None
        if k == len(ends):
            ends.append(q)
            idx.append(i)
        else:
            ends[k], idx[k] = q, i
    run, i = [], idx[-1] if idx else None
    while i is not None:
        run.append(i)
        i = par[i]
    run.reverse()
    found = set(run)
    n = kind.count("decides")
    share = len(found) / n if n else 0.0
    out = {"share": round(share, 3), "deciding": n, "found": len(found), "last": None, "at": {i: where[i][0] for i in run},
           "end": run[-1] if run else None}
    # through to the last message: whatever follows the last one found must be a repetition known here, or a `system` message
    whole = bool(run) and not any(k in ("decides", "foreign") for k in kind[run[-1] + 1:])
    tail = [i for i, k in enumerate(kind) if k == "decides"][-OWN_END:]
    whole = whole and 2 * sum(1 for i in tail if i in found) >= len(tail)
    if whole:
        last = max(where[run[-1]][0])
        for i in range(run[-1] + 1, len(items)):              # "ok", said again: the first one after the page before it
            nxt = next((p for p in (pages.after(h, last) for h in items[i][0]) if p), None) if kind[i] == "again" else None
            if nxt:
                last = max(nxt)
                out["at"][i] = nxt
        out["last"] = last
    if not n:
        out["verdict"] = "undecided"
    elif whole and share >= OWN_SHARE and (n >= OWN_MIN_ANCHORS or len(found) == n):
        out["verdict"] = "own"
    elif share <= OTHER_SHARE and n >= OWN_MIN_ANCHORS:
        out["verdict"] = "other"                                    # none of it is here
    elif share >= OWN_SHARE and any((items[i][2] or items[i][3]) and i not in where for i in range(run[-1] + 1, len(items))):
        out["verdict"] = "other"                                    # its beginning is here, its end is calls this mind never made: a fork
    else:
        out["verdict"] = "undecided"
    return out


def choose_active(chains, pending=()):
    """The index of the stored chain whose prefix stands in this mind's window, or None. Ferry's own rule (find_match): of the
    chains that run through the history as it is now, the one that ends furthest. (Each holds only the turns ITS curation
    took out, so the longest is an old one.) `pending`: chains whose curation has not reached the mind: planned just now, or never
    took effect. What they took out is still in its window."""
    live = [(c["last"], i) for i, c in enumerate(chains) if c["verdict"] == "own" and c["live"]]
    return max((x for x in live if x[1] not in pending), default=(None, None))[1]


class OwnView:
    """What of Ferry's data is this mind's own: the stored chains, the archive lines, the curation rows. get() -> a dict,
    cached on every file it was read from. ONE place: every tab's notes, cut, totals, ebbs and counts come from here."""

    def __init__(self, tev, asrc, msrc, wsrc, pk):
        self.tev, self.asrc, self.msrc, self.wsrc, self.pk = tev, asrc, msrc, wsrc, pk
        self.lock = threading.Lock()
        self.pages = OwnPages(tev)
        self._ckey = self._content = None
        self._key = self._val = None

    def get(self):
        with self.tev.view_lock:            # derive() mutates the light records when the file changes
            with self.lock:
                st, d = self.tev.derive()
                chains = self.asrc.chains()
                files = self.asrc.files()
                mod = self.pk.get() if self.pk is not None else {"state": "not_configured", "reason": "no page-key module"}
                m = self.msrc.load()
                rd = witness_readings_m(self.wsrc)
                mkey = (m.get("state"), m.get("mtime"), m.get("bytes"))
                ckey = (st.get("state"), st.get("key"), self.tev._dkey, chains.get("key"), files.get("key"), mkey, mod.get("state"),
                        tuple(id(f) for _, f in mod.get("fns") or ()))
                if ckey != self._ckey:
                    self._content, self._ckey = self._read(st, d, chains, files, mod, m), ckey
                key = (ckey, None if rd is None else (len(rd), rd[-1][0] if rd else None))
                if key != self._key:
                    C = self._content
                    T = curation_table(m, rd, self.wsrc.boundaries() if rd is not None else (), C)
                    pending = {r["chain"] for r in T["rows"] if r["owner"] == "own" and r["status"] != "landed" and r["chain"] is not None}
                    act = choose_active(C["chains"], pending)
                    self._val, self._key = dict(C, lines=settle_lines(C["lines"], T["rows"]), curations=T, active=act, cut=None if act is None else C["chains"][act]["last"]), key
                return self._val

    def _read(self, st, d, chains, files, mod, m):
        out = {"state": "ok", "why": None, "chains": [], "lines": {}, "stored": len(chains.get("entries") or ()), "runs": {}, "made": {}}
        entries = chains.get("entries") or ()
        if not entries and not files["files"]:
            return dict(out, state="none")
        if d is None:
            return dict(out, state="could-not-tell", why="the transcript is " + str(st.get("state")))
        if mod.get("state") != "ok" or not mod.get("fns"):
            return dict(out, state="could-not-tell", why="Ferry's page keys could not be computed (%s)" % (mod.get("reason") or "no page-key module"))
        err = self.pages.update(mod["fns"])
        if err:
            return dict(out, state="could-not-tell", why="the transcript's page keys could not be computed (%s)" % err)
        know, runs, ends = {}, {}, {}
        for i, hashes in enumerate(entries):
            if hashes:
                ends.setdefault((hashes[-1], len(hashes)), []).append(i)
        ptrs = [pointer_range(r.get("note")) for r in m.get("rows") or () if r.get("event") == "archive_write"]
        for f in files["files"]:
            if "lines" not in f:
                continue
            hs = self.asrc.line_hashes(f["name"], mod["fns"])
            if hs is None or len(hs) != len(f["lines"]):
                out["lines"][f["name"]] = {ln["line"]: "undecided" for ln in f["lines"]}
                continue
            items = [(tuple(h), ln["role"], ln["tids"], ln["res_ids"]) for h, ln in zip(hs, f["lines"])]
            for it in items:
                for h in it[0]:
                    know.setdefault(h, it)
            out["lines"][f["name"]] = self._lines(f, items, [p for p in ptrs if p and p[0] == f["name"]], runs)
            for (name, a, b) in runs:               # which stored chain wrote these lines: it ends on their last page
                if name == f["name"]:
                    i = next((ends[(h, b - a + 1)][-1] for h in items[b - 1][0] if (h, b - a + 1) in ends), None)
                    if i is not None:
                        out["made"][(name, a, b)] = i
        out["runs"] = runs
        on = {r["seq"] for r in d["chain"]}
        first = d["boundary"]["seq"] if d.get("boundary") else 0
        for hashes in entries:
            v = judge_chain([know.get(h) or ((h,), None, (), ()) for h in hashes], self.pages)
            at = v.pop("at")
            here = sum(1 for q in at.values() if max(q) > first and not on.isdisjoint(q))
            v.update(n=len(hashes), live=v["verdict"] == "own" and bool(at) and here >= 0.9 * len(at)
                     and not on.isdisjoint(at[max(at)]))
            out["chains"].append(v)
        if entries and not any(c["verdict"] == "own" for c in out["chains"]):
            out.update(state="could-not-tell", why="none of the %d chains Ferry stores runs through this conversation" % len(entries))
        return out

    def _lines(self, f, items, ptrs, runs):
        """{line: own | other | undecided}: each batch Ferry wrote in one go (its ledger, else the archive_write rows) is one
        conversation's; a line no batch names stands for itself: found by its own page or call, or undecided."""
        n, out = len(items), {}
        spans = [(b.get("first"), b.get("last")) for b in f.get("batches") or ()] + [(a, b) for _, a, b in ptrs]
        for a, b in spans:
            if not (isinstance(a, int) and isinstance(b, int) and 1 <= a <= b <= n) or (f["name"], a, b) in runs:
                continue
            v = judge_chain(items[a - 1:b], self.pages)
            runs[(f["name"], a, b)] = v["verdict"]
            for q in range(a, b + 1):
                k = v["verdict"]
                if k == "own" and v["end"] is not None and q - a > v["end"] and (q - a) not in v["at"]:
                    k = "undecided"                 # after the last message found: nothing says whose it is
                # two spans over one line that disagree: undecided
                out[q] = k if out.get(q, k) == k else "undecided"
        for q in range(1, n + 1):
            if q not in out:
                v = judge_chain(items[q - 1:q], self.pages)
                out[q] = "own" if v["verdict"] == "own" else "undecided"
        return out


_PTR_RANGE = re.compile(r"(archive_\d{8}\.jsonl)#L(\d+)(?:-L(\d+))?")


def pointer_range(note):
    m = _PTR_RANGE.search(note or "")
    return None if not m else (m.group(1), int(m.group(2)), int(m.group(3) or m.group(2)))


_AGENT_STREAM = re.compile(r"agent:[^:\s]+:(?:main|side)")


def stream_owner(s):
    """Whose a curation row is by its own stream label (Ferry writes it since 2026-12-28), matched WHOLE: `main` and `side` are
    the mind's own (`side`: a call without the tools set it off), `agent:<id>:main` and `agent:<id>:side` a helper's: "main" is
    inside that one too, so never a search or a prefix. -> own | helper | None (blank, an older row; or a form not known here)."""
    return "own" if s in ("main", "side") else "helper" if s and _AGENT_STREAM.fullmatch(s) else None


def curation_table(m, readings, comps=(), content=None):
    """THE table of Ferry's curation rows, and the one count of them: {rows, counts, shrinks}. Each row has
      owner   own | helper | unclear. In order: the row's own stream label (stream_owner); then, for an older row without one:
              a request of the main loop with exactly its size near it (Ferry's `main` rows, or the transcript's readings) =
              own; the same of an agent's row = a helper's; the archive lines it wrote, or its stored chain, are this
              conversation's = own; it is the ONLY row that can explain a drop of the main chain = own. Otherwise unclear:
              never a guess. (A request row under `side` says nothing: it is a title call, a helper's, or the mind's own loop.)
      status  (own rows) landed: a later request of the main loop carries it (`injected`, and clearly smaller) or the
              main chain shrank by it; never_landed: the next main request did not carry it, or something else came first (a later
              curation, a /compact); waiting: just now, nothing has been sent since.
    Every row is in exactly one group: landed + never_landed + waiting + helpers + unclear = rows."""
    rows = _curation_rows(m)
    mstate = m.get("state")
    reqs, by_ctx, flags = [], {}, False
    for r in (m.get("rows") or ()) if mstate == "ok" else ():
        if r.get("event") != "request":
            continue
        t, ctx, s = parse_ts(r.get("ts_iso")), to_int(r.get("context_tokens")), request_stream(r)
        if t is None or ctx is None:
            continue
        inj = "injected" in note_flags(r.get("note"))
        flags = flags or inj
        by_ctx.setdefault(ctx, []).append((t, s))
        if s == "main" or (s is None and "interleaved" not in (r.get("note") or "")):
            reqs.append((t, ctx, s, inj, (r.get("session") or "").strip()))
    reqs.sort(key=lambda x: x[0])
    rt = [x[0] for x in reqs]
    W = WITNESS_COMPARE_WINDOW_S
    if readings is None:
        rd = [(t, c, mdl) for t, c, _, mdl in ferry_chain(m)[0] if c is not None] if mstate == "ok" else []
    else:
        rd = readings
    rd = sorted(rd, key=lambda x: x[0])
    read_at = {}
    for x in rd if readings is not None else ():
        read_at.setdefault(x[1], []).append(x[0])
    C = content or {}
    by_turns = {}
    for i, c in enumerate(C.get("chains") or ()):
        by_turns.setdefault(c["n"], []).append(i)
    turns = {}
    for c in rows:
        turns[c["turns"]] = turns.get(c["turns"], 0) + 1
    for c in rows:
        # which stored chain this row made: the one that ends on the last line it wrote; when it wrote none, the only one with
        # as many turns as it took out (never a guess between two)
        ptr = c["pointer"]
        cands = by_turns.get(c["turns"], ()) if c["turns"] and not ptr else ()
        c["chain"] = (C.get("made") or {}).get(ptr) if ptr else cands[0] if len(cands) == 1 and turns[c["turns"]] == 1 else None
        same = [s for t, s in by_ctx.get(c["trigger_ctx"], ()) if abs(t - c["t"]) <= W]
        read = any(abs(t - c["t"]) <= W for t in read_at.get(c["trigger_ctx"], ()))
        lines = [(C.get("lines") or {}).get(ptr[0], {}).get(q) for q in range(ptr[1], ptr[2] + 1)] if ptr else []
        mine = bool(lines) and lines.count("own") * 2 > len(lines) and "other" not in lines
        mine = mine or (c["chain"] is not None and C["chains"][c["chain"]]["verdict"] == "own")
        said = stream_owner(c["stream"])
        c["owner"], c["owner_by"] = (
            (said, "stream") if said else
            ("own", "a main request of its size") if "main" in same else              # a list: whole labels
            ("own", "the transcript's reading of its size") if read else
            ("helper", "an agent's request of its size") if any(stream_owner(x) == "helper" for x in same) else
            ("own", "its archive lines or stored chain") if mine else
            ("unclear", None))

    def veto(t, ctx):
        """Ferry says the request behind this reading did NOT carry its prefix: the drop is not a curation's landing."""
        if not flags:
            return False                    # this Ferry never writes the flag: its absence says nothing
        k = bisect.bisect_left(rt, t - W)
        near = [x for x in reqs[k:bisect.bisect_right(rt, t + W)] if x[2] == "main" and x[1] == ctx]
        return bool(near) and not any(x[3] for x in near)

    own = [c for c in rows if c["owner"] == "own"]
    known = classify_shrinks(rd, own, comps, mstate, veto)
    maybe = [c for c in rows if c["owner"] == "unclear"]
    if maybe:
        taken = {sh["t"] for sh in known if sh["kind"] == "ferry"}
        before = float("-inf")
        for sh in classify_shrinks(rd, own + maybe, comps, mstate, veto):
            c = next((c for c in maybe if c["t"] == sh["curation_ts"]), None) if sh["kind"] == "ferry" else None
            if c is not None and sh["t"] not in taken and sum(1 for x in maybe if before < x["t"] <= sh["t"]) == 1:
                c["owner"], c["owner_by"] = "own", "the main chain shrank after it"
            before = sh["t"]
        own = [c for c in rows if c["owner"] == "own"]
        known = classify_shrinks(rd, own, comps, mstate, veto)
    felt = {sh["curation_ts"]: sh for sh in known if sh["kind"] == "ferry"}
    for i, c in enumerate(own):
        nxt = own[i + 1]["t"] if i + 1 < len(own) else float("inf")
        c["landing"] = None
        if c["t"] in felt:
            sh = felt[c["t"]]
            c["landing"] = {"t": sh["t"], "ctx": sh["to"], "by": "the main chain shrank"}
        else:
            # smaller than what was sent before it: after a 400 the row's own size is an estimate of a request nobody took
            k = bisect.bisect_right(rt, c["t"])
            top = min((x for x in (c["trigger_ctx"], reqs[k - 1][1] if k else None) if x is not None), default=None)
            for t, ctx, _s, inj, sess in reqs[bisect.bisect_right(rt, c["t"]):]:
                if t >= nxt:
                    break
                if inj and top is not None and top - ctx > SHRINK_MIN_TOKENS and not (sess and c["session"] and sess != c["session"]):
                    c["landing"] = {"t": t, "ctx": ctx, "by": "the next request with Ferry's prefix is smaller"}
                    break
        # the next main request of this conversation decides (a Ferry that writes `injected`, a row under `main`): it carries
        # the new prefix, or this curation never took effect. Should a later one carry it after all, it has landed
        came = flags and any(x[2] == "main" and x[0] < nxt and not (x[4] and c["session"] and x[4] != c["session"])
                             for x in reqs[bisect.bisect_right(rt, c["t"]):])
        passed = came or nxt < float("inf") or any(sh["t"] > c["t"] for sh in known) or any(t > c["t"] for t in comps)
        c["status"] = "landed" if c["landing"] else "never_landed" if passed else "waiting"
    # what a person reads: the mind's own landed ones, 1, 2, 3 ... (`cycle` counts every conversation's: Ferry's logs use it)
    for k, c in enumerate((c for c in own if c["status"] == "landed"), 1):
        c["n"] = k
    n = lambda f: sum(1 for c in rows if f(c))
    last = next((c for c in reversed(own) if c["status"] != "never_landed"), None)
    counts = {"state": mstate, "rows": len(rows), "own": len(own), "landed": n(lambda c: c.get("status") == "landed"),
              "never_landed": n(lambda c: c.get("status") == "never_landed"), "waiting": n(lambda c: c.get("status") == "waiting"),
              "helpers": n(lambda c: c["owner"] == "helper"), "unclear": n(lambda c: c["owner"] == "unclear"),
              "last_landed_t": max((c["t"] for c in own if c["status"] == "landed"), default=None),
              "last": None if last is None else {"t": last["t"], "n": last.get("n"), "cycle": last["cycle"], "status": last["status"]}}
    return {"rows": rows, "counts": counts, "shrinks": known}


def settle_lines(lines, rows):
    """The archive lines once the curation rows are known: what a helper's curation wrote is a helper's, however little its
    words say; what the mind's own main loop wrote and this transcript does not hold is from another conversation of ITS own
    (`elsewhere`: an earlier session). Neither is served: only `own` is."""
    out = {f: dict(w) for f, w in lines.items()}
    for c in rows:
        ptr = c["pointer"]
        if not ptr or ptr[0] not in out or c["owner"] == "unclear":
            continue
        w = out[ptr[0]]
        for q in range(ptr[1], ptr[2] + 1):
            if c["owner"] == "helper" and w.get(q) == "undecided":
                w[q] = "other"
            elif c["owner"] == "own" and w.get(q) == "other" and c["owner_by"] in ("stream", "a main request of its size"):
                w[q] = "elsewhere"
    return out


def own_view(src):
    """The OwnView main() ties to every source, or None (a source used on its own: a test, a tool)."""
    v = getattr(src, "own", None)
    return v.get() if v is not None else None


def curations_of(msrc, wsrc=None):
    v = own_view(msrc)
    if v is not None:
        return v["curations"]
    rd = witness_readings_m(wsrc)
    return curation_table(msrc.load(), rd, wsrc.boundaries() if rd is not None else ())


# ---------------------------------------------------------------- builders

def _curation_rows(m):
    """Every Ferry curation row, whoever's it is, with the target in force at it (from the last proxy_start before it) and
    where it wrote (the archive_write row of its cycle)."""
    if m.get("state") != "ok":
        return []
    target = trigger = None
    out, by_cycle = [], {}
    for r in m["rows"]:
        ev = r.get("event")
        if ev == "proxy_start":
            p = parse_params(r.get("note"))
            target, trigger = to_int(p.get("target")), to_int(p.get("trigger"))
        elif ev == "archive_write":
            c = by_cycle.get(to_int(r.get("cycle")))
            if c is not None and c["pointer"] is None:
                c["pointer"] = pointer_range(r.get("note"))
                c["stream"] = c["stream"] or request_stream(r)
                c["session"] = c["session"] or (r.get("session") or "").strip() or None
        elif ev == "curation":
            t = parse_ts(r.get("ts_iso"))
            if t is None:
                continue
            c = {"cycle": to_int(r.get("cycle")), "t": t, "seq": to_int(r.get("seq")),
                 "trigger_ctx": to_int(r.get("context_tokens")),
                 "evicted_estimate": to_int(r.get("tokens_evicted")),
                 "target": target, "trigger": trigger,
                 "turns": to_int((_TURNS.search(r.get("note") or "") or (None, None))[1]),
                 "stream": request_stream(r), "session": (r.get("session") or "").strip() or None, "pointer": None}
            out.append(c)
            by_cycle[c["cycle"]] = c
    out.sort(key=lambda c: c["t"])
    return out


_TURNS = re.compile(r"\bturns=(\d+)")
CURATION_FIELDS = ("n", "cycle", "t", "seq", "trigger_ctx", "evicted_estimate", "target", "trigger", "status", "landing", "owner_by")


def own_curations(table):
    """The rows a tab may draw on this mind's tide: its own, as numbers only."""
    return [{k: c.get(k) for k in CURATION_FIELDS} for c in table["rows"] if c["owner"] == "own"]


def curation_relief(curs, readings, shrinks=None):
    """Time-to-relief per curation, on the MAIN CHAIN (the transcript's own
    main-loop usage, non-sidechain, one per requestId), never Ferry's
    'interleaved' label.
    v0.6.2: "felt it" = the FIRST main-chain shrink that classify_shrinks attributes to this curation (the
    same table /witness serves and /events draws). Where it LANDED against the target is its own number
    (landed_vs_target: + above, - under), so a curation that lands above target is still felt.
    shrinks: that table; None = classify `readings` here (no compaction boundaries known)."""
    if shrinks is None:
        shrinks = classify_shrinks([(r["ts"], r["ctx"], r["model"]) for r in readings if r["ts"] is not None],
                                   curs)
    out = []
    rds = [rd for rd in readings if rd["ts"] is not None and rd["ctx"] is not None]
    for i, c in enumerate(curs):
        nxt_t = curs[i + 1]["t"] if i + 1 < len(curs) else None
        felt = next((sh for sh in shrinks if sh["kind"] == "ferry" and sh["curation_ts"] == c["t"]), None)
        before = None
        relief = None
        peak = None
        last_before_relief = None
        for rd in rds:
            if rd["ts"] <= c["t"]:
                before = rd
                continue
            if felt is not None and abs(rd["ts"] - felt["t"]) < 1e-6:
                relief = rd
                break
            last_before_relief = rd
            if peak is None or rd["ctx"] > peak["ctx"]:
                peak = rd
        if felt is not None and relief is None:      # the shrink's reading is outside these readings
            relief = {"ts": felt["t"], "ctx": felt["to"], "first": None, "model": None}
        if felt is None and c.get("landing"):         # before this transcript: only Ferry's own rows saw it land
            relief = {"ts": c["landing"]["t"], "ctx": c["landing"]["ctx"], "first": None, "model": None}
        def pt(rd):
            return None if rd is None else {"t": rd["ts"], "ctx": rd["ctx"], "seq": rd["first"],
                                            "model": rd["model"]}
        vs = None if (relief is None or c["target"] is None) else relief["ctx"] - c["target"]
        o = dict(c)
        o.update({
            "basis": "main chain = transcript main-loop usage (non-sidechain, one per requestId)",
            "felt_rule": "the first main-chain shrink attributed to this curation (classify_shrinks)",
            "main_before": pt(before),
            "peak_while_waiting": pt(peak),
            "last_main_before_relief": pt(last_before_relief),
            "relief": pt(relief),
            "time_to_relief_s": None if relief is None else round(relief["ts"] - c["t"], 1),
            "growth_while_waiting": (None if (peak is None or before is None)
                                     else peak["ctx"] - before["ctx"]),
            "landed": None if relief is None else relief["ctx"],
            "landed_vs_target": vs,
            "undershoot": None if vs is None else -vs,
            "relief_after_next_curation": (relief is not None and nxt_t is not None and relief["ts"] > nxt_t),
            "planned_landing": None,
            "planned_landing_requires": "F2 (a planned-landing column in metrics.csv)",
        })
        if relief is None:
            o["relief_state"] = ("never took effect: something else came first" if c.get("status") == "never_landed" else
                                 "pending: no main-chain shrink attributed to this curation yet")
        out.append(o)
    return out


def _r1(x):
    return None if x is None else round(x, 1)


def build_events_core(tev, msrc):
    """Shared by /events, /window, /voice: events list incl. synthetic ferry events."""
    with tev.view_lock:      # derive() mutates the light records when the file changes
        return _build_events_core(tev, msrc)


def _build_events_core(tev, msrc):
    st, d = tev.derive()
    if d is None:
        return st, None
    cur = curations_of(msrc, getattr(tev, "witness", None))
    curs = own_curations(cur)              # a helper's curation is no ebb on this mind's tide
    mstate = msrc.load().get("state")      # O9: no metrics.csv = we could not look, not "no curation"
    events = []
    ferry_n = 0
    by_iv = {}
    for iv in d["intervals"]:
        by_iv[iv["k"]] = iv
    # group chain records by interval again in order; insert a ferry event at the end of a shrink interval
    readings = d["readings"]
    firsts = [c["first"] for c in readings]
    cur_k = None
    # v0.6.2: the ONE shrink classifier. The table is /witness's own (the same transcript, every main-loop
    # reading, compaction boundaries known); only without a usable witness source is it built from this
    # chain's readings -- by the same function.
    table = shrink_table(getattr(tev, "witness", None), msrc)
    if table is None:
        table = classify_shrinks([(c["ts"], c["ctx"], c["model"]) for c in readings if c["ts"] is not None],
                                 curs, (), mstate)

    def flush_shrink(iv):
        nonlocal ferry_n
        nxt = iv["next"]
        sh = next((x for x in table if nxt["ts"] is not None and abs(x["t"] - nxt["ts"]) < 1e-3), None)
        kind = sh["kind"] if sh else "dip"
        cyc = None
        if sh and sh["kind"] == "ferry":
            cyc = next((c for c in curs if c["t"] == sh["curation_ts"]), None)
        ferry_n += 1
        events.append({
            "seq": None, "id": "ferry-%d" % ferry_n, "synthetic": True,
            "ts": nxt["ts"], "type": "ferry-index" if cyc is not None else "other",
            "speaker": "ferry" if cyc is not None else "system",
            "chars": None, "tokens": None, "provenance": "measured: main-chain readings",
            "ctx_before": _r1(iv["end_run"]), "ctx_after": nxt["ctx"],
            "delta": _r1(nxt["ctx"] - iv["end_run"]) if iv["end_run"] is not None else None,
            "private": False, "cycle": None if cyc is None else cyc["cycle"], "curation_n": None if cyc is None else cyc["n"],
            "kind": kind, "curation_ts": None if cyc is None else cyc["t"],
            "label": sh["label"] if sh else "small drop (under the shrink rule)",
            "reading_seq": nxt["first"],
            "note": ("Ferry's curated prefix reached the main chain" if cyc is not None
                     else "a compaction boundary falls in this drop" if kind == "compaction"
                     else "unexplained drop: no Ferry curation row and no compaction boundary explain it"
                     if kind == "unexplained"
                     else "main-chain context shrank; Ferry's metrics.csv could not be read (%s), so the "
                          "cause is unknown" % mstate if kind == "unknown"
                     else "main-chain context dipped by less than the shrink rule; not classified"),
        })

    for r in d["chain"]:
        if r["rt"] == "attachment":
            continue
        k = bisect.bisect_right(firsts, r["seq"])
        if cur_k is not None and k != cur_k and by_iv.get(cur_k, {}).get("kind") == "shrink":
            flush_shrink(by_iv[cur_k])
        cur_k = k
        priv = r["private"]
        ev = {"seq": r["seq"], "ts": r["ts"],
              "type": "private" if priv else r["etype"],
              "speaker": None if priv else r["speaker"],
              "chars": None if priv else r["chars"],
              "tokens": _r1(r.get("tokens")), "provenance": r.get("prov"),
              "ctx_before": _r1(r.get("ctx_before")), "ctx_after": _r1(r.get("ctx_after")),
              "private": priv}
        if not priv:
            if r["rt"] == "assistant":
                ev["model"] = r.get("model")
            if r.get("tool") and r["rt"] == "user":
                ev["tool"] = r["tool"]
            if r.get("images"):
                ev["images"] = r["images"]
            if r["etype"] == "mind-thinking":
                ev["weight_basis"] = r.get("thinking_weight")
            if not r["wire"]:
                ev["wire"] = False
        if r["rt"] == "assistant" and r.get("rid"):
            c = d["calls"].get(r["rid"])
            if c and c["first"] == r["seq"] and c["ctx"] is not None and not c["synthetic"]:
                ev["reading"] = c["ctx"]      # exact main-chain reading taken as this call started
        events.append(ev)
    if cur_k is not None and by_iv.get(cur_k, {}).get("kind") == "shrink":
        flush_shrink(by_iv[cur_k])
    for i, e in enumerate(events):
        e["i"] = i
    for i, e in enumerate(events):
        nxt = events[i + 1]["ts"] if i + 1 < len(events) else None
        e["dur_s"] = None if (nxt is None or e["ts"] is None) else round(nxt - e["ts"], 1)
        prv = events[i - 1]["ts"] if i > 0 else None
        e["gap_before_s"] = None if (prv is None or e["ts"] is None) else round(e["ts"] - prv, 1)
    # D-01, size only: a private event carries no time of its own (start, duration, gap, the exact
    # reading taken at it), and its neighbours do not carry the fields that would give its time away
    # (the previous event's duration ends at it; the next event's gap starts at it). Its place in the
    # sequence and its context before/after remain: they are how its SIZE is drawn, and they follow
    # from its neighbours' sizes anyway.
    for i, e in enumerate(events):
        if not e["private"]:
            continue
        e["ts"] = None
        e["dur_s"] = None
        e["gap_before_s"] = None
        e.pop("reading", None)
        if i > 0:
            events[i - 1]["dur_s"] = None
        if i + 1 < len(events):
            events[i + 1]["gap_before_s"] = None
    return st, {"d": d, "events": events, "curations": curs, "shrinks": table, "curation_counts": cur["counts"]}


def _base3():
    return {"schema": SCHEMA3, "server_version": SERVER_VERSION, "generated_at": time.time()}


def build_events(tev, msrc, after_i=None, fields=None):
    out = _base3()
    st, core = build_events_core(tev, msrc)
    out["source"] = {k: v for k, v in st.items() if k != "key"}
    out["metrics_state"] = msrc.load().get("state")   # curations come from metrics.csv: not "ok" = could not look
    out["privacy"] = tev.rules.describe()
    out["ferry_marks"] = tev.ferry_status()
    if core is None:
        out.update({"events": [], "counts": {}, "curations": []})
        return out
    d, events = core["d"], core["events"]
    b = d["boundary"]
    by_type, by_prov = {}, {}
    for e in events:
        by_type[e["type"]] = by_type.get(e["type"], 0) + 1
        by_prov[e["provenance"]] = by_prov.get(e["provenance"], 0) + 1
    ivk = {}
    for iv in d["intervals"]:
        ivk[iv["kind"]] = ivk.get(iv["kind"], 0) + 1
    att = [r for r in d["chain"] if r["rt"] == "attachment"]
    readings = d["readings"]
    model_changes = []
    for a, c in zip(readings, readings[1:]):
        if a["model"] != c["model"]:
            model_changes.append({"t": c["ts"], "seq": c["first"], "from": a["model"], "to": c["model"]})
    out.update({
        "boundary": None if b is None else {"seq": b["seq"], "ts": b["ts"]},
        "leaf": None if d["leaf"] is None else {"seq": d["leaf"]["seq"], "ts": d["leaf"]["ts"]},
        "last_prompt_leaf_on_chain": d["last_prompt_leaf_on_chain"],
        "definitions": {
            "event": "one conversation record (user/assistant/system) on the live leaf chain since the last "
                     "compact_boundary; attachments, side branches and sidechains excluded",
            "main_chain": "non-sidechain assistant records on that chain, one reading per requestId: "
                          "input + cache_creation + cache_read tokens (never Ferry's 'interleaved' label)",
            "tokens": "weigh the truck: the measured delta between consecutive main-chain readings is "
                      "shared over the records between them by character count (attachments take their "
                      "share too, so events never absorb harness injections). measured-share = total exact, "
                      "split estimated. estimate:2.7 = chars/2.7 when no same-model, non-shrinking pair "
                      "of readings brackets the record",
            "seq": "1-based line number in the transcript jsonl; null on synthetic ferry events",
            "i": "ordinal on the event axis (use this for the x-axis)",
            "dur_s": "seconds until the next event starts (null on the last)",
            "gap_before_s": "seconds since the previous event started (null on the first); a gap over "
                            "gap_seam_s is drawn as a seam",
            "gap_seam_s": GAP_SEAM_S,
        },
        "counts": {
            "events": len(events),
            "events_synthetic": sum(1 for e in events if e["seq"] is None),
            "by_type": by_type, "by_provenance": by_prov,
            "private": sum(1 for e in events if e["private"]),
            "attachments_weighed_not_listed": len(att),
            "attachment_tokens": _r1(sum(r.get("tokens", 0) for r in att)),
            "readings": len(readings),
            "intervals_by_kind": ivk,
            "unattributed_tokens": _r1(sum(iv["unattributed"] for iv in d["intervals"])),
            "chain_records": len(d["chain"]),
            "transcript": d["counts"],
        },
        "latest_reading": (None if not readings else
                           {"t": readings[-1]["ts"], "ctx": readings[-1]["ctx"],
                            "seq": readings[-1]["first"], "model": readings[-1]["model"]}),
        "model_changes": model_changes,
        "curations": curation_relief(core["curations"], readings, shrinks=core["shrinks"]),
        "curation_counts": core["curation_counts"],
    })
    if after_i is not None:
        events = [e for e in events if e["i"] > after_i]
    if fields:
        keep = set(fields) | {"i"}
        events = [{k: v for k, v in e.items() if k in keep} for e in events]
        out["fields"] = sorted(keep)
    out["events"] = events
    return out


def render_event(tev, seq):
    """Content of one event, re-read from disk. Never for private events."""
    out = _base3()
    st, d = tev.derive()
    if d is None:
        out.update({"error": "transcript " + st.get("state", "unavailable")})
        return 404, out
    r = next((x for x in d["chain"] if x["seq"] == seq and x["rt"] != "attachment"), None)
    if r is None:
        out["error"] = "no event at that seq on the live chain since the boundary"
        return 404, out
    out.update({"seq": seq, "ts": None if r["private"] else r["ts"], "private": r["private"],
                "type": "private" if r["private"] else r["etype"],
                "tokens": _r1(r.get("tokens")), "provenance": r.get("prov")})
    if r["private"]:
        out.update({"content": None, "note": ("private: Ferry's private marks could not be read, so every event is "
                                              "withheld; size only" if tev.ferry_closed() else
                                              "private: Ferry holds this page private; size only" if r.get("fprivate") else
                                              "private (D-01): content is never served; size only")})
        return 200, out
    # P5: how the mind marks THIS event private. The server is read-only: it never writes the file.
    out["mark_private"] = {
        "file": "~/preferences.json",
        "line": '"observatory": {"private_events": [%d]}' % seq,
        "note": "add this seq to the observatory block of the mind's own ~/preferences.json (merge into an existing "
                "private_events list); the page re-reads the file and withholds the event everywhere, including "
                "its result. This server never writes the file.",
    }
    raw = tev.read_line(r["off"], r["ln"])
    o = json.loads(raw)
    parts = []          # [{kind, text, truncated, chars}]

    def add(kind, text, limit):
        text = text or ""
        cut = len(text) > limit
        parts.append({"kind": kind, "text": text[:limit], "chars": len(text), "truncated": cut,
                      "note": ("truncated at %d of %d chars" % (limit, len(text))) if cut else None})

    try:
        if r["rt"] == "assistant":
            for b in (o.get("message") or {}).get("content") or []:
                if not isinstance(b, dict):
                    continue
                bt = b.get("type")
                if bt == "text":
                    add("text", b.get("text"), TRUNC_TEXT)
                elif bt == "thinking":
                    parts.append({"kind": "thinking", "text": None, "chars": 0, "truncated": False,
                                  "note": "thinking is not recoverable from the transcript (signature only)"})
                elif bt == "tool_use":
                    out["tool"] = b.get("name")
                    add("tool_input", json.dumps(b.get("input", {}), ensure_ascii=False, indent=1), TRUNC_TOOL)
        elif r["rt"] == "user":
            ct = (o.get("message") or {}).get("content")
            if isinstance(ct, str):
                add("text", ct, TRUNC_TEXT)
            elif isinstance(ct, list):
                for b in ct:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "tool_result":
                        c = b.get("content")
                        if isinstance(c, list):
                            txt = "\n".join(x.get("text", "") if x.get("type") == "text"
                                            else "[%s]" % x.get("type") for x in c if isinstance(x, dict))
                        else:
                            txt = c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
                        add("tool_result", txt, TRUNC_TOOL)
                        if b.get("is_error"):
                            parts[-1]["is_error"] = True
                    elif b.get("type") == "text":
                        add("text", b.get("text"), TRUNC_TEXT)
                    elif b.get("type") == "image":
                        parts.append({"kind": "image", "text": None, "chars": 0, "truncated": False,
                                      "note": "image (not served)"})
            if r.get("tool"):
                out["tool"] = r["tool"]
        elif r["rt"] == "system":
            add("text", o.get("content") if isinstance(o.get("content"), str) else "", TRUNC_TEXT)
            out["subtype"] = r.get("sub")
    finally:
        del o
    out["parts"] = parts
    return 200, out


def archive_cut(d, arch):
    """(the last transcript line Ferry has taken out of this mind's window, how it is known). own-chain: the line of the last
    message of ITS active chain, plain text included. tool-ids, only when no own chain can be told: the newest line whose
    tool id is in the archive (it misses plain text after the last call); lines known to be another's do not count."""
    v = arch.get("own") or {}
    if v.get("cut") is not None:
        return v["cut"], "own-chain"
    if any(c["verdict"] == "own" for c in v.get("chains") or ()):
        return None, None                       # its chains are from before the last /compact, or not in effect: nothing is cut
    ids, cut = archive_tool_ids(arch), None
    for r in d["chain"]:
        if any(t in ids for t in r.get("tids", ())):
            cut = r["seq"] if cut is None else max(cut, r["seq"])
    return cut, None if cut is None else "tool-ids"


def archive_tool_ids(arch):
    """The tool ids in the archive, without the lines known to be another conversation's."""
    lines = (arch.get("own") or {}).get("lines") or {}
    return {t for f in arch.get("files", []) for ln in f.get("lines", ())
            if lines.get(f["name"], {}).get(ln["line"]) not in ("other", "elsewhere") for t in [*ln["tids"], *ln["res_ids"]]}


def ownership(arch):
    """What a tab may say about whose Ferry's data is: states and counts, never a word. `active` counts from 1, as Ferry's list."""
    v = arch.get("own") or {}
    ch = v.get("chains") or []
    act = v.get("active")
    n = lambda k: sum(1 for c in ch if c["verdict"] == k)
    return {"state": v.get("state"), "why": v.get("why"), "chains": v.get("stored"), "own": n("own"), "others": n("other"), "undecided": n("undecided"),
            "active": None if act is None else act + 1, "active_turns": None if act is None else ch[act]["n"],
            "active_share": None if act is None else ch[act]["share"],
            "notes_of": None if arch.get("shown") is None else arch["shown"] + 1, "notes_in_window": act is not None,
            "rule": "a chain is this mind's own when at least %d%% of the messages that can decide are in its transcript, in order, "
                    "through to the last one; the active one ends furthest" % round(100 * OWN_SHARE),
            "message": "could not tell which of Ferry's curations is %s" if v.get("state") == "could-not-tell" else None}


def compose_window(core, arch):
    """The current window as layers whose sizes add up to the latest main-chain reading.

    Anchor: the first main-chain reading after Ferry's injection reached her (else the first reading
    after the compaction boundary). Below the anchor, everything she carries was weighed ONCE, by
    that reading: the frame (system prompt + tools, estimated once from the first reading after the
    boundary), Ferry's index (chars/2.7) and the records kept across the curation. The kept records
    were weighed before the curation, when the request still held everything, and Ferry's rewrite
    changed what they cost (v0.3.1 stacked their old sizes and over-counted by ~100k). So their old
    sizes only SPLIT what the anchor reading leaves after the frame and the index: total measured,
    split estimated, provenance 'estimate:share-of-anchor'. Above the anchor every size is the
    measured-share of the readings, as everywhere else. Numbers only; no content."""
    d, events = core["d"], core["events"]
    cut, cut_from = archive_cut(d, arch)
    ferry_evs = [e for e in events if e.get("synthetic") and e["type"] == "ferry-index"]
    reached = bool(ferry_evs)
    start_seq = cut if (reached and cut is not None) else None
    readings = d["readings"]
    latest = readings[-1] if readings else None
    pre = arch.get("prefix", {})
    mine = (arch.get("own") or {}).get("active") is not None           # only its own index stands in its window
    idx_tokens = (pre["prefix_chars"] / CHARS_PER_TOKEN) if (reached and mine and pre.get("state") == "ok") else None
    inj_seq = ferry_evs[-1]["reading_seq"] if ferry_evs else None
    # the frame: first reading after the boundary minus every record before it (chars/2.7)
    r0 = readings[0] if readings else None
    frame = None
    if r0 is not None:
        before = sum(r.get("tokens", 0) or 0 for r in d["chain"] if r["seq"] < r0["first"])
        frame = max(0.0, r0["ctx"] - before)
    anchor = None
    if start_seq is not None and inj_seq is not None:
        anchor = next((c for c in readings if c["first"] == inj_seq), None)
    in_win = lambda seq: start_seq is None or seq > start_seq
    carried = lambda seq: anchor is not None and seq < anchor["first"]
    # the carried block: what the anchor reading holds besides the frame and the index
    orig = sum(r.get("tokens", 0) or 0 for r in d["chain"] if in_win(r["seq"]) and carried(r["seq"]))
    factor, budget = None, None
    if anchor is not None:
        budget = anchor["ctx"] - (frame or 0) - (idx_tokens or 0)
        if orig > 0 and budget > 0:
            factor = budget / orig
    think_orig = sum(r.get("tokens", 0) or 0 for r in d["chain"] if in_win(r["seq"]) and carried(r["seq"])
                     and r.get("etype") == "mind-thinking" and not r["private"])

    def wtok(r_or_e, seq):
        t = r_or_e.get("tokens")
        if t is None:
            return None
        return t * factor if (factor is not None and carried(seq)) else t

    layers = []
    if idx_tokens is not None:
        layers.append({"type": "ferry-index", "speaker": "ferry", "seq": None, "i": None,
                       "tokens": _r1(idx_tokens), "provenance": "estimate:2.7",
                       "private": False, "note": "carried by Ferry: the index of what was yeeted"})
    for e in events:
        if e.get("synthetic") or not in_win(e["seq"]):
            continue
        lay = {k: e.get(k) for k in ("i", "seq", "ts", "type", "speaker", "tokens",
                                     "provenance", "private", "chars", "dur_s")}
        if factor is not None and carried(e["seq"]):
            lay["tokens_before_curation"] = e["tokens"]
            lay["tokens"] = _r1(wtok(e, e["seq"]))
            lay["provenance"] = "estimate:share-of-anchor"
        if inj_seq is not None and e["type"] == "mind-thinking" and e["seq"] < inj_seq:
            lay["before_injection"] = True
        layers.append(lay)
    lim = latest["first"] if latest else None
    att_tok = att_tail = att_carried = 0.0
    for r in d["chain"]:
        if r["rt"] != "attachment" or not in_win(r["seq"]):
            continue
        t = wtok(r, r["seq"]) or 0
        if carried(r["seq"]):
            att_carried += t
        if lim is not None and r["seq"] >= lim:
            att_tail += t
        else:
            att_tok += t
    ev_in = sum(l["tokens"] or 0 for l in layers if l["type"] != "ferry-index"
                and (lim is None or l["seq"] < lim))
    ev_tail = sum(l["tokens"] or 0 for l in layers if l["type"] != "ferry-index"
                  and lim is not None and l["seq"] >= lim)
    counted = ev_in + att_tok + (idx_tokens or 0) + (frame or 0)
    tot = latest["ctx"] if latest else None
    return {
        "cut": cut, "cut_from": cut_from, "reached": reached, "start_seq": start_seq, "inj_seq": inj_seq,
        "latest": latest, "anchor": anchor, "factor": factor, "frame": frame, "idx": idx_tokens,
        "layers": layers, "ev_in": ev_in, "ev_tail": ev_tail, "att": att_tok, "att_tail": att_tail, "att_carried": att_carried,
        "counted": counted, "tot": tot, "orig": orig, "budget": budget, "think_orig": think_orig,
        "seq_tokens": {l["seq"]: l["tokens"] for l in layers if l.get("seq") is not None},
    }


def build_window(tev, msrc, asrc, cfg):
    out = _base3()
    st, core = build_events_core(tev, msrc)
    out["source"] = {k: v for k, v in st.items() if k != "key"}
    out["metrics_state"] = msrc.load().get("state")   # Ferry's injection is known only from metrics.csv
    out["ferry_marks"] = tev.ferry_status()
    if core is None:
        out.update({"layers": []})
        return out
    arch = asrc.load()
    W = compose_window(core, arch)
    layers, latest, tot, anchor = W["layers"], W["latest"], W["tot"], W["anchor"]
    by_type, by_speaker = {}, {}
    for l in layers:
        t = l["type"]
        sp = l["speaker"] or "private"
        for dct, key in ((by_type, t), (by_speaker, sp)):
            a = dct.setdefault(key, {"n": 0, "tokens": 0.0})
            a["n"] += 1
            a["tokens"] += l["tokens"] or 0
    for dct in (by_type, by_speaker):
        for a in dct.values():
            a["tokens"] = _r1(a["tokens"])
            a["share_of_latest_reading"] = None if not tot else round(a["tokens"] / tot, 4)
    sp = {}
    m = msrc.load()
    if m.get("state") == "ok":
        ps = [r for r in m["rows"] if r.get("event") == "proxy_start"]
        if ps:
            p = parse_params(ps[-1].get("note"))
            sp = {"trigger": to_int(p.get("trigger")), "target": to_int(p.get("target")),
                  "source": "last proxy_start note in metrics.csv"}
    rewrite = None
    if anchor is not None:
        removed = (W["orig"] + (W["frame"] or 0) + (W["idx"] or 0)) - anchor["ctx"]
        rewrite = {
            "anchor_reading": anchor["ctx"], "anchor_t": anchor["ts"], "anchor_seq": anchor["first"],
            "carried_tokens_before_curation": _r1(W["orig"]),
            "carried_tokens_in_window": _r1(W["budget"]) if W["factor"] is not None else None,
            "factor": None if W["factor"] is None else round(W["factor"], 4),
            "removed_beyond_archive": _r1(removed),
            "removed_share_of_latest_reading": None if not tot else round(removed / tot, 4),
            "thinking_carried_before_curation": _r1(W["think_orig"]),
            "label": ("the records kept across the curation, weighed before it, came to "
                      "carried_tokens_before_curation; after Ferry's rewrite the anchor reading leaves "
                      "carried_tokens_in_window for them (anchor minus frame and index estimates). "
                      "removed_beyond_archive is the difference: what the rewrite dropped that the "
                      "layers cannot place. The split across layers is proportional: a guess."),
        }
    counted = W["counted"]
    out.update({
        "basis": ("events after the archive cut (" + ("the last message of this mind's own active chain"
                  if W["cut_from"] == "own-chain" else "the newest transcript record whose tool id is in Ferry's archive: no own "
                  "chain could be told") + "), plus the injected index and the frame; sizes below the first "
                  "reading after Ferry's injection are shares of that reading" if W["start_seq"] is not None else
                  "no Ferry injection has reached the main chain since the boundary: the frame plus every "
                  "event since the compaction boundary"),
        "archive_cut_seq": W["cut"],
        "cut_from": W["cut_from"],
        "ownership": ownership(arch),
        "ferry_injection_reached_main_chain": W["reached"],
        "start_after_seq": W["start_seq"],
        "latest_reading": None if latest is None else {"t": latest["ts"], "ctx": latest["ctx"],
                                                       "seq": latest["first"], "model": latest["model"]},
        "declared_window": cfg.window,
        "pct_of_declared_window": None if tot is None else round(tot / cfg.window, 4),
        "setpoints": sp,
        "curation_rewrite": rewrite,
        "totals": {
            "events_tokens_to_latest_reading": _r1(W["ev_in"]),
            "harness_attachments_tokens": _r1(W["att"]),
            "harness_attachments_before_anchor_tokens": _r1(W["att_carried"]) if anchor is not None else None,
            "ferry_index_tokens_estimate": _r1(W["idx"]),
            "frame_tokens_estimate": _r1(W["frame"]),
            "frame_label": ("system prompt + tool definitions: the first main-chain reading after the "
                            "compaction boundary minus chars/2.7 of every record before it. An estimate."),
            "sum_of_layers": _r1(counted),
            "residual": None if tot is None else _r1(tot - counted),
            "residual_label": ("latest reading minus every layer (frame included). Near 0 by "
                               "construction when every interval after the anchor is measured; "
                               "otherwise the part no reading pins down."),
            "residual_negative": None if tot is None else (tot - counted) < -1,
            "thinking_hypothesis": (
                "HYPOTHESIS, unverified: a full-history request (the kind Ferry rewrites) may not carry "
                "thinking from earlier turns, so thinking written before the injection may no longer be "
                "in the window. Layers it would affect carry before_injection=true. The transcript "
                "cannot show which; Ferry's captured request could."),
            "tail_events_tokens_estimate": _r1(W["ev_tail"]),
            "tail_attachments_tokens_estimate": _r1(W["att_tail"]),
            "now_estimate": None if tot is None else _r1(tot + W["ev_tail"] + W["att_tail"]),
            "now_label": "latest reading + chars/2.7 for records written after it",
        },
        "by_type": by_type, "by_speaker": by_speaker,
        "layers": layers,
    })
    return out


def archive_entry_private(ln, src, gist, rules):
    """P3: one index entry (gist) is private when its archive line is, when the transcript event it came from is
    (a declared path, a marked seq), when the gist itself NAMES a declared-private path, or when the rules failed
    closed and the line cannot be found to judge."""
    return bool((ln and ln["private"]) or (src is not None and src["private"])
                or rules.text_private(gist) or (rules.fail_closed and ln is None))


def text_hash(s):
    """A short hash of a text, whitespace-normalised (to find a marked text event among archive lines)."""
    import hashlib
    t = " ".join((s or "").split())
    return hashlib.sha1(t.encode("utf-8", "replace")).hexdigest()[:20] if t else None


def archive_lines_private(files, tools, chain=None, line_src=None):
    """P3: the effective private flag of every archive line, ACROSS files: {(file, line): bool}.
    A call line is private by name, or by the transcript's own verdict on that call (which knows its cwd) when the
    transcript has it, else by the rules with the cwd unknown. A result line is private when it names a private
    path, or when its call is private -- wherever that call is (another archive file, or the transcript).
    A text line is private when it is a hand-marked (P5) text event: see archive_text_marks."""
    priv_calls = set()
    for f in files:
        for ln in f.get("lines", ()):
            for tid, p_name, p_nocwd in ln.get("calls", ()):
                known = tools.get(tid)
                if p_name or (known[1] if known is not None else p_nocwd):
                    priv_calls.add(tid)
    for tid, (_nm, pv) in tools.items():
        if pv:
            priv_calls.add(tid)
    marks = archive_text_marks(files, chain or [], line_src or {})
    out = {}
    for f in files:
        for ln in f.get("lines", ()):
            k = (f["name"], ln["line"])
            out[k] = bool(ln.get("p_text") or ln.get("p_ferry") or k in marks
                          or any(t in priv_calls for t in ln.get("tids", ()))
                          or any(t in priv_calls for t in ln.get("res_ids", ())))
    return out


def archive_text_marks(files, chain, line_src):
    """P5 on the archive: which TEXT lines (a human line, a mind reply: no tool id to match by) are hand-marked
    events. First by content (whitespace-normalised hash). Otherwise by position: lines matched by tool id are
    anchors; between two anchors (or before the first / after the last) the text lines of one role are paired in
    order with the transcript's text records of that role in the same stretch -- only when the counts agree.
    When they do not, and a marked record of that role is in the stretch, EVERY text line of that role in the
    stretch is withheld (it cannot be told which one it is). A marked mind text that shares its request with a
    call shares that call's archive line."""
    marked = [r for r in chain if r["private"] and r["rt"] in ("user", "assistant") and not r.get("tids")]
    if not marked:
        return set()
    out = set()
    alines = [(f["name"], ln) for f in files for ln in f.get("lines", ())]
    hashes = {r["th"] for r in marked if r.get("th")}
    hit = set()
    for fn, ln in alines:
        if ln.get("th") and ln["th"] in hashes:
            out.add((fn, ln["line"]))
            hit.add(ln["th"])
    rids = {r["rid"] for r in marked if r["rt"] == "assistant" and r.get("rid")}
    pos = {id(r): i for i, r in enumerate(chain)}
    anchors = []
    for k, (fn, ln) in enumerate(alines):
        src = line_src.get((fn, ln["line"]))
        if src is not None and id(src) in pos:
            anchors.append((k, pos[id(src)]))
            if src.get("rid") in rids:
                out.add((fn, ln["line"]))
    edges = [(-1, -1)] + anchors + [(len(alines), len(chain))]
    for (ka, ca), (kb, cb) in zip(edges, edges[1:]):
        lo, hi = min(ca, cb), max(ca, cb)
        for role in ("user", "assistant"):
            T = [r for r in chain[lo + 1:hi] if r["rt"] == role and not r.get("tids")]
            pending = [r for r in T if r["private"] and not (r.get("th") and r["th"] in hit)]
            if not pending:
                continue
            A = [(fn, ln) for fn, ln in alines[ka + 1:kb]
                 if ln.get("role") == role and not ln.get("tids") and not ln.get("res_ids")]
            if len(T) == len(A):
                out.update((fn, ln["line"]) for r, (fn, ln) in zip(T, A) if r["private"])
            else:
                out.update((fn, ln["line"]) for fn, ln in A)
    return out


def build_archive(asrc, tev, msrc):
    out = _base3()
    arch = asrc.load()
    out["state"] = arch.get("state")
    # archive line -> the transcript record it came from, by tool id and role (numbers only)
    st_ev, core = build_events_core(tev, msrc)
    by_tid = {}
    chain = core["d"]["chain"] if core is not None else []
    for r in chain:
        if r["rt"] in ("assistant", "user"):
            for t in r.get("tids", ()):
                by_tid.setdefault((r["rt"], t), r)
    line_src = {}
    whose = (arch.get("own") or {}).get("lines") or {}
    mine = {f["name"]: dict(f, lines=[ln for ln in f["lines"] if whose.get(f["name"], {}).get(ln["line"]) == "own"])
            for f in arch.get("files", []) if "lines" in f}
    for f in mine.values():
        for ln in f["lines"]:
            for t in list(ln.get("tids", ())) + list(ln.get("res_ids", ())):
                r = by_tid.get((ln.get("role"), t))
                if r is not None:
                    line_src[(f["name"], ln["line"])] = r
                    break
    tools = tev.tools_snapshot() if hasattr(tev, "tools_snapshot") else {}
    eff = archive_lines_private(list(mine.values()), tools, chain, line_src)
    fclosed = bool(getattr(tev, "ferry_closed", lambda: False)())
    if fclosed:                        # Ferry's marks cannot be read: every archive line is withheld too
        eff = {k: True for k in eff}
    for k in getattr(tev, "ferry_lines", frozenset)():      # the lines Ferry's private pages point at (a late mark)
        eff[k] = True
    hs, fns = tev.ferry_hashes() if hasattr(tev, "ferry_hashes") else (frozenset(), ())
    if hs and not fclosed:
        for f in arch.get("files", []):
            if "lines" in f:
                for n in asrc.lines_of(f["name"], hs, fns):
                    eff[(f["name"], n)] = True
    out["ferry_marks"] = tev.ferry_status() if hasattr(tev, "ferry_status") else {"state": "off"}
    files = []
    priv_lines = {}
    all_ids = archive_tool_ids(arch)
    # lines that are not this mind's: how many, how much. No words, no role, no pointer
    apart = {k: {"lines": 0, "tokens_estimate": 0.0} for k in ("other", "undecided", "elsewhere")}
    for f in arch.get("files", []):
        if "lines" not in f:
            files.append({k: f.get(k) for k in ("name", "state", "error")})
            continue
        w = whose.get(f["name"], {})
        for ln in f["lines"]:
            k = w.get(ln["line"], "undecided")
            if k != "own":
                apart[k]["lines"] += 1
                apart[k]["tokens_estimate"] += ln["chars"] / CHARS_PER_TOKEN
        by_kind, roles = {}, {}
        np = 0
        own_lines = mine[f["name"]]["lines"]
        for ln in own_lines:
            ln = dict(ln, private=eff.get((f["name"], ln["line"]), ln["private"]))
            key = (ln["role"] or "?") + ":" + ("+".join(ln["kinds"]) or "empty")
            a = by_kind.setdefault(key, {"n": 0, "tokens_estimate": 0.0})
            a["n"] += 1
            a["tokens_estimate"] += ln["chars"] / CHARS_PER_TOKEN
            roles[ln["role"]] = roles.get(ln["role"], 0) + 1
            if ln["private"]:
                np += 1
            priv_lines[(f["name"], ln["line"])] = ln
        for a in by_kind.values():
            a["tokens_estimate"] = _r1(a["tokens_estimate"])
        whole = len(own_lines) == len(f["lines"])
        files.append({"name": f["name"], "bytes": f["bytes"], "mtime": f["mtime"],
                      "lines": len(own_lines), "lines_in_file": len(f["lines"]), "roles": roles, "private_lines": np,
                      "archived_ts_min": f["archived_ts_min"] if whole else None, "archived_ts_max": f["archived_ts_max"] if whole else None,
                      "parse_errors": f["parse_errors"],
                      "batches": None if f["batches"] is None else [b for b in f["batches"] if isinstance(b.get("first"), int)
                                                                    and w.get(b["first"]) == "own" and w.get(b.get("last")) == "own"],
                      "tokens_estimate": _r1(sum(l["chars"] for l in own_lines) / CHARS_PER_TOKEN),
                      "by_kind": by_kind})
    for a in apart.values():
        a["tokens_estimate"] = _r1(a["tokens_estimate"])
    out["helpers"], out["undecided"], out["elsewhere"] = apart["other"], apart["undecided"], apart["elsewhere"]
    out["ownership"] = ownership(arch)
    out["curation_counts"] = curations_of(msrc)["counts"]
    out["files"] = files
    pre = arch.get("prefix", {})
    # the command exactly as Ferry's own framing tells the mind to run it (absolute path), else bare
    fetch_cmd = pre.get("fetch_cmd") or "ferry-fetch"
    out["fetch_cmd"] = {"cmd": fetch_cmd, "source": "Ferry's injected framing (proxy-state.json)"
                        if pre.get("fetch_cmd") else "not found in Ferry's framing: bare name, may not resolve"}
    out["fetch_format"] = "%s '<file>#L<n>'  or  '<file>#L<a>-L<b>'" % fetch_cmd
    entries = []
    rules = asrc.privacy.get()
    notes_apart = 0                       # notes in its index whose line is not known to be this mind's: counted, not shown
    for e in pre.get("entries", []):
        if whose.get(e["file"], {}).get(e["line"]) != "own":
            notes_apart += 1
            continue
        ln = priv_lines.get((e["file"], e["line"]))
        src = line_src.get((e["file"], e["line"]))
        # P3: the same marks cover the gists -- the line's own rule, the transcript event it came from (a declared
        # path, a marked seq), a gist that NAMES a declared-private path, and a failed-closed rule
        priv = (archive_entry_private(ln, src, e["gist"], rules) or fclosed
                or bool(eff.get((e["file"], e["line"]))))
        tok = None if ln is None else _r1(ln["chars"] / CHARS_PER_TOKEN)
        ptr = "%s#L%d" % (e["file"], e["line"])
        entries.append({"file": e["file"], "line": e["line"], "role": e["role"] if not priv else None,
                        "gist": None if priv else e["gist"], "private": priv,
                        "gist_withheld": ("[private, %s tokens]" % ("?" if tok is None else int(round(tok))))
                        if priv else None,
                        "tokens_estimate": tok, "in_archive": ln is not None,
                        "seq": None if src is None else src["seq"],
                        "ts": None if (src is None or priv) else src["ts"],
                        "pointer": ptr, "fetch": "%s '%s'" % (fetch_cmd, ptr)})
    out["entries_matched_to_transcript"] = sum(1 for e in entries if e["seq"] is not None)
    out["privacy"] = rules.describe()

    def range_tokens(r):
        lns = [priv_lines.get((r["file"], n)) for n in range(r["from"], r["to"] + 1)]
        if not lns or any(x is None for x in lns):
            return None
        return _r1(sum(x["chars"] for x in lns) / CHARS_PER_TOKEN)
    ranges = [dict(r, tokens_estimate=range_tokens(r),
                   pointer="%s#L%d-L%d" % (r["file"], r["from"], r["to"]),
                   fetch="%s '%s#L%d-L%d'" % (fetch_cmd, r["file"], r["from"], r["to"]),
                   private_lines=sum(1 for n in range(r["from"], r["to"] + 1)
                                     if (priv_lines.get((r["file"], n)) or {}).get("private")))
              for r in pre.get("ranges", [])
              if all(whose.get(r["file"], {}).get(n) == "own" for n in range(r["from"], r["to"] + 1))]
    notes_apart += len(pre.get("ranges", [])) - len(ranges)
    out["index"] = {k: pre.get(k) for k in ("state", "bytes", "mtime", "compressions", "original_hashes",
                                            "prefix_chars", "unparsed_lines", "error")}
    out["index"]["notes_withheld"] = notes_apart
    out["index"]["source"] = "proxy-state.json (the prefix Ferry injects); gists are Ferry's own 80-char index text"
    out["index"]["prefix_tokens_estimate"] = (None if not pre.get("prefix_chars") else
                                              _r1(pre["prefix_chars"] / CHARS_PER_TOKEN))
    out["entries"] = entries
    out["ranges"] = ranges
    # The window vs archive on one time axis, by type (from the transcript events).
    out["transcript"] = None
    if core is not None:
        d, events = core["d"], core["events"]
        cut, cut_from = archive_cut(d, arch)
        tool_evs = [r for r in d["chain"] if r["rt"] != "attachment" and r.get("tids")
                    and (cut is not None and r["seq"] <= cut)]
        missing = sum(1 for r in tool_evs if not any(t in all_ids for t in r["tids"]))

        W = compose_window(core, arch)
        wt = W["seq_tokens"]

        def side(sel, window=False):
            # the window side uses the SAME sizes as Now (/window): below the first reading after
            # Ferry's injection they are shares of that reading, not their pre-curation sizes
            evs = [e for e in events if not e.get("synthetic") and sel(e)]
            tk = (lambda e: wt.get(e["seq"], e["tokens"]) or 0) if window else (lambda e: e["tokens"] or 0)
            bt = {}
            for e in evs:
                a = bt.setdefault(e["type"], {"n": 0, "tokens": 0.0})
                a["n"] += 1
                a["tokens"] += tk(e)
            for a in bt.values():
                a["tokens"] = _r1(a["tokens"])
            ts = [e["ts"] for e in evs if e["ts"] is not None]
            return {"n": len(evs), "tokens": _r1(sum(tk(e) for e in evs)),
                    "first_ts": min(ts) if ts else None, "last_ts": max(ts) if ts else None,
                    "first_seq": evs[0]["seq"] if evs else None, "last_seq": evs[-1]["seq"] if evs else None,
                    "by_type": bt}
        out["transcript"] = {
            "archive_cut_seq": cut,
            "cut_from": cut_from,
            "basis": "transcript events since the compaction boundary, split at " + (
                     "the last message of this mind's own active chain" if cut_from != "tool-ids" else
                     "the newest record whose tool id appears in Ferry's archive (no own chain could be told)"),
            "archived": side(lambda e: cut is not None and e["seq"] <= cut),
            "in_window": side(lambda e: cut is None or e["seq"] > cut, window=True),
            "window": {
                "latest_reading": W["tot"],
                "latest_reading_t": None if W["latest"] is None else W["latest"]["ts"],
                "events_tokens": _r1(W["ev_in"] + W["ev_tail"]),
                "frame_tokens_estimate": _r1(W["frame"]),
                "ferry_index_tokens_estimate": _r1(W["idx"]),
                "harness_attachments_tokens": _r1(W["att"] + W["att_tail"]),
                "sum_of_layers": _r1(W["counted"]),
                "label": "the same composition as /window (Now): frame + Ferry's index + attachments + "
                         "events, adding up to the latest main-chain reading",
            },
            "private_without_time": sum(1 for e in events if e["private"]),
            "check_tool_events_before_cut_missing_from_archive": missing,
            "check_tool_events_before_cut": len(tool_evs),
        }
    return out


def build_voice(tev, msrc):
    out = _base3()
    st, core = build_events_core(tev, msrc)
    out["source"] = {k: v for k, v in st.items() if k != "key"}
    out["ferry_marks"] = tev.ferry_status()
    out.update({
        "label": "HYPOTHESIS: no noise floor measured yet (D-02, D-06). Per-event readings are state, not trait.",
        "lexicon": VOICE_LEXICON_VERSION,
        "method": "deterministic, no LLM (D-09). MATTR window %d; densities per 100 words; "
                  "question_rate = sentences ending '?' / sentences. valid=false under %d words."
                  % (MATTR_W, VOICE_MIN_WORDS),
        "registers": {
            "mind-final": "mind-text-final (text in a call that ended end_turn)",
            "mind-narration": "mind-text-narration (text in a call that ended tool_use)",
            "human-terminal": "human-terminal",
            "human-web": "human-web (text after the web-bridge marker)",
        },
        "never_pooled": "registers are separate series; never average across them (D-06)",
        "other_minds": "not shown (D-01: opt-in)",
        "points": {"mind-final": [], "mind-narration": [], "human-terminal": [], "human-web": []},
        "seams": [],
    })
    if core is None:
        return out
    d, events = core["d"], core["events"]
    reg = {"mind-text-final": "mind-final", "mind-text-narration": "mind-narration",
           "human-terminal": "human-terminal", "human-web": "human-web"}
    by_seq = {r["seq"]: r for r in d["chain"]}
    for e in events:
        rg = reg.get(e["type"])
        if rg is None or e["private"]:
            continue
        v = by_seq.get(e["seq"], {}).get("voice")
        if v is None:
            continue
        p = {"i": e["i"], "seq": e["seq"], "ts": e["ts"]}
        p.update(v)
        out["points"][rg].append(p)
    for e in events:
        if e.get("synthetic"):
            out["seams"].append({"kind": "curation" if e["type"] == "ferry-index" else "shrink",
                                 "i": e["i"], "ts": e["ts"], "cycle": e.get("cycle"), "curation_n": e.get("curation_n")})
    prev = None
    for e in events:
        mdl = e.get("model")
        if not mdl or mdl == "<synthetic>":
            continue
        if prev is not None and mdl != prev:
            out["seams"].append({"kind": "model-change", "i": e["i"], "ts": e["ts"],
                                 "from": prev, "to": mdl})
        prev = mdl
    out["seams"].sort(key=lambda s: s["i"])
    out["axis"] = {
        "n_events": len(events),
        "i0": events[0]["i"] if events else None, "i1": events[-1]["i"] if events else None,
        "t0": events[0]["ts"] if events else None, "t1": events[-1]["ts"] if events else None,
        "gap_seam_s": GAP_SEAM_S,
        "gaps": [{"i": e["i"], "gap_s": e["gap_before_s"], "ts": e["ts"]} for e in events
                 if e.get("gap_before_s") is not None and e["gap_before_s"] > GAP_SEAM_S],
    }
    out["counts"] = {k: {"points": len(v), "valid": sum(1 for p in v if p["valid"])}
                     for k, v in out["points"].items()}
    return out


# ---------------------------------------------------------------- /health

class Health:
    def __init__(self, port):
        self.port = port
        self.lock = threading.Lock()
        self._at = 0
        self._val = None

    def get(self):
        with self.lock:
            if self._val is not None and time.time() - self._at < 5:
                return self._val
            if not self.port:
                # No --ferry-port and no ~/preferences.json ferry.port: we could not look.
                return {"state": "not_configured", "fetched_at": time.time()}
            url = "http://127.0.0.1:%d/health" % self.port
            v = {"url": url, "fetched_at": time.time()}
            try:
                with urllib.request.urlopen(url, timeout=2) as r:
                    body = r.read(65536)
                    v["http_status"] = r.status
                try:
                    data = json.loads(body)
                    v["state"] = "ok"
                    v["data"] = data if isinstance(data, dict) else {"_value": data}
                except ValueError:
                    v["state"] = "bad_json"
            except urllib.error.HTTPError as e:
                v["state"] = "http_error"
                v["http_status"] = e.code
            except (urllib.error.URLError, OSError) as e:
                v["state"] = "unreachable"
                v["error"] = type(getattr(e, "reason", e)).__name__
            self._val, self._at = v, time.time()
            return v


def ferry_port_from_prefs(path=None):
    """~/preferences.json ferry.port, or None (then Ferry's /health is 'not_configured')."""
    path = path or os.path.expanduser("~/preferences.json")
    try:
        with open(path, "rb") as f:
            v = json.loads(f.read(1 << 20)).get("ferry", {}).get("port")
        return int(v) if v else None
    except (OSError, ValueError, AttributeError, TypeError):
        return None


# ---------------------------------------------------------------- /api/v1/tags (the Kept tab)
#
# Ferry's TAGS (pins, priority, discarded kinds, sets) as Ferry itself reports them: GET /tags/view on the
# mind's Ferry, schema "ferry-tags-view/1". Never cached (a curation moves pins); never logged. When the
# Ferry is older and has no /tags/view, the summary numbers come from /health "tags" and the page says
# "needs a newer Ferry". Ferry never reads the transcript, so a pin's line is null there: THIS server joins
# each pin's page key to a transcript line with the page-key module of the mind's OWN Ferry clone (never a
# vendored copy), and shows a short preview of that line only when the Observatory's declared rules let it.

TAGS_VIEW_SCHEMA = "ferry-tags-view/1"
TAGS_NO_VIEW_REASON = "this Ferry has no /tags/view yet (needs a newer Ferry)"
TAGS_PREVIEW_CHARS = 80
TAGS_TEXT_CHARS = 200                 # receipts' reasons, alarms' details, kinds' why: cut here
_HOOK_RE = re.compile(r"""(?:^|[\s"'])((?:/|[A-Za-z]:[\\/])[^"'\s]*?)[\\/]hooks[\\/]start-proxy\.(?:sh|ps1)""")


def fetch_ferry(port, path, limit=4 << 20, timeout=3):
    """One GET to the mind's Ferry. {state: ok|http_error|bad_json|unreachable, http_status?, data?}.
    No cache: every call asks Ferry again."""
    url = "http://127.0.0.1:%d%s" % (port, path)
    v = {"fetched_at": time.time()}
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            body = r.read(limit)
            v["http_status"] = r.status
        try:
            v["data"] = json.loads(body)
            v["state"] = "ok"
        except ValueError:
            v["state"] = "bad_json"
    except urllib.error.HTTPError as e:
        v["state"] = "http_error"
        v["http_status"] = e.code
    except (urllib.error.URLError, OSError) as e:
        v["state"] = "unreachable"
        v["error"] = type(getattr(e, "reason", e)).__name__
    return v


def ferry_repo_from_settings(home=None):
    """The clone the mind's Ferry runs from: the SessionStart hook Ferry's installer registers in Claude
    Code's settings.json runs <clone>/hooks/start-proxy.{sh,ps1}. Returns the clone's path or None."""
    home = home or os.path.expanduser("~")
    cdir = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude")
    for name in ("settings.json", "settings.local.json"):
        try:
            with open(os.path.join(cdir, name), "rb") as f:
                raw = f.read(1 << 20).decode("utf-8", "replace")
        except OSError:
            continue
        m = _HOOK_RE.search(raw.replace("\\\\", "\\"))
        if m:
            return m.group(1)
    return None


def resolve_ferry_repo(cfg):
    """(path or None, source). --ferry-repo / FERRY_UI_FERRY_REPO, else ~/preferences.json ferry.repo, else
    the clone Ferry's SessionStart hook runs. Nothing found = None: the join cannot look."""
    if getattr(cfg, "ferry_repo", None):
        return cfg.ferry_repo, "flag/env"
    try:
        with open(getattr(cfg, "preferences", None) or os.path.expanduser("~/preferences.json"), "rb") as f:
            v = json.loads(f.read(1 << 20)).get("ferry", {}).get("repo")
        if isinstance(v, str) and v.strip():
            return os.path.expanduser(v.strip()), "preferences"
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    p = ferry_repo_from_settings()
    return (p, "settings hook") if p else (None, None)


# Names a versioned pagekey.py may give its legacy function (the Ferry tags contract, 2026-12-24: "a VERSION constant and TWO
# functions: current and legacy"). The current one is always page_keys(messages).
PAGEKEY_LEGACY_NAMES = ("page_keys_legacy", "legacy_page_keys", "page_keys_v1")
# Ferry's pagekey.py (2026-12-25) names its versions PAGE_KEY_VERSION and keeps EVERY older one: page_keys_v2, then
# legacy_page_keys ("look a recorded key up in page_keys first, then page_keys_v2, then legacy_page_keys").
PAGEKEY_V2_NAMES = ("page_keys_v2",)


class PageKeyModule:
    """<ferry clone>/proxy/pagekey.py, loaded by path (never vendored, never this UI's own clone by default),
    re-loaded when the file changes. get() -> {state, source, versioning, version, current, legacy}."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.Lock()
        self._key = None
        self._val = None

    def get(self):
        repo, source = resolve_ferry_repo(self.cfg)
        if not repo:
            return {"state": "not_configured", "source": None,
                    "reason": "the mind's Ferry clone was not found (--ferry-repo, ~/preferences.json ferry.repo, "
                              "or Ferry's SessionStart hook in settings.json)"}
        path = os.path.join(repo, "proxy", "pagekey.py")
        try:
            st = os.stat(path)
        except FileNotFoundError:
            return {"state": "absent", "source": source,
                    "reason": "the mind's Ferry clone has no proxy/pagekey.py (an older Ferry)"}
        except OSError as e:
            return {"state": "unreadable", "source": source, "reason": "proxy/pagekey.py: " + type(e).__name__}
        key = (path, st.st_ino, st.st_mtime_ns, st.st_size)
        with self.lock:
            if key == self._key:
                return self._val
            import importlib.util
            try:
                spec = importlib.util.spec_from_file_location("ferry_ui_pagekey_%d" % (hash(key) & 0xffffff), path)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                cur = getattr(mod, "page_keys")
                if not callable(cur):
                    raise TypeError("page_keys")
            except Exception as e:  # never echo the module's text
                v = {"state": "unreadable", "source": source,
                     "reason": "proxy/pagekey.py could not be loaded: " + type(e).__name__}
            else:
                leg = next((getattr(mod, n) for n in PAGEKEY_LEGACY_NAMES if callable(getattr(mod, n, None))), None)
                ver = getattr(mod, "VERSION", getattr(mod, "PAGE_KEY_VERSION", None))
                older = []
                for n in PAGEKEY_V2_NAMES + PAGEKEY_LEGACY_NAMES:
                    f = getattr(mod, n, None)
                    if callable(f) and f is not cur and all(f is not g for _, g in older):
                        older.append(("v2" if n == "page_keys_v2" else "legacy", f))
                versioned = ver is not None and bool(older)
                fns = [("current" if versioned else "pre-versioned", cur)] + (older if versioned else [])
                v = {"state": "ok", "source": source, "reason": None,
                     "versioning": "versioned" if versioned else "pre-versioned",
                     "version": ver if isinstance(ver, (int, float, str)) else None,
                     "current": cur, "legacy": leg if versioned else None, "fns": fns}
            self._key, self._val = key, v
            return v


def _merged_messages(recs, msgs):
    """Assistant records of one API message (same message.id, consecutive) merged into one message, the way
    Claude Code rebuilds its history from the one-block-per-line transcript. -> [(first record, message)]."""
    out = []
    for r, m in zip(recs, msgs):
        prev = out[-1] if out else None
        mid = m.get("_id")
        if (prev and mid and r["rt"] == "assistant" and prev[1].get("_id") == mid
                and isinstance(prev[1].get("content"), list) and isinstance(m.get("content"), list)):
            prev[1]["content"] = prev[1]["content"] + m["content"]
            prev[2].append(r)
            continue
        out.append((r, dict(m), [r]))
    return out


def _khash(key):
    """A page key without its ordinal."""
    return key.rsplit(".", 1)[0]


def _wire_guesses(recs, body):
    """The messages as they go out, rebuilt from the transcript's lines in FILE order: -> [(role, content, seqs)].
    On disk one assistant message is several lines (one per block) with tool results between them, and a call can carry
    what the wire does not: Edit's `replace_all: false` (Claude Code fills the default in), `caller`. Every form a page
    may have had is offered; its hash is all that is kept."""
    out, asst, res, owner = [], {}, {}, {}
    for r in recs:
        m = body[id(r)]
        c = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}]
        if r["rt"] == "assistant":
            e = asst.setdefault(r.get("mid") or id(r), ["assistant", [], []])
            for t in r.get("tids") or ():
                owner[t] = r.get("mid") or id(r)
        elif r.get("tids"):
            e = res.setdefault(owner.get(r["tids"][0], id(r)), ["user", [], []])
        else:
            continue                            # a plain message is read as it stands (join_maps)
        e[1].extend(c)
        e[2].append(r["seq"])
    for mid, (role, c, seqs) in list(asst.items()) + list(res.items()):
        forms = [c]
        if role == "assistant":
            for drop in (("replace_all",), ("caller",), ("replace_all", "caller")):
                v = [_as_sent(b, drop) for b in c]
                if v not in forms:
                    forms.append(v)
        elif len(c) > 1:
            order = [b.get("id") for b in asst.get(mid, ("", [], []))[1] if isinstance(b, dict) and b.get("type") == "tool_use"]
            v = sorted(c, key=lambda b: order.index(b.get("tool_use_id")) if isinstance(b, dict) and b.get("tool_use_id") in order else len(order))
            if v != c:
                forms.append(v)
        out.extend((role, f, tuple(sorted(seqs))) for f in forms)
    return out


def _as_sent(b, drop):
    if not isinstance(b, dict) or b.get("type") != "tool_use":
        return b
    b = dict(b)
    if "caller" in drop:
        b.pop("caller", None)
    if "replace_all" in drop and isinstance(b.get("input"), dict) and b["input"].get("replace_all") is False:
        b["input"] = {k: v for k, v in b["input"].items() if k != "replace_all"}
    return b


def _wire_messages(merged):
    """The merged reading, with neighbouring user records (parallel tool results, one transcript line each) joined
    into the one user message Claude Code sends. -> [(message, [records])]"""
    blocks = lambda c: c if isinstance(c, list) else [{"type": "text", "text": c}] if isinstance(c, str) else []
    out = []
    for _, m, rs in merged:
        if out and m["role"] == "user" and out[-1][0]["role"] == "user":
            pm, prs = out[-1]
            out[-1] = ({"role": "user", "content": blocks(pm["content"]) + blocks(m["content"])}, prs + rs)
        else:
            out.append(({"role": m["role"], "content": m["content"]}, list(rs)))
    return out


class TagJoin:
    """Ferry page key -> transcript line, over the live chain since the boundary (the history Claude Code
    sends). Three readings of that history (one message per record; assistant blocks merged per message.id),
    each under the current and, when Ferry has one, the legacy key. A key matches exactly or not at all.
    Cached on the transcript's derive key and the module; holds keys and line numbers only, never content."""

    def __init__(self, tev, pk):
        self.tev, self.pk = tev, pk
        self.lock = threading.Lock()
        self._key = None
        self._val = None

    def get(self):
        mod = self.pk.get()
        if mod.get("state") != "ok":
            return {"state": "could-not-look", "reason": mod.get("reason"), "module": mod}
        if not self.tev.path:
            return {"state": "could-not-look", "reason": "no transcript configured (--transcript)", "module": mod}
        with self.tev.view_lock:          # derive() mutates the light records when the file changes
            st, d = self.tev.derive()
            if d is None:
                return {"state": "could-not-look", "reason": "the transcript is " + str(st.get("state")), "module": mod}
            with self.tev.lock:
                maps_all, err, n, _units = self.tev.join_maps(d, mod)
            # what each key holds NOW (Ferry's private marks included: the overlay ran in derive())
            key = (st.get("key"), id(maps_all), self.tev._okey)
            with self.lock:
                if key == self._key:
                    return self._val
                maps = []
                for ver, basis, keys, rows, idx in maps_all:
                    mp = {}
                    for k, i in idx.items():
                        mp[k] = {"seq": rows[i][0]["seq"], "private": any(x["private"] for x in rows[i])}
                    maps.append((ver, basis, mp))
                v = {"state": "ok" if maps else "could-not-look",
                     "reason": None if maps else "Ferry's page-key function failed (%s)" % err,
                     "module": mod, "maps": maps, "records": n}
                self._key, self._val = key, v
                return v

    @staticmethod
    def lookup(j, key):
        """-> (version, basis, {seq, private}) or None. Current before legacy; per record before merged."""
        if not isinstance(key, str):
            return None
        for ver, basis, mp in j.get("maps") or ():
            if key in mp:
                return ver, basis, mp[key]
        return None


_VOLATILE_RE = re.compile(r"<(system-reminder|local-command-caveat|local-command-stdout|available-deferred-tools)>"
                          r".*?</\1>", re.S)


def tags_preview(tev, seq, rules):
    """<= 80 chars of the transcript line `seq`, from /event's own privacy-governed renderer.
    -> (text or None, state: shown | private | withheld | none)."""
    code, ev = render_event(tev, seq)
    if code != 200:
        return None, "none"
    if ev.get("private"):
        return None, "private"
    for p in ev.get("parts") or ():
        t = p.get("text")
        if not isinstance(t, str) or not t.strip():
            continue
        t = " ".join(_VOLATILE_RE.sub(" ", t).split())
        if not t:
            continue
        if p.get("kind") == "tool_input" and ev.get("tool"):
            t = "%s %s" % (ev["tool"], t)
        if rules.text_private(t):
            return None, "withheld"
        return (t if len(t) <= TAGS_PREVIEW_CHARS else t[:TAGS_PREVIEW_CHARS - 1].rstrip() + "…"), "shown"
    return None, "none"


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


# text-direction controls (embeddings, overrides, isolates, marks): one in a name can reverse the rest of a line
_BIDI_RE = re.compile("[\u202a-\u202e\u2066-\u2069\u200e\u200f\u061c]")


def _short(v, n=TAGS_TEXT_CHARS):
    if not isinstance(v, str):
        return None
    v = _BIDI_RE.sub("", re.sub(r"[\x00-\x1f\x7f]", " ", v))
    return v if len(v) <= n else v[:n - 1] + "…"


def _safe_text(v, rules, n=TAGS_TEXT_CHARS):
    """A short Ferry string (a reason, a detail, a why): withheld when it names a declared-private path."""
    s = _short(v, n)
    if s and rules.text_private(s):
        return "[withheld: names a private path]"
    return s


def tags_health_summary(t):
    """The /health "tags" block's summary numbers (no paths, no rule detail)."""
    if not isinstance(t, dict):
        return None
    kinds = t.get("kinds") if isinstance(t.get("kinds"), dict) else {}
    sets = t.get("sets")
    return {"state": _short(t.get("state"), 64), "enabled": t.get("enabled") if isinstance(t.get("enabled"), bool) else None,
            "rules": [_short(x, 64) for x in t.get("rules") or () if isinstance(x, str)] if isinstance(t.get("rules"), list) else None,
            "pinned_est": _num(t.get("pinned_est")), "pin_budget": _num(t.get("pin_budget")),
            "priority_est": _num(t.get("priority_est")), "priority_budget": _num(t.get("priority_budget")),
            "target": _num(t.get("target")), "set_by": _short(t.get("set_by"), 64), "pins": _num(t.get("pins")),
            "private": _num(t.get("private")), "owners": _num(t.get("owners")),
            "sets": len(sets) if isinstance(sets, (dict, list)) else _num(sets),
            "kinds": {_short(k, 64): _num(v if not isinstance(v, dict) else v.get("count")) for k, v in kinds.items()},
            "alarm": _short(t.get("alarm") if isinstance(t.get("alarm"), str) else
                            (t.get("alarm") or {}).get("name") if isinstance(t.get("alarm"), dict) else None, 120),
            "reason": _short(t.get("reason"))}


def tags_off(state, enabled):
    return enabled is False or (isinstance(state, str) and (state == "off" or state.startswith("off:") or state == "absent"))


NO_TAGS_FEATURE = "no-tags-feature"      # Ferry's /health answers and has no "tags" at all: a Ferry from before pins


def no_tags_feature(h):
    """Ferry answered, and does not know tags. NOT the state "absent": that is a Ferry that knows them, for a mind whose
    preferences have no tags block (most minds). Not answering is neither: nobody could look."""
    return h.get("state") == "ok" and isinstance(h.get("data"), dict) and "tags" not in h["data"]


def tags_privacy(rules):
    """The declared mode the Pinned and Filters routes honour: (mode, source). Only a valid "observatory" block
    is a declaration; absent or no block is withhold, "undeclared" (nothing could fail: there is nothing to read);
    unreadable or invalid is withhold, "fail-closed" (spec 91 §4, §6)."""
    if getattr(rules, "state", None) == "ok" and not rules.fail_closed and rules.mode in OBS_MODES:
        return rules.mode, "declared"
    if getattr(rules, "state", None) in ("absent", "no_block") and not rules.fail_closed:
        return "withhold", "undeclared"
    return "withhold", "fail-closed"


def tags_row_private(row, joined, rules, mode="show"):
    """Belt and braces, ORed, never ANDed: a row is private when Ferry says so (true, or anything that is not a
    plain false: "unknown" counts as true), when its joined transcript line is private by the Observatory's
    declared rules, when the rules failed closed and the row could not be joined, or under withhold (every
    conversation element is on no safe path: until Ferry exposes document records, F6, that is every row)."""
    ferry = row.get("private") is not False          # absent, null, "unknown", true: all private
    return (ferry or bool(joined and joined[2]["private"]) or (rules.fail_closed and not joined)
            or mode == "withhold")


# `ferry_tag.py ls --json` (the Ferry contract, branch pins-view, 2026-12-26): states may be ADDED; any word not known here is "unknown"
TAG_PIN_STATES = ("riding", "cut-inside-group", "waiting-for-place", "reworded", "retry-without-pins", "overlay-refused",
                  "not-in-this-history", "kill-switch", "tags-off", "unknown")
TAG_NAME_CHARS = 40
YEET_SET_RE = re.compile(r"^yeet-[0-9a-f]{8}$")


def _ts_iso(v):
    """An ISO "...Z" string or epoch seconds -> ISO "...Z", else None."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return iso(v)
    if isinstance(v, str):
        t = parse_ts(v.strip())
        return iso(t) if t is not None else None
    return None


def _tag_name(x, rules):
    """The mind-chosen label (ferry-tags-view/1 `name`): ABSENT when unset, one line, <= 40 chars. Control and
    text-direction characters out (U+202A-202E, U+2066-2069, U+200E/200F, U+061C: one can reverse a line); withheld
    when it names a declared-private path. The page escapes it as well."""
    if "name" not in x or not isinstance(x.get("name"), str):
        return None
    v = " ".join(_BIDI_RE.sub("", re.sub(r"[\x00-\x1f\x7f]", " ", x["name"])).split())[:TAG_NAME_CHARS]
    if not v or rules.text_private(v):
        return None
    return v


def _tag_state(x):
    s = x.get("state")
    return s if s in TAG_PIN_STATES else ("unknown" if isinstance(s, str) else None)


def compactions(tev):
    """The times of the compact boundaries this conversation's history goes back through, oldest first. A boundary that was taken
    back (its record is in the file, and the history as it is now does not pass it) removed nothing."""
    with tev.view_lock:
        _st, d = tev.derive()
        b, seen, out = (d or {}).get("boundary"), set(), []
        while b is not None and b["u"] not in seen:
            seen.add(b["u"])
            if b["rt"] == "system" and b.get("sub") == "compact_boundary" and b["ts"] is not None:
                out.append(b["ts"])
            nxt = b["p"] or b["lp"]
            b = tev.by_uuid.get(nxt) if isinstance(nxt, str) else None
    return sorted(out)


def compacted_day(x, state, comps):
    """The day of the first compaction after this pin was made, when the pin is no longer in the history; else None: then
    nobody knows why (Ferry does not say: a /compact, a rewind, another session), and the page names no cause."""
    t = parse_ts(_ts_iso(x.get("pinned_ts", x.get("pinned_at"))))
    if state != "not-in-this-history" or t is None:
        return None
    return next((iso(c)[:10] for c in comps if c > t), None)


def tags_rows(rows, rules, join, tev, mode="show", kind="pin"):
    """ferry-tags-view/1 pin or priority records -> rows for the page. A PRIVATE row keeps only what may be said
    of it anywhere: its size (pages, tokens_est), its state with the day it began, where it is sent, and the
    mind's own label. No key, ord, pointer, pinned_ts, role, gist, tag, reason or join of it is served, and the
    private rows come last, ordered by size (so their order says nothing of when or where they are)."""
    pub, priv = [], []
    rows = [x for x in rows if isinstance(x, dict)] if isinstance(rows, list) else []
    comps = compactions(tev) if any(_tag_state(x) == "not-in-this-history" for x in rows) else ()
    for x in rows:
        jn = TagJoin.lookup(join, x.get("key")) if join.get("state") == "ok" else None
        isp = tags_row_private(x, jn, rules, mode)
        tokens = _num(x.get("tokens_est")) if "tokens_est" in x else _num(x.get("est_tokens"))
        name = _tag_name(x, rules)
        st = _tag_state(x)
        changed = x.get("sent_to_changed") is True
        if isp:
            since = _ts_iso(x.get("state_ts", x.get("state_since")))
            pinned = _ts_iso(x.get("pinned_ts", x.get("pinned_at")))
            r = {"kind": kind, "private": True, "ferry_private": x.get("private") is not False,
                 "pages": _num(x.get("pages")), "tokens_est": tokens, "state": st,
                 "state_day": since[:10] if since else None, "sent_to": _short(x.get("sent_to"), 120),
                 "pinned_day": pinned[:10] if pinned else None,      # "kept since": a day, as Ferry's own ls prints
                 "sent_to_changed": changed, "synopsis": None, "compacted_day": compacted_day(x, st, comps)}
            if name:
                r["name"] = name
            priv.append(r)
            continue
        gist = _short(x.get("gist"), TAGS_PREVIEW_CHARS)
        if gist and rules.text_private(gist):
            gist = None
        r = {"kind": kind, "private": False, "ferry_private": False,
             "key": _short(x.get("key"), 64), "ord": _num(x.get("ord")), "pages": _num(x.get("pages")),
             "tokens_est": tokens, "pinned_ts": _ts_iso(x.get("pinned_ts", x.get("pinned_at"))),
             "pointer": _short(x.get("pointer", x.get("ptr")), 300), "sent_to": _short(x.get("sent_to"), 120),
             "state": st, "state_ts": _ts_iso(x.get("state_ts", x.get("state_since"))), "sent_to_changed": changed,
             "role": _short(x.get("role"), 32), "gist": gist,
             "tags": [_short(t, 64) for t in x.get("tags") or () if isinstance(t, str)][:24],
             "reason": _short(x.get("pin_reason", x.get("reason")), 32), "owner": _short(x.get("owner"), 32),
             "compacted_day": compacted_day(x, st, comps)}
        if name:
            r["name"] = name
        if join.get("state") != "ok":
            r.update(join="none", join_state="could-not-look", seq=None, preview=None, preview_state="not-joined")
        elif jn is None:
            r.update(join="none", join_state="not-found", seq=None, preview=None, preview_state="not-joined")
        else:
            ver, basis, hit = jn
            pv, ps = tags_preview(tev, hit["seq"], rules)
            r.update(join=ver, join_basis=basis, join_state="joined", seq=hit["seq"], preview=pv, preview_state=ps)
        pub.append(r)
    priv.sort(key=lambda r: (-(r["tokens_est"] or 0), r.get("name") or ""))
    return pub + priv


LS_JSON_TIMEOUT = 8


def ferry_ls_json(cfg):
    """The mind's own `<clone>/proxy/ferry_tag.py ls --json`, READ-ONLY, as this server's uid (the mind's), on
    this machine. ls is a read: it never writes the spool, tags.json or a receipt. This is the ONLY process this
    server starts (test D2-06 counts it). -> {state: ok | unsupported | unreadable | error | not_configured |
    absent, data?, rc?}. stdout is parsed and never logged; stderr is dropped."""
    repo, _ = resolve_ferry_repo(cfg)
    if not repo:
        return {"state": "not_configured"}
    path = os.path.join(repo, "proxy", "ferry_tag.py")
    if not os.path.isfile(path):
        return {"state": "absent"}
    import subprocess
    argv = [sys.executable, path] + (["--data", cfg.data_dir] if getattr(cfg, "data_dir", None) else []) + ["ls", "--json"]
    try:
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=LS_JSON_TIMEOUT, cwd=repo)
    except subprocess.TimeoutExpired:
        return {"state": "error", "rc": None, "why": "ferry_tag.py ls --json took longer than %d s" % LS_JSON_TIMEOUT}
    except OSError as e:
        return {"state": "error", "rc": None, "why": "ferry_tag.py could not be started (%s)" % type(e).__name__}
    if r.returncode == 4:                                # can't look: no object on stdout, the reason on stderr (dropped)
        return {"state": "unreadable", "rc": 4}
    if r.returncode != 0:
        # an older ls exits 2 on a flag it does not know
        return {"state": "unsupported" if r.returncode == 2 else "error", "rc": r.returncode}
    try:
        d = json.loads(r.stdout[: 4 << 20].decode("utf-8", "replace"))
    except ValueError:
        return {"state": "unsupported", "rc": 0}         # today's ls prints text: --json is not known yet
    if isinstance(d, list):                              # a bare list of records
        d = {"schema": TAGS_VIEW_SCHEMA,
             "pins": [x for x in d if isinstance(x, dict) and "priority" not in (x.get("tags") or ())],
             "priority": [x for x in d if isinstance(x, dict) and "priority" in (x.get("tags") or ())]}
    # the contract's ls --json: {"schema", "at", "pins": [...]}; a ferry-tags-view body is accepted too
    if not isinstance(d, dict) or not isinstance(d.get("pins"), list) or not (
            d.get("schema") is None or str(d.get("schema")).startswith("ferry-tags")):
        return {"state": "unsupported", "rc": 0}
    return {"state": "ok", "data": d, "rc": 0}


def tags_source(cfg):
    """Where the tag view comes from, in order: GET /tags/view on the mind's Ferry; else the mind's own
    `ferry_tag.py ls --json`; else (neither speaks ferry-tags-view/1) the /health summary, "needs a newer Ferry".
    -> {state: ok, V, via} | {state: unavailable, why} | {state: could-not-look, why}."""
    r = fetch_ferry(cfg.ferry_port, "/tags/view")
    src = {k: r.get(k) for k in ("state", "http_status", "error")}
    V = r.get("data") if r["state"] == "ok" else None
    if isinstance(V, dict) and V.get("schema") == TAGS_VIEW_SCHEMA:
        return {"state": "ok", "V": V, "via": "tags/view", "source": src}
    why = TAGS_NO_VIEW_REASON
    if isinstance(V, dict) and V.get("schema"):
        why = "this Ferry's /tags/view speaks %s; this page reads %s (needs a matching Ferry)" % (
            _short(V.get("schema"), 40), TAGS_VIEW_SCHEMA)
    elif r["state"] == "http_error" and r.get("http_status") != 404:
        why = "Ferry's /tags/view answered HTTP %s" % r.get("http_status")
    ls = ferry_ls_json(cfg)
    src["ls"] = {k: ls.get(k) for k in ("state", "rc")}
    if ls["state"] == "ok":
        return {"state": "ok", "V": ls["data"], "via": "ferry_tag.py ls --json", "source": src,
                "ferry_answering": r["state"] != "unreachable"}
    if ls["state"] == "unreadable":
        return {"state": "could-not-look", "why": "Ferry's tag store is unreadable (ferry_tag.py ls exited 4)",
                "source": src, "store": "unreadable"}
    if r["state"] == "unreachable":
        return {"state": "could-not-look", "source": src,
                "why": "Ferry is not answering on :%d (%s)" % (cfg.ferry_port, r.get("error"))}
    if ls["state"] == "error":
        why += "; ferry_tag.py ls --json failed (%s)" % (ls.get("why") or "exit %s" % ls.get("rc"))
    elif ls["state"] == "unsupported":
        why += "; this Ferry's ferry_tag.py has no `ls --json` yet"
    return {"state": "unavailable", "why": why, "source": src}


# ---------------------------------------------------------------- Ferry's private marks bind every tab (M1)
#
# The real-Ferry check, 2026-12-26: the Events tab printed the full text of a page Ferry holds as private, because
# render_event knew only the Observatory's own rules. Now every surface (/events, /event/<seq>, /window, /archive,
# /voice, the Pinned previews) reads a record as private when Ferry marks its group private, joined through the page
# keys of the mind's OWN Ferry clone (current key, then every older one). When Ferry's tags are on and its marks
# cannot be read (Ferry not answering, no ls --json, exit 4, a private group that cannot be placed), EVERY transcript
# record is private, size only, and the page says why. Tags off, or no tags block: the Observatory's own rules only.

FERRY_MARKS_TTL = 2.0           # seconds a reading of Ferry's marks is reused (a curation or a new mark lands next)
TAG_STORE_LIMIT = 16 << 20
TAG_STORE_SCHEMA = "ferry-tags/1"


def prefs_tags_enabled(path):
    """The mind's own ~/preferences.json ferry.tags.enabled (the switch Ferry itself reads): True, False, or None
    when the file is there and could not be read (then nobody can say that tags are off)."""
    try:
        d = json.loads(read_prefs(path or os.path.expanduser("~/preferences.json"), 1 << 20))
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return None
    f = d.get("ferry") if isinstance(d, dict) else None
    t = f.get("tags") if isinstance(f, dict) else None
    if t is None:
        return False
    # a block Ferry would refuse (not an object, "enabled": "yes") was still meant to turn tags on
    return not isinstance(t, dict) or t.get("enabled", False) is not False


_PTR_RE = re.compile(r"^(?:.*/)?(archive_\d{8}\.jsonl)#L(\d+)(?:-L(\d+))?$")


def pointer_lines(ptr):
    """"archive_20261226.jsonl#L40-L43" -> {(file, 40), ... (file, 43)}; anything else -> an empty set."""
    m = _PTR_RE.match(ptr) if isinstance(ptr, str) else None
    if not m:
        return set()
    lo, hi = int(m.group(2)), int(m.group(3) or m.group(2))
    return {(m.group(1), n) for n in range(lo, min(hi, lo + 100000) + 1)}


def tag_store_private(data_dir):
    """Ferry's tag store, <data dir>/tags.json, READ for keys only: the keys of the pages it marks private, and the
    full key list of every pinned group that holds one. Never a word of a page (the store holds none).
    -> {state: ok | absent | unreadable, why?, pages: set, groups: {gid: [keys]}}"""
    if not data_dir:
        return {"state": "absent", "pages": set(), "groups": {}}
    path = os.path.join(data_dir, "tags.json")
    try:
        raw = read_prefs(path, TAG_STORE_LIMIT + 1)            # a regular file, never blocking
    except FileNotFoundError:
        try:
            names = os.listdir(data_dir)
        except FileNotFoundError:
            names = []
        except OSError as e:
            return {"state": "unreadable", "why": "Ferry's data directory could not be read (%s)" % type(e).__name__}
        # a mind that never had tags has none of these; the kill switch alone says nothing about a store
        was = next((n for n in sorted(names) if n.startswith(("tags.", "tags.json")) and n != "tags-kill-switch"), None)
        if was:
            return {"state": "unreadable", "why": "tags.json is missing, but %s beside it says there was one"
                    % ("a backup" if was.startswith("tags.json") else "the queue of marks" if was.startswith("tags.ops")
                       else "a record of marks")}
        return {"state": "absent", "pages": set(), "groups": {}}
    except OSError as e:
        return {"state": "unreadable", "why": "tags.json could not be read (%s)" % type(e).__name__}
    if len(raw) > TAG_STORE_LIMIT:
        return {"state": "unreadable", "why": "tags.json is larger than 16 MiB"}
    try:
        st = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return {"state": "unreadable", "why": "tags.json is not valid JSON"}
    b = st.get("bindings") if isinstance(st, dict) else None
    pins = st.get("pins") if isinstance(st, dict) else None
    if isinstance(st, dict) and st.get("schema") != TAG_STORE_SCHEMA:
        return {"state": "unreadable", "why": "tags.json is not the version this page reads (%s)" % TAG_STORE_SCHEMA}
    if not isinstance(st, dict) or not isinstance(b if b is not None else {}, dict) or not isinstance(pins if pins is not None else {}, dict):
        return {"state": "unreadable", "why": "tags.json is not the shape Ferry writes"}
    pages = {k for k, v in (b or {}).items() if isinstance(k, str) and isinstance(v, dict) and v.get("private")}
    groups, lines = {}, set()
    for k in pages:
        lines |= pointer_lines(b[k].get("pointer"))
    for gid, p in (pins or {}).items():
        ks = [k for k in (p.get("keys") or ()) if isinstance(k, str)] if isinstance(p, dict) else []
        if isinstance(gid, str) and (not pages.isdisjoint(ks) or (isinstance(p, dict) and p.get("private"))):
            groups[gid] = ks
            if isinstance(p, dict):
                lines |= pointer_lines(p.get("pointer"))
    return {"state": "ok", "pages": pages, "groups": groups, "lines": lines, "views": tag_views(data_dir, st)}


def tag_views(data_dir, st):
    """Ferry's record of each conversation's last full history: [{session, hashes}], the page keys in order as they went
    out (no ordinals). From tags.view.json, or the store itself (an older Ferry). [] when there is none, when it cannot
    be read, or when the store has disowned it: then nobody can say where an unmatched page is."""
    v = st.get("views")
    if not isinstance(v, dict):
        try:
            f = json.loads(read_prefs(os.path.join(data_dir, "tags.view.json"), TAG_STORE_LIMIT))
            v = f.get("views") if int(f.get("gen") or 0) == int(st.get("view_gen") or 0) else None
        except (OSError, ValueError, TypeError, AttributeError):
            v = None
    out = []
    for o, x in (v.items() if isinstance(v, dict) else ()):
        if not isinstance(x, dict) or not isinstance(x.get("keys"), list):
            continue
        parts = str(o).split("|")
        if len(parts) > 1 and parts[1] != "-":            # a subagent's
            continue
        out.append({"session": x.get("session") or parts[0], "hashes": [_khash(k) for k in x["keys"] if isinstance(k, str)]})
    return out


class FerryMarks:
    """Ferry's private marks for this mind. get() -> {state: off | ok | closed, why, enabled_by, via, groups:
    [{key, pages, state}], pages: [keys], store_groups: {gid: [keys]}, sig}. Asked again every FERRY_MARKS_TTL s.
    A standing alarm that Ferry cannot tell what is private closes it too (private_unknown).
    Keys only: what a key holds is looked up in the transcript by the overlay (TranscriptEvents._overlay)."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.Lock()
        self._at = 0.0
        self._val = None
        self.seen_on = False          # this Ferry said "tags on" since the server started: silence is not "off"

    def get(self):
        with self.lock:
            if self._val is not None and time.time() - self._at < FERRY_MARKS_TTL:
                return self._val
            v = self._read()
            v["sig"] = json.dumps([v.get("state"), v.get("why"), v.get("groups"), sorted(v.get("pages") or ()), v.get("lines"),
                                   v.get("views"),
                                   sorted((k, tuple(x)) for k, x in (v.get("store_groups") or {}).items())],
                                  sort_keys=True, default=str)
            self._val, self._at = v, time.time()
            return v

    def _read(self):
        cfg = self.cfg
        port = getattr(cfg, "ferry_port", None)
        closed = lambda why, by: {"state": "closed", "why": why, "enabled_by": by, "tags_on": True}
        declared = prefs_tags_enabled(getattr(cfg, "preferences", None))
        prefs = "the mind's preferences"
        h = fetch_ferry(port, "/health", limit=1 << 20, timeout=2) if port else {"state": "not_configured"}
        hd = h.get("data") if h.get("state") == "ok" and isinstance(h.get("data"), dict) else None
        if any(private_unknown(x.get("kind")) for x in standing_alarms(cfg, h)):
            return closed("Ferry says it cannot tell right now which pages are private, so any event could be one", "Ferry's alarm")
        if hd is None:
            how = ("Ferry is not answering on :%d" % port if h.get("state") == "unreachable" else
                   "no Ferry port is configured" if not port else
                   "Ferry's /health answered %s" % (h.get("http_status") or h.get("state")))
            if declared or self.seen_on:
                by = prefs if declared else "the last answer of this Ferry"
                return closed("%s, and tags are on for this mind (%s), so Ferry's private marks cannot be read" % (how, by), by)
            if declared is None and tag_store_private(getattr(cfg, "data_dir", None))["state"] != "absent":
                return closed("%s, and the mind's preferences could not be read, so nobody can say whether Ferry holds "
                              "private pages" % how, "the mind's preferences could not be read")
            return self._off("Ferry could not be asked, and the mind's preferences do not turn tags on")
        t = hd.get("tags") if isinstance(hd.get("tags"), dict) else {}
        st = t.get("state") if isinstance(t.get("state"), str) else None
        off = not t or tags_off(st, t.get("enabled") if isinstance(t.get("enabled"), bool) else None)
        if off:
            # DECLARED AND OFF (a refused config, a layer that did not start, the kill switch): a page the mind marks
            # now is not marked, and nobody can say which one that would be
            if declared or (st or "").startswith(("off:", "config-error")):
                self.seen_on = True
                word = "the kill switch is on" if st == "off:kill-switch" else "Ferry says: %s" % (_short(st, 40) or "no tags")
                return closed("tags are declared for this mind but off (%s): a page marked private now is not protected, and "
                              "nobody can say which page that would be" % word, prefs if declared else "Ferry's /health")
            if declared is None and tag_store_private(getattr(cfg, "data_dir", None))["state"] != "absent":
                return closed("tags are off in Ferry, and the mind's preferences could not be read, so nobody can say "
                              "whether they should be on", "the mind's preferences could not be read")
            self.seen_on = False
            return self._off("tags are off in Ferry (%s)" % (_short(st, 32) or "no tags block"))
        self.seen_on, by = True, "Ferry's /health"
        s = tags_source(cfg)
        if s["state"] != "ok":
            return closed("Ferry's private marks cannot be read: %s" % (s.get("why") or "no source answered"), by)
        V = s["V"]
        groups, lines = [], set()
        for x in list(V.get("pins") or ()) + list(V.get("priority") or ()):
            if not isinstance(x, dict) or x.get("private") is False:
                continue                      # absent, null, "unknown", true: Ferry may hold it private
            k = x.get("key")
            groups.append({"key": k if isinstance(k, str) else None})
            lines |= pointer_lines(x.get("pointer"))
        store = tag_store_private(getattr(cfg, "data_dir", None))
        if store["state"] == "unreadable":
            return closed("Ferry's tag store cannot be read (%s)" % store["why"], by)
        if store["state"] == "absent" and declared:
            return closed("tags are declared for this mind, and Ferry's tag store (tags.json) is not there", prefs)
        return {"state": "ok", "why": None, "enabled_by": by, "tags_on": True, "via": s.get("via"), "groups": groups,
                "pages": sorted(store["pages"]), "store_groups": store["groups"], "lines": sorted(lines | store.get("lines", set())),
                "views": store.get("views") or tag_views(getattr(cfg, "data_dir", None) or "", {})}

    def _off(self, why):
        """Tags off and not declared: the Observatory's own rules -- and the marks the mind made before, when the store
        still has them (turning tags off is not a wish to have the private pages shown). A store that is torn, or
        missing where something says there was one, is NOT an empty one: everything is withheld."""
        store = tag_store_private(getattr(self.cfg, "data_dir", None))
        if store["state"] == "unreadable":
            return {"state": "closed", "enabled_by": None, "tags_on": True,
                    "why": "%s, and the marks made before cannot be read: %s" % (why, store["why"])}
        if store["state"] != "ok" or not store["pages"]:
            return {"state": "off", "why": why}
        return {"state": "ok", "why": why, "enabled_by": None, "tags_on": False, "via": "tags.json", "groups": [],
                "pages": sorted(store["pages"]), "store_groups": {}, "lines": sorted(store["lines"]), "views": store["views"]}


class FerryDefaultPrivacy:
    """The mind's declared rules (PrivacySource), with ONE default changed (real-data check, 2026-12-26): a mind that declared
    nothing, whose Ferry has tags on, is read under withhold, not show."""

    def __init__(self, base, marks):
        self.base, self.marks = base, marks
        self._k, self._r = None, None

    def __getattr__(self, name):
        return getattr(self.base, name)

    def get(self):
        r = self.base.get()
        if r.state not in ("absent", "no_block") or r.fail_closed or r.mode != "show":
            return r
        if not self.marks.get().get("tags_on"):
            return r
        k = (r.key, "ferry-tags-on")
        if self._k != k:
            nr = PrivacyRules(state=r.state, mode="withhold", fail_closed=False, key=k, home=r.home)
            nr.default_from = "ferry-tags"
            self._k, self._r = k, nr
        return self._r


def _spool_lines(path):
    """The second witness for queued ops: the spool's LINE COUNT (no line is read as text), or None."""
    if not isinstance(path, str) or os.path.basename(path) != "tags.ops.jsonl":
        return None
    try:
        with open(path, "rb") as f:
            n = 0
            for chunk in iter(lambda: f.read(1 << 16), b""):
                n += chunk.count(b"\n")
                if f.tell() > 16 << 20:
                    return None
            return n
    except OSError:
        return None


def _last_main_ts(msrc):
    """The newest request row with stream == "main" (exactly), or None."""
    if msrc is None:
        return None
    m = msrc.load()
    if m.get("state") != "ok":
        return None
    best = None
    for r in m["rows"]:
        if r.get("event") == "request" and request_stream(r) == "main":
            t = parse_ts(r.get("ts_iso"))
            if t is not None and (best is None or t > best):
                best = t
    return best


def tags_receipts(rows, rules, mode):
    """Public receipts as rows; receipts about private things (or every receipt under withhold) only as an
    aggregate of op type, outcome and size, so neither their order nor their time says anything."""
    pub, agg = [], {}
    for x in (rows if isinstance(rows, list) else ())[-200:]:
        if not isinstance(x, dict):
            continue
        tgt = x.get("target")
        isp = (mode == "withhold" or x.get("private") is True or (isinstance(tgt, str) and "(private)" in tgt)
               or (_num(x.get("private_n")) or 0) > 0)
        op = _short(x.get("op"), 32) or "op"
        outcome = _short(x.get("outcome", x.get("state")), 48) or "outcome not given"
        tokens = _num(x.get("tokens_est")) if "tokens_est" in x else _num(x.get("est_tokens"))
        if isp:
            k = "%s %s" % (op, outcome.split(":")[0])
            a = agg.setdefault(k, {"op": op, "outcome": outcome.split(":")[0], "n": 0, "tokens_est": 0})
            a["n"] += 1
            a["tokens_est"] += tokens or 0
            continue
        s = x.get("set")
        pub.append({"id": _short(x.get("op_id", x.get("id")), 40), "ts": _ts_iso(x.get("ts")), "op": op,
                    "outcome": outcome, "reason": _safe_text(x.get("reason"), rules), "tokens_est": tokens,
                    "by": _short(x.get("by", x.get("proposed_by")), 64),
                    "set": s if isinstance(s, str) and YEET_SET_RE.match(s) else None})
    return pub, [agg[k] for k in sorted(agg)]


def private_unknown(kind):
    """An alarm that means: which pages are private is not known (`tags-private-unknown`). One of this family that this
    page has never heard of counts too: hiding too much for a while is the safe mistake. The two it knows say something
    else: one page is not private as asked; private pins go to another provider."""
    return isinstance(kind, str) and kind.startswith("tags-private-") and kind not in ("tags-private-undone", "tags-private-provider")


def standing_alarms(cfg, h):
    """Every alarm that stands, as Ferry wrote it: /health "alarm" and the `others` inside it (Ferry keeps ONE slot, the
    worst; the rest are a list in it). When Ferry does not answer: the same object from its status.json. An older Ferry
    has no `others`."""
    hd = h.get("data") if h.get("state") == "ok" and isinstance(h.get("data"), dict) else None
    a = hd.get("alarm") if hd is not None else None
    if hd is None and getattr(cfg, "data_dir", None):
        try:
            d = json.loads(read_prefs(os.path.join(cfg.data_dir, "status.json"), 1 << 20))
            a = d if isinstance(d, dict) and d.get("ok") is False else None
        except (OSError, ValueError):
            a = None
    if not isinstance(a, dict):
        return []
    return [a] + [y for y in (a.get("others") if isinstance(a.get("others"), list) else ()) if isinstance(y, dict)]


def ferry_alarms(cfg, h, rules):
    """The standing alarms about tags -> [{kind, text, since, ops, step}], `tags-private-undone` first (the Ferry tab has
    the rest)."""
    out = []
    for x in standing_alarms(cfg, h):
        k = x.get("kind")
        if isinstance(k, str) and k.startswith("tags-"):
            out.append({"kind": _short(k, 48), "text": _safe_text(x.get("alarm"), rules), "since": _ts_iso(x.get("since") or x.get("at")),
                        "ops": _safe_text(x.get("ops"), rules, 600), "step": _safe_text(x.get("step"), rules)})
    out.sort(key=lambda x: x["kind"] != "tags-private-undone")
    return out


def tags_state_ts(V, rows):
    """When Ferry saw the request that every pin `state` describes (its LAST request, not this moment), or None.
    Ferry's ls gives one time for all pins: that is the mind's last request, no private page's own time. Where rows
    carry different times (another source), only the public rows' newest is served."""
    ts = {_ts_iso(x.get("state_ts", x.get("state_since"))) for x in list(V.get("pins") or ()) + list(V.get("priority") or ())
          if isinstance(x, dict)} - {None}
    if len(ts) == 1:
        return ts.pop()
    return max((x["state_ts"] for x in rows if not x["private"] and x.get("state_ts")), default=None)


def build_tags(cfg, tev, join, msrc=None):
    """/api/v1/tags. view: ok | unavailable (no ferry-tags-view/1 anywhere: health_tags summary) | could-not-look.
    Privacy is applied HERE, before serialisation: what a private row may not say is absent from the JSON."""
    rules = tev.privacy.get()
    mode, msource = tags_privacy(rules)
    out = {"schema": SCHEMA3, "generated_at": time.time(), "view_schema": TAGS_VIEW_SCHEMA,
           "view": None, "reason": None, "tags_view": None, "health_tags": None,
           "privacy_mode": mode, "privacy_mode_source": msource}
    if not cfg.ferry_port:
        out.update(view="could-not-look", reason="no Ferry port configured (--ferry-port or ~/preferences.json ferry.port)",
                   source={"state": "not_configured"})
        return out
    h = fetch_ferry(cfg.ferry_port, "/health", limit=1 << 20)
    hd = h.get("data") if h.get("state") == "ok" and isinstance(h.get("data"), dict) else {}
    ht = hd.get("tags") if isinstance(hd.get("tags"), dict) else {}
    mr = ht.get("minimal_rules") if isinstance(ht.get("minimal_rules"), dict) else {}
    out["ferry"] = {"health": h.get("state"), "tags_state": _short(ht.get("state"), 64),
                    "trigger": _num(hd.get("trigger_tokens")), "target": _num(hd.get("target_tokens")),
                    "minimal_rules": sum(1 for v in mr.values() if not (isinstance(v, dict) and v.get("inert"))) if ht else None,
                    "kill_switch": ht.get("state") == "off:kill-switch" if ht else None,
                    "spool_lines": _spool_lines(ht.get("spool")), "pins_private": _num(ht.get("pins_private")),
                    "last_main_ts": _last_main_ts(msrc),
                    # M2: a stopped Ferry is not "0 of 5 riding"; the page says "Ferry is not running"
                    "answering": h.get("state") == "ok"}
    repo, _ = resolve_ferry_repo(cfg)
    out["clone"] = repo if repo and os.path.isabs(repo) else None
    out["ferry_alarms"] = ferry_alarms(cfg, h, rules)
    s = tags_source(cfg)
    out["source"] = s.get("source")
    out["via"] = s.get("via")
    out["ferry_marks"] = tev.ferry_status()
    out["state_ts"] = tags_state_ts(s["V"], []) if s["state"] == "ok" else None
    if no_tags_feature(h) and s.get("via") != "tags/view":
        out.update(view=NO_TAGS_FEATURE, reason="Ferry's /health has no \"tags\": this Ferry is from before pins")
        return out
    if s["state"] == "could-not-look":
        out.update(view="could-not-look", reason=s["why"])
        if s.get("store") == "unreadable":
            out["tags_view"] = {"state": "unreadable"}
        return out
    if s["state"] == "unavailable":
        if ht.get("state") == "absent":
            # tags are not declared: there is nothing a newer Ferry would show. Only its older command line is worth a word
            old = ((s.get("source") or {}).get("ls") or {}).get("state") == "unsupported"
            out.update(view="unavailable", health_tags=tags_health_summary(ht), older_cli=old,
                       reason="This Ferry knows pins, but its ferry_tag.py is an older one that cannot list them for this page yet" if old else None)
        elif ht:
            out.update(view="unavailable", reason=s["why"], health_tags=tags_health_summary(ht))
        else:
            out.update(view="could-not-look", reason="%s, and /health has no \"tags\" block (%s)" % (s["why"], h.get("state")))
        return out
    V = s["V"]
    j = join.get()
    jout = {"state": j.get("state"), "reason": j.get("reason"), "records": j.get("records"),
            "module": {k: (j.get("module") or {}).get(k) for k in ("state", "source", "versioning", "version")}}
    q = V.get("quota") if isinstance(V.get("quota"), dict) else {}
    pins = tags_rows(V.get("pins"), rules, j, tev, mode, "pin")
    prio = tags_rows(V.get("priority"), rules, j, tev, mode, "priority")
    rc_pub, rc_priv = tags_receipts(V.get("receipts"), rules, mode)
    sets = []
    for x in V.get("sets") or ():
        if not isinstance(x, dict):
            continue
        some_private = mode == "withhold" or bool(x.get("private") or x.get("some_private") or _num(x.get("private_members")))
        base = {"members": _num(x.get("members")), "anon": bool(x.get("anon")),
                "in_window_est": _num(x.get("in_window_est")), "archived_est": _num(x.get("archived_est"))}
        if some_private:
            sets.append(dict(base, name=None, private=True))
        else:
            sets.append(dict(base, name=_short(x.get("name"), 64), private=False, state=_short(x.get("state"), 16),
                             mapped_in=_num(x.get("mapped_in")) if not isinstance(x.get("mapped_in"), bool) else x.get("mapped_in"),
                             last_ka_thunk=_ts_iso(x.get("last_ka_thunk")), last_re_thunk=_ts_iso(x.get("last_re_thunk"))))
    tv = {
        "generated_ts": _ts_iso(V.get("at", V.get("generated_ts"))),      # the snapshot time: ls --json `at`
        # the state is read from /health.tags.state by transaction; the view's own word only when /health has none
        "state": _short(ht.get("state"), 64) if ht.get("state") else _short(V.get("state"), 32),
        "reason": _safe_text(V.get("reason"), rules), "enabled": V.get("enabled") if isinstance(V.get("enabled"), bool) else None,
        "quota": {k: _num(q.get(k)) for k in ("pinned_est", "pin_budget", "priority_est", "priority_budget", "target")},
        "other_owners": _num(V.get("other_owners")),
        "pins": pins, "priority": prio,
        "removed": [{"kind": _short(x.get("kind"), 64), "why": _safe_text(x.get("why"), rules), "count": _num(x.get("count"))}
                    for x in V.get("removed") or () if isinstance(x, dict)],
        "sets": sets, "receipts": rc_pub, "private_receipts": rc_priv,
        "alarms": [{"name": _short(x.get("name"), 64), "since": _ts_iso(x.get("since")), "detail": _safe_text(x.get("detail"), rules)}
                   for x in V.get("alarms") or () if isinstance(x, dict)],
        "stale": None,
        # what this source carries at all: `ls --json` lists pins only, so "nothing kept longer", "no sets" and "no
        # receipts" would be untrue there; the page says "not reported here" instead
        "carried": dict({k: isinstance(V.get(k), list) for k in ("priority", "sets", "receipts", "removed", "alarms")},
                        reasons=any(isinstance(x, dict) and ("pin_reason" in x or "reason" in x) for x in V.get("pins") or ())),
        "state_ts": tags_state_ts(V, pins + prio),
    }
    for k_q, k_h in (("pinned_est", "pinned_est"), ("pin_budget", "pin_budget"), ("priority_est", "priority_est"),
                     ("priority_budget", "priority_budget")):
        if tv["quota"][k_q] is None:              # ls --json carries no quota: /health.tags has the numbers
            tv["quota"][k_q] = _num(ht.get(k_h))
    tv["quota"]["set_by"] = _short(q.get("set_by"), 64)
    if tv["quota"]["target"] is None:
        tv["quota"]["target"] = out["ferry"]["target"]
    tv["quota"]["trigger"] = out["ferry"]["trigger"]
    tv["private_count"] = sum(1 for r in pins + prio if r["private"])
    pub = [x for x in pins + prio if not x["private"]]
    jout["matched"] = sum(1 for x in pub if x["join_state"] == "joined")
    jout["of"] = len(pub)
    out["ferry_marks"] = tev.ferry_status()                   # again: the join above read the transcript anew
    out.update(view="ok", tags_view=tv, join=jout)
    return out


# ---------------------------------------------------------------- /api/v1/filters (the Filters tab)
#
# What a doorbell costs the mind: Ferry's rules (shape only), the kinds it has seen and discarded, and the
# main chain against each minimal lane, in tokens ESTIMATED from raw_chars. No saving is computed (whether a
# minimal answer paid off is not measured: v2 #36). A sender who is not a fleet mind is "a person": the name
# never leaves this server, and that kind's fire times are counted per day, no finer.

FLEET_SENDER_RE = re.compile(r"^[A-Z][A-Za-z0-9]{1,31}-[0-9a-f]{4}$")
FILTER_CHARS_PER_TOKEN = 4.0
FILTER_BASIS = "raw_chars ÷ 4 (Ferry's own chars-per-token)"
FILTER_WINDOW_S = 86400
MINIMAL_PREFIX = "main:minimal:"


def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def filter_lanes(msrc):
    """Request rows of the last 24 h (ending at the newest request row): main = stream == "main" EXACTLY, and
    one lane per stream == "main:minimal:<rule>" EXACTLY. Each point [ts, tokens_est or None]."""
    out = {"state": None, "basis": FILTER_BASIS, "window": None, "main": None, "minimal": {}, "raw_chars": False}
    if msrc is None:
        out["state"] = "not_configured"
        return out
    m = msrc.load()
    out["state"] = m.get("state")
    if m.get("state") != "ok":
        return out
    out["raw_chars"] = "raw_chars" in m["header"]
    reqs = []
    for r in m["rows"]:
        if r.get("event") != "request":
            continue
        t = parse_ts(r.get("ts_iso"))
        if t is None:
            continue
        rc = to_int(r.get("raw_chars"))
        reqs.append((t, request_stream(r), None if rc is None else rc / FILTER_CHARS_PER_TOKEN))
    if not reqs:
        return out
    t1 = max(t for t, _, _ in reqs)
    t0 = t1 - FILTER_WINDOW_S
    out["window"] = [t0, t1]
    lanes = {"main": []}
    for t, s, e in reqs:
        if t < t0 or s is None:
            continue
        if s == "main":
            lanes["main"].append([t, e])
        elif s.startswith(MINIMAL_PREFIX) and len(s) > len(MINIMAL_PREFIX):
            lanes.setdefault(s[len(MINIMAL_PREFIX):], []).append([t, e])
    for k, pts in lanes.items():
        pts.sort()
        v = {"n": len(pts), "median_est": _median([e for _, e in pts]), "points": pts[-2000:]}
        if k == "main":
            out["main"] = v
        else:
            out["minimal"][_short(k, 64)] = v
    return out


def filter_kinds(view_kinds, health_kinds, rules, mode="show"):
    out = []
    names = set()
    vk = view_kinds if isinstance(view_kinds, dict) else {}
    hk = health_kinds if isinstance(health_kinds, dict) else {}
    for k in list(vk) + [k for k in hk if k not in vk]:
        if not isinstance(k, str) or k in names:
            continue
        names.add(k)
        v = vk.get(k) if isinstance(vk.get(k), dict) else {}
        fleet, human, times = set(), False, []
        for f in v.get("fired") or ():
            snd, ts = None, None
            if isinstance(f, dict):
                snd, ts = f.get("sender", f.get("from")), f.get("ts")
            else:
                ts = f
            if isinstance(snd, str) and snd:
                if FLEET_SENDER_RE.match(snd):
                    fleet.add(snd)
                else:
                    human = True                     # the name stays here
            t = parse_ts(ts) if isinstance(ts, str) else _num(ts)
            if t is not None:
                times.append(t)
        times.sort()
        row = {"kind": _short(k, 64), "count": _num(v.get("count")) if "count" in v else _num(hk.get(k) if not isinstance(hk.get(k), dict) else hk[k].get("count")),
               "why": _safe_text(v.get("why"), rules), "copies": _num(v.get("copies")),
               "bytes_discarded": _num(v.get("bytes_discarded")), "tail_version": _short(v.get("tail_version"), 32),
               "keep_last": _num(v.get("keep_last")), "human_sender": human,
               "senders": sorted(fleet)[:8] + (["a person"] if human else []),
               "found": _num(v.get("found"))}
        if human:
            days = {}
            for t in times:
                d = iso(t)[:10]
                days[d] = days.get(d, 0) + 1
            row.update(fires=None, fires_by_day=days, example_ptr=None, last_day=iso(times[-1])[:10] if times else None)
        else:
            row.update(fires=[iso(t) for t in times[-200:]], fires_by_day=None,
                       # a pointer is a position: under withhold (or failed closed) it is not served
                       example_ptr=None if mode == "withhold" else _short(v.get("example_ptr", v.get("example")), 300),
                       last_day=iso(times[-1])[:10] if times else None)
        out.append(row)
    return out


def build_filters(cfg, tev, msrc):
    """/api/v1/filters: rules (shape only), kinds (a person's name never served), lanes, counts. No savings."""
    rules = tev.privacy.get()
    mode, msource = tags_privacy(rules)
    out = {"schema": SCHEMA3, "generated_at": time.time(), "privacy_mode": mode, "privacy_mode_source": msource,
           "view": None, "reason": None, "state": None, "rules": [], "kinds": [], "counts": None,
           "lanes": filter_lanes(msrc), "breakouts": None, "t23b_open": True, "configured_vs_loaded": None}
    if not cfg.ferry_port:
        out.update(view="could-not-look", reason="no Ferry port configured (--ferry-port or ~/preferences.json ferry.port)")
        return out
    h = fetch_ferry(cfg.ferry_port, "/health", limit=1 << 20)
    if h["state"] == "unreachable":
        out.update(view="could-not-look", reason="Ferry is not answering on :%d (%s)" % (cfg.ferry_port, h.get("error")))
        return out
    hd = h.get("data") if h.get("state") == "ok" and isinstance(h.get("data"), dict) else None
    if hd is None:
        out.update(view="could-not-look", reason="Ferry's /health answered %s" % (h.get("http_status") or h.get("state")))
        return out
    if no_tags_feature(h):
        out.update(view=NO_TAGS_FEATURE, state=None, reason="Ferry's /health has no \"tags\": this Ferry is from before filters")
        return out
    t = hd.get("tags")
    if not isinstance(t, dict):
        out.update(view="could-not-look", reason="Ferry's /health gives \"tags\" in a form this page does not know")
        return out
    out["state"] = _short(t.get("state"), 64)
    detail = t.get("rule_detail") if isinstance(t.get("rule_detail"), dict) else {}
    minimal = t.get("minimal_rules") if isinstance(t.get("minimal_rules"), dict) else {}
    names = [x for x in t.get("rules") or () if isinstance(x, str)]
    for n in names + [k for k in minimal if k not in names]:
        d = detail.get(n) if isinstance(detail.get(n), dict) else {}
        mr = minimal.get(n) if isinstance(minimal.get(n), dict) else None
        pol = d.get("policy") if d.get("policy") in ("minimal", "discard") else ("minimal" if mr else None)
        out["rules"].append({
            "name": _short(n, 64), "policy": pol,
            "source_prefix": _short(d.get("source_prefix"), 64), "wrapped": d.get("wrapped") if isinstance(d.get("wrapped"), bool) else None,
            "reply_tools": len(d["reply_tools"]) if isinstance(d.get("reply_tools"), list) else _num(d.get("reply_tools")),
            "tail_version": _short(d.get("tail_version"), 32),
            "pattern": None,                          # not exposed by Ferry yet (ask #1); shape only when it is
            "minimal": None if not mr else {"context": _short(mr.get("context"), 64), "loop_tools": _num(mr.get("loop_tools")),
                                            "inert": bool(mr.get("inert"))}})
    vk = None
    if out["state"] == "on":
        s = tags_source(cfg)
        if s["state"] == "ok":
            vk = s["V"].get("kinds")
    out["kinds"] = filter_kinds(vk, t.get("kinds"), rules, mode)
    pols = {r["name"]: r["policy"] for r in out["rules"]}
    out["counts"] = {"rules": len(out["rules"]),
                     "minimal": sum(1 for p in pols.values() if p == "minimal"),
                     "discard": sum(1 for p in pols.values() if p == "discard"),
                     "neither": sum(1 for k in out["kinds"] if k["kind"] not in pols)}
    out["view"] = "ok"
    return out


# ---------------------------------------------------------------- HTTP

KNOWN_HEALTH_KEYS = {
    "status", "enabled", "default_enabled", "trigger_tokens", "target_tokens",
    "summarizer_model", "curation_mode", "summarizer_mode", "upstream_url",
    "compression_count", "total_tokens_saved", "stored_compressions",
    "active_compressions", "curation_locked_out", "lockout_note",
    "tags",            # the tags block (Ferry tags, stage 0+): the Kept tab reads it when there is no /tags/view
}


PRONOUN_SLOTS = ("subject", "object", "possessive")


def parse_pronouns(v):
    """{"subject","object","possessive"} (free text, each <= 24 chars) from a dict or "a/b/c", else None.
    A slot left out stays null: the page uses the name in that slot."""
    if isinstance(v, str):
        parts = [x.strip() for x in v.split("/")]
        v = dict(zip(PRONOUN_SLOTS, parts)) if any(parts) else None
    if not isinstance(v, dict):
        return None
    out = {}
    for k in PRONOUN_SLOTS:
        x = v.get(k)
        x = re.sub(r"[\x00-\x1f\x7f<>]", "", x).strip()[:24] if isinstance(x, str) else ""
        out[k] = x or None
    return out if out["subject"] else None


def default_mind():
    """The account name, as the default --mind. POSIX: pwd; Windows (no pwd): getpass (spec 43 D.2, feba090)."""
    try:
        if pwd is not None and hasattr(os, "getuid"):
            return pwd.getpwuid(os.getuid()).pw_name
        import getpass
        return getpass.getuser()
    except (KeyError, OSError, ImportError):
        return "this mind"


def read_identity(cfg):
    """v0.4: who this page is about, as config. Glyph and colour come from flags/env, else from the
    mind's web-mirror profile (~/.claude-mirror/profile.json), else blank. The profile's state is
    named apart (ok / absent / unreadable / not_configured) and never treated as broken."""
    prof = {"path": cfg.profile or None}
    pdata = {}
    if not cfg.profile:
        prof["state"] = "not_configured"
    else:
        try:
            with open(cfg.profile, "rb") as f:
                raw = json.loads(f.read(65536))
            pdata = raw if isinstance(raw, dict) else {}
            prof["state"] = "ok"
        except FileNotFoundError:
            prof["state"] = "absent"
        except (OSError, ValueError) as e:
            prof["state"] = "unreadable"
            prof["error"] = type(e).__name__
    def clean(v, n):
        return v.strip()[:n] if isinstance(v, str) and v.strip() else None
    hexc = lambda v: v if v and re.match(r"^#[0-9A-Fa-f]{3}([0-9A-Fa-f]{3})?$", v) else None
    flag_color = hexc(clean(cfg.color, 16))     # only a hex colour reaches the page's CSS
    color = flag_color or hexc(clean(pdata.get("color"), 16))
    glyph = clean(cfg.glyph, 8) or clean(pdata.get("glyph"), 8)
    # v0.5: pronouns are the mind's to declare, in its OWN profile ("pronouns": {"subject", "object",
    # "possessive"}), or --pronouns / FERRY_UI_PRONOUNS ("she/her/her"). Unset = none: the page uses the name.
    flag_pr = parse_pronouns(getattr(cfg, "pronouns", None))
    prof_pr = parse_pronouns(pdata.get("pronouns"))
    pronouns = flag_pr or prof_pr
    human = clean(getattr(cfg, "human", None), 40)
    return {
        "mind": cfg.mind,
        "mind_label": cfg.mind_label,
        "glyph": glyph,
        "color": color,
        "glyph_source": "flag/env" if clean(cfg.glyph, 8) else ("profile" if glyph else None),
        "color_source": "flag/env" if flag_color else ("profile" if color else None),
        "pronouns": pronouns,
        "pronouns_source": "flag/env" if flag_pr else ("profile" if prof_pr else None),
        "human": human,
        "human_pronouns": parse_pronouns(getattr(cfg, "human_pronouns", None)),
        "web_mark": HUMAN_WEB_MARK,
        "human_match": HUMAN_MATCH,
        "profile": prof,
    }


def context_now(tev):
    """The latest exact main-chain reading (the same number /events and /window call latest_reading),
    for the shell's battery. Uses the cached derivation; no new parse."""
    if not tev.path:
        return {"state": "not_configured"}
    try:
        with tev.view_lock:
            st, d = tev.derive()
    except Exception as e:  # never echo data
        return {"state": "error", "error": type(e).__name__}
    if d is None or not d.get("readings"):
        return {"state": (st or {}).get("state") or "no_reading"}
    r = d["readings"][-1]
    return {"state": "ok", "t": r["ts"], "ctx": r["ctx"], "seq": r["first"], "model": r["model"],
            "basis": "latest exact main-chain reading in the transcript (input + cache_creation + cache_read)"}


def build_meta(cfg, msrc, wsrc, health, tev=None):
    m = msrc.load()
    h = health.get()
    meta = {
        "schema": SCHEMA, "server_version": SERVER_VERSION, "generated_at": time.time(),
        "mind": cfg.mind,
        "identity": read_identity(cfg),
        "sources": {
            "metrics": {k: m.get(k) for k in ("state", "path", "bytes", "mtime", "torn_last_line", "error")},
            "transcript": {"configured": bool(cfg.transcript)},
            "health": h,
        },
        "declared": {
            "window": cfg.window,
            "window_label": "declared, not measured (--window flag; Ferry does not know the window)",
        },
        "setpoints": {},
        "requires": [
            {"what": "Reserved output buffer", "requires": "output reserve from max_tokens (not logged yet)"},
            {"what": "Measured window cap", "requires": "Ferry knows the model window (window column is FERRY_WINDOW env, a label only)"},
            {"what": "Set-point changes between restarts", "requires": "a metrics row on every set-point change (only proxy_start carries them today)"},
            {"what": "Per-session on/off", "requires": "per-session state in /health"},
        ],
    }
    if h.get("state") == "ok":
        d = h["data"]
        meta["sources"]["health"]["unknown_keys"] = sorted(k for k in d if k not in KNOWN_HEALTH_KEYS)
    if m.get("state") == "ok":
        meta["sources"]["metrics"]["rows"] = len(m["rows"])
        hdr = m["header"]
        meta["sources"]["metrics"]["unknown_columns"] = [c for c in hdr if c not in EXPECTED_COLUMNS]
        meta["sources"]["metrics"]["missing_columns"] = [c for c in EXPECTED_COLUMNS if c not in hdr]
        ps = [r for r in m["rows"] if r.get("event") == "proxy_start"]
        if ps:
            last = ps[-1]
            p = parse_params(last.get("note"))
            meta["setpoints"]["proxy_start"] = {
                "ts": last.get("ts_iso"), "seq": to_int(last.get("seq")),
                "trigger": to_int(p.get("trigger")), "target": to_int(p.get("target")),
                "params": p,
            }
    if h.get("state") == "ok":
        d = h["data"]
        meta["setpoints"]["health"] = {"trigger": d.get("trigger_tokens"),
                                       "target": d.get("target_tokens")}
    a, b = meta["setpoints"].get("proxy_start"), meta["setpoints"].get("health")
    if a and b:
        meta["setpoints"]["agree"] = (a["trigger"] == b["trigger"] and a["target"] == b["target"])
    if cfg.transcript:
        try:
            st = os.stat(cfg.transcript)
            meta["sources"]["transcript"].update({"state": "ok", "bytes": st.st_size, "mtime": st.st_mtime})
        except FileNotFoundError:
            meta["sources"]["transcript"]["state"] = "absent"
        except OSError as e:
            meta["sources"]["transcript"].update({"state": "unreadable", "error": type(e).__name__})
    if tev is not None:
        meta["context"] = context_now(tev)
        meta["privacy"] = tev.privacy.get().describe()
        meta["ferry_marks"] = tev.ferry_status()
    return meta


STATIC_TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
                ".html": "text/html; charset=utf-8", ".json": "application/json",
                ".svg": "image/svg+xml"}


def make_handler(cfg, msrc, wsrc, health, tev, asrc, join=None):
    class H(BaseHTTPRequestHandler):
        server_version = "ferry-p1/" + SERVER_VERSION
        sys_version = ""

        def log_message(self, fmt, *args):
            # Request line and status only. Never bodies.
            if cfg.quiet:
                return
            sys.stderr.write("%s %s\n" % (iso(time.time()), fmt % args))

        def _send(self, code, body, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if getattr(self, "_gz", False):
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
                self._gz = False
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                             "script-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                             "connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, obj, code=200):
            if isinstance(obj, dict) and "server_version" not in obj:
                obj["server_version"] = SERVER_VERSION
            body = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()
            if len(body) > 8192 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
                self._gz = True
                body = gzip.compress(body, 6)
            self._send(code, body, "application/json; charset=utf-8")

        def _static(self, rel):
            """Serve tabs/<file> or a top-level *.js/*.css from HERE. Names only; no traversal."""
            parts = rel.split("/")
            if not all(re.match(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,100}$", p) for p in parts):
                return self._json({"schema": SCHEMA3, "error": "not found"}, 404)
            if not (len(parts) == 1 and parts[0].endswith((".js", ".css"))) and \
                    not (len(parts) == 2 and parts[0] == "tabs"):
                return self._json({"schema": SCHEMA3, "error": "not found"}, 404)
            ext = os.path.splitext(parts[-1])[1]
            ctype = STATIC_TYPES.get(ext)
            path = os.path.realpath(os.path.join(HERE, *parts))
            if ctype is None or not path.startswith(os.path.realpath(HERE) + os.sep) \
                    or not os.path.isfile(path):
                return self._json({"schema": SCHEMA3, "error": "not found"}, 404)
            with open(path, "rb") as f:
                body = f.read()
            return self._send(200, body, ctype)

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            try:
                if u.path in ("/", "/index.html"):
                    with open(os.path.join(HERE, "index.html"), "rb") as f:
                        body = f.read()
                    return self._send(200, body, "text/html; charset=utf-8")
                if u.path == "/api/v1/meta":
                    return self._json(build_meta(cfg, msrc, wsrc, health, tev))
                if u.path == "/api/v1/series":
                    m = msrc.load()
                    if m.get("state") != "ok":
                        return self._json({"schema": SCHEMA, "generated_at": time.time(),
                                           "source": {k: m.get(k) for k in ("state", "error")},
                                           "main": [], "other_streams": [], "events": [],
                                           "curations": []})
                    since = None
                    if "since" in q:
                        try:
                            since = float(q["since"][0])
                        except ValueError:
                            pass
                    mp = 4000
                    if "max_points" in q:
                        try:
                            mp = max(0, int(q["max_points"][0]))
                        except ValueError:
                            pass
                    return self._json(build_series(m, since=since, max_points=mp, witness=witness_readings(wsrc),
                                                   own=curations_of(msrc, wsrc)))
                if u.path == "/api/v1/witness":
                    rng = q.get("range", ["ferry"])[0]
                    rng = rng if rng in ("ferry", "all") else "ferry"
                    return self._json(build_witness(wsrc, msrc, rng))
                if u.path == "/api/v1/events":
                    after = None
                    if "after_i" in q:
                        try:
                            after = int(q["after_i"][0])
                        except ValueError:
                            pass
                    fields = None
                    if "fields" in q:
                        fields = [f for f in q["fields"][0].split(",") if re.match(r"^[a-z_]{1,32}$", f)]
                    return self._json(build_events(tev, msrc, after, fields))
                if u.path.startswith("/api/v1/event/"):
                    try:
                        seq = int(u.path[len("/api/v1/event/"):])
                    except ValueError:
                        return self._json({"schema": SCHEMA3, "server_version": SERVER_VERSION,
                                           "error": "seq must be an integer"}, 400)
                    code, obj = render_event(tev, seq)
                    return self._json(obj, code)
                if u.path == "/api/v1/window":
                    return self._json(build_window(tev, msrc, asrc, cfg))
                if u.path == "/api/v1/archive":
                    return self._json(build_archive(asrc, tev, msrc))
                if u.path == "/api/v1/voice":
                    return self._json(build_voice(tev, msrc))
                if u.path == "/api/v1/tags":
                    return self._json(build_tags(cfg, tev, join or TagJoin(tev, PageKeyModule(cfg)), msrc))
                if u.path == "/api/v1/filters":
                    return self._json(build_filters(cfg, tev, msrc))
                if u.path == "/favicon.ico":
                    return self._send(204, b"", "image/x-icon")
                if u.path == "/healthz":
                    return self._send(200, b"ok\n", "text/plain")
                if u.path.startswith("/tabs/") or (u.path.count("/") == 1 and
                                                   u.path.endswith((".js", ".css"))):
                    return self._static(u.path.lstrip("/"))
                return self._json({"schema": SCHEMA, "error": "not found"}, 404)
            except Exception as e:  # never echo data in an error
                return self._json({"schema": SCHEMA, "error": type(e).__name__}, 500)

        def do_POST(self):
            self._json({"schema": SCHEMA, "error": "read-only"}, 405)

        do_PUT = do_DELETE = do_PATCH = do_POST

    return H


class _Server(ThreadingHTTPServer):
    # The page opens every tab module, stylesheet and its first API calls at once (seven tabs: ~20 requests).
    # The socketserver default backlog of 5 refused some of them on a loaded box ("Failed to fetch
    # dynamically imported module", 2026-12-25, load 23 on 4 cores): a larger listen queue, nothing else.
    request_queue_size = 64


def warm(own):
    try:
        own.get()
    except Exception as e:  # never echo data; the first request looks again and says what is wrong
        sys.stderr.write("own view at start: %s\n" % type(e).__name__)


def main(argv=None):
    global HUMAN_WEB_MARK, HUMAN_MATCH
    ap = argparse.ArgumentParser(description="Ferry P1, corrected: per-mind context-over-time page (read-only).")
    ap.add_argument("--data-dir", default=os.path.expanduser("~/ferry-data"))
    ap.add_argument("--transcript", default=None,
                    help="Claude Code session .jsonl for the second witness (usage numbers only)")
    ap.add_argument("--ferry-port", type=int, default=None,
                    help="Ferry proxy port; only GET /health is read (default: ~/preferences.json "
                         "ferry.port; absent = Ferry shown as 'could not look')")
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=22062)
    ap.add_argument("--window", type=int, default=1000000,
                    help="DECLARED model window, drawn as 'declared, not measured' (default 1,000,000 for opus[1m])")
    env = os.environ.get
    ap.add_argument("--mind", default=env("FERRY_UI_MIND"),
                    help="the mind's full name (env FERRY_UI_MIND; default: unix user)")
    ap.add_argument("--mind-label", default=env("FERRY_UI_MIND_LABEL"),
                    help="short name in labels (env FERRY_UI_MIND_LABEL; default: --mind without a -xxxx suffix)")
    ap.add_argument("--glyph", default=env("FERRY_UI_GLYPH"),
                    help="the mind's mark (env FERRY_UI_GLYPH; default: from --profile)")
    ap.add_argument("--color", default=env("FERRY_UI_COLOR"),
                    help="the mark's colour, #hex (env FERRY_UI_COLOR; default: from --profile)")
    ap.add_argument("--profile", default=env("FERRY_UI_PROFILE", os.path.expanduser("~/.claude-mirror/profile.json")),
                    help="web-mirror profile with glyph and color (env FERRY_UI_PROFILE; '' = none)")
    ap.add_argument("--pronouns", default=env("FERRY_UI_PRONOUNS"),
                    help="the mind's pronouns, subject/object/possessive, e.g. she/her/her (env FERRY_UI_PRONOUNS; "
                         "default: \"pronouns\" in --profile; unset = none, the page uses the name)")
    ap.add_argument("--human", default=env("FERRY_UI_HUMAN", ""),
                    help="the collaborator's name (env FERRY_UI_HUMAN; unset = the page says \"collaborator\")")
    ap.add_argument("--human-pronouns", default=env("FERRY_UI_HUMAN_PRONOUNS"),
                    help="the collaborator's pronouns, subject/object/possessive (env FERRY_UI_HUMAN_PRONOUNS; "
                         "unset = none, the page uses the name)")
    ap.add_argument("--web-mark", default=env("FERRY_UI_WEB_MARK"),
                    help="marker that makes a peer message the human's, via the web bridge "
                         "(env FERRY_UI_WEB_MARK; default empty = off)")
    ap.add_argument("--human-match", default=env("FERRY_UI_HUMAN_MATCH"),
                    help="a doorbell whose from= contains this (case-insensitive) is the human's "
                         "(env FERRY_UI_HUMAN_MATCH; default empty = off)")
    ap.add_argument("--preferences", default=env("FERRY_UI_PREFERENCES", os.path.expanduser("~/preferences.json")),
                    help="the mind's own preferences.json, whose \"observatory\" block declares private and safe paths "
                         "(env FERRY_UI_PREFERENCES; default ~/preferences.json; absent = show)")
    ap.add_argument("--privacy-required", action="store_true",
                    default=(env("FERRY_UI_PRIVACY_REQUIRED") or "").strip().lower() not in ("", "0", "false", "no"),
                    help="this mind declared privacy: a preferences.json or \"observatory\" block that is missing, "
                         "unreadable or invalid withholds (fail closed), always, from startup (env "
                         "FERRY_UI_PRIVACY_REQUIRED=1). Without it, an unreadable block withholds only once a valid "
                         "block has been read since the server started")
    ap.add_argument("--ferry-repo", default=env("FERRY_UI_FERRY_REPO"),
                    help="the clone the mind's Ferry runs from; its proxy/pagekey.py joins Ferry's pins to transcript "
                         "lines (env FERRY_UI_FERRY_REPO; default: ~/preferences.json ferry.repo, else the clone "
                         "Ferry's SessionStart hook runs; none found = the join could not look)")
    ap.add_argument("--allow-remote", action="store_true",
                    help="permit a non-loopback --bind (the page serves this mind's context sizes)")
    ap.add_argument("--quiet", action="store_true")
    cfg = ap.parse_args(argv)
    if cfg.mind is None:
        cfg.mind = default_mind()
    if not cfg.mind_label:
        cfg.mind_label = re.sub(r"-[0-9a-f]{4}$", "", cfg.mind) or cfg.mind
    HUMAN_WEB_MARK = cfg.web_mark or ""
    HUMAN_MATCH = (cfg.human_match or "").strip().lower()
    if cfg.ferry_port is None:
        cfg.ferry_port = ferry_port_from_prefs()
    try:
        loop = ipaddress.ip_address(cfg.bind).is_loopback
    except ValueError:
        loop = cfg.bind == "localhost"
    if not loop and not cfg.allow_remote:
        ap.error("refusing non-loopback --bind %s without --allow-remote" % cfg.bind)
    msrc = MetricsSource(os.path.join(cfg.data_dir, "metrics.csv"))
    wsrc = WitnessSource(cfg.transcript)
    health = Health(cfg.ferry_port)
    base = PrivacySource(cfg.preferences, required=cfg.privacy_required)
    base.get()                         # read at startup: "ever seen a block" counts from the server's start
    marks = FerryMarks(cfg)            # Ferry's private marks bind every tab (M1)
    privacy = FerryDefaultPrivacy(base, marks)
    pk = PageKeyModule(cfg)
    tev = TranscriptEvents(cfg.transcript, privacy)
    tev.witness = wsrc                 # /events classifies shrinks with /witness's own table (one classifier)
    tev.ferry, tev.pk = marks, pk
    asrc = ArchiveSource(cfg.data_dir, privacy)
    asrc.own = msrc.own = OwnView(tev, asrc, msrc, wsrc, pk)
    join = TagJoin(tev, pk)
    srv = _Server((cfg.bind, cfg.port), make_handler(cfg, msrc, wsrc, health, tev, asrc, join))
    srv.daemon_threads = True
    # whose curations these are costs seconds once per start (every page of the transcript and the archive is hashed): done now, not
    # by the first visitor. A request meanwhile waits for this same reading (OwnView.get holds the locks), never starts another
    threading.Thread(target=warm, args=(asrc.own,), daemon=True, name="own-view").start()
    sys.stderr.write("ferry-p1 %s on http://%s:%d/ (data %s, transcript %s, ferry /health %s)\n" % (
        SERVER_VERSION, cfg.bind, srv.server_address[1], cfg.data_dir,
        "configured" if cfg.transcript else "not configured",
        (":%d" % cfg.ferry_port) if cfg.ferry_port else "not configured"))
    host = "[%s]" % cfg.bind if ":" in cfg.bind else cfg.bind
    # The URL to open, on stdout.
    sys.stdout.write("http://%s:%d/\n" % (host, srv.server_address[1]))
    sys.stdout.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
