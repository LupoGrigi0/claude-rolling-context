#!/usr/bin/env python3
"""The `tag` metrics event exists and keeps the contract (ferry-tags DESIGN §5
"Receipts in metrics"; ship card T38, stage 0: the EVENTS half).

Stage 0 declares the event and the helper that writes it; nothing in the proxy
calls it yet. What this file pins:

  A. contract -- "tag" in EVENTS; the header is UNCHANGED (HEADER_LINE equals
     the 15-column contract string, equals the first line a fresh writer
     writes, equals core/fetch.py's own copy); TAG_FIELDS are the nine §5
     names in order and none collides with a CSV column.
  B. tag_row -- exactly one row, event "tag", contract width, session/stream
     filled, every numeric column BLANK (not 0), the note parses back to
     exactly the fields given in TAG_FIELDS order, 0 written as "0", None
     omitted, seq monotonic; a tag row never enters a request delta chain.
  C. off-contract names -- the writer's existing warnings fire for a bogus
     field and a misspelled event; tag_row refuses a bogus field and writes
     nothing.
  D. control -- EVENTS planted WITHOUT "tag": tag_row raises and the row count
     is unchanged. If the event were dropped from the contract, the helper
     fails at the call site instead of writing an off-contract row.

Runs anywhere: stdlib, a temp dir, no proxy, no network.
"""
import shutil
import atexit
import csv
import logging
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "proxy"))
sys.path.insert(0, str(REPO / "core"))
import metrics  # noqa: E402
from metrics import (EVENTS, HEADER, HEADER_LINE, TAG_EVENT, TAG_FIELDS,  # noqa: E402
                     MetricsWriter, tag_note, tag_row)
import fetch as core_fetch  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({ctx})" if ctx else ""))


# The contract pin, spelled out here as well as in test_metrics.py: a reader
# that opens metrics.csv tomorrow must find THIS first line.
CONTRACT_HEADER = ("ts_iso,event,cycle,context_tokens,tokens_in,tokens_evicted,"
                   "archive_lines,archive_bytes,carry_chars,model,window,note,"
                   "seq,session,stream")
NUMERIC = ("cycle", "context_tokens", "tokens_in", "tokens_evicted",
           "archive_lines", "archive_bytes", "carry_chars")

root = Path(tempfile.mkdtemp(prefix="ferry-tagevent-"))

def _keep_or_remove_root():
    """The temp root goes at exit; it is KEPT, path printed, only when a check failed
    (stage-0 review finding 10: every run left its mkdtemp root behind)."""
    if globals().get("failed", 1):      # a crash before the counters exist keeps the dir too
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


atexit.register(_keep_or_remove_root)

path = root / "metrics.csv"


def rows():
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.reader(f))


def dict_rows():
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def parse_note(note):
    return [tuple(kv.split("=", 1)) for kv in note.split("; ")] if note else []


# --- A. contract --------------------------------------------------------------
print("A. contract")
check("'tag' is a contract event", "tag" in EVENTS and TAG_EVENT == "tag", EVENTS)
check("the contract event set is test_metrics' pin plus 'tag'",
      set(EVENTS) == {"proxy_start", "request", "probe", "curation", "archive_write",
                      "fetch", "restart", "error", "gate", "plan", "alarm", "alive", "tag"}, EVENTS)
check("HEADER_LINE is the 15-column contract string (no new column for tag rows)",
      HEADER_LINE == CONTRACT_HEADER, HEADER_LINE)
w = MetricsWriter(path)
w.row("proxy_start", note="mode=test")
check("a fresh writer's first line IS HEADER_LINE",
      path.read_text(encoding="utf-8").splitlines()[0] == HEADER_LINE)
check("core/fetch.py's METRICS_HEADER equals metrics.HEADER (the two copies agree)",
      list(core_fetch.METRICS_HEADER) == list(HEADER), getattr(core_fetch, "METRICS_HEADER", None))
check("TAG_FIELDS are the nine DESIGN §5 receipt fields, in order",
      TAG_FIELDS == ("op", "op_id", "owner", "applied_ts", "applied_at_ord",
                     "withheld_est", "mapped_in_est", "outcome", "provenance"), TAG_FIELDS)
check("no TAG_FIELD collides with a CSV column name",
      not set(TAG_FIELDS) & set(HEADER), set(TAG_FIELDS) & set(HEADER))

# --- B. tag_row ---------------------------------------------------------------
print("B. tag_row")
before = len(rows())
note = tag_row(w, session="sess-1", stream="main", op="pin", op_id="op-7", owner="sess-1|main",
               applied_ts="2026-12-13T00:00:00Z", applied_at_ord=1402, withheld_est=388012,
               mapped_in_est=0, outcome="applied", provenance="declared:human:lupo")
