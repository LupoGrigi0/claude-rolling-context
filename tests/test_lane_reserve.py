#!/usr/bin/env python3
"""A lane of curations is reserved in the same step in which it is seen to be free (server.py, _reserve_lane).

"Is one running?" and "start one" were two steps with the whole plan between them: two requests of a lane answered at
the same moment both started one (seen 2026-12-27, twice in nine loaded runs of test_fair_landing).

  ROUNDS  the real handler on ONE core, 100 rounds: six requests of one lane, or six of each, answered at the same moment,
          all over the trigger; in every second round the plan takes 30 ms. Exactly one curation starts in each lane.
          Control: the tree before, from history
  WAYS    a reservation that stays would stop a mind's curation for good. A fault on every way out: the plan, the store,
          the watch, the thread that cannot start, nothing to evict, a curation that fails, the emergency one after a 400
          (before, in and after its curation), a request thread that is killed. After each the lane is free, the client had
          its one answer, and the next curation starts
  LIMIT   the last resort: a reservation too old, or whose request is gone, is taken away with an error line and a row; its
          owner, coming back, starts no second one
  MAIN    a helper's lane that is locked and reserved for good does not hold the main loop for a moment

Run: python3 tests/test_lane_reserve.py      (stdlib only)
"""
import http.client
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))


