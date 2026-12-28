#!/usr/bin/env python3
"""What a request leaves behind in the proxy, and how often it reads the same page (card T26; Hark, 2026-12-27).

  HISTORY  when a request is answered, nothing holds its messages any more. Tags on: rings, pins, a private page, a hidden set, a heartbeat on minimal
           context, a subagent, the kill switch, a curation. The proxy runs with Python's cycle collector OFF, so a cycle stays and is seen: before, the decision of
           each request and its index held each other, and with them some MB of history, until the collector came by.
  GIVEN BACK  (Linux with glibc) blocks of the size of a body are mappings of their own, also after a bigger one was freed.
  STARTS   also on a Python built without ctypes. A stored chain holds plain lists (Hashes knows its messages by id(), and an id is used again).
  HASHES   the older versions of the page hashes are what they were, on 4,000 random messages, and each page is looked at once per request, not four times.

Control: the trees before, from history. The size itself (MB under load) is tests/test_tags_load.py --full.
"""
import importlib.util
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
import _tags_min as mn  # noqa: E402
from _tags_s3 import Checker, Mind, asst, honest, user, work  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-memory-"))
PROCS, OVER = [], [0]
rec = tp.Recorder(tokens_for_body=lambda ms: honest(ms) + OVER[0])
MAIN = "\ndef _say_where():\n"
LOOK = '''
import gc as _gc                                          # INSTRUMENT: no collector, and a word on what is still there
_gc.disable()
def _look():
    while True:
        time.sleep(0.05)
        ask = os.path.join(_ferry_data, "LOOK")
        if os.path.exists(ask):
            long_ = [x for x in _gc.get_objects() if type(x) is list and len(x) > 60 and all(type(m) is dict and "role" in m for m in x)]
            with open(ask + ".tmp", "w") as f:
                f.write(" ".join([str(len(long_))] + [type(e.get("v3_hashes")).__name__ for e in store._compressions]))
            del long_
            os.replace(ask + ".tmp", ask + "ED")
            os.remove(ask)
threading.Thread(target=_look, daemon=True).start()
'''


def left_over(name, tree):
    """-> (requests sent, message lists still there afterwards)."""
    switch = root / f"{name}-switch"
    m = Mind(root, name, mn.block(switch), rec, PROCS, tree=tree)
    h = work(30, "w", 300) + mn.GUIDE + [user("PINME keep"), asst("kept"), user("PRIVME told"), asst("ok")] + [x for i in range(3) for x in (user(f"SETME {i}"), asst("in"))] \
        + fx.ring_group("r1") + fx.ring_group("r2") + [user("go")]
    n = 0

    def send(more=(), agent=None, hist=None):
        nonlocal n, h
        h = h + list(more)
        m.hist = hist or h
        tp.send(m.px.port, fx.payload(m.hist), session="sess-mem", extra_headers={"x-claude-code-agent-id": agent} if agent else None)
        n += 1

    def op(*args):
        oid = tp.queued_id(m.cli(*args)[1])
        send([asst("k"), user("on")])
        return m.status(oid)[0]
    send()
    done = [op("pin", "--grep", "PINME"), op("add", "private", "--grep", "PRIVME"), op("add", "lore", "--grep", "SETME"), op("add", "for:heartbeat", "--grep", "PILOTS-GUIDE"), op("ka-thunk", "lore")]
    send([asst("k"), user(mn.KA)])
    minimal = len(rec.last["messages"]) < 20
    for i in range(4):
        send(agent="agent-1", hist=work(40, "helper", 200) + [user(f"go {i}")])
    switch.write_text("", encoding="utf-8")
    send([asst("k"), user("off")])
    switch.unlink()
    OVER[0] = 300000
    send([asst("k"), user("over")])
    OVER[0] = 0
    curated = tp.wait_until(lambda: m.curations() >= 1, timeout=30)
    for i in range(6):
        send([asst("k"), user(f"later {i}")])
    done.append(op("re-thunk", "lore"))
    time.sleep(1)
    (m.data / "LOOK").write_text("", encoding="utf-8")
    ok = tp.wait_until(lambda: (m.data / "LOOKED").exists(), timeout=20)
    said = (m.data / "LOOKED").read_text().split() if ok else []
    left, stored = int(said[0]) if said else None, said[1:]
    m.stop()
    errors = [ln for ln in (root / name / "debug.log").read_text(encoding="utf-8", errors="replace").splitlines() if "[TAGS]" in ln and "[ERROR]" in ln]
    return {"requests": n, "ops": done, "minimal": minimal, "curated": curated, "left": left, "stored": stored, "errors": errors[:3]}