after = rows()
check("tag_row writes exactly one row", len(after) == before + 1, (before, len(after)))
last = after[-1]
check("the row's event is 'tag'", last[1] == "tag", last[1])
check("the row has the contract width", len(last) == len(HEADER), len(last))
d = dict_rows()[-1]
check("session and stream columns are filled like a request row's",
      d["session"] == "sess-1" and d["stream"] == "main", (d["session"], d["stream"]))
check("every numeric column is BLANK (not 0): a tag row carries no measurement",
      all(d[c] == "" for c in NUMERIC), {c: d[c] for c in NUMERIC})
check("the note parses back to exactly the fields given, in TAG_FIELDS order",
      parse_note(d["note"]) == [("op", "pin"), ("op_id", "op-7"), ("owner", "sess-1|main"),
                                ("applied_ts", "2026-12-13T00:00:00Z"), ("applied_at_ord", "1402"),
                                ("withheld_est", "388012"), ("mapped_in_est", "0"),
                                ("outcome", "applied"), ("provenance", "declared:human:lupo")],
      d["note"])
check("mapped_in_est=0 is written as '0' (zero is a value; blank is absence)",
      "mapped_in_est=0" in d["note"], d["note"])
check("tag_row returns the note it wrote", note == d["note"], (note, d["note"]))
seqs = [int(r["seq"]) for r in dict_rows()]
check("seq is monotonic across the tag row", seqs == sorted(seqs) and len(set(seqs)) == len(seqs), seqs)

tag_row(w)
d = dict_rows()[-1]
check("tag_row with no fields is a legal row with an empty note",
      d["event"] == "tag" and d["note"] == "" and len(rows()[-1]) == len(HEADER), d)
tag_row(w, op="yeet", outcome="refused:budget", owner=None)
d = dict_rows()[-1]
check("a partial row carries only what was given; None is omitted",
      d["note"] == "op=yeet; outcome=refused:budget", d["note"])
check("tag_note alone renders in TAG_FIELDS order regardless of call order",
      tag_note(outcome="queued", op="ka-thunk", op_id="op-9") == "op=ka-thunk; op_id=op-9; outcome=queued")

# tag rows must not enter the request delta chain (tokens_in = delta since the
# previous REQUEST of the same stream).
w.row("request", session="s2", stream_key="k", stream="main", context_tokens=1000)
tag_row(w, session="s2", stream="main", op="pin", outcome="applied")
w.row("request", session="s2", stream_key="k", stream="main", context_tokens=1500)
d = dict_rows()[-1]
check("a request row after a tag row still gets tokens_in = delta from the previous REQUEST",
      d["event"] == "request" and d["tokens_in"] == "500", d["tokens_in"])

# --- C. off-contract names ----------------------------------------------------
print("C. off-contract names")


class Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


cap = Capture()
mlog = logging.getLogger(metrics.log.name) if hasattr(metrics, "log") else logging.getLogger()
mlog.addHandler(cap)
mlog.setLevel(logging.DEBUG)
n0 = len(rows())
w.row("tag", bogus_field=7)
check("raw writer.row('tag', bogus_field=7) warns 'ignoring unknown field(s)' naming it",
      any("ignoring unknown field" in l and "bogus_field" in l for l in cap.lines), cap.lines[-2:])
check("...and the row is still written with intact columns",
      len(rows()) == n0 + 1 and len(rows()[-1]) == len(HEADER))
cap.lines.clear()
w.row("tagg")
check("writer.row('tagg') warns 'off-contract event' and the quoted contract names tag",
      any("off-contract event 'tagg'" in l and "tag" in l.split("contract:")[-1] for l in cap.lines),
      cap.lines[-2:])
n1 = len(rows())
try:
    tag_row(w, bogus_field=7)
    raised = None
except ValueError as e:
    raised = str(e)
check("tag_row(w, bogus_field=7) raises ValueError naming the field",
      raised is not None and "bogus_field" in raised, raised)
check("...and writes nothing", len(rows()) == n1, (n1, len(rows())))
mlog.removeHandler(cap)

# --- D. control ---------------------------------------------------------------
print("D. control")
n2 = len(rows())
_real = metrics.EVENTS
metrics.EVENTS = tuple(e for e in _real if e != "tag")      # the plant
try:
    try:
        tag_row(w, op="pin", outcome="applied")
        raised = None
    except ValueError as e:
        raised = str(e)
    check("control: EVENTS planted without 'tag' -> tag_row raises ValueError quoting 'tag'",
          raised is not None and "'tag'" in raised, raised)
    check("control: ...and the row count is unchanged (nothing off-contract was written)",
          len(rows()) == n2, (n2, len(rows())))
finally:
    metrics.EVENTS = _real
check("plant restored: 'tag' is back in EVENTS and tag_row writes again",
      "tag" in metrics.EVENTS and (tag_row(w, op="pin", outcome="applied") or True)
      and len(rows()) == n2 + 1)
check("every row in the file has the contract width",
      all(len(r) == len(HEADER) for r in rows()), [len(r) for r in rows()])

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