def world(tree, work, story):
    """In a process of its own: the stories, on one tree. -> one JSON object on the last line."""
    if hasattr(os, "sched_setaffinity"):
        os.sched_setaffinity(0, {sorted(os.sched_getaffinity(0))[-1]})
    sys.argv = ["_landing_sim.py", tree, work, "reserve"]
    import _landing_sim as W
    srv = W.srv
    real_total, meet = W.total_of, [None]

    def total(body):                                      # the stub answers when all of a round have asked
        if meet[0] is not None:
            try:
                meet[0].wait(20)
            except threading.BrokenBarrierError:
                pass
        return real_total(body)
    W.total_of = total

    def over(who, R):
        """A conversation that goes over the trigger with its next request."""
        s = W.Stream(R, *who, frame=9000, turn=(2500, 4000))
        while W.size(s) < W.TRIGGER + 3000:
            s.grow()
        return s

    def ask(streams):
        ts = [threading.Thread(target=W.post, args=(s, 0, s.system, W.TOOLS, s.hist)) for s in streams]
        [t.start() for t in ts]
        [t.join(60) for t in ts]

    def rounds(n):
        out = {"main": [], "helper": [], "both": []}
        sys.setswitchinterval(1e-5)
        plan, slow = srv._curation_private, [False]

        def planned(*a, **kw):                            # a long history, a tag store that is busy: 30 ms
            if slow[0]:
                time.sleep(0.03)
            return plan(*a, **kw)
        srv._curation_private = planned
        for k in range(n):
            R, slow[0] = W.fresh(k), k % 2 == 1
            kind = ("main", "helper", "both")[k % 3]
            whos = [(f"main-{i}", "") for i in range(6)] if kind != "helper" else []
            whos += [("main-0", f"agent-{i}") for i in range(6)] if kind != "main" else []
            streams = [over(w, R) for w in whos]
            W.GATE.clear()
            meet[0] = threading.Barrier(len(streams))
            ask(streams)
            meet[0] = None
            time.sleep(0.02)                              # (a new thread's first instruction)
            lanes = [e.get("lane") for e in srv.store.compressions if e["thread"] is not None and e["thread"].is_alive()]
            out[kind].append([lanes.count("main"), lanes.count("helper")])
            W.GATE.set()
            W.settle()
        sys.setswitchinterval(0.005)
        srv._curation_private = plan
        return out

    def held():
        return [x["name"] for x in (srv._hysteresis, srv._helpers) if x["reserved"] is not None]

    def after(s):
        """-> how many turns it takes, long after, until the next curation starts (0: it does not)."""
        n = W.started()
        for turn in range(1, 16):
            W.Clock.now += 5000
            s.grow()
            W.send(s, 0)
            if W.started() > n:
                return turn
        return 0

    def way(name, plant, agent="", status=()):
        """One request with the fault in its way, then a healthy one."""
        R = W.fresh(500 + len(name))
        s = over(("main", agent), R)
        undo, answers = plant(), []
        real_send = srv.ProxyHandler.send_response

        def counted(self, code, *a):
            answers.append(code)
            return real_send(self, code, *a)
        srv.ProxyHandler.send_response = counted
        STATUS[:] = list(status)
        try:
            W.post(s, 0, s.system, W.TOOLS, s.hist)
        except (http.client.HTTPException, OSError):      # killed before it answered
            with W.IDLE:
                W.IDLE.wait_for(lambda: W.BUSY[0] == 0, 20)
            W.settle()
        finally:
            for obj, attr, was in undo:
                setattr(obj, attr, was)
            srv.ProxyHandler.send_response = real_send
            STATUS.clear()
        o = {"answers": answers, "held": held(), "left": sum(e.get("prefix") is None and e.get("pending") is None and (
            e["thread"] is None or e["thread"].ident is None) for e in srv.store.compressions)}      # (never ran)
        o["next"] = after(s)
        o["held then"] = held()
        return o

    STATUS = []
    real_post = W.Stub.do_POST

    def refusing(self):                                   # a status for the next requests, else the stub as it is
        if not STATUS:
            return real_post(self)
        code = STATUS.pop(0)
        self.rfile.read(int(self.headers["content-length"]))
        out = b'{"type":"error","error":{"type":"invalid_request_error","message":"prompt is too long: 250000 tokens > 200000 maximum"}}'
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)
    W.Stub.do_POST = refusing

    def broken(obj, attr, exc=RuntimeError, when=lambda *a, **k: True):
        """`obj.attr` raises, once."""
        def plant():
            was, done = getattr(obj, attr), []

            def bad(*a, **k):
                if not done and when(*a, **k):
                    done.append(1)
                    raise exc("planted fault")
                return was(*a, **k)
            setattr(obj, attr, bad)
            return [(obj, attr, was)]
        return plant

    def nothing_to_do():
        kind = type(srv.compressor)
        was = kind.compress
        kind.compress = lambda self, *a, **k: None
        return [(kind, "compress", was)]

    curating = lambda self, *a, **k: getattr(self, "_target", None) is srv._do_background_compression  # noqa: E731

    reserved = lambda *a, **k: bool(held())  # noqa: E731

    def ways():
        out = {}
        for name, plant in (("the plan", broken(srv, "_curation_private")), ("the hashes", broken(srv, "_v2_hashes", when=reserved)),
                            ("the store", broken(srv.store, "add")), ("the watch", broken(srv, "_watch_landing")),
                            ("the cycle's note", broken(srv, "_hysteresis_note_cycle")),
                            ("the thread cannot start", broken(threading.Thread, "start", when=curating)),
                            ("nothing to evict", nothing_to_do), ("the curation fails", broken(type(srv.compressor), "compress")),
                            ("the request thread is killed", broken(srv, "_curation_private", SystemExit))):
            for agent in ("", "agent-1"):
                out[f"{name}{', a helper' if agent else ''}"] = way(name + agent, plant, agent)
        for name, plant, status in (
                ("400: healthy", lambda: [], (400,)),
                ("400: before its curation", broken(srv.store, "find_match", when=reserved), (400,)),
                ("400: its plan", broken(srv, "_curation_private"), (400,)),
                ("400: its curation", broken(type(srv.compressor), "compress"), (400,)),
                ("400: nothing to evict", nothing_to_do, (400,)),
                ("400: after its curation", broken(srv, "_watch_landing"), (400,)),
                ("400: killed in its plan", broken(srv, "_curation_private", SystemExit), (400,)),
                ("400: and once more", lambda: [], (400, 400))):
            out[name] = way(name, plant, "", status)
        return out

    def recuration():
        """The forced one: a fault while it is started gives the lane back and tells the tags layer."""
        W.fresh(900)
        told = []

        class Tagger:
            def recurate_failed(self, impossible=False, why=""):
                told.append((impossible, why))
        was, srv._tagger = srv._tagger, Tagger()
        try:
            srv._reserve_if_free(srv._hysteresis, srv.RECURATION)
            entry = srv._reserved_entry(srv._hysteresis, srv.store.add())
            got = srv._start_failed(RuntimeError("planted fault"))
        finally:
            srv._tagger = was
        return {"taken": got, "held": held(), "told": len(told), "gone": all(e is not entry for e in srv.store.compressions)}

    def limit():
        out, stop = {}, threading.Event()
        alive, dead = threading.Thread(target=stop.wait, daemon=True), threading.Thread(target=lambda: None)
        alive.start()
        dead.start()
        dead.join()
        for name, by, age in (("young", alive, 1.0), ("too old", alive, srv.RESERVED_FOR + 1), ("its request is gone", dead, 1.0)):
            s = over(("main", ""), W.fresh(700 + len(name)))
            srv._hysteresis["reserved"] = {"by": by, "at": W.Clock.now - age, "what": srv.ORDINARY, "entry": None}
            n = W.started()
            W.post(s, 0, s.system, W.TOOLS, s.hist)
            out[name] = {"started": W.started() - n, "said": sum("was still reserved" in x for x in W.LOG)}
            srv._hysteresis["reserved"] = None
        with open(W.WORK + "/data/metrics.csv", encoding="utf-8") as f:
            out["rows"] = f.read().count("lane reservation:")
        # taken away while its owner still plans: the owner starts nothing when it comes back
        s = over(("main", ""), W.fresh(777))
        real, other = srv._curation_private, {"by": alive, "at": W.Clock.now, "what": srv.ORDINARY, "entry": None}

        def lost(*a, **k):
            srv._hysteresis["reserved"] = other
            return real(*a, **k)
        srv._curation_private = lost
        try:
            n = W.started()
            W.post(s, 0, s.system, W.TOOLS, s.hist)
        finally:
            srv._curation_private = real
        out["owner comes back"] = {"started": W.started() - n, "the other's stays": srv._hysteresis["reserved"] is other,
                                   "502": sum("Upstream error" in x for x in W.LOG)}
        srv._hysteresis["reserved"] = None
        stop.set()
        return out

    def main_waits_for_nobody():
        s = over(("main", ""), W.fresh(800))
        srv._helpers["reserved"] = {"by": threading.current_thread(), "at": W.Clock.now, "what": srv.ORDINARY, "entry": None}
        n = W.started()
        with srv._helpers["lock"]:
            t = threading.Thread(target=W.post, args=(s, 0, s.system, W.TOOLS, s.hist))
            t.start()
            t.join(15)
            out = {"answered": not t.is_alive(), "started": W.started() - n}
        srv._helpers["reserved"] = None
        t.join()
        return out

    if story == "rounds":
        print(json.dumps(rounds(100)))
    else:
        print(json.dumps({"ways": ways(), "recuration": recuration(), "limit": limit(), "main": main_waits_for_nobody()}))


