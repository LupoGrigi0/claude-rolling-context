"""SYNTHETIC fixture for the shrink-attribution rows (T1..T4, TA): a main chain of given readings, Ferry's
curation rows, nothing else. Every text is a fixed filler sentence; there is no real transcript content.

    build(root, readings, curations, target=600000, trigger=800000, metrics=True)
      readings  : [(dt_seconds, ctx, model)]   one main-loop call each (dt from T0)
      curations : [(dt_seconds, cycle)]        Ferry curation rows in metrics.csv
    -> {"data", "transcript", "t": [absolute reading times], "cur_t": [absolute curation times]}
"""
import csv
import json
import os

import fixture as F

T0 = 1797120000.0            # 2026-12-13T00:00:00Z
MODEL_A, MODEL_B = "claude-test", "claude-test-next"
FILLER = "a synthetic sentence about boats and bridges."


def build(root, readings, curations=(), target=600000, trigger=800000, metrics=True):
    data = os.path.join(root, "ferry-data")
    os.makedirs(data, exist_ok=True)
    recs, parent, n = [], None, 0
    ts = []
    for k, (dt, ctx, model) in enumerate(readings):
        t = T0 + dt
        ts.append(t)
        n += 1
        uid = "tu-%04d" % n
        recs.append({"type": "user", "uuid": uid, "parentUuid": parent, "isSidechain": False, "sessionId": "s-tide",
                     "timestamp": F.iso(t - 3), "origin": {"kind": "human"},
                     "message": {"role": "user", "content": FILLER}})
        parent = uid
        n += 1
        aid = "tu-%04d" % n
        recs.append({"type": "assistant", "uuid": aid, "parentUuid": parent, "isSidechain": False,
                     "sessionId": "s-tide", "timestamp": F.iso(t), "requestId": "req_tide_%03d" % k,
                     "message": {"role": "assistant", "model": model, "id": "msg_tide_%03d" % k,
                                 "stop_reason": "end_turn", "content": [{"type": "text", "text": FILLER}],
                                 "usage": {"input_tokens": 3, "cache_creation_input_tokens": 200,
                                           "cache_read_input_tokens": ctx - 203, "output_tokens": 20}}})
        parent = aid
    tr = os.path.join(root, "t.jsonl")
    with open(tr, "w") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")
    cur_t = [T0 + dt for dt, _ in curations]
    if metrics:
        rows = [{"ts_iso": F.iso(T0 - 600), "event": "proxy_start",
                 "note": "mode=ferry, trigger=%d, target=%d" % (trigger, target)}]
        for (dt, ctx, model) in readings:
            rows.append({"ts_iso": F.iso(T0 + dt - 1), "event": "request", "context_tokens": str(ctx),
                         "model": model, "note": "", "stream": "main", "session": "s-tide"})
        for dt, cyc in curations:
            rows.append({"ts_iso": F.iso(T0 + dt), "event": "curation", "cycle": str(cyc),
                         "context_tokens": str(trigger + 10000), "tokens_evicted": "200000", "note": "turns=4",
                         "stream": "main"})          # a newer Ferry says whose it is
        rows.sort(key=lambda r: r["ts_iso"])
        for i, r in enumerate(rows, 1):
            r["seq"] = str(i)
        from server import EXPECTED_COLUMNS
        cols = list(EXPECTED_COLUMNS) + ["session", "stream"]
        with open(os.path.join(data, "metrics.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow({c: r.get(c, "") for c in cols})
    return {"data": data, "transcript": tr, "t": ts, "cur_t": cur_t}


def serve(root, x, page=True, endpoints=False):
    """Start the server on x; return (witness, events, dom-or-skip-reason, endpoints-or-None)."""
    s = F.Server(x["data"], x["transcript"], args=["--mind", "Synthetic-0000"])
    try:
        _, w = s.json("/api/v1/witness?range=all")
        _, e = s.json("/api/v1/events")
        eps = F.endpoints(s) if endpoints else None
        dom = None
        if page:
            dom = F.cdp("text", s.port)["results"]
        return w, e, dom, eps
    finally:
        s.stop()


def synthetic_drops(events):
    """The Events tab's drop records, keyed by their reading time."""
    return {round(e["ts"], 3): e for e in events.get("events", []) if e.get("synthetic")}


def assert_agree(tc, w, e):
    """Witness kind == Events kind (and the same matched curation) for EVERY witness shrink."""
    drops = synthetic_drops(e)
    tc.assertTrue(w["shrinks"], "the fixture must have shrinks")
    for sh in w["shrinks"]:
        ev = drops.get(round(sh["t"], 3))
        tc.assertIsNotNone(ev, "Events has no drop at the witness shrink t=%s" % sh["t"])
        tc.assertEqual(ev["kind"], sh["kind"], "witness and Events disagree at t=%s" % sh["t"])
        tc.assertEqual(ev.get("curation_ts"), sh["curation_ts"], "matched curation differs at t=%s" % sh["t"])
        tc.assertEqual(ev["type"] == "ferry-index", sh["kind"] == "ferry")