MALLOC = """
import ctypes, importlib.util, os, sys
sys.path.insert(0, sys.argv[1] + "/proxy")
spec = importlib.util.spec_from_file_location("srv", sys.argv[1] + "/proxy/server.py"); srv = importlib.util.module_from_spec(spec); spec.loader.exec_module(srv)
getattr(srv, "_give_memory_back", lambda: None)()
c = ctypes.CDLL("libc.so.6"); c.malloc.restype = ctypes.c_void_p; c.malloc.argtypes = [ctypes.c_size_t]; c.free.argtypes = [ctypes.c_void_p]
class MI(ctypes.Structure): _fields_ = [(n, ctypes.c_size_t) for n in "arena ordblks smblks hblks hblkhd usmblks fsmblks uordblks fordblks keepcost".split()]
c.mallinfo2.restype = MI
c.free(c.malloc(8 << 20))
[c.malloc(1 << 20) for _ in range(8)]                     # what loading server.py left free in the heap is used up first
was = c.mallinfo2().hblks
got = [c.malloc(1 << 20) for _ in range(8)]
print(c.mallinfo2().hblks - was)
"""


def own_mappings(tree, name, **env):
    """After ONE block of 8 MB was freed: how many of 8 blocks of 1 MB are a mapping of their own (which goes back when it is freed)?"""
    d = root / name
    d.mkdir()
    e = {k: v for k, v in os.environ.items() if not k.startswith(("FERRY_", "ROLLING_", "MALLOC_"))}
    e.update(FERRY_DATA=str(d), ROLLING_CONTEXT_HOME=str(d), ROLLING_CONTEXT_LOG=str(d / "log"), **env)
    r = subprocess.run([sys.executable, "-c", MALLOC, str(tree)], capture_output=True, text=True, env=e, timeout=60)
    return int(r.stdout.split()[-1]) if r.returncode == 0 else r.stderr[-300:]


NO_CTYPES = """
import importlib.util, sys
class No:
    def find_spec(self, name, *a):
        if name.split(".")[0] in ("ctypes", "_ctypes"): raise ModuleNotFoundError("No module named '_ctypes'")
sys.meta_path.insert(0, No())
sys.path.insert(0, sys.argv[1] + "/proxy")
spec = importlib.util.spec_from_file_location("srv", sys.argv[1] + "/proxy/server.py"); srv = importlib.util.module_from_spec(spec); spec.loader.exec_module(srv)
srv._give_memory_back()
print("went on")
"""


def without_ctypes(tree, name):
    d = root / name
    d.mkdir()
    e = {k: v for k, v in os.environ.items() if not k.startswith(("FERRY_", "ROLLING_", "MALLOC_"))}
    e.update(FERRY_DATA=str(d), ROLLING_CONTEXT_HOME=str(d), ROLLING_CONTEXT_LOG=str(d / "log"))
    r = subprocess.run([sys.executable, "-c", NO_CTYPES, str(tree)], capture_output=True, text=True, env=e, timeout=60)
    return ((r.stdout if r.returncode == 0 else r.stderr).strip().splitlines() or [""])[-1]


