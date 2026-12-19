#!/usr/bin/env python3
"""T8(a) on the WIRE: seen is marked only after a 200 relay; a non-200 or a mid-SSE
failure leaves the event new.

The card's UNBUILT clauses (21-SHIP-CARD row T8): no suite sent a 529 or a broken stream
to the tags layer. Here a REAL proxy (tags on) talks to tests/_tags_stub.ShapedStub, and
"marked seen" is read from outside: /health.tags.owners (an owner's ledger record is
created ONLY by mark_seen) and /health.tags.kinds["doorbell-ring"] (the kind count moves
only in mark_seen), then tags.json's ledger for the per-hash occurrence count.

History: slab(3) + three rings + event (13 messages): a marked request = 1 owner, ring
count 3.

  A. 529 then 200: after the 529 nothing is marked (0 owners, count 0); after the 200
     exactly one seen mark (every hash at its occurrence count, not twice).
  B. a stream dropped after THREE SSE chunks (chunked framing, no terminating chunk):
     nothing marked; the next 200 marks.
  C. a 200 that did not COMPLETE marks nothing: a Content-Length-framed 200 closed after
     three events, and a complete 200 whose stream carries `event: error` and no
     message_stop (was a printed FINDING; fixed: server.py asks
     ferry_tags.relay_completed before mark_seen).

Controls, each in a COPY of the tree (tests/_tags_proxy.plant_tree), must fail the claim:
  * A: server.py's `_tagger.mark_seen(...)` handed 200 always -> the
    529 marks the event seen;
  * B: the mark moved BEFORE the relay loop -> the dropped stream is marked seen;
  * C, from HISTORY (not a plant, not a branch): the parent of the commit `git log -S
    relay_completed -- proxy/server.py` names, git-archived -> both broken 200s of C
    are marked seen there.

Private temp root, removed at exit unless a check failed. Hark, 2026-12-19. Card T8(a),
design v1 §3.3 ("a 5xx, a mid-SSE stall or a probe leaves the event new").
"""
import json
import shutil
import sys
import tempfile
import time
import urllib.error
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
from _tags_fixtures import ring_group, slab, event, payload, block_for  # noqa: E402
from pagekey import hash_messages  # noqa: E402
import _tags_proxy as px  # noqa: E402
from _tags_stub import ShapedStub  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:400]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-tags-t8-"))
PROCS = []


def teardown():
    px.stop_all(PROCS)
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


HIST = slab(3) + ring_group("s1") + ring_group("s2") + ring_group("s3") + event("go")
BLOCK = block_for(root)
stub = ShapedStub("anthropic")


def send(p, session):
    """-> the HTTP status the client saw (or 'error' when the relay broke mid-body)."""
    try:
        px.send(p.port, payload(HIST), session=session)
        return 200
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return "error"


def seen(p):
    """(owners, ring count) from /health: both move only in mark_seen."""
    h = px.health(p.port)["tags"]
    return h.get("owners"), (h.get("kinds") or {}).get("doorbell-ring", 0)


def ledger(p):
    f = Path(p.data) / "tags.json"
    st = json.loads(f.read_text()) if f.exists() else {}
    led = st.get("ledger") or {}
    return next(iter(led.values()))["counts"] if len(led) == 1 else None


def scenario(name, modes, tree=REPO):
    p = px.start_proxy(root, name, BLOCK, stub.port, PROCS, tree=tree)
    st = px.health(p.port)["tags"].get("state")
    if st != "on":
        raise px.CouldNotLook(f"{name}: /health.tags.state is {st!r}, not on")
    stub.modes[:] = list(modes)
    before = len(stub.got)
    code = send(p, f"sess-{name}")
    time.sleep(0.5)
    after_fail = seen(p)
    reached = len(stub.got) - before
    return p, code, after_fail, reached