if len(sys.argv) > 1 and sys.argv[1] == "--world":
    world(*sys.argv[2:5])
    sys.stdout.flush()
    os._exit(0)

import _tags_proxy as tp  # noqa: E402
from _tags_s3 import Checker  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-lane-reserve-")).resolve()
RUNS = []
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))    # interrupted: the `finally` below stops the worlds


def start(name, tree, story):
    (root / name).mkdir()
    p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--world", str(tree), str(root / name / "work"), story],
                         stdout=open(root / name / "out", "w"), stderr=open(root / name / "err", "w"), cwd=str(root / name))
    RUNS.append(p)
    return name, p


def result(run):
    name, p = run
    p.wait(timeout=800)
    lines = (root / name / "out").read_text(encoding="utf-8").strip().splitlines()
    if p.returncode or not lines:
        check(f"the world `{name}` ran", False, (root / name / "err").read_text(encoding="utf-8")[-900:])
        return None
    return json.loads(lines[-1])


try:
    before, sha = tp.history_tree_before(root, "before", "def _reserve_lane(", "proxy/server.py")
    check(f"the control tree is the parent of the change, from history ({str(sha)[:10]})", before is not None, sha)
    new, old, ways = [result(x) for x in [start("new", REPO, "rounds"), start("old", before, "rounds"), start("ways", REPO, "ways")]]
    if new and old:
        print("ROUNDS")
        for kind, want, what in (("main", [1, 0], "six main sessions"), ("helper", [0, 1], "six subagents"), ("both", [1, 1], "six of each")):
            bad = [x for x in new[kind] if x != want]
            check(f"{what} answered at the same moment, {len(new[kind])} rounds: exactly one curation starts in each lane", new[kind] and not bad, bad)
        many = [x for kind in old for x in old[kind] if max(x) > 1]
        check(f"CONTROL (must FAIL it): before, more than one started in {len(many)} of 100 rounds, up to {max(map(max, many), default=0)}", len(many) > 30, many)
    if ways:
        print("WAYS")
        for name, o in ways["ways"].items():
            status = {"400: before its curation": [502], "400: and once more": [400], "400: its plan": [400], "400: nothing to evict": [400],
                      "400: its curation": [400], "400: after its curation": [400], "400: killed in its plan": []}.get(name, [200])
            check(f"{name}: one answer {status}, the lane is free, nothing half made is left, the next curation starts",
                  o["answers"] == status and not o["held"] and not o["left"] and not o["held then"]
                  # (at the first turn; where the emergency one did its work the history has to grow first)
                  and (o["next"] > 1 if name in ("400: healthy", "400: after its curation", "400: and once more") else o["next"] == 1), o)
        check("the forced re-curation: taken back, the tags layer is told", ways["recuration"] == {"taken": True, "held": [], "told": 1, "gone": True}, ways["recuration"])
        print("LIMIT")
        o = ways["limit"]
        check("a young reservation of a live request holds", o["young"] == {"started": 0, "said": 0}, o["young"])
        check("one that is too old, or whose request is gone, is taken away, with an error line and a row", o["rows"] == 2
              and all(o[k] == {"started": 1, "said": 1} for k in ("too old", "its request is gone")), o)
        check("its owner comes back: it starts nothing, leaves the other's alone, and sends no second answer",
              o["owner comes back"] == {"started": 0, "the other's stays": True, "502": 0}, o["owner comes back"])
        print("MAIN")
        check("the helpers' lane is locked and reserved: the main loop is answered and curated at once", ways["main"] == {"answered": True, "started": 1}, ways["main"])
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