def load(tree):
    spec = importlib.util.spec_from_file_location(f"pagekey_{abs(hash(str(tree)))}", Path(tree) / "proxy" / "pagekey.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def random_message(R):
    REM = "<system-reminder>note</system-reminder>"

    def text():
        return R.choice(["", "a word", REM, REM + "\n", "  " + REM, f"before {REM} after", REM + "x", "<b>", f"{REM}{REM}"])

    def block(deep=True):
        k = R.choice(["text"] * 4 + ["thinking", "redacted_thinking", "tool_use", "tool_result", "odd"])
        if k == "text":
            b = {"type": "text", "text": text()}
        elif k == "thinking":
            b = {"type": "thinking", "thinking": R.choice("abc"), "signature": "s"}
        elif k == "redacted_thinking":
            b = {"type": k, "data": "d"}
        elif k == "tool_use":
            b = {"type": k, "id": "t", "name": "Bash", "input": {"b": 1, "a": text()}}
        elif k == "tool_result":
            b = {"type": k, "tool_use_id": "t", "content": R.choice([text(), None, [block(False) for _ in range(R.randrange(3))] if deep else []])}
        else:
            return R.choice(["a string", None, 7, {"type": "image", "source": {}}, {"type": "text"}, {"type": "text", "text": None},
                             {"type": "text", "text": "x", "content": [{"type": "thinking", "thinking": "a"}]}])
        if R.random() < 0.3:
            b["cache_control"] = {"type": "ephemeral"}
        return b
    m = {"role": R.choice(["user", "assistant", "system"]), "content": R.choice([text(), None, *[[block() for _ in range(R.randrange(4))] for _ in range(6)]])}
    if R.random() < 0.02:
        del m["content"]
    return m


def looks(tree, n=300):
    """A request's four questions (find_match, the tags layer): how often is a page examined for each?"""
    pk = load(tree)
    msgs = [x for i in range(n // 2) for x in (user([{"type": "text", "text": f"u{i}"}, {"type": "text", "text": "b"}]), {"role": "assistant", "content": [{"type": "text", "text": "a"}]})]
    seen, was = [0], pk._may_differ

    def counted(*a):
        seen[0] += 1
        return was(*a)
    pk._may_differ = counted
    hs = pk.hash_messages(msgs)
    for f in (pk.legacy_hashes, pk.v2_hashes, pk.v2_hashes, pk.legacy_hashes):
        f(msgs, hs)
    return seen[0] / n


try:
    before, sha, _i = tp.history_tree(root, "before", "It holds the lists it needs, NEVER the decision", "proxy/ferry_tags.py")
    four, sha4, _i = tp.history_tree(root, "four", "class Hashes(list)", "proxy/pagekey.py")
    check(f"control setup: the trees before, from history ({sha[:10]}, {sha4[:10]})", before is not None and four is not None, (sha, sha4))
    print("HISTORY")

    def seen_from_inside(tree):
        p = Path(tree) / "proxy" / "server.py"
        s = p.read_text(encoding="utf-8")
        assert s.count(MAIN) == 1
        p.write_text(s.replace(MAIN, LOOK + MAIN), encoding="utf-8")
        return tree
    o = left_over("now", seen_from_inside(tp.plant_tree(root, "now-tree", {})[0]))
    check(f"{o['requests']} requests through every part of the tags layer, no cycle collector: at most 2 histories are still there ({o['left']})",
          o["ops"] == [0] * 6 and o["minimal"] and o["curated"] and o["left"] is not None and o["left"] <= 2 and not o["errors"], o)
    check(f"a stored chain holds plain lists, nothing that remembers a request's ({len(o['stored'])} stored)", o["stored"] and set(o["stored"]) == {"list"}, o["stored"])
    oc = left_over("then", seen_from_inside(before))
    check(f"CONTROL (must FAIL it): before, at least one for each of them ({oc['left']})", oc["left"] is not None and oc["left"] >= oc["requests"] * 0.8, oc)

    if sys.platform.startswith("linux"):
        print("GIVEN BACK")
        learns, sha3, _i = tp.history_tree(root, "learns", "def _give_memory_back", "proxy/server.py")
        now, then, theirs = own_mappings(REPO, "m-now"), own_mappings(learns, "m-then"), own_mappings(REPO, "m-env", MALLOC_MMAP_THRESHOLD_="4194304")
        check(f"after a big block was freed, blocks of 1 MB are still mappings of their own ({now} of 8); CONTROL, {sha3[:10]}: {then}", now == 8 and then == 0, (now, then))
        check(f"a limit of 4 MB in the environment is left alone ({theirs} of 8)", theirs == 0, theirs)
        older, sha5, _i = tp.history_tree(root, "no-ctypes", "except (ImportError, OSError, AttributeError)", "proxy/server.py")
        now, then = without_ctypes(REPO, "c-now"), without_ctypes(older, "c-then")
        check(f"a Python built without ctypes: Ferry starts all the same; CONTROL, {(sha5 or '')[:10]}: it does not", now == "went on" and "_ctypes" in then, (now, then))

    print("HASHES")
    new, old, R = load(REPO), load(four), random.Random(26)
    bad = []
    for k in range(200):
        msgs = [random_message(R) for _ in range(20)]
        a, b = new.hash_messages(msgs), old.hash_messages(msgs)
        for name in ("v2_hashes", "legacy_hashes", "v2_hashes"):
            x, y = getattr(new, name)(msgs, a), getattr(old, name)(msgs, b)
            if x != y or (x is a) != (y is b) or a != b:
                bad.append((name, json.dumps(msgs)[:200]))
    differ = sum(new.v2_hashes([m], new.hash_messages([m])) != new.hash_messages([m]) or new.legacy_hashes([m], new.hash_messages([m])) != new.hash_messages([m])
                 for m in (random_message(R) for _ in range(1000)))
    check(f"versions 1 and 2 of 4,000 random messages are the values from before, and the very list itself where nothing differs ({differ} of 1,000 do differ)", not bad and differ > 200, (bad[:3], differ))
    a, b = [user([{"type": "text", "text": "one"}])], [user([{"type": "text", "text": "two"}])]
    hs = new.hash_messages(a)
    new.v2_hashes(a, hs)
    check("a list of hashes that is asked about OTHER messages is worked out anew", new.v2_hashes(b, hs) == old.v2_hashes(b, old.hash_messages(a)))
    check("a stored chain cut out of it is a plain list, and nothing in it is a message", type(hs[:1]) is list and all(isinstance(x, str) for v in hs.older[1].values() if v for x in v) and isinstance(hs.older[0], int), hs.older)
    n, c = looks(REPO), looks(four)
    check(f"each page is examined once per request for its older hashes ({n:g})", n == 1, n)
    check(f"CONTROL (must FAIL it): before, four times ({c:g})", c == 4, c)
except tp.CouldNotLook as e:
    print(f"COULD-NOT-LOOK: {e}")
    check("the proxies came up", False, e)
finally:
    tp.stop_all(PROCS)
    if check.failed or not check.passed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed or not check.passed else 0)