try:
    # ---- A. 529 then 200 -------------------------------------------------------------------------
    print("A. a 529, then a 200: nothing marked after the 529, exactly one mark after the 200")
    try:
        p, code, s_fail, reached = scenario("a529", [("status", 529)])
    except px.CouldNotLook as e:
        print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
    check("the 529 reached the client as a 529 (the stub got the request once)", code == 529 and reached == 1,
          (code, reached))
    check("after the 529: 0 owners, ring count 0 (nothing marked seen)", s_fail == (0, 0), s_fail)
    code2 = send(p, "sess-a529")
    time.sleep(0.5)
    check("the 200 after it: 1 owner, ring count 3", code2 == 200 and seen(p) == (1, 3), (code2, seen(p)))
    c = ledger(p)
    check("tags.json: every hash of the request at exactly its occurrence count (ONE seen mark, not two)",
          c is not None and all(c.get(h) == hash_messages(HIST).count(h) for h in set(hash_messages(HIST))),
          c and sorted(set(c.values())))
    p.stop()

    # ---- B. a stream dropped after three SSE chunks ----------------------------------------------------
    print("B. a chunked 200 dropped after three SSE chunks (no terminating chunk): nothing marked")
    p, code, s_fail, reached = scenario("bdrop", ["drop-chunked"])
    check("the stub sent three chunks and dropped; the client did not get a complete 200", reached == 1, (code, reached))
    check("after the drop: 0 owners, ring count 0 (the event is still new)", s_fail == (0, 0), s_fail)
    code2 = send(p, "sess-bdrop")
    time.sleep(0.5)
    check("the next (complete) 200 marks: 1 owner, ring count 3", code2 == 200 and seen(p) == (1, 3), (code2, seen(p)))
    p.stop()

    # ---- C. a 200 that did not COMPLETE marks nothing (card T8a; was a FINDING) ------------------
    print("C. two broken 200s: a Content-Length-framed 200 closed early, a 200 carrying `event: error`")
    BROKEN = (("ctrunc", "truncate-cl", "a Content-Length-framed 200 closed after 3 of 6 events"),
              ("csseerr", "sse-error", "a 200 whose stream carries `event: error` and no message_stop"))
    for name, mode, what in BROKEN:
        p, code, s_fail, reached = scenario(name, [mode])
        check(f"{what}: the stub got it once; after it 0 owners, ring count 0 (the event stays new)",
              reached == 1 and s_fail == (0, 0), (code, reached, s_fail))
        code2 = send(p, f"sess-{name}")
        time.sleep(0.5)
        check(f"{what}: the next (complete) 200 marks: 1 owner, ring count 3",
              code2 == 200 and seen(p) == (1, 3), (code2, seen(p)))
        p.stop()

    # the completion rule itself, in-process (the non-stream JSON half has no stub mode)
    import ferry_tags as _ft
    import _tags_stub as _ts
    _full = b"".join(_ts.sse(_ts.turn_events("anthropic", 9)))
    check("relay_completed: a whole SSE stream (message_stop, no error) is complete; cut before message_stop, "
          "or carrying an `event: error`, it is not",
          _ft.relay_completed(_full, True) and not _ft.relay_completed(_full[:len(_full) // 2], True)
          and not _ft.relay_completed(_full + b'event: error\ndata: {"type": "error"}\n\n', True))
    _js = json.dumps({"type": "message", "content": [], "usage": {"input_tokens": 9}}).encode()
    check("relay_completed: a non-stream JSON 200 is complete only when the body parses whole (truncated or "
          "an error object is not)",
          _ft.relay_completed(_js, False) and not _ft.relay_completed(_js[:-3], False)
          and not _ft.relay_completed(b'{"type": "error", "error": {}}', False))

    # control C, from HISTORY: the parent of the commit that brought `relay_completed` into
    # server.py (git log -S). There the same two broken 200s are marked seen.
    tree_c, c_sha, c_intro = px.history_tree(root, "hist-pre-completed", "relay_completed", "proxy/server.py")
    check(f"control C setup: pre-fix tree from history = {c_sha[:7]} (parent of {c_intro[:7] or '?'}, the commit "
          f"`git log -S relay_completed -- proxy/server.py` names); its server.py has no completion check",
          tree_c is not None and "relay_completed" not in (tree_c / "proxy" / "server.py").read_text(encoding="utf-8"),
          (c_sha, c_intro))
    if tree_c is not None:
        for name, mode, what in BROKEN:
            p, code, s_fail, _ = scenario("ctl-c-" + name, [mode], tree=tree_c)
            check(f"CONTROL (must fail the claim): on the pre-fix tree, {what} IS marked seen (1 owner, count 3)",
                  s_fail == (1, 3), (code, s_fail))
            p.stop()

    # ---- controls ------------------------------------------------------------------------------------
    MARK = '                _tagger.mark_seen(_tdec, _upstream_status if _tdone else "incomplete")\n'
    tree_a, problems = px.plant_tree(root, "plant-any-status",
                                     {"proxy/server.py": [(MARK, "                _tagger.mark_seen(_tdec, 200)  # PLANTED\n")]})
    check("control A setup: the mark_seen call occurs exactly once in server.py (the plant took)", not problems, problems)
    if not problems:
        p, code, s_fail, _ = scenario("ctl-a", [("status", 529)], tree=tree_a)
        check("CONTROL (must fail the claim): with mark_seen handed 200 always, the 529 marks the event seen",
              code == 529 and s_fail == (1, 3), (code, s_fail))
        p.stop()
    RELAY = '            log.info(f"[MSG] Streaming response...")\n'
    EARLY = (RELAY + "            if _tdec is not None and _tdec.live:  # PLANTED: marked before the relay\n"
             "                _tagger.mark_seen(_tdec, _upstream_status)\n")
    tree_b, problems = px.plant_tree(root, "plant-early-mark", {"proxy/server.py": [(RELAY, EARLY)]})
    check("control B setup: the relay start occurs exactly once in server.py (the plant took)", not problems, problems)
    if not problems:
        p, code, s_fail, _ = scenario("ctl-b", ["drop-chunked"], tree=tree_b)
        check("CONTROL (must fail the claim): marked before the relay loop, the dropped stream is marked seen",
              s_fail == (1, 3), s_fail)
        p.stop()
finally:
    teardown()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
