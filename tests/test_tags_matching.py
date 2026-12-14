#!/usr/bin/env python3
"""T4: the overlay never reaches the curation key. Curate, remove a ring, resend the
RAW history: the curated prefix is injected (row `injected`, body starts with
SUMMARY_MARKER), because the key was taken from the raw list, not from the wire.

Stage-1 review (31-STAGE-1-REVIEW-FINDINGS.json, high #2): no suite curated AND
overlaid -- the core suite's proxy runs at trigger 800,000 against a stub reporting
1,000 tokens and never curates -- so plant P14-class changes to what feeds the key
went unmeasured. Here a real proxy (tags on, trigger 800,000 / target 600,000) talks
to a stub that reports 900,000 input tokens for any history over 300 messages:

  history H = slab(3) + three rings + slab(200) + event        (413 messages)
  request A: H                 -> 409 reach the stub (w1, w2 removed: the overlay is
                                  live) AND the response is over the trigger: Ferry
                                  curates H in the background (metrics row `plan`).
                                  The rings sit in the first third, the part that
                                  gets summarised.
  request B: H + one new turn  -> the stored prefix matches the RAW hashes: the body's
                                  first message starts with SUMMARY_MARKER, fewer
                                  messages than raw, the request row carries
                                  `injected`; proxy-state.json's original_hashes
                                  CONTAIN the hashes of the ring pages the overlay had
                                  removed from A's wire (the key is the raw list).

CONTROL (must fail the claim): a planted server.py where the overlay IS fed to the key
(`current_messages = _wire` after the overlay). It still curates (row `plan`), but the
key is the wire's hash chain -- w1 and w2 are missing from it -- so it is not a
contiguous run of the raw request's hashes: request B is NOT injected (first message
is the raw one, no `injected` mark) and original_hashes lack the ring hashes.

Plants are refused unless the needle occurs exactly once. Private temp root, removed at
exit unless a check failed. Ports: stub on 0, proxies on free ports. Known flake window:
the archive file is named by the UTC date (a run crossing midnight).
Hark, 2026-12-13. Design v1 §3.6 (wire-only overlay; `current_messages` feeds the key), card T4.
"""
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
from _tags_fixtures import ring_group, slab, event, payload, block_for  # noqa: E402
from pagekey import hash_messages  # noqa: E402
from compressor import SUMMARY_MARKER  # noqa: E402
import _tags_proxy as px  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:400]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-tags-matching-"))
PROCS = []


def teardown():
    px.stop_all(PROCS)
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


HIST = slab(3) + ring_group("w1") + ring_group("w2") + ring_group("w3") + slab(200, "s", 100) + event("go")
RAW_N = len(HIST)                                                  # 413
WIRE_N = RAW_N - 4                                                 # w1, w2 removed
RING_HASHES = hash_messages(HIST)[6:10]                            # the four pages of w1 and w2
HIST_B = HIST[:-1] + [{"role": "assistant", "content": [{"type": "text", "text": "ok go"}]}] + slab(1, "n", 9000)
check("history: 413 messages, the two removed rings are pages 6-9, request B is 415",
      RAW_N == 413 and len(HIST_B) == 415 and HIST[6]["content"][0]["text"].startswith(HIST[8]["content"][0]["text"][:40]),
      (RAW_N, len(HIST_B)))

rec = px.Recorder(tokens_for=lambda n: 900000 if n > 300 else 1000)
BLOCK = block_for(root)


def events(data):
    return [r["event"] for r in px.rows_of(data)]


def first_text(msg):
    c = msg.get("content", "")
    if isinstance(c, str):
        return c
    for b in c:
        if isinstance(b, dict) and b.get("type") == "text":
            return b.get("text", "")
    return ""


def original_hashes(data):
    p = Path(data) / "proxy-state.json"
    if not p.exists():
        return []
    return [h for e in json.loads(p.read_text(encoding="utf-8")) for h in e.get("original_hashes", [])]


