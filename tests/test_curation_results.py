#!/usr/bin/env python3
"""Two curations at the same time, and a set's index line that no one owned (2026-12-26).

compress() used to leave its results on the ONE shared compressor, and the curation read them afterwards. The gate holds an ordinary
curation while another runs, but the emergency curation after a provider's 400 (F13) is not behind it. So two conversations could overlap,
and the first read the second's results, or none.

  OVERLAP  a real proxy, two conversations. B's request is refused (400) and its emergency curation runs while A's ordinary one is between its
           own work and the reading of its results. In that window a page of A is made private. (A tree with PAUSES planted, and the lane open: with_pauses.)
             other's   B finishes in the window: A used to read B's archive batch;
             none      B has only begun: A used to read "no batch".
           Then: is the page's line in A's prefix, on the wire, in proxy-state.json; what does `status` say; does a line of B lose its words; does
           a later curation mend it; is A's pending set line written twice.
  SHARED   a session that goes on with the same history curates first, and then the mind goes on from that same prefix: the line stands
           in it once, over three curations, and waits no longer.
  UNIT     two compress() calls that overlap: each has its own batch, plan, released groups, impossible flag; the counters count both.
  OWNER    a ka-thunked set's index line goes to the conversation that hid it: not to a subagent, nor to another session that does not
           hold the pages; a session that goes on with the same history under another id has it too.

Controls: the tree before, from history. Synthetic text only. Private temp root. Hark, 2026-12-26.
"""
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
from _tags_s3 import Checker, Mind  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-curation-results-"))
PROCS = []
TRIG, TARG = 10000, 6000
FLAG = {"over": False}
rec = tp.Recorder(tokens_for_body=lambda ms: max(TRIG + 500, len(json.dumps(ms)) // 4) if FLAG["over"] else 1000)
BLOCK = {"enabled": True, "kill_switch": str(root / "no-switch"), "capacity_margin_tokens": 1000, "set_op_max_per_window": 50}
TOO_LONG = (400, b'{"type":"error","error":{"type":"invalid_request_error","message":"prompt is too long: 250000 tokens > 200000 maximum"}}')

# A pause where the file HOLD-<place>-<conversation> stands; IN-<place>-<conversation> says that it was reached.
PAUSE = ("import time as _t, json as _j, os as _o\n"
         "{i}_d = _o.environ['FERRY_DATA']; _c = 'CONVA' if 'CONVA' in _j.dumps(messages) else 'CONVB'\n"
         "{i}_h = f'{{_d}}/HOLD-{place}-{{_c}}'\n"
         "{i}if _o.path.exists(_h):\n"
         "{i}    open(f'{{_d}}/IN-{place}-{{_c}}', 'w').close()\n"
         "{i}    _w = _t.monotonic()\n"
         "{i}    while _o.path.exists(_h) and _t.monotonic() - _w < 90:\n"
         "{i}        _t.sleep(0.01)\n")
BEFORE = '    log.info(f"[BG] Starting compression of {len(messages)} messages...")\n'
AFTER = "        if compressed is None:\n            # Nothing worth compressing"
INSIDE = "        evicted = messages[start_idx:keep_from_idx]\n        if not evicted:\n            return existing_payload"


def with_pauses(tree):
    for rel, needle, place, ind in (("proxy/server.py", BEFORE, "before", 4), ("proxy/server.py", AFTER, "after", 8), ("proxy/curation.py", INSIDE, "inside", 8)):
        p = Path(tree) / rel
        s = p.read_text(encoding="utf-8")
        assert s.count(needle) == 1, (rel, place, s.count(needle))
        p.write_text(s.replace(needle, " " * ind + PAUSE.format(i=" " * ind, place=place) + needle), encoding="utf-8")
    # Since the two lanes (2026-12-26) an emergency curation fills its lane and an ordinary one waits for it. They can still
    # overlap, across the lanes and after F13's 60 s; here the second is let through, so that the claim keeps its test.
    p = Path(tree) / "proxy" / "server.py"
    s = p.read_text(encoding="utf-8")
    lane = '                    entry["thread"] = threading.current_thread()\n'
    assert s.count(lane) == ("_new_lane" in s)
    s, reserve = s.replace(lane, ""), "if not _reserve_if_free(_gate, EMERGENCY):"
    assert s.count(reserve) == ("def _reserve_if_free" in s)
    p.write_text(s.replace(reserve, "if store.any_alive(_gate['name']) and not _reserve_if_free(_gate, EMERGENCY):"), encoding="utf-8")
    return tree


def text(prefix, n, chars=560):
    return [m for i in range(n) for m in (fx.user(f"{prefix}{i} " + "lorem ipsum " * (chars // 12)), fx.assistant(f"ok {prefix}{i}"))]


def index_of(wire):
    c = wire[0].get("content") if wire else ""
    c = c if isinstance(c, str) else "\n".join(b.get("text", "") for b in c)
    return [ln for ln in c.split("\n") if ln.startswith("- [") and "→ archive_" in ln]


class Two:
    """One proxy, two conversations A and B."""

    def __init__(self, name, tree):
        self.m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=TRIG, target=TARG)
        self.data, self.hist = self.m.data, {}
        self.sess = {"A": f"sess-a-{name}", "B": f"sess-b-{name}"}

    def send(self, who, hist, over=False, agent=None, session=None):
        n = len(rec.got)
        FLAG["over"] = over
        try:
            tp.send(self.m.px.port, fx.payload(hist), session=session or self.sess[who], extra_headers={"x-claude-code-agent-id": agent} if agent else None)
        except urllib.error.HTTPError:
            pass
        finally:
            FLAG["over"] = False
        return [g["messages"] for g in rec.got[n:] if "count_tokens" not in g["path"]][-1]

    def ask(self, who, hist, *args):
        """ferry_tag.py, run in that conversation. -> (the op, its history with the answer)."""
        if "--later" not in (self.m.tree / "proxy" / "ferry_tag.py").read_text(encoding="utf-8"):
            args = [a for a in args if a != "--later"]     # (the default then)
        os.environ["CLAUDE_CODE_SESSION_ID"], self.m.hist = self.sess[who], []
        try:
            oid, (_rc, out) = self.m.queue(*args)
        finally:
            del os.environ["CLAUDE_CODE_SESSION_ID"]
        return oid, hist + tp.ran(out, args)

    def ready(self):
        return (root / self.m.name / "debug.log").read_text(encoding="utf-8", errors="replace").count("Compression ready")

    def curate(self, who, hist, **kw):
        n = self.ready()
        w = self.send(who, hist, over=True, **kw)
        ok = tp.wait_until(lambda: self.ready() > n, timeout=30)
        return ok, w

    def hold(self, place, who):
        (self.data / f"HOLD-{place}-CONV{who}").write_text("", encoding="utf-8")

    def reached(self, place, who):
        return tp.wait_until(lambda: (self.data / f"IN-{place}-CONV{who}").exists(), timeout=30)

    def go(self, place, who):
        (self.data / f"HOLD-{place}-CONV{who}").unlink()

    def state(self):
        p = self.data / "proxy-state.json"
        return p.read_text(encoding="utf-8") if p.exists() else ""


def more(h, tag, n=0):
    return h + [fx.assistant("k")] + text(tag, n) + [fx.user(f"next {tag}")]


def overlap(name, tree, how):
    beacon = "BEACON" + secrets.token_hex(6)
    t, o = Two(name, tree), {}
    A = text("CONVA-a", 3) + [fx.user(f"{beacon} what I told no one PRIVSEL"), fx.assistant(f"{beacon} kept")] \
        + [fx.user("LORESEL one " + "z" * 300), fx.assistant("lore")] + text("CONVA-b", 16) + [fx.user("go")]
    B = text("CONVB-", 24) + [fx.user("go")]
    t.send("A", A)
    t.m.queue("add", "lore", "--grep", "LORESEL")
    A = more(A, "CONVA-1")
    t.send("A", A)
    kt = t.m.queue("ka-thunk", "lore")[0]
    A = more(A, "CONVA-2")
    t.send("A", A)
    o["set"] = t.m.status(kt)[0]
    # B is refused: its emergency curation starts, and nothing else in the proxy counts it as running
    t.hold("before", "B")
    got = {}

    def b():
        got["B"] = t.send("B", B)
    rec.statuses[:] = [TOO_LONG]
    tb = threading.Thread(target=b)
    tb.start()
    o["setup"] = [t.reached("before", "B")]
    rec.statuses[:] = []
    t.hold("after", "A")
    n = t.ready()
    t.send("A", A, over=True)                             # A's ordinary curation, on its own trigger
    o["setup"].append(t.reached("after", "A"))
    op, A = t.ask("A", A, "add", "private", "--grep", "PRIVSEL", "--later")
    A = more(A, "CONVA-3")
    t.send("A", A)                                        # in the window: the page is private from here on
    o["op"] = t.m.status(op)[0]
    if how == "none":
        t.hold("inside", "B")
    t.go("before", "B")
    if how == "none":
        o["setup"].append(t.reached("inside", "B"))
    else:
        tb.join(60)
    t.go("after", "A")
    o["setup"].append(tp.wait_until(lambda: t.ready() > n + (how != "none"), timeout=30))
    if how == "none":
        t.go("inside", "B")
        tb.join(60)
    time.sleep(0.5)
    A = more(A, "CONVA-4")
    w = t.send("A", A)
    o["injected"] = bool(index_of(w))
    o["wire"], o["state"] = sum(beacon in ln for ln in index_of(w)), t.state().count(beacon)
    o["own lines private"] = sum(ln.startswith("- [private, ") for ln in index_of(w))
    st = t.m.status(op)[1]
    o["status says done"] = "done" in str(st.get("gist_removed_at"))
    B = more(B, "CONVB-1")
    ib = index_of(t.send("B", B))
    o["B injected"], o["B's lines without words"] = bool(ib), sum(ln.startswith("- [private, ") for ln in ib)
    o["curated again"] = []
    for k in range(2):
        A = more(A, f"CONVA-5{k}", 14)
        ok, _w = t.curate("A", A)
        A = more(A, f"CONVA-6{k}")
        w = t.send("A", A)
        o["curated again"].append(ok)
    o["wire later"], o["state later"] = sum(beacon in ln for ln in index_of(w)), t.state().count(beacon)
    o["set lines"] = sum("[set:lore]" in ln for ln in index_of(w))
    again, A = t.ask("A", A, "add", "private", "--grep", "PRIVSEL", "--now")     # the way out for one whom it has hit
    A = more(A, "CONVA-7")
    w = t.send("A", A)
    o["asked again, --now"] = (t.m.status(again)[0], sum(beacon in ln for ln in index_of(w)), t.state().count(beacon))
    t.m.stop()
    log = (root / name / "debug.log").read_text(encoding="utf-8", errors="replace")
    o["errors"] = [ln[:200] for ln in log.splitlines() if "Compression failed" in ln or "after-curation failed" in ln]
    return o


def owner(name, tree):
    t, o = Two(name, tree), {}
    A = text("CONVA-a", 3) + [fx.user("LORESEL one " + "z" * 300), fx.assistant("lore")] + text("CONVA-b", 16) + [fx.user("go")]
    t.send("A", A)
    t.m.queue("add", "lore", "--grep", "LORESEL")
    A = more(A, "CONVA-1")
    t.send("A", A)
    kt = t.m.queue("ka-thunk", "lore")[0]
    A = more(A, "CONVA-2")
    t.send("A", A)
    o["set"] = t.m.status(kt)[0]

    def sets(who, hist, tag, **kw):
        ok, _w = t.curate(who, hist, **kw)
        w = t.send(who, more(hist, tag), **kw)
        return ok and bool(index_of(w)), sum("[set:lore]" in ln for ln in index_of(w))
    o["subagent"] = sets("A", text("CONVB-sub", 24) + [fx.user("go")], "CONVB-s1", agent="agent-1")
    o["another session"] = sets("B", text("CONVB-", 24) + [fx.user("go")], "CONVB-1")
    o["same history, another id"] = sets("A", more(A, "CONVA-f", 3), "CONVA-f1", session="sess-resumed")
    A = more(A, "CONVA-3", 4)
    o["the mind"] = sets("A", A, "CONVA-4")
    A = more(A, "CONVA-7", 16)
    o["... after one more curation"] = sets("A", A, "CONVA-8")
    o["left"] = (t.m.side().get("pending_slugs"), t.m.side().get("pending_owner"))
    t.m.stop()
    return o


def shared(name, tree):
    """The set is hidden by A; its history, resumed under another id, is curated first; then A goes on from the prefix they share.
    -> how often the set's line stands in A's index: from the shared prefix, then after each of three curations of A's own."""
    t, o = Two(name, tree), {}
    A = text("CONVA-a", 3) + [fx.user("LORESEL one " + "z" * 300), fx.assistant("lore")] + text("CONVA-b", 16) + [fx.user("go")]
    t.send("A", A)
    t.m.queue("add", "lore", "--grep", "LORESEL")
    A = more(A, "CONVA-1")
    t.send("A", A)
    kt = t.m.queue("ka-thunk", "lore")[0]
    A = more(A, "CONVA-2")
    t.send("A", A)

    def lines(session=None):
        ix = index_of(t.send("A", A, session=session))
        return sum("[set:lore]" in ln for ln in ix) if ix else None
    o["setup"] = [t.m.status(kt)[0], t.curate("A", A, session="sess-resumed")[0]]
    A = more(A, "CONVA-3")
    o["the resumed session"], o["the mind, same prefix"] = lines("sess-resumed"), lines()
    o["lines"], o["curated"] = [], []
    for k in range(3):
        A = more(A, f"CONVA-4{k}", 14)
        o["curated"].append(t.curate("A", A)[0])
        A = more(A, f"CONVA-5{k}")
        o["lines"].append(lines())
    o["left"] = (t.m.side().get("pending_slugs"), t.m.side().get("pending_owner"))
    t.m.stop()
    return o


UNIT = r"""
import json, os, sys, threading
sys.path.insert(0, sys.argv[1] + "/proxy")
import compressor, curation
def u(t): return {"role": "user", "content": t}
def a(t): return {"role": "assistant", "content": [{"type": "text", "text": t}]}
def run(tag, n):
    out = [m for i in range(n) for m in (u(f"{tag}{i} " + "x" * 400), a("ok"))]
    return out
def tools(n):
    out = [u("go")]
    for i in range(n):
        out += [{"role": "assistant", "content": [{"type": "tool_use", "id": f"t{i}", "name": "Bash", "input": {}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{i}", "content": "x" * 400}]}]
    return out
comp = compressor.RollingCompressor(trigger_tokens=4000, target_tokens=2000)
own = getattr(curation, "CurationResults", None)
JOBS = {"one": (run("one", 20), 5000, {"pinned": {"mapped_in": [["s|g", 9000]], "extra_chars": 9000}}),
        "two": (run("two", 31), 9000, {}),
        "stuck": (tools(12), 5000, {"private": {"all": True, "idx": [], "ptrs": {}, "recurate": True}})}
def pair(x, y):
    meet, got = threading.Barrier(2, timeout=60), {}
    def go(name):
        ms, tok, kw = JOBS[name]
        res = own() if own else None
        r = comp.compress(ms, {}, real_token_count=tok, payload={"messages": ms}, **kw, **({"out": res} if own else {}))
        meet.wait()                       # both are done before either looks
        if own:
            b, land, rel, imp = res.batch, res.planned_landing, res.released_map_in, res.recurate_impossible
        else:
            b, land, rel, imp = comp.last_batch, comp.planned_landing, comp.released_map_in, comp.recurate_impossible
        first = None
        if b:
            line = open(os.path.join(os.environ["FERRY_DATA"], "archive", b["file"]), encoding="utf-8").read().split("\n")[b["first"] - 1]
            first = json.loads(line)["content"][:3]
        got[name] = {"first": first, "n": (b or {}).get("n"), "evicted": len(ms) - (len(r) - 2) if r else None, "land": land, "rel": list(rel), "imp": imp}
    ts = [threading.Thread(target=go, args=(k,)) for k in (x, y)]
    [t.start() for t in ts]; [t.join() for t in ts]
    return got
print(json.dumps({"pair": pair("one", "two"), "stuck": pair("stuck", "two"), "count": comp.compression_count}))
"""


def unit(tree, name):
    d = root / name
    d.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ROLLING_CONTEXT", "FERRY"))}
    r = subprocess.run([sys.executable, "-c", UNIT, str(tree)], capture_output=True, text=True, timeout=120,
                       env={**env, "FERRY_DATA": str(d), "ROLLING_CONTEXT_CURATION": "ferry", "HOME": str(d)})
    try:
        return json.loads(r.stdout.splitlines()[-1])
    except (ValueError, IndexError):
        return {"error": r.stderr[-600:]}


def good(o):
    """What is wrong with an overlap's outcome."""
    bad = []
    if o["wire"] or o["state"] or o["wire later"] or o["state later"]:
        bad.append("words")
    if o["own lines private"] != 2:
        bad.append("own lines")
    if o["B's lines without words"]:
        bad.append("B's lines")
    if o["set lines"] != 1:
        bad.append("set line twice" if o["set lines"] > 1 else "no set line")
    return bad


try:
    before, sha, _i = tp.history_tree(root, "before", "class CurationResults", "proxy/curation.py")
    check(f"control setup: the tree before, from history ({sha[:10]})", before is not None, sha)
    NOW, OLD = with_pauses(tp.plant_tree(root, "now", {})[0]), with_pauses(before)

    print("OVERLAP")
    for how, was in (("other's", ["words", "own lines", "B's lines", "set line twice"]), ("none", ["words", "own lines", "set line twice"])):
        o = overlap(f"now-{how[:4]}", NOW, how)
        check(f"{how}: setup: the two overlapped as planned, the page was made private in the window, both prefixes went out, all curated",
              all(o["setup"]) and o["op"] == o["set"] == 0 and o["injected"] and o["B injected"] and o["curated again"] == [True, True] and not o["errors"], o)
        check(f"{how}: no word of the private page on the wire or in proxy-state.json, its own two lines are private, B's lines are whole, the "
              "set's line stands once", not good(o), (good(o), o))
        oc = overlap(f"old-{how[:4]}", OLD, how)
        check(f"CONTROL (must FAIL it), {how}: before, {', '.join(was)}; `status` said that it was done, and two more curations mended nothing",
              all(oc["setup"]) and good(oc) == was and oc["status says done"] and oc["wire later"] and oc["state later"], (good(oc), oc))
        check(f"... for a mind whom it has hit: `add private` once more with --now takes the words out, {how}", oc["asked again, --now"] == (0, 0, 0), oc["asked again, --now"])

    print("UNIT")
    o, oc = unit(NOW, "unit-now"), unit(OLD, "unit-old")

    def own(x):
        p = x.get("pair") or {}
        a_, b_ = p.get("one") or {}, p.get("two") or {}
        return (a_.get("first"), b_.get("first")) == ("one", "two") and a_["n"] == a_["evicted"] and b_["n"] == b_["evicted"] and a_["land"] != b_["land"] \
            and (a_["rel"], b_["rel"]) == (["s|g"], [])
    check("two compress() calls at once: each has the batch of its own pages, its own plan and its own released groups; both are counted", own(o)
          and o["count"] == 3, o)
    st = o.get("stuck") or {}
    check("... and only the one that found no cut says impossible", (st.get("stuck") or {}).get("imp") is True and (st.get("two") or {}).get("imp") is False, st)
    st = oc.get("stuck") or {}
    check("CONTROL (must FAIL both): before, both read the same results", "pair" in oc and not own(oc) and oc["pair"]["one"]["n"] == oc["pair"]["two"]["n"]
          and st["stuck"]["imp"] == st["two"]["imp"], oc)

    print("OWNER")
    o = owner("owner-now", NOW)
    check("a hidden set's index line: not in a subagent's index, not in another conversation's; in the mind's, once, also after another curation; "
          "and in the index of the same history under another id", (o["subagent"], o["another session"], o["same history, another id"], o["the mind"],
                                                                 o["... after one more curation"]) == ((True, 0), (True, 0), (True, 1), (True, 1), (True, 1)), o)
    check("... nothing is left waiting", o["set"] == 0 and not o["left"][0] and not o["left"][1], o["left"])
    oc = owner("owner-old", OLD)
    check("CONTROL (must FAIL it): before, the subagent had it, and the mind never", (oc["subagent"], oc["the mind"], oc["... after one more curation"]) == ((True, 1), (True, 0), (True, 0)), oc)

    print("SHARED")
    o = shared("shared-now", NOW)
    check("setup: the resumed session was curated first and has the line; the mind goes on from that prefix; three more curations",
          o["setup"] == [0, True] and (o["the resumed session"], o["the mind, same prefix"]) == (1, 1) and o["curated"] == [True] * 3, o)
    check("the line stands once in the mind's index after each of them, and nothing is left waiting", o["lines"] == [1, 1, 1] and not o["left"][0] and not o["left"][1], o)
    first, sha, _i = tp.history_tree(root, "before-shared", "NOBODY gets a line that stands in the prefix", "proxy/ferry_tags.py")
    check(f"control setup: the tree before, from history ({sha[:10]})", first is not None, sha)
    oc = shared("shared-before", with_pauses(first))
    check("CONTROL (must FAIL it): before, it stood there twice, for good", oc["setup"] == [0, True] and oc["lines"] == [2, 2, 2], oc)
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
