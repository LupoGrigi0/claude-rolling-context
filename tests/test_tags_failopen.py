#!/usr/bin/env python3
"""T5: an illegal overlay is REFUSED -- the un-overlaid body ships, with an alarm.

Stage-1 review (31-STAGE-1-REVIEW-FINDINGS.json, high #2): the refusal branch of
Tags._resolve (`overlay refused`) was never exercised by any suite; plant P14 (the
`wire[-1] is not current_messages[-1]` guard removed) left core and rules green. The
module's own plan never produces an illegal wire (it removes whole closed text-only
groups), so the branch is reached here by making the plan WRONG on purpose and
asserting what the module does with the wrong plan.

IN-PROCESS (the module driven directly, test_tags_core's harness):
  * `validate` is an injected dependency (server.py hands _validate_tool_pairs). A
    validate that drops a message = "orphaned tool_result": resolve returns None, the
    alarm `tags: overlay refused: orphaned tool_result` (kind tags-overlay) is raised,
    d.removed is empty, NO discard row and no kind `left`/`example` is recorded; the
    same history with the identity validate overlays (13 of 17): the refusal came
    from the validate, not the history.
  * ft.alternates patched to say no: `roles would not alternate`, same outcome.
  CONTROL (must fail the claim): a PLANTED copy of ferry_tags.py whose refusal block is
  replaced by `wire = validate(wire)` (forward validate(wire) directly, the finding's
  control). Loaded from the planted tree by importlib: the illegal plan ships a wire,
  discard rows are written, no alarm.

  Added 2026-12-19 (card T5's UNBUILT clauses): a hidden-final-turn plan and an
  all-but-one plan, each planted in a COPY of ferry_tags.py's plan site (importlib-loaded):
  refused with `the final turn would change` / `1 messages would remain`. CONTROL for
  each: the same plan + the refusal block removed ships the illegal wire.

REAL PROXY (the wire = what the stub upstream received):
  * plant A: ferry_tags.py's plan also drops the assistant tool_use page of a tool
    group (`drop.add(<its index>)`) -- an orphaned tool_result. The proxy still answers
    200; the stub receives ALL 17 messages; an `alarm` metrics row `tags: overlay
    refused: orphaned tool_result`; /health.alarm names it right after the request;
    status.json ok:false; no discard row. A following request whose history has no
    ring (nothing to overlay) clears it on its 200: /health.alarm null.
  * CONTROL (must fail the claim): plant A + the refusal replaced by `wire =
    validate(wire)`: the stub receives FEWER than 17 (the orphan-cut wire ships), no
    `overlay refused` alarm row, /health.alarm null.
  Baseline on the unplanted tree first: 13 of 17, no alarm.

F13 x tags (PR #9 reviews):
  * Crossing: plant A + a size-400 on the raw body; F13's curated retry gets 200 and must
    NOT clear the overlay alarm raised in the same request (it predates nothing). CONTROL:
    the old unconditional clear at the retry site, planted, leaves /health.alarm null.
  * Forge: the overlay shrinks the wire; the curated retry (built un-overlaid) is smaller
    than the raw but larger than the wire and MUST be sent. CONTROL: msg_chars reassigned
    to the wire size, planted, drops it as "nothing evicted" (client gets the 400).

T11(a) (card): a NON-size 400 on a body whose overlay is a RE-INSERTED PIN (the group curation
evicted, riding after the ack), and one whose overlay is a HIDDEN SET (a ka-thunked set withheld),
the set's also as a 413: exactly one retry with the body WITHOUT the overlay (the stored prefix +
the raw tail, no pin; the raw history, the set back), the client gets 200, one `tags: overlay
dropped on retry` alarm row; the next request is overlaid again. FINDING (printed, not counted): F13
curates BEFORE it falls back, so a history it can shrink loses its oldest pages to a 400 that was not
about size; the set case uses one it cannot shrink. CONTROL: the raw fallback planted
out -> one POST, the client gets the 400.

Plants are refused unless every needle occurs exactly once. Private temp root, removed
at exit unless a check failed. Ports: stub on 0, proxies on free ports.
Hark, 2026-12-13. Design v1 §3.6/§4 (the overlay REFUSED: un-overlaid body ships, alarm), card T5.
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.error
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import ferry_tags as ft  # noqa: E402
import compressor as _cmod  # noqa: E402
from _tags_fixtures import (ring_group, slab, event, payload, user, assistant, tool_use, tool_result,  # noqa: E402
                            make, turn, block_for, idx)
import _tags_proxy as px  # noqa: E402
import _tags_s3 as s3  # noqa: E402  (T11(a): the stage-3 mind, its sets and pins)

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:400]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-tags-failopen-"))
PROCS = []


def teardown():
    px.stop_all(PROCS)
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


def tool_group(n):
    tid = f"toolu_t5_{n}"
    return [user(f"do thing {n}"),
            {"role": "assistant", "content": [tool_use(tid, "Bash", command=f"echo {n}")]},
            {"role": "user", "content": [tool_result(tid, f"{n}\n")]},
            assistant(f"done {n}")]


# slab(2) 0-3 | ring w1 4-5 | ring w2 6-7 | tool group 8-11 | ring w3 12-13 | slab 14-15 | event 16
HIST = slab(2) + ring_group("w1") + ring_group("w2") + tool_group(1) + ring_group("w3") + slab(1, "y", 70) + event("go")
RAW_N = len(HIST)                                               # 17
WIRE_N = RAW_N - 4                                              # w1, w2 removed
TOOL_USE_IDX = next(i for i, m in enumerate(HIST) if m["role"] == "assistant"
                    and any(b.get("type") == "tool_use" for b in m["content"]))
check("history: 17 messages, the tool_use page is at index 9 (between the two removed rings and the kept one)",
      RAW_N == 17 and TOOL_USE_IDX == 9, (RAW_N, TOOL_USE_IDX))


def overlay_alarms(alarms):
    return [(w, d) for w, d in alarms.raised if w.startswith("tags: overlay refused")]


def kind_rec(t):
    return t.state.get("kinds", {}).get("doorbell-ring") or {}


try:
    # =========================================================================================
    print("IN-PROCESS: the refusal branch, driven through the module's injected validate")
    # =========================================================================================
    t, data, rows, alarms = make(root, "ip-orphan")
    d, wire = turn(t, HIST, validate=lambda w: w[1:])            # "an orphaned tool_result": one page fewer
    check("validate drops a page: resolve returns None (no wire: the un-overlaid list is what ships)", wire is None)
    oa = overlay_alarms(alarms)
    check("the alarm `tags: overlay refused: orphaned tool_result`, kind tags-overlay, naming the 2 groups it would have removed",
          len(oa) == 1 and oa[0][0] == "tags: overlay refused: orphaned tool_result"
          and oa[0][1].get("kind") == "tags-overlay" and oa[0][1].get("removed") == 2, alarms.raised)
    check("refused: d.removed empty, no discard `tag` row, no kind `left`, no `example` (nothing is recorded as discarded)",
          d.removed == [] and not rows.tags("discard") and not kind_rec(t).get("left") and kind_rec(t).get("example") is None,
          (d.removed, len(rows.tags("discard")), kind_rec(t)))
    check("refused: the classifier still saw the three rings (matches == 3) and H4 still marked the turn (count 3): "
          "only the overlay was withheld", len(d.matches) == 3 and kind_rec(t).get("count") == 3, (len(d.matches), kind_rec(t)))
    t2, _, rows2, alarms2 = make(root, "ip-identity")
    d2, wire2 = turn(t2, HIST)                                    # the harness default: validate = identity
    check(f"the SAME history with the identity validate overlays: {WIRE_N} of {RAW_N} on the wire, 2 discard rows, no alarm "
          "(the refusal above came from the validate, not from the history)",
          wire2 is not None and len(wire2) == WIRE_N and len(rows2.tags("discard")) == 2 and not overlay_alarms(alarms2),
          (wire2 and len(wire2), len(rows2.tags("discard")), alarms2.raised))
    # alternation
    t3, _, rows3, alarms3 = make(root, "ip-alternate")
    saved = ft.alternates
    ft.alternates = lambda *_w: False
    try:
        d3, wire3 = turn(t3, HIST)
    finally:
        ft.alternates = saved
    oa3 = overlay_alarms(alarms3)
    check("alternates() says no: refused with `roles would not alternate`, no wire, no discard row",
          wire3 is None and len(oa3) == 1 and oa3[0][0].endswith("roles would not alternate") and not rows3.tags("discard"),
          (wire3 and len(wire3), alarms3.raised))

    # ---- CONTROL in-process: the planted module forwards validate(wire) directly ------------------
    REFUSAL = ('        if why:\n'
               '            self._alarm(f"tags: overlay refused: {why}", kind="tags-overlay", owner=d.owner,\n'
               '                        removed=len(removed))\n'
               '            return None\n')
    NO_REFUSAL = '        wire = validate(wire)  # PLANTED: forward validate(wire) directly, never refuse\n'
    ctree, problems = px.plant_tree(root, "plant-norefuse", {"proxy/ferry_tags.py": [(REFUSAL, NO_REFUSAL)]})
    check("control setup: the refusal block occurs exactly once in ferry_tags.py (the plant took)", not problems, problems)
    if not problems:
        spec = importlib.util.spec_from_file_location("ferry_tags_planted", ctree / "proxy" / "ferry_tags.py")
        plant = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(plant)
        tc, _, rowsc, alarmsc = make(root, "ip-control", cls=plant.Tags)
        dc, wirec = turn(tc, HIST, validate=lambda w: w[1:])
        check("CONTROL (must fail the claim): the planted module ships the illegal plan as a wire "
              f"({RAW_N - 4 - 1} messages), writes 2 discard rows and raises NO alarm",
              wirec is not None and len(wirec) == RAW_N - 5 and len(rowsc.tags("discard")) == 2 and not overlay_alarms(alarmsc),
              (wirec and len(wirec), len(rowsc.tags("discard")), alarmsc.raised))

    # =========================================================================================
    print("IN-PROCESS: a hidden final turn and a <2-message overlay are refused too (card T5)")
    # =========================================================================================
    # The module's own plan never drops the trailing event or all but one page, so the plan is
    # made WRONG in a planted COPY of ferry_tags.py (loaded by importlib; the module under test
    # is never edited): the drop set also takes the final turn, or every page but the last.
    # Each plant is paired with its control: the same wrong plan + the refusal block removed
    # (NO_REFUSAL above) ships the illegal wire, so each check below can fail.
    T5_SITE = ('        if not drop:\n'
               '            return None\n'
               '        wire = [m for k, m in enumerate(current_messages) if k not in drop]\n')
    T5_PLANS = {
        "final": ("the final turn would change",
                  '        drop.add(len(current_messages) - 1)  # PLANTED: the plan hides the final turn\n'),
        "one": ("1 messages would remain",
                '        drop.update(range(len(current_messages) - 1))  # PLANTED: all but the last page\n'),
    }

    def t5_load(name, edits):
        tree, probs = px.plant_tree(root, name, {"proxy/ferry_tags.py": edits})
        if probs:
            return None, probs
        spec = importlib.util.spec_from_file_location(f"ferry_tags_{name.replace('-', '_')}",
                                                      tree / "proxy" / "ferry_tags.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod, []

    for label, (why, line) in T5_PLANS.items():
        bad = T5_SITE.replace("        wire = [m for", line + "        wire = [m for")
        mod, probs = t5_load(f"plant-t5-{label}", [(T5_SITE, bad)])
        check(f"T5 {label} setup: the plan site occurs exactly once in ferry_tags.py (the plant took)", not probs, probs)
        if mod is None:
            continue
        tp_, _, rows_p, alarms_p = make(root, f"ip-t5-{label}", cls=mod.Tags)
        dp, wirep = turn(tp_, HIST)
        oa_p = overlay_alarms(alarms_p)
        check(f"T5 {label}: the wrong plan is REFUSED: resolve returns None (the un-overlaid {RAW_N} ship), "
              f"one alarm `tags: overlay refused: {why}`, kind tags-overlay, no discard row, no kind example",
              wirep is None and len(oa_p) == 1 and oa_p[0][0] == f"tags: overlay refused: {why}"
              and oa_p[0][1].get("kind") == "tags-overlay" and not rows_p.tags("discard")
              and kind_rec(tp_).get("example") is None,
              (wirep and len(wirep), alarms_p.raised, len(rows_p.tags("discard"))))
        cmod, probs = t5_load(f"plant-t5-{label}-norefuse", [(T5_SITE, bad), (REFUSAL, NO_REFUSAL)])
        check(f"T5 {label} control setup: plan site + refusal block each occur exactly once", not probs, probs)
        if cmod is None:
            continue
        tcx, _, rows_c, alarms_c = make(root, f"ip-t5-{label}-ctl", cls=cmod.Tags)
        dcx, wirec = turn(tcx, HIST)
        shipped_bad = (wirec is not None and (wirec[-1] is not HIST[-1] if label == "final" else len(wirec) < 2))
        check(f"CONTROL (must fail the claim): with the refusal gone the {label} plan SHIPS "
              + ("a wire whose last page is not the final turn" if label == "final" else "a 1-message wire")
              + ", no `overlay refused` alarm",
              shipped_bad and not overlay_alarms(alarms_c), (wirec and len(wirec), alarms_c.raised))

    # =========================================================================================
    print("REAL PROXY: the stub's record, the alarm row, /health, status.json")
    # =========================================================================================
    rec = px.Recorder()
    BLOCK = block_for(root)

    def alarm_rows(data):
        return [r for r in px.rows_of(data) if r["event"] == "alarm" and "overlay refused" in (r.get("note") or "")]

    def discard_rows(data):
        return [r for r in px.rows_of(data) if r["event"] == "tag" and "op=discard" in (r.get("note") or "")]

    def status(data):
        p = Path(data) / "status.json"
        return json.load(open(p)) if p.exists() else None

    try:
        base = px.start_proxy(root, "baseline", BLOCK, rec.port, PROCS)
    except px.CouldNotLook as e:
        print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
    px.send(base.port, payload(HIST), session="sess-base")
    check(f"baseline (unplanted tree): {WIRE_N} of {RAW_N} reach the stub, no overlay alarm, /health.alarm null",
          rec.last["n"] == WIRE_N and not alarm_rows(base.data) and px.health(base.port).get("alarm") is None,
          (rec.last["n"], alarm_rows(base.data)))
    base.stop()

    PLAN_SITE = ('        if not drop:\n'
                 '            return None\n'
                 '        wire = [m for k, m in enumerate(current_messages) if k not in drop]\n')
    BAD_PLAN = ('        if not drop:\n'
                '            return None\n'
                f'        drop.add({TOOL_USE_IDX})  # PLANTED: the plan also drops the tool_use page (an orphaned tool_result)\n'
                '        wire = [m for k, m in enumerate(current_messages) if k not in drop]\n')
    atree, problems = px.plant_tree(root, "plant-badplan", {"proxy/ferry_tags.py": [(PLAN_SITE, BAD_PLAN)]})
    check("plant A setup: the plan site occurs exactly once in ferry_tags.py", not problems, problems)
    if not problems:
        try:
            pa = px.start_proxy(root, "plant-badplan", BLOCK, rec.port, PROCS, tree=atree)
        except px.CouldNotLook as e:
            print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
        body = px.send(pa.port, payload(HIST), session="sess-A")
        h = px.health(pa.port)
        check(f"illegal plan: the proxy answers 200 and the stub receives ALL {RAW_N} messages (the un-overlaid body ships)",
              rec.last["n"] == RAW_N and b"message_stop" in body, (rec.last["n"], body[:80]))
        check("illegal plan: an `alarm` metrics row `tags: overlay refused: orphaned tool_result`",
              px.wait_until(lambda: bool(alarm_rows(pa.data))) and "orphaned tool_result" in alarm_rows(pa.data)[-1]["note"],
              [r["note"][:120] for r in px.rows_of(pa.data) if r["event"] == "alarm"])
        check("illegal plan: /health.alarm right after the request names `tags: overlay refused: orphaned tool_result`",
              (h.get("alarm") or {}).get("alarm") == "tags: overlay refused: orphaned tool_result", h.get("alarm"))
        st = status(pa.data)
        check("illegal plan: no discard row, no tags.json kind `example` (nothing recorded as discarded)",
              not discard_rows(pa.data) and (not (pa.data / "tags.json").exists()
                                             or (json.loads((pa.data / "tags.json").read_text()).get("kinds", {})
                                                 .get("doorbell-ring", {}).get("example") is None)),
              (len(discard_rows(pa.data)), os.listdir(pa.data)))
        check("illegal plan: status.json records the alarm (ok:false, or a cleared record naming it as previous_alarm)",
              st is not None and ((st.get("ok") is False and st.get("alarm", "").startswith("tags: overlay refused"))
                                  or (st.get("previous_alarm") or {}).get("alarm", "").startswith("tags: overlay refused")), st)
        # a good turn clears it: a history with nothing to overlay
        px.send(pa.port, payload(slab(8) + event("go")), session="sess-A2")
        check("a following 200 turn with nothing to overlay clears the alarm: /health.alarm null, stub got that history whole",
              px.health(pa.port).get("alarm") is None and rec.last["n"] == 17, (px.health(pa.port).get("alarm"), rec.last["n"]))
        pa.stop()

    # ---- F13 x H2 (Crossing, PR #9 review): the curated retry's 200 must not clear an alarm raised
    # in THIS request. Plant A refuses the overlay (alarm raised during the request); the stub answers
    # the raw body 400 with a size-shaped error, so F13 curates NOW and retries; the retry gets 200.
    SIZE_400 = (b'{"type":"error","error":{"type":"invalid_request_error",'
                b'"message":"prompt is too long: 900000 tokens > 800000 maximum"}}')
    NEW_RETRY_CLEAR = ('                elif (resp.status == 200 and _alarm is not None and _alarm is _alarm_at_entry\n'
                       '                      and _alarm.get("kind") not in _PERSISTENT_ALARMS):\n')
    OLD_RETRY_CLEAR = ('                elif resp.status == 200 and (_alarm or {}).get("kind") not in _PERSISTENT_ALARMS:\n'
                       '                    # PLANTED: the pre-review unconditional clear at the curated-retry site\n')

    def f13_run(name, tree):
        """-> (client body, the stub's message POSTs, /health.alarm after, status.json after, proxy)."""
        p = px.start_proxy(root, name, BLOCK, rec.port, PROCS, tree=tree)
        before = len(rec.got)
        rec.statuses[:] = [(400, SIZE_400)]
        body = px.send(p.port, payload(HIST), session=f"sess-{name}")
        got = [g for g in rec.got[before:] if "count_tokens" not in g["path"]]
        return body, got, px.health(p.port).get("alarm"), status(p.data), p

    ftree, problems = px.plant_tree(root, "plant-badplan-f13", {"proxy/ferry_tags.py": [(PLAN_SITE, BAD_PLAN)]})
    check("F13 setup: plant A takes on a fresh tree (the server.py retry site is the committed one)", not problems, problems)
    if not problems:
        try:
            body, got, alarm_after, st, pf = f13_run("plant-badplan-f13", ftree)
        except px.CouldNotLook as e:
            print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
        check(f"F13: the stub got the raw {RAW_N} (answered 400), then a SMALLER curated retry (answered 200); "
              "the client got the 200 stream",
              len(got) == 2 and got[0]["n"] == RAW_N and got[1]["n"] < RAW_N and b"message_stop" in body
              and not rec.statuses, ([g["n"] for g in got], body[:80], rec.statuses))
        check("F13: the overlay alarm was raised in this request (alarm row `overlay refused`)",
              px.wait_until(lambda: bool(alarm_rows(pf.data))), [r["note"][:120] for r in px.rows_of(pf.data)
                                                                  if r["event"] == "alarm"])
        check("F13: after the curated retry's 200, /health.alarm STILL names the overlay refusal",
              (alarm_after or {}).get("alarm") == "tags: overlay refused: orphaned tool_result", alarm_after)
        check("F13: status.json ok is false (the alarm survived its own request's retry)",
              st is not None and st.get("ok") is False and st.get("alarm", "").startswith("tags: overlay refused"), st)
        px.send(pf.port, payload(slab(8) + event("go")), session="sess-f13-clean")
        st2 = status(pf.data)
        check("F13: a later clean request's 200 clears it: /health.alarm null, status.json ok true",
              px.health(pf.port).get("alarm") is None and st2 is not None and st2.get("ok") is True,
              (px.health(pf.port).get("alarm"), st2))
        pf.stop()

    ctree3, problems = px.plant_tree(root, "plant-badplan-f13-oldclear",
                                     {"proxy/ferry_tags.py": [(PLAN_SITE, BAD_PLAN)],
                                      "proxy/server.py": [(NEW_RETRY_CLEAR, OLD_RETRY_CLEAR)]})
    check("F13 control setup: plant A + the retry site's condition each occur exactly once", not problems, problems)
    if not problems:
        try:
            body, got, alarm_after, st, pc3 = f13_run("plant-badplan-f13-oldclear", ctree3)
        except px.CouldNotLook as e:
            print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
        check("F13 CONTROL (must fail the claim): with the OLD unconditional clear at the retry site, the same "
              "400 -> curated 200 leaves /health.alarm null (the overlay alarm was wiped by its own retry)",
              len(got) == 2 and got[1]["n"] < RAW_N and alarm_after is None
              and px.wait_until(lambda: bool(alarm_rows(pc3.data))),
              ([g["n"] for g in got], alarm_after, len(alarm_rows(pc3.data))))
        pc3.stop()
    rec.statuses.clear()

    # ---- F13 x overlay size (Forge, PR #9 review): the curated retry is built UN-OVERLAID from the
    # raw messages, so its "nothing evicted" guard must compare against the PRE-overlay size. Here the
    # overlay removes 9 rings (the wire is much smaller than the raw), the stub answers the wire with a
    # size-400 (wording we do not parse: the chars estimate), and the curated retry evicts old slabs:
    # smaller than the raw, LARGER than the wire. It must still be sent.
    count = lambda ms: _cmod.RollingCompressor._count_chars(None, ms)  # noqa: E731
    PLAIN_400 = b'{"type":"error","error":{"type":"invalid_request_error","message":"some wording we do not parse"}}'
    RINGS = []
    for i in range(10):
        RINGS += ring_group(f"r{i}")
    HIST2 = slab(40) + RINGS + slab(1, "y", 70) + event("go")
    WIRE_FIX = '                wire_chars = compressor._count_chars(_wire)\n'
    WIRE_OLD = '                msg_chars = compressor._count_chars(_wire)  # PLANTED: the pre-review reassignment\n'

    def size_run(name, tree):
        p = px.start_proxy(root, name, BLOCK, rec.port, PROCS, tree=tree, trigger=15000, target=12000)
        before = len(rec.got)
        rec.statuses[:] = [(400, PLAIN_400)]
        try:
            code = 200
            body = px.send(p.port, payload(HIST2), session=f"sess-{name}")
        except urllib.error.HTTPError as e:
            code, body = e.code, e.read()
        got = [g for g in rec.got[before:] if "count_tokens" not in g["path"]]
        rec.statuses.clear()
        return code, body, got, p

    stree, problems = px.plant_tree(root, "f13-overlay-size")
    try:
        code, body, got, ps = size_run("f13-overlay-size", stree)
    except px.CouldNotLook as e:
        print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
    raw_c = count(HIST2)
    wire_c = count(got[0]["messages"]) if got else None
    retry_c = count(got[1]["messages"]) if len(got) > 1 else None
    check(f"overlay size: the first request ships the OVERLAID wire ({len(HIST2) - 18} of {len(HIST2)}: 9 rings "
          "removed) and the stub answers it 400",
          bool(got) and got[0]["n"] == len(HIST2) - 18, [g["n"] for g in got])
    check("overlay size: the curated retry IS sent (stub records it), client gets 200; its size is below the raw "
          "and ABOVE the wire (the case the old guard dropped)",
          code == 200 and len(got) == 2 and retry_c is not None and wire_c < retry_c < raw_c,
          (code, [g["n"] for g in got], raw_c, wire_c, retry_c))
    ps.stop()

    otree, problems = px.plant_tree(root, "f13-overlay-size-old", {"proxy/server.py": [(WIRE_FIX, WIRE_OLD)]})
    check("overlay size control setup: the wire_chars assignment occurs exactly once in server.py", not problems, problems)
    if not problems:
        try:
            code, body, got, po = size_run("f13-overlay-size-old", otree)
        except px.CouldNotLook as e:
            print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
        # Since stage 4's T11(a) an OVERLAID body whose curated retry is dropped is retried ONCE with the
        # raw body, so the plant no longer ends in the client's 400; the claim still fails: the curated
        # retry (smaller than raw, larger than wire) is never sent -- the only retry is the RAW body.
        retry_cc = count(got[1]["messages"]) if len(got) > 1 else None
        check("overlay size CONTROL (must fail the claim): with msg_chars reassigned to the wire, the same retry "
              "(smaller than raw, larger than wire) is DROPPED as 'nothing evicted': the curated retry is never "
              "sent (the client gets the 400, or T11(a)'s one retry is the RAW body, not the curated one)",
              (code == 400 and len(got) == 1) or (len(got) == 2 and retry_cc == raw_c),
              (code, [g["n"] for g in got], body[:120]))
        po.stop()

    # ---- T11(a): the overlay is a re-inserted pin / a hidden set, not a ring removal ---------------
    print("T11(a): a non-size 400 on a re-inserted-pin body and on a hidden-set body -> ONE retry with no overlay")
    T11 = {"over": False}
    rec11 = px.Recorder(tokens_for_body=lambda ms: max(200500, s3.honest(ms)) if T11["over"] else s3.honest(ms))
    BLOCK11 = {"enabled": True, "kill_switch": str(root / "fleet" / "tags-kill-switch"),
               "capacity_margin_tokens": 1000, "set_op_max_per_window": 50}
    PIN11 = s3.table_group(910, beacon="T11PIN", chars=200)
    SET11 = [s3.table_group(960 + i, beacon=f"T11SET{i}", chars=200) for i in range(4)]
    SIG_400 = (b'{"type":"error","error":{"type":"invalid_request_error",'
               b'"message":"messages.3: thinking signature invalid"}}')

    def refused(m, status_):
        """The next request, answered `status_` once by the upstream. -> the code the client saw, the
        bodies the stub got for it, and the `overlay dropped on retry` rows it added."""
        rows0 = sum(1 for r in m.rows("alarm") if "tags: overlay dropped on retry" in (r.get("note") or ""))
        n0 = len(rec11.got)
        rec11.statuses[:] = [(status_, SIG_400)]
        try:
            code = 200
            m.send()
        except urllib.error.HTTPError as e:
            code = e.code
        rec11.statuses.clear()
        got = [g["messages"] for g in rec11.got[n0:] if "count_tokens" not in g["path"]]
        rows1 = sum(1 for r in m.rows("alarm") if "tags: overlay dropped on retry" in (r.get("note") or ""))
        return {"code": code, "got": got, "alarms": rows1 - rows0, "hist": list(m.hist)}

    def t11_pin(name, tree):
        T11["over"] = False
        m = s3.Mind(root, name, BLOCK11, rec11, PROCS, tree=tree, trigger=200000, target=60000)
        m.hist = s3.work(2, "p0") + PIN11 + s3.work(220, "p1") + [s3.user("go")]
        m.send()
        oid, _ = m.queue("pin", "--grep", "T11PIN")
        m.send()
        T11["over"] = True
        m.send()
        cur = px.wait_until(lambda: m.curations() >= 1, timeout=90)
        T11["over"] = False
        m.hist += [s3.asst("r"), s3.user("landed")]
        w_on = m.send()
        m.hist += [s3.asst("r2"), s3.user("next")]
        o = refused(m, 400)
        o.update(setup=(m.status(oid)[0], cur, s3.find_run(w_on, PIN11)))
        m.hist += [s3.asst("r3"), s3.user("after")]
        o["next"] = m.send() if o["code"] == 200 else None
        m.stop()
        return o

    def t11_set(name, tree, statuses=(400,), lead=60):
        """`lead`: chars of each leading page. 60 -> F13's emergency curation cannot shrink the history (its
        index line is longer than what it would evict), so what is retried is the raw body itself."""
        T11["over"] = False
        m = s3.Mind(root, name, BLOCK11, rec11, PROCS, tree=tree, trigger=200000, target=60000)
        m.hist = s3.work(3, "s0", lead)
        for g in SET11:
            m.hist += g
        m.hist += s3.work(2, "s1") + [s3.user("go")]
        m.send()
        oa, _ = m.queue("add", "s", "--grep", "T11SET")
        m.send()
        ok_, _ = m.queue("ka-thunk", "s")
        w_on = m.send()
        out = {"setup": (m.status(oa)[0], m.status(ok_)[0], not s3.contains(w_on, "T11SET"))}
        for st_ in statuses:
            m.hist += [s3.asst(f"r{st_}"), s3.user(f"next {st_}")]
            out[st_] = refused(m, st_)
        m.hist += [s3.asst("r3"), s3.user("after")]
        out["next"] = m.send()
        m.stop()
        return out

    def is_raw_pin(o):
        """Exactly two bodies: the overlaid one (the pin right after the ack), then the SAME body with
        the pinned group gone and nothing else changed: the stored prefix + the raw tail."""
        g, h = o["got"], o["hist"]
        return (len(g) == 2 and s3.find_run(g[0], PIN11) == 2 and s3.find_run(g[1], PIN11) is None
                and g[1] == g[0][:2] + g[0][2 + len(PIN11):] and bool(s3.summary_of(g[1]))
                and g[1][2:] == h[len(h) - (len(g[1]) - 2):])

    try:
        tpn = t11_pin("t11-pin", REPO)
        tst = t11_set("t11-set", REPO, (400, 413))
        tev = t11_set("t11-set-evictable", REPO, (400,), lead=1100)
    except px.CouldNotLook as e:
        print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
    check("T11(a) setup: the pin applied, a curation evicted it, and it rides after the ack; the set was ka-thunked and "
          "is off the wire", tpn["setup"] == (0, True, 2) and tst["setup"] == (0, 0, True), (tpn["setup"], tst["setup"]))
    check("T11(a) re-inserted pin: a non-size 400 -> EXACTLY ONE retry, the body with NO overlay (the stored prefix + "
          "the raw tail, the pinned group not re-inserted); the client got 200", tpn["code"] == 200 and is_raw_pin(tpn),
          (tpn["code"], [len(g) for g in tpn["got"]], [s3.find_run(g, PIN11) for g in tpn["got"]]))
    check("T11(a) re-inserted pin: one `tags: overlay dropped on retry` alarm row; the next request carries the pin again",
          tpn["alarms"] == 1 and tpn["next"] is not None and s3.find_run(tpn["next"], PIN11) == 2, tpn["alarms"])
    for st_ in (400, 413):
        o = tst[st_]
        check(f"T11(a) hidden set: a non-size {st_} -> EXACTLY ONE retry with the RAW history (every member of the set "
              f"back, {len(o['hist'])} messages); the client got 200",
              o["code"] == 200 and len(o["got"]) == 2 and not s3.contains(o["got"][0], "T11SET")
              and o["got"][1] == o["hist"], (o["code"], [len(g) for g in o["got"]], len(o["hist"])))
        check(f"T11(a) hidden set ({st_}): one `tags: overlay dropped on retry` alarm row", o["alarms"] == 1, o["alarms"])
    check("T11(a) hidden set: the next request withholds the set again", not s3.contains(tst["next"], "T11SET"))
    o = tev[400]
    g1 = o["got"][1] if len(o["got"]) == 2 else []
    check("T11(a) hidden set, an EVICTABLE history: still exactly one retry with NO overlay (every member of the set back, "
          "each page of the tail the client's own), the client got 200, one alarm row", o["code"] == 200
          and len(o["got"]) == 2 and all(s3.find_run(g1, g) is not None for g in SET11)
          and g1[2:] == o["hist"][len(o["hist"]) - (len(g1) - 2):] and o["alarms"] == 1, (o["code"], len(g1)))
    px.finding("T11(a) `retry with the RAW body`: on an evictable history far below the trigger the retry after a NON-size "
               "400 is the raw history whole", g1 == o["hist"],
               f"F13 curates first: the retry starts with a fresh prefix ({len(s3.summary_of(g1))} chars) and the oldest "
               f"pages of a ~{s3.honest(o['hist']):,} est history (trigger 200,000) are evicted for a signature error")
    FB = ("                if retry is None and _overlaid:\n"
          "                    _raw_fallback = True\n")
    ftree11, problems = px.plant_tree(root, "plant-t11-nofallback", {"proxy/server.py": [
        (FB, "                if False:  # PLANTED: no raw fallback for an overlaid body\n"
             "                    _raw_fallback = True\n")]})
    check("T11(a) control setup: the raw-fallback site occurs exactly once in server.py", not problems, problems)
    if not problems:
        cp_, cs_ = t11_pin("t11-pin-plant", ftree11), t11_set("t11-set-plant", ftree11)
        check("CONTROL (must fail the claim): with the raw fallback planted out both overlaid 400s reach the client (one "
              "POST each, no raw retry)", cp_["setup"] == (0, True, 2) and cp_["code"] == 400 and len(cp_["got"]) == 1
              and cs_["setup"] == (0, 0, True) and cs_[400]["code"] == 400 and len(cs_[400]["got"]) == 1,
              (cp_["code"], len(cp_["got"]), cs_[400]["code"], len(cs_[400]["got"])))

    # ---- CONTROL: plant A + no refusal -----------------------------------------------------------
    ctree2, problems = px.plant_tree(root, "plant-badplan-norefuse",
                                     {"proxy/ferry_tags.py": [(PLAN_SITE, BAD_PLAN), (REFUSAL, NO_REFUSAL)]})
    check("control setup: both plant sites occur exactly once", not problems, problems)
    if not problems:
        try:
            pc = px.start_proxy(root, "plant-badplan-norefuse", BLOCK, rec.port, PROCS, tree=ctree2)
        except px.CouldNotLook as e:
            print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
        px.send(pc.port, payload(HIST), session="sess-C")
        time.sleep(0.5)
        check(f"CONTROL (must fail the claim): with the refusal gone the stub receives FEWER than {RAW_N} messages "
              "(the orphan-cut wire ships), no `overlay refused` alarm row, /health.alarm null",
              rec.last["n"] < RAW_N and not alarm_rows(pc.data) and px.health(pc.port).get("alarm") is None,
              (rec.last["n"], alarm_rows(pc.data), px.health(pc.port).get("alarm")))
        check("CONTROL: the shipped wire is the orphan cut -- it starts AFTER the tool_result (validate dropped the head)",
              rec.last["n"] == RAW_N - 4 - 1 - 6 and rec.last["messages"][0]["content"][0]["text"] == "done 1"
              if rec.last["n"] < RAW_N and isinstance(rec.last["messages"][0]["content"], list) else False,
              (rec.last["n"], str(rec.last["messages"][0])[:100]))
        pc.stop()
finally:
    teardown()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