def run(proxy, label):
    """Request A (curates), wait for the plan row, request B. -> dict of what was seen."""
    px.send(proxy.port, payload(HIST), session=f"sess-{label}")
    a = rec.last
    planned = px.wait_until(lambda: "plan" in events(proxy.data), timeout=90)
    time.sleep(0.5)
    px.send(proxy.port, payload(HIST_B), session=f"sess-{label}")
    b = rec.last
    px.wait_until(lambda: len(px.request_rows(proxy.data)) >= 2, timeout=15)
    rows = px.request_rows(proxy.data)
    time.sleep(0.5)
    return {"a_n": a["n"], "planned": planned, "b_n": b["n"], "b_first": first_text(b["messages"][0]),
            "b_marks": px.marks(rows[-1]) if rows else [], "orig": original_hashes(proxy.data)}


try:
    try:
        live = px.start_proxy(root, "live", BLOCK, rec.port, PROCS)
    except px.CouldNotLook as e:
        print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
    r = run(live, "live")
    check(f"request A: {WIRE_N} of {RAW_N} reach the stub (two rings removed from the wire)", r["a_n"] == WIRE_N, r["a_n"])
    check("request A: over the trigger, Ferry curated in the background (metrics row `plan`)", r["planned"], events(live.data))
    check("request B (raw history + one turn): the body's first message starts with SUMMARY_MARKER (the curated prefix was injected)",
          r["b_first"].startswith(SUMMARY_MARKER), r["b_first"][:80])
    check(f"request B: fewer messages than raw ({r['b_n']} < {len(HIST_B)}) and the request row carries `injected`",
          r["b_n"] < len(HIST_B) and "injected" in r["b_marks"], (r["b_n"], r["b_marks"]))
    check("the curation key (proxy-state.json original_hashes) CONTAINS the four ring pages the overlay removed from A's wire: "
          "the key is the raw list, never the overlay", all(h in r["orig"] for h in RING_HASHES) and len(r["orig"]) > 10,
          (len(r["orig"]), sum(h in r["orig"] for h in RING_HASHES)))
    tj = json.loads((live.data / "tags.json").read_text()) if (live.data / "tags.json").exists() else {}
    check("tags.json: kind doorbell-ring count 3 (the sidecar is unaffected by the curation)",
          tj.get("kinds", {}).get("doorbell-ring", {}).get("count") == 3, tj.get("kinds"))
    live.stop()

    # ---- CONTROL: the overlay fed to the key --------------------------------------------------------
    SITE = ('            if _wire is not None:\n'
            '                payload["messages"] = _wire\n'
            '                wire_chars = compressor._count_chars(_wire)\n')
    PLANT = ('            if _wire is not None:\n'
             '                payload["messages"] = _wire\n'
             '                wire_chars = compressor._count_chars(_wire)\n'
             '                current_messages = _wire  # PLANTED: the overlay fed to the curation key\n')
    tree, problems = px.plant_tree(root, "plant-key", {"proxy/server.py": [(SITE, PLANT)]})
    check("control setup: the overlay site occurs exactly once in server.py (the plant took)", not problems, problems)
    if not problems:
        try:
            ctl = px.start_proxy(root, "plant-key", BLOCK, rec.port, PROCS, tree=tree)
        except px.CouldNotLook as e:
            print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
        c = run(ctl, "ctl")
        check(f"CONTROL setup: the planted proxy also overlays ({c['a_n']} == {WIRE_N}) and curates (row `plan`)",
              c["a_n"] == WIRE_N and c["planned"], (c["a_n"], c["planned"], events(ctl.data)))
        check("CONTROL (must fail the claim): with the overlay fed to the key, request B is NOT injected -- first message "
              "is the raw one, no `injected` mark", not c["b_first"].startswith(SUMMARY_MARKER) and "injected" not in c["b_marks"],
              (c["b_first"][:60], c["b_marks"], c["b_n"]))
        check("CONTROL (must fail the claim): the planted key LACKS the removed ring pages (it is the wire's chain)",
              c["orig"] and not any(h in c["orig"] for h in RING_HASHES), (len(c["orig"]), sum(h in c["orig"] for h in RING_HASHES)))
        ctl.stop()
finally:
    teardown()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
