#!/usr/bin/env python3
"""The mind's main loop has its own lane for curations; its subagents share a second one (Crossing, 2026-12-26).

  GATE   in process: each lane has its own cap, landing and cooldown; two main sessions share one; the alarm
         `curation-failing` says whose it is, and a helper's does not take the slot from the mind's
  WAY    the real handler (_landing_sim.py): a helper has used up the slots, never landed, is still running, or
         keeps failing, and the main loop goes over the trigger: its curation starts with that very request
         control: the tree before the lanes, from history: it waits
  SIDE   a side call over the trigger starts no curation; the fourth in a row does, or the loop's next turn at once
  CARRY  in process: the carry reads transcripts from a disk. A helper whose read hangs does not hold up, nor cut
         short, what the mind's own curation or request waits for
  TWO    a main and a helper curation at the same time, a page made private meanwhile: each index line points to
         its own page, the private page's words are nowhere, the archive's batches do not overlap, the state file
         finds both again; a third curation is not started
         control (planted): both write into one CurationResults, as when there was only ever one: the page's words go out

Run: python3 tests/test_two_lanes.py      (stdlib only)
"""
import importlib.util
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import _tags_proxy as tp  # noqa: E402
from _tags_s3 import Checker  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-two-lanes-")).resolve()
os.environ.update(ROLLING_CONTEXT_HOME=str(root / "rch"), ROLLING_CONTEXT_LOG=str(root / "debug.log"), FERRY_DATA=str(root / "unit-data"))
RUNS = []
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))    # interrupted: the `finally` below stops the worlds


def gate():
    print("GATE")
    spec = importlib.util.spec_from_file_location("srv_lanes", REPO / "proxy" / "server.py")
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    log = logging.getLogger("lanes")
    log.addHandler(logging.NullHandler())
    main, helper = srv._lane(("s", "")), srv._lane(("s", "agent-1"))
    check("a main loop and a subagent are in two lanes; two main sessions, and two subagents, in one",
          main is not helper and srv._lane(("fork", "")) is main and srv._lane(("s", "agent-2")) is helper)
    allowed = lambda lane, t: srv._hysteresis_gate(160000, t, log, lane)[0]  # noqa: E731
    for k in range(4):
        srv._hysteresis_note_cycle(150000, 1000.0 + 20 * k, helper)
    check("the helpers' four slots are used up: theirs is held, the main loop's is not", not allowed(helper, 1080.0) and allowed(main, 1080.0))
    for k in range(4):
        srv._hysteresis_note_cycle(150000, 1100.0 + 20 * k, main)
    check("the main lane has the same cap for itself", not allowed(main, 1180.0) and allowed(helper, 1400.0))
    helper.update(recent=[], awaiting=True, awaiting_since=2000.0)
    check("a helper's landing is awaited in its lane only", not allowed(helper, 2010.0) and allowed(main, 2010.0))
    e, f = srv.store.add("helper"), srv.store.add()
    check("a store entry knows its lane", srv._lane_of(e) is helper and srv._lane_of(f) is main and srv._lane_of({}) is main)

    msgs = [{"role": "user", "content": "x"}] * 8

    def curate(lane, fail):
        def compress(messages, *a, **kw):
            if fail:
                raise RuntimeError("simulated curation fault")
            return [{"role": "user", "content": "P"}, {"role": "assistant", "content": "k"}] + messages[4:]
        srv.compressor.compress = compress
        srv._do_background_compression(srv.store.add(lane), msgs, {})
        a = srv._alarm or {}
        return a.get("kind"), a.get("lane")

    srv._alarm = None
    trail = [curate("helper", True), curate("helper", True)]
    check("a helper's failures: the alarm names the lane, and only its lane cools down", trail == [(None, None), ("curation-failing", "helper")]
          and helper["failed_at"] > 0 and main["failed_at"] == 0, (trail, main["failed_at"]))
    trail = [curate("main", True), curate("main", True), curate("helper", True), curate("helper", False)]
    check("the mind's own takes the slot; a helper's next failure or success does not touch it",
          trail == [("curation-failing", "helper")] + [("curation-failing", "main")] * 3, trail)
    check("... its own success ends it", curate("main", False) == (None, None), srv._alarm)


def carry():
    print("CARRY")
    import threading
    import time
    import uuid
    import lead_head
    for d in ("heads", "cfg"):
        (root / d).mkdir()
    h, sid = lead_head.Heads(str(root / "heads"), str(root / "cfg")), str(uuid.uuid4())
    real, hold = h._decide, threading.Event()

    def slow(sid_, agent, *a):
        if agent:
            hold.wait(30)
        return real(sid_, agent, *a)
    h._decide = slow
    msgs = [{"role": "user", "content": f"m{k}"} for k in range(6)]
    try:
        helper = h.choose_aside([0.2], sid, "agent-1", {"role": "user", "content": "P-helper"}, msgs, 4)
        t0 = time.monotonic()
        mind = h.choose_aside([10.0], sid, "", {"role": "user", "content": "P-mind"}, msgs, 4)
        took = time.monotonic() - t0
        check(f"a helper's choice hangs on its disk: the mind's own is made at once ({took:.1f} s)", helper is None and mind is not None and took < 5)
        h.running[object()] = time.monotonic() - 60, (sid, "agent-1")
        check("a helper that is stuck cuts its own waits short, not the mind's", h.stuck((sid, "agent-1")) and not h.stuck((sid, "")))
    finally:
        hold.set()


