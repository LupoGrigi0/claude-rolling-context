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

Added 2026-12-19 (card T4's UNBUILT clauses):
  * IDENTITY, in-process: resolve() returns a NEW wire and leaves the list it was handed
    (server.py's `current_messages`, the curation key's source) the same object, same
    elements, in order. CONTROL: a planted Tags whose resolve writes the wire back into
    the caller's list (`current_messages[:] = w`) leaves it overlaid.
  * THE SET CASE, real proxy (tests/_tags_s3.Mind): curation 1 + injection; a set opened,
    filled from the tail, closed and ka-thunked; curation 2 runs WHILE the set is withheld;
    the client resends its full raw history (twice): injected with curation 2's prefix,
    and curation 2's original_hashes contain every withheld member. CONTROL: the same
    planted server.py (overlay fed to the key): curation 2's key lacks the members and
    the resend does not carry curation 2's prefix.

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
from pagekey import hash_messages, legacy_hashes  # noqa: E402
from compressor import SUMMARY_MARKER  # noqa: E402
import _tags_proxy as px  # noqa: E402
import ferry_tags as ft  # noqa: E402
from _tags_fixtures import make, turn  # noqa: E402
from _tags_s3 import Mind, work, table_group, user, asst, honest, contains, summary_of  # noqa: E402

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
RING_HASHES_V1 = legacy_hashes(HIST, hash_messages(HIST))[6:10]    # as `original_hashes` (version 1) holds them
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


def original_hashes(data, field="original_hashes"):
    p = Path(data) / "proxy-state.json"
    if not p.exists():
        return []
    return [h for e in json.loads(p.read_text(encoding="utf-8")) for h in e.get(field, [])]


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
            "b_marks": px.marks(rows[-1]) if rows else [], "orig": original_hashes(proxy.data),
            "orig3": original_hashes(proxy.data, "v3_hashes")}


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
          "the key is the raw list, never the overlay", all(h in r["orig"] for h in RING_HASHES_V1) and len(r["orig"]) > 10,
          (len(r["orig"]), sum(h in r["orig"] for h in RING_HASHES_V1)))
    check("... and so does the list matched today (v3_hashes)", all(h in r["orig3"] for h in RING_HASHES) and len(r["orig3"]) > 10,
          (len(r["orig3"]), sum(h in r["orig3"] for h in RING_HASHES)))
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
              c["orig"] and c["orig3"] and not any(h in c["orig"] for h in RING_HASHES_V1)
              and not any(h in c["orig3"] for h in RING_HASHES),
              (len(c["orig"]), sum(h in c["orig"] for h in RING_HASHES_V1), len(c["orig3"]), sum(h in c["orig3"] for h in RING_HASHES)))
        ctl.stop()

    # =========================================================================================
    print("T4 identity (in-process): resolve hands back a NEW wire; the un-overlaid list it was given is untouched")
    # =========================================================================================
    # server.py binds `current_messages` to the un-overlaid list and hands the SAME object to
    # resolve(); the curation key is read from it after the forward. The module half of that
    # identity: resolve must return a different list and leave the given one as it was (same
    # object, same length, every element the same object, in order). The server half is the
    # planted-key control above (a rebinding of current_messages to the wire breaks the match).
    t4i, _, _, _ = make(root, "t4-identity")
    cur = list(HIST)
    ids_before = [id(m) for m in cur]
    hashes = hash_messages(cur)
    d4 = t4i.classify(cur, hashes, "/v1/messages?beta=true", {"x-claude-code-session-id": "sess-t4i"}, payload(cur))
    w4 = t4i.resolve(d4, cur, lambda w: w)
    check(f"in-process: resolve returns a wire of {WIRE_N} that IS NOT the list it was given, and that list is still "
          f"the un-overlaid {RAW_N}, every element the same object in order (`current_messages is` the raw list)",
          w4 is not None and w4 is not cur and len(w4) == WIRE_N and len(cur) == RAW_N
          and [id(m) for m in cur] == ids_before and d4.messages is cur,
          (w4 is cur, len(w4 or []), len(cur)))

    class InPlaceTags(ft.Tags):          # PLANTED: an overlay written back into the caller's list
        def resolve(self, d, current_messages, validate):
            w = super().resolve(d, current_messages, validate)
            if w is not None:
                current_messages[:] = w
            return w

    t4c, _, _, _ = make(root, "t4-identity-ctl", cls=InPlaceTags)
    curc = list(HIST)
    idsc = [id(m) for m in curc]
    dc4 = t4c.classify(curc, hash_messages(curc), "/v1/messages?beta=true", {"x-claude-code-session-id": "sess-t4c"},
                       payload(curc))
    t4c.resolve(dc4, curc, lambda w: w)
    check("CONTROL (must fail the claim): an overlay written back into the given list leaves it at "
          f"{WIRE_N}, not the un-overlaid {RAW_N}", len(curc) == WIRE_N and [id(m) for m in curc] != idsc, len(curc))

    # =========================================================================================
    print("T4 (set): curate, ka-thunk a set from the tail, curate it away, resend the raw history: injected")
    # =========================================================================================
    # One mind (tests/_tags_s3.Mind): curation 1 and its injection; `set open`, 20 table reads,
    # `set close`, `ka-thunk` (the set is in the TAIL and withheld from the wire); then the history
    # grows and curation 2 runs WHILE the set is withheld and sweeps it; then the client resends its
    # full raw history (twice). The key must be the raw list: curation 2's original_hashes contain
    # the withheld members, and the resend is injected with curation 2's prefix.
    TRIG2, TARG2 = 200000, 20000
    FLAG2 = {"over": False}
    rec2 = px.Recorder(tokens_for_body=lambda ms: max(TRIG2 + 500, honest(ms)) if FLAG2["over"] else honest(ms))
    KS2 = root / "fleet2" / "tags-kill-switch"
    KS2.parent.mkdir(parents=True, exist_ok=True)
    BLOCK2 = {"enabled": True, "kill_switch": str(KS2), "capacity_margin_tokens": 1000, "set_op_max_per_window": 50}
    SB = "BEACON-T4-SET-5521"

    def state_hashes(data):
        p = Path(data) / "proxy-state.json"
        return [e.get("original_hashes", []) for e in json.loads(p.read_text(encoding="utf-8"))] if p.exists() else []

    def send_seen(m):
        """send; -> (wire, the request row of THIS request carries `injected`). The row lands
        after the relay, so wait for the row count to move."""
        n = len(m.rows("request"))
        w = m.send()
        px.wait_until(lambda: len(m.rows("request")) > n, timeout=15)
        rows = m.rows("request")
        return w, len(rows) > n and "injected" in px.marks(rows[-1])

    def set_story(name, tree=REPO):
        m = Mind(root, name, BLOCK2, rec2, PROCS, tree=tree, trigger=TRIG2, target=TARG2)
        o = {}
        FLAG2["over"] = False
        m.hist = work(40, "old") + [user("start")]
        m.send()
        m.hist += [asst("a")] + work(160, "c1") + [user("e-c1")]
        FLAG2["over"] = True
        m.send()
        o["cur1"] = px.wait_until(lambda: m.curations() >= 1, timeout=90)
        FLAG2["over"] = False
        m.hist += [asst("r1"), user("landed-1")]
        o["w1"], o["inj1"] = send_seen(m)
        o["open"], _ = m.queue("set", "open", "t4-set")
        m.send()
        start = len(m.hist) + 1
        m.hist += [asst("the set begins")]
        for i in range(20):
            m.hist += table_group(i, beacon=SB if i == 10 else None, chars=200)
        m.hist += [user("set break")]
        o["members"] = m.hist[start:len(m.hist) - 1]
        m.send()
        o["close"], _ = m.queue("set", "close", "t4-set")
        m.send()
        o["kt"], _ = m.queue("ka-thunk", "t4-set")
        o["wk"] = m.send()
        o["kt_status"] = m.status(o["kt"])
        m.hist += [asst("after the set")] + work(200, "c2") + [user("e-c2")]
        FLAG2["over"] = True
        m.send()
        o["cur2"] = px.wait_until(lambda: m.curations() >= 2, timeout=90)
        FLAG2["over"] = False
        m.hist += [asst("r2"), user("landed-2")]
        o["w2"], o["inj2"] = send_seen(m)
        o["w3"], o["inj3"] = send_seen(m)
        o["hist"] = list(m.hist)
        o["keys"] = state_hashes(m.data)
        m.stop()
        return o

    def c2_prefix(w):
        """curation 2's prefix is on the wire: a summary first, and the raw page `c2-0` (the first
        turn after the set) is behind it -- by page, not by text: the summary's gist lines quote it."""
        c2_0 = next(m for m in work(1, "c2"))
        return bool(summary_of(w)) and c2_0 not in w[1:] and contains(w, "landed-2")

    o = set_story("t4-set")
    member_h = set(hash_messages(o["members"]))
    check("T4 set setup: curation 1 ran and its prefix was injected on the next raw request (row `injected`)",
          o["cur1"] and o["inj1"] and bool(summary_of(o["w1"])), (o["cur1"], o["inj1"]))
    check("T4 set setup: set open/close applied, the ka-thunk applied (status 0) and withheld the set from the TAIL "
          "(the beacon is off the wire, the injected prefix still on it)",
          o["kt_status"][0] == 0 and not contains(o["wk"], SB) and bool(summary_of(o["wk"])) and contains(o["wk"], "set break"),
          (o["kt_status"], contains(o["wk"], SB)))
    check("T4 set: curation 2 ran while the set was withheld, and its key (proxy-state.json original_hashes) CONTAINS "
          f"every one of the {len(member_h)} withheld member pages: the key is the raw list",
          o["cur2"] and any(member_h <= set(k) for k in o["keys"]), (o["cur2"], [len(member_h & set(k)) for k in o["keys"]]))
    check("T4 set: the client's full raw history resent: `injected`, curation 2's prefix first, the set still off the wire",
          o["inj2"] and c2_prefix(o["w2"]) and not contains(o["w2"], SB) and len(o["w2"]) < len(o["hist"]),
          (o["inj2"], c2_prefix(o["w2"]), len(o["w2"])))
    check("T4 set: the identical raw history once more: injected again, the same wire",
          o["inj3"] and o["w3"] == o["w2"], (o["inj3"], len(o["w3"])))

    tree2, problems = px.plant_tree(root, "plant-key-set", {"proxy/server.py": [(SITE, PLANT)]})
    check("T4 set control setup: the overlay site occurs exactly once in server.py (the plant took)", not problems, problems)
    if not problems:
        oc = set_story("t4-set-ctl", tree=tree2)
        check("T4 set CONTROL setup: the planted proxy also curated twice and withheld the set",
              oc["cur1"] and oc["cur2"] and oc["kt_status"][0] == 0 and not contains(oc["wk"], SB),
              (oc["cur1"], oc["cur2"], oc["kt_status"]))
        check("CONTROL (must fail the claim): with the overlay fed to the key, curation 2's key LACKS the withheld "
              "members and the raw resend does NOT carry curation 2's prefix",
              not any(member_h <= set(k) for k in oc["keys"]) and not c2_prefix(oc["w2"]),
              ([len(member_h & set(k)) for k in oc["keys"]], oc["inj2"], c2_prefix(oc["w2"])))
finally:
    teardown()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
