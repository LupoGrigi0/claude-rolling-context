#!/usr/bin/env python3
"""Ferry tags, stage 3: H8's curation_busy reads the compression store UNDER the store's
lock (review F7; design §4 H8, §8).

server.py hands the tags layer `curation_busy` = "any store entry whose thread is alive, or whose
result is not promoted yet" (review M2, 2026-12-25: the spool is decided before the promotion).
It iterated store.compressions bare while the curation thread and the request threads
add and remove entries under store._lock. The claim, measured on the real server module
(server.py loaded as a module with the tags block on, never served):
  * with store._lock HELD by another thread, curation_busy() WAITS for it (it is inside
    the lock, so it never reads a list mid-change);
  * released, it answers: False with no live thread, True with an entry whose thread is
    alive, False again once that thread ends.

The test is its own control: on the pre-fix tree curation_busy() returns while the lock
is held (proven before the fix was committed). Private temp dirs. Hark, 2026-12-19.
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "proxy"))
tmp = Path(tempfile.mkdtemp(prefix="ferry-tags-busylock-"))
os.environ.update(ROLLING_CONTEXT_HOME=str(tmp / "rch"), ROLLING_CONTEXT_LOG=str(tmp / "debug.log"),
                  ROLLING_CONTEXT_CURATION="ferry", FERRY_DATA=str(tmp / "ferry-data"),
                  FERRY_TAGS_JSON=json.dumps({"enabled": True, "kill_switch": str(tmp / "ks")}))
(tmp / "ferry-data").mkdir()

spec = importlib.util.spec_from_file_location("ferry_server_busy", HERE.parent / "proxy" / "server.py")
srv = importlib.util.module_from_spec(spec)
sys.modules["ferry_server_busy"] = srv
spec.loader.exec_module(srv)

passed, failed = 0, 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({ctx})" if ctx is not None else ""))


try:
    busy = getattr(srv._tagger, "_curation_busy", None)
    check("setup: the server module built its tags layer with a curation_busy hook",
          srv._tagger is not None and callable(busy), srv._tags)
    if callable(busy):
        out = {}
        srv.store._lock.acquire()
        try:
            t = threading.Thread(target=lambda: out.setdefault("v", busy()), daemon=True)
            t.start()
            t.join(0.5)
            waited = t.is_alive()
        finally:
            srv.store._lock.release()
        t.join(5)
        check("F7: with store._lock held elsewhere, curation_busy() WAITS (it reads the store under the lock)",
              waited, out)
        check("F7: released, it answers False (no live curation thread)", out.get("v") is False, out)
        gate = threading.Event()
        worker = threading.Thread(target=gate.wait, daemon=True)
        entry = srv.store.add()
        entry["thread"] = worker
        worker.start()
        check("curation_busy() is True while an entry's thread is alive", busy() is True)
        gate.set()
        worker.join(5)
        check("and False once it has ended with no result", busy() is False)
        entry["pending"], entry["pending_hashes"] = [{"role": "user", "content": "p"}, {"role": "assistant", "content": "ok"}], ["h"]
        check("M2: True while its result waits for the request it lands on", busy() is True)
        check("M2: that is not a live thread (any_alive, the forced re-curation's own check, stays False)",
              srv.store.any_alive() is False)
        check("M2: the promotion ends it", srv._promote_pending(entry) is True and busy() is False)
        srv.store.remove(entry)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