def world(name, tree, stories):
    (root / name).mkdir()
    p = subprocess.Popen([sys.executable, str(REPO / "tests" / "_landing_sim.py"), str(tree), str(root / name / "work"), stories],
                         stdout=open(root / name / "out", "w"), stderr=open(root / name / "err", "w"), cwd=str(root / name))
    RUNS.append(p)
    return name, p


def result(run):
    name, p = run
    p.wait(timeout=600)
    lines = (root / name / "out").read_text(encoding="utf-8").strip().splitlines()
    if p.returncode or not lines:
        check(f"the world `{name}` ran", False, (root / name / "err").read_text(encoding="utf-8")[-900:])
        return None
    return json.loads(lines[-1])


try:
    gate()
    carry()
    before, sha = tp.history_tree_before(root, "before", "_helpers = _new_lane", "proxy/server.py")
    check(f"the control tree is the parent of the lanes, from history ({str(sha)[:10]})", before is not None, sha)
    shared, prob = tp.plant_tree(root, "plant-shared", {"proxy/server.py": [(
        "        res = CurationResults()                  # this curation's own; another may run at the same time\n",
        "        res = globals().setdefault('_planted', CurationResults())   # PLANTED: both write into one\n")]})
    runs = [world("new", REPO, "lanes"), world("old", before, "lanes"), world("two", REPO, "two"), world("two-shared", shared, "two")]
    new, old, two, bad = [result(x) for x in runs]

    if new and old:
        print("WAY")
        n, o = new["in_the_way"], old["in_the_way"]
        for key, what in (("slots", "helpers have used up the slots"), ("landing", "a helper's curation never landed"),
                          ("failing", "a helper's curation has just failed")):
            check(f"{what}: the main loop's curation starts with the request that goes over the trigger",
                  n[key]["waited"] == 0 and not n[key]["held"], n[key])
            check(f"CONTROL (before): it waited {o[key]['waited']} s", o[key]["waited"] >= 60 and o[key]["held"], o[key])
        check("setup: the helpers did curate, and did fail", n["slots"]["helpers"] >= 4 and o["slots"]["helpers"] >= 4
              and n["landing"]["helpers"] == 1 and n["failing"]["failed"] == o["failing"]["failed"] == 1, (n, o))
        check("a helper's curation is still running: the main loop's runs beside it", n["running"] == {"helpers": 1, "both": True}, n["running"])
        check("CONTROL (before): it did not start", o["running"] == {"helpers": 1, "both": False}, o["running"])
        print("SIDE")
        check("three side calls over the trigger start nothing, the fourth in a row does", new["side"]["side_calls"][:4] == [0, 0, 0, 1], new["side"])
        check("... and the loop's own next turn does at once", new["side"]["then_the_loop"] == [0, 1], new["side"])
        check("CONTROL (before): the first side call started one", old["side"]["side_calls"][0] == 1, old["side"])
    if two and bad:
        print("TWO")
        check("one curation in each lane, and no third for another helper or another main session", two["together"] == 2
              and two["lanes"] == ["helper", "main"], (two["together"], two["lanes"]))
        check("every index line points to its own conversation's page, and says what is there", two["mind"]["lines"] > 3
              and two["helper"]["lines"] > 3 and not two["mind"]["wrong"] and not two["helper"]["wrong"], (two["mind"], two["helper"]))
        check("the page made private while both ran: `[private, N tokens]` in the mind's index, its words in no prefix and not in the state file",
              two["mind"]["private"] >= 1 and not two["mind"]["secret"] and not two["helper"]["secret"] and not two["state"]["secret"]
              and "applied" in two["receipts"], two)
        check("... and nothing of the helper's was taken for private", two["helper"]["private"] == 0, two["helper"])
        check("the archive: every line in exactly one batch, one writer at a time", two["ledger"] and all(two["ledger"]) and two["inside"] == 1, two)
        check("proxy-state.json holds both, and the next proxy finds both", two["state"]["entries"] == 2 and two["state"]["found"] == [True, True], two["state"])
        check("two cycle numbers, two plans, two counted", two["cycles"] == ["1", "2"] and two["plans"] == 2 and two["count"] == 2, two)
        check("CONTROL (planted: one CurationResults for both): the private page's words go out", not prob and bad["mind"]["secret"], (prob, bad["mind"]))
finally:
    for p in RUNS:
        if p.poll() is None:
            p.kill()
    if check.failed or not check.passed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed or not check.passed else 0)
