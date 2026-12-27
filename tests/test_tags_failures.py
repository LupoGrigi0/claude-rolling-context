#!/usr/bin/env python3
"""What the tags layer does when a write fails, a history changes hands, or a text cannot be written
(the adversarial review of 2571b52, 2026-12-25; its own scripts are the seeds of these cases).

Each section states a rule and proves it twice: on this tree, and that it did NOT hold on the tree just
before its fix, taken from history (`git log -S <a name the fix brought in>`, that commit's parent).

  B1  text that UTF-8 cannot hold (half a surrogate pair in a ring's sender) never stops tags.json: a private
      mark made after it survives a restart. And ANY failure while an op is being decided, a write or an
      exception, puts the state back, leaves the op queued, and raises an alarm.

  S1  a write of tags.json that failed is owed: the very next request makes it, whichever kind it is, and does
      not wait out the 30 s (a discard's receipt and its example's pointer have no op left to replay them).

  S2  an update from a proxy that kept the views in tags.json: they are in the view file BEFORE the write that
      takes them out, whichever request writes first and wherever a kill lands. After a rollback and forward
      again, the newer views (tags.json's) win over the stale file, in the proxy and in the CLI.

  S3  a view file that could not be rewritten is never counted in: it is removed, or, when it cannot be removed,
      disowned (a generation number in tags.json); the CLI refuses --ord / --last instead of marking the wrong
      turn private, and the next request that can write puts it right. 0600 whatever the umask.

  M1  a page key ignores <system-reminder> and command-output blocks, so two pages with one key can say different
      things. A pointer stands for such a page, and such a page leaves the wire, only when the archived record
      holds exactly its text; else it stays, or is archived for itself.

  M3  a re-thunk with no record of what is behind this conversation's prefix (a fork, a new session id, a
      history just /compacted) waits for one request instead of answering `in-place` and bringing nothing back.

  K   an update across a change of the page keys: the views of every session keep counting in their own history,
      whichever session comes first; a merge of two writers knows which recorded keys still wait for their page.

  G   a group is private whole while one of its pages still carries the mark: a model change rewrites the others
      (page 1 rebuilt, thinking stripped). Curation, the archive flags and the end of a running curation agree;
      nothing past that group becomes private.

  L   a late `private` finds the archived line of its page although a reminder or the thinking came or went since.

  R   comparing pages with their archived records reads each archive file once per request at most, and not again
      while nothing changed: not for a set of many groups, not for a file that is missing or torn; said once.

  S   a hidden page whose text is not its archived record's any more goes back on the wire: one receipt, one alarm,
      the set's state and every number say so. Nothing is archived again until ka-thunk is asked again. A
      precaution: Claude Code changing a reminder in an old message is UNOBSERVED (as of 2026-12-25: 10 sessions,
      about 640 request pairs, 2.1.353 and 2.1.285).

  H   that wait ends: after three holds the re-thunk is decided from the newest main record, says so, and what it
      says came back is on the wire even when that record was of another history.

  O   two ops on one set are applied in the order they were asked, also when the first has to wait.

  Y   a decision's bytes are on the disk (fsync) before tags.json gets its name; the ledger's batched write does not
      pay for that.

  W   two processes on one data dir (a restart: the old proxy finishes while the new one decides): neither writes
      over what the other added since; what this one removed stays removed; an unreadable file is not overwritten.

  E   a re-key that raises half way leaves every key as it was; a set given up (S) is on disk before the request
      goes on.

  Q   the marker `reset --confirm` leaves in the store is honoured once: a copy of the file, or an older Ferry that
      keeps the field for ever, does not drop the private marks made since.

  X   while an op waits, a request that would be minimal goes FULL: a mind that sends only heartbeats does not hold a
      re-thunk for ever. Not for an op of another session, nor while a write is owed; and three times per op, then
      minimal again, with one alarm: a fault that lasts must not make every heartbeat full.

  D   nothing is decided while a write of tags.json is owed: two ka-thunks on a full disk do not archive their pages
      again on every request.

  P   the same between two requests, when the whole file is taken over: private marks it lacks are kept, unless the
      operator's `reset --confirm` wrote it.

  U   a mark an older Ferry made without finding the page's archived line finishes its job after the update, once.

In process: the module's four hook calls in the handler's order, on a request parsed from JSON each time, with
the files read back from disk. Private temp root. Hark, 2026-12-25.
"""
import errno
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
import _tags_min as mn  # noqa: E402
from _tags_s3 import Checker  # noqa: E402
import metrics as mx  # noqa: E402
from pagekey import hash_messages, legacy_hashes  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-failures-"))
TOOLS = [{"name": f"t{i}", "description": "d", "input_schema": {"type": "object"}} for i in range(40)]
_n = {"mod": 0, "op": 0, "dir": 0}


def load(tree):
    """proxy/ferry_tags.py of `tree` as its own module object (so its `os`/`open` can be replaced alone)."""
    _n["mod"] += 1
    spec = importlib.util.spec_from_file_location(f"ferry_tags_f{_n['mod']}", str(Path(tree) / "proxy" / "ferry_tags.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.TREE = str(tree)
    return mod


def before(symbol, rel="proxy/ferry_tags.py"):
    """The module of the tree just before `symbol` came into `rel` (never a branch name)."""
    tree, sha, _i = tp.history_tree(root, f"before-{_n['mod']}-{symbol[:12].strip('_ ').replace(' ', '-')}", symbol, rel)
    check(f"control setup: the tree before `{symbol[:50]}`, from history ({sha[:10]})", tree is not None, sha)
    return load(tree) if tree is not None else None


NOW = load(REPO)


class FakeOs:
    """The module's `os`, with chosen calls replaced: only this module sees the failure."""

    def __init__(self, **replaced):
        self._r = replaced

    def __getattr__(self, name):
        return self._r[name] if name in self._r else getattr(os, name)


def u(t):
    return {"role": "user", "content": [{"type": "text", "text": t}]}


def a(t):
    return {"role": "assistant", "content": [{"type": "text", "text": t}]}


def grp(i, mark="", n=200):
    return [u(f"turn {i} {mark} " + "x" * n), a(f"reply {i} {mark}")]


def hist(k, mark=lambda i: "", start=0):
    return [m for i in range(start, start + k) for m in grp(i, mark(i))]


def new_dir(name):
    _n["dir"] += 1
    d = root / f"{_n['dir']:03d}-{name}"
    d.mkdir()
    return d


def validate(ms):
    ids, start = set(), 0
    for i, m in enumerate(ms):
        for b in m.get("content") if isinstance(m.get("content"), list) else []:
            if b.get("type") == "tool_use":
                ids.add(b["id"])
            elif b.get("type") == "tool_result" and b["tool_use_id"] not in ids:
                start = i + 1
    return ms[start:]


class Mind:
    """One Tags object on a data dir, its rows and alarms, and requests as the handler makes them."""

    def __init__(self, mod, d, **kw):
        self.mod, self.d, self.alarms, self.busy = mod, Path(d), [], False
        self.rows = mx.MetricsWriter(self.d / "metrics.csv") if kw.pop("csv", False) else fx.Rows()
        block = {"enabled": True, "kill_switch": str(self.d / "no-switch"), "set_op_max_per_window": 1000}
        self.t = mod.Tags(dict(block, **kw.pop("block", {})), str(d), trigger=2000000, target=1500000,
                          metrics=self.rows, tag_row=mx.tag_row, raise_alarm=lambda why, **k: self.alarms.append((why, k)),
                          is_main=lambda p, ag, n, s, sess: not ag and n >= 20,
                          curation_busy=lambda: self.busy, **kw)

    def req(self, h, cut=0, sess="S", agent=None, tools=TOOLS, op=None, mark=True, model="m", legacy=False):
        """One request: `h` as Claude Code sends it; `cut` > 0: a curated prefix stands for h[:cut].
        legacy: the page hashes as a proxy from before 2026-12-24 made them (thinking in them)."""
        oid = self.queue(op) if op else None
        pl = json.loads(json.dumps({"model": model, "stream": True, "tools": tools, "system": "s", "messages": h}))
        ms, hd = pl["messages"], {"x-claude-code-session-id": sess}
        if agent:
            hd["x-claude-code-agent-id"] = agent
        hashes = legacy_hashes(ms, hash_messages(ms)) if legacy else hash_messages(ms)
        dec = self.t.classify(ms, hashes, "/v1/messages", hd, pl)
        if dec.live:
            self.t.consume(dec, pl)
        cur = ([u("=== ARCHIVED TURNS ==="), a("ok")] + ms[cut:]) if cut else ms
        w = self.t.resolve(dec, cur, validate) if dec.live else None
        if mark:
            self.t.mark_seen(dec, 200)
        self.dec, self.wire = dec, (w if w is not None else cur)
        return oid

    def queue(self, op):
        _n["op"] += 1
        oid = f"op-f-{_n['op']:04d}"
        fd = os.open(self.d / "tags.ops.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        os.write(fd, (json.dumps(dict(op, op_id=oid, via="cli")) + "\n").encode("utf-8"))
        os.close(fd)
        return oid

    def disk(self, name="tags.json"):
        p = self.d / name
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def receipts(self, oid=None):
        p = self.d / "tags.receipts.jsonl"
        out = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []
        return [r for r in out if oid is None or r.get("op_id") == oid]

    def outcome(self, oid):
        r = self.receipts(oid)
        return str(r[-1]["outcome"]) if r else None

    def cli(self, *args, sess="S"):
        r = subprocess.run([sys.executable, str(Path(self.mod.TREE) / "proxy" / "ferry_tag.py"), "--data", str(self.d), *args],
                           capture_output=True, text=True, encoding="utf-8", timeout=60,
                           env=dict(os.environ, CLAUDE_CODE_SESSION_ID=sess))
        return r.returncode, r.stdout + r.stderr

    def alarmed(self, text):
        return [k for w, k in self.alarms if text in w]


class Killed(BaseException):
    """What a kill -9 is to the code it lands in: nothing below it runs, no `except Exception` sees it."""


LORE = {"op": "add", "tag": "lore", "selector": {"grep": "SETX"}}


def lore_mind(mod, d, k=10):
    """A ka-thunked set (groups 2 to 5 of k) that a curation has put behind the prefix. -> (mind, history);
    the prefix stands for the first 16 pages from here on."""
    m, h = Mind(mod, d), hist(k, lambda i: "SETX" if 2 <= i < 6 else "")
    m.req(h + [u("a")])
    m.req(h + [u("a"), a("b"), u("c")], op=LORE)
    h = h + [u("a"), a("b"), u("c"), a("d")]
    m.req(h + [u("e")], op={"op": "ka-thunk", "set": "lore"})
    h = h + [u("e"), a("f")] + [x for i in range(3) for x in (u(f"n{i}"), a(f"m{i}"))]
    m.req(h + [u("z")], cut=16)
    return m, h + [u("z"), a("zz")]


def private_n(st):
    """Private pages; the same page under an older Ferry's key (`alias_of`) is not another one."""
    return sum(1 for b in (st.get("bindings") or {}).values() if b.get("private") and not b.get("alias_of"))


def pending(m):
    return (m.d / "tags.ops.jsonl").exists() or (m.d / "tags.ops.jsonl.consuming").exists()


try:
    # =====================================================================================
    print("B1 a text UTF-8 cannot hold, and any failure while an op is decided")
    # =====================================================================================
    HALF = "Bob \ud83d"                                    # an emoji cut in half, as JSON "\\ud83d" delivers it

    def b1_run(mod, sender):
        m = Mind(mod, new_dir("b1"), csv=True)
        base = hist(8) + fx.ring_group("r1", sender=sender) + fx.ring_group("r2", sender=sender)
        m.req(base + [u("go")])
        oid = m.req(base + [u("go"), a("ok"), u("n1")], op={"op": "add", "tag": "private", "selector": {"grep": "turn 3"}})
        m.req(base + [u("go"), a("ok"), u("n1"), a("ok"), u("n2")])
        again = Mind(mod, m.d)                            # a restart on the same data dir
        rows = (m.d / "metrics.csv").read_text(encoding="utf-8")
        ex = (m.disk().get("kinds") or {}).get("doorbell-ring", {}).get("example")
        return {"disk": private_n(m.disk()), "after": private_n(again.t.state), "outcome": m.outcome(oid),
                "pending": pending(m), "alarms": [w for w, _k in m.alarms], "discard_row": "op=discard" in rows,
                "fired": [f.get("from") for f in again.t.state["kinds"].get("doorbell-ring", {}).get("fired") or []],
                "example": ex}
    o, clean = b1_run(NOW, HALF), b1_run(NOW, "Bob")
    check("B1: a ring whose sender is half an emoji, then `add private`: the mark is on disk and there after a restart, the "
          "receipt says applied, the spool is empty, no alarm", o["disk"] == o["after"] == 2 and o["outcome"] == "applied"
          and not o["pending"] and not o["alarms"], o)
    check("B1: ... the sender reads back exactly as it came, the ring's discard row is in metrics.csv, its example is in "
          "the archive", o["fired"] == [[HALF], [HALF]] and o["discard_row"] and o["example"], o)
    check("B1: an ordinary sender behaves the same (the text is not the point)", clean["disk"] == clean["after"] == 2
          and clean["fired"] == [["Bob"], ["Bob"]], clean)
    import curation as cur
    spec_ = importlib.util.spec_from_file_location("reconcile_archive", str(REPO / "tools" / "reconcile-archive.py"))
    rec_ = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(rec_)
    recs_ = [{"role": "user", "content": HALF}, {"role": "assistant", "content": [{"type": "text", "text": "h\u00e9llo"}]}]
    digs_ = {NOW.Tags.batch_digest(recs_), rec_.batch_digest(recs_),
             cur.FerryCurationProducer(str(new_dir("b1-digest")))._batch_digest(recs_)}
    check("B1: the three programs that compute a batch's digest agree on such a page (else the reconcile tool reads it as "
          "rewritten)", len(digs_) == 1, digs_)
    m = Mind(NOW, new_dir("b1-owner"))                    # the owner key itself (model) carries one
    for x in ([u("go")], [u("go"), a("k"), u("n1")]):
        m.req(hist(8) + x, model=HALF)
    rc, out = m.cli("add", "private", "--last", "1")
    oid = out.split()[1].rstrip(":") if rc == 0 else None
    m.req(hist(8) + [u("go"), a("k"), u("n1"), a("k"), u("n2")], model=HALF)
    check("B1: with one in the owner key itself the view file is written, the CLI stamps its op from it, and it applies",
          rc == 0 and m.outcome(oid) == "applied" and private_n(m.disk()) == 2 and not m.alarms, (rc, out, m.outcome(oid)))
    old = before("def json_text(")
    if old:
        oc = b1_run(old, HALF)
        check("CONTROL (must FAIL B1): before, tags.json is never written again: the mark is lost with the restart while the "
              "spool that asked for it is gone, and nobody is told", oc["after"] == 0 and not oc["pending"] and not oc["alarms"], oc)

    def b1_fail(mod, how, held=False):
        """One op whose decision fails to be saved, or raises; then a request where nothing fails."""
        m = Mind(mod, new_dir("b1-fail"))
        h = hist(8)
        m.req(h + [u("go")])
        if held:                                          # the other door: an op held for a curation
            m.busy = True
            oid = m.req(h + [u("go"), a("k"), u("n0")], op={"op": "yeet", "selector": {"grep": "turn 3"}})
            m.busy = False
            h = h + [u("go"), a("k"), u("n0"), a("k")]
        real_replace, real_quota = os.replace, mod.Tags._quota

        def no_replace(x, y):
            if str(y).endswith("tags.json"):
                raise OSError(errno.ENOSPC, "No space left on device")
            return real_replace(x, y)

        def boom(self):
            raise RuntimeError("PLANTED: anything at all")
        if how == "write":
            mod.os = FakeOs(replace=no_replace)
        else:
            mod.Tags._quota = boom
        op = None if held else {"op": "add", "tag": "private", "selector": {"grep": "turn 3"}}
        got = m.req(h + [u("n1")], op=op, mark=False)
        oid = oid if held else got
        mod.os, mod.Tags._quota = os, real_quota
        mem = private_n(m.t.state) + len(m.t.state.get("sets") or {})
        o1 = {"mem": mem, "waiting": pending(m) or bool(m.disk().get("held_ops")), "alarms": m.alarmed("state not written")}
        m.req(h + [u("n1"), a("k"), u("n2")])
        again = Mind(mod, m.d)
        o1.update(outcome=m.outcome(oid), after=private_n(again.t.state) + len(again.t.state.get("sets") or {}))
        return o1
    for how in ("write", "exception"):
        for held in (False, True):
            f = b1_fail(NOW, how, held)
            check(f"B1: a {how} failure while {'a held op' if held else 'an op'} is decided: nothing stays applied in memory, the "
                  "op waits, and the next request applies it for good"
                  + ("; an alarm says tags.json was not written" if how == "write" else ""),
                  f["mem"] == 0 and f["waiting"] and f["outcome"] == "applied" and f["after"] > 0
                  and (how != "write" or [k.get("file") for k in f["alarms"]] == ["tags.json"]), f)
    if old:
        f = b1_fail(old, "exception")
        check("CONTROL (must FAIL it): before, an exception leaves the op applied in memory only",
              f["mem"] > 0, f)
        f = b1_fail(old, "write")
        check("CONTROL (must FAIL it): before, a failed write raises no alarm", not f["alarms"], f)
    sec = (REPO / "docs" / "RUNBOOK.md").read_text(encoding="utf-8")
    check("B1: the RUNBOOK's alarm table has a row for `tags: state not written`",
          any(ln.startswith("| `tags: state not written`") and ln.count("|") == 4 for ln in sec.splitlines()))

    # =====================================================================================
    print("S1 a failed write of tags.json is owed at the next request")
    # =====================================================================================
    def s1_run(mod, agent):
        m = Mind(mod, new_dir("s1"))
        b = hist(8)
        m.req(b + [u("go")])
        real = os.replace

        def bad(x, y):
            if str(y).endswith("tags.json"):
                raise PermissionError(errno.EACCES, "sharing violation")
            return real(x, y)
        b2 = b + [u("go"), a("ok")] + fx.ring_group("r1") + fx.ring_group("r2")
        mod.os = FakeOs(replace=bad)
        m.req(b2 + [u("x")])                              # the first ring leaves the wire: a decision with no op
        mod.os = os
        lost = sum(r.get("op") == "discard" for r in m.disk().get("receipts") or [])
        if agent:                                         # a subagent's: no spool step, saved when it is marked seen
            m.req(hist(5, start=50) + [u("agent")], agent="ag")
        else:                                             # main's: on disk before it is even answered
            m.req(b2 + [u("x"), a("k"), u("y")], mark=False)
        st = m.disk()
        return {"at_failure": lost, "now": sum(r.get("op") == "discard" for r in st.get("receipts") or []),
                "example": (st.get("kinds") or {}).get("doorbell-ring", {}).get("example")}
    runs = {ag: s1_run(NOW, ag) for ag in (False, True)}
    for ag, o in runs.items():
        check(f"S1: the discard whose write failed is on disk after the next request ({'a subagent' if ag else 'main'}'s), with its "
              "example's pointer", o["at_failure"] == 0 and o["now"] == 1 and o["example"], o)
    def s1_dirty(mod):
        """A failed write, then an ordinary (unforced) one with nothing changed since."""
        m = Mind(mod, new_dir("s1-dirty"))
        m.req(hist(8) + [u("go")])

        def bad(x, y):
            raise OSError(errno.ENOSPC, "No space left on device")
        m.t._dirty = True
        mod.os = FakeOs(replace=bad)
        first = m.t.persist(force=True)
        mod.os = os
        return first, m.t.persist()
    check("S1: after a failed write the state is still unsaved: an unforced write makes it, with no 30 s wait",
          s1_dirty(NOW) == (False, True), s1_dirty(NOW))
    tree, prob = tp.plant_tree(root, "plant-forgotten", {"proxy/ferry_tags.py": [(
        '            self._not_written("tags.json", e)\n',
        '            self._not_written("tags.json", e)\n            self._dirty = False  # PLANTED: forgotten\n')]})
    oc = s1_dirty(load(tree))
    check("CONTROL (must FAIL it): a failure that clears `_dirty` is never made good", not prob and oc == (False, False), (prob, oc))
    old = before("_save_owed")
    if old:
        oc = [s1_run(old, ag) for ag in (False, True)]
        check("CONTROL (must FAIL S1): before, it is still not there after the next request, of either kind",
              all(o["now"] == 0 for o in oc), oc)

    # =====================================================================================
    print("S2 the update from a proxy that kept the views in tags.json, a rollback, and forward again")
    # =====================================================================================
    PRE = before("VIEW_NAME")                             # the last tree whose tags.json holds the views

    def s2_update(mod, how):
        """An old proxy's data dir, this proxy's first request, and a kill during it. -> what is on disk."""
        d = new_dir(f"s2-{how}")
        _m, h = lore_mind(PRE, d)
        n_old = _m.disk()["view"]["n"]
        m = Mind(mod, d)
        if how == "op":                                   # killed after the op is saved, before the view is noted
            real = mod.Tags._note_view

            def killed(self, _d):
                raise Killed
            mod.Tags._note_view = killed
            try:
                m.req(h + [u("up")], cut=16, op={"op": "add", "tag": "private", "selector": {"grep": "turn 7"}})
            except Killed:
                pass
            mod.Tags._note_view = real
        else:                                             # a subagent's request comes first; then the kill
            m.req(hist(5, start=50) + [u("agent")], agent="ag")
        views, st = tp.views_of(d), m.disk()
        rc, out = m.cli("pin", "--last", "1")
        back = Mind(mod, d)
        ov = list(getattr(back.t, "_overlays", {}).values())
        return {"n_old": n_old, "views": [v["n"] for v in views.values()], "in_store": "views" in st, "private": private_n(st),
                "cli": rc, "overlay": [v.get("evicted") for v in ov], "out": out[:200]}
    if PRE:
        for how in ("op", "agent"):
            o = s2_update(NOW, how)
            check(f"S2: killed at the first request after the update ({'an op just saved' if how == 'op' else 'a subagent first'}): "
                  "the views and the overlay are on disk (the CLI counts in them, the restart loads them)",
                  o["views"] == [o["n_old"]] and o["cli"] == 0 and o["overlay"] == [16] and o["private"] == (2 if how == "op" else 0), o)
        old = before("VIEWS FIRST: this write")
        if old:
            oc = [s2_update(old, how) for how in ("op", "agent")]
            check("CONTROL (must FAIL S2): before, that kill leaves them in neither file", all(not o["views"] and not o["overlay"]
                  and o["cli"] == 2 for o in oc), oc)

        def s2_rollback(mod):
            """This proxy, back to the old one for a while, and forward again. The view file is stale by then."""
            d = new_dir("s2-rollback")
            m = Mind(mod, d)
            h = hist(6)
            m.req(h + [u("go")])
            stale = len(h) + 1
            mo = Mind(PRE, d)
            h = h + [u("go"), a("k")] + hist(3, start=20)
            mo.req(h + [u("later")])
            m2 = Mind(mod, d)
            m2.d_file = m2.disk("tags.view.json")
            rc, _out = m2.cli("add", "private", "--last", "1")
            oid = _out.split()[1].rstrip(":") if rc == 0 else None
            line = [json.loads(x) for x in (d / "tags.ops.jsonl").read_text(encoding="utf-8").splitlines()] if rc == 0 else [{}]
            loaded = [v["n"] for v in m2.t._views.values()]
            m2.req(h + [u("later"), a("k"), u("more")])
            priv = [m2.dec.messages[i]["content"][0]["text"][:7] for i, k in enumerate(m2.dec.keys) if k in m2.t._private_keys()]
            return {"stale": stale, "file": [v["n"] for v in m2.d_file["views"].values()], "newest": len(h) + 1, "loaded": loaded,
                    "stamped": (line[0].get("expect") or {}).get("n"), "outcome": m2.outcome(oid), "private": priv,
                    "moved": [v["n"] for v in m2.disk("tags.view.json")["views"].values()], "in_store": "views" in m2.disk()}
        o = s2_rollback(NOW)
        check("S2: after a rollback and forward again the stale view file loses: this proxy loads the newer views, the CLI "
              "stamps from them, `--last 1` marks the last turn (22), and they move to the file",
              o["file"] == [o["stale"]] and o["loaded"] == [o["newest"]] and o["stamped"] == o["newest"]
              and o["outcome"] == "applied" and o["private"] == ["turn 22", "reply 2"] and o["moved"] == [o["newest"] + 2]
              and not o["in_store"], o)
        tree, prob = tp.plant_tree(root, "plant-prefers-file", {"proxy/ferry_tags.py": [(
            '            if isinstance(old["views"], dict) or isinstance(old["view"], dict):\n',
            '            if not os.path.exists(self.view_path):  # PLANTED: the file wins over tags.json\n')]})
        oc = s2_rollback(load(tree))
        check("CONTROL (must FAIL S2): a proxy that prefers the file loads the stale history",
              not prob and oc["loaded"] == [oc["stale"]], (prob, oc))

    # =====================================================================================
    print("S3 a view file that cannot be written is never counted in")
    # =====================================================================================
    def s3_run(mod, stuck):
        """The view write fails on the request that carries the secret; stuck: the old file cannot go either."""
        m = Mind(mod, new_dir("s3"))
        h = hist(6)
        m.req(h + [u("go")])

        def full(p, *x, **k):
            if "tags.view.json" in str(p):
                raise OSError(errno.ENOSPC, "No space left on device")
            return os.open(p, *x, **k)

        def held(p, *x, **k):
            if str(p).endswith("tags.view.json"):
                raise PermissionError(errno.EACCES, "in use by another process")
            return os.unlink(p, *x, **k)
        mod.os = FakeOs(open=full, **({"unlink": held} if stuck else {}))
        h = h + [u("go"), a("ok"), u("MY SECRET"), a("secret kept")]
        m.req(h + [u("mark that private")])
        mod.os = os
        rc, out = m.cli("add", "private", "--last", "1")
        rcg, _g = m.cli("quota")
        rc_line = pending(m)
        back = [v["n"] for v in Mind(mod, m.d).t._views.values()]   # a restart at this moment
        h = h + [u("mark that private"), a("done")]
        m.req(h + [u("next")])                            # the disk is well again
        wrong = [m.dec.messages[i]["content"][0]["text"] for i, k in enumerate(m.dec.keys) if k in m.t._private_keys()]
        rc2, out2 = m.cli("add", "private", "--last", "2")
        m.req(h + [u("next"), a("k"), u("last")])
        right = [m.dec.messages[i]["content"][0]["text"] for i, k in enumerate(m.dec.keys) if k in m.t._private_keys()]
        return {"cli": rc, "said": out.strip()[:300], "quota": rcg, "queued": rc_line, "restart": back, "wrong": wrong,
                "alarm": [k.get("file") for k in m.alarmed("state not written")], "cli2": rc2, "said2": out2.strip()[:200],
                "right": right, "gen": (m.disk().get("view_gen"), m.disk("tags.view.json").get("gen"))}
    for stuck in (False, True):
        o = s3_run(NOW, stuck)
        check(f"S3: the view write failed{' and the old file cannot be removed' if stuck else ''}: `add private --last 1` exits "
              f"{4 if stuck else 2} and queues nothing, `quota` still answers, a restart does not use the old history, an alarm "
              "names the file", o["cli"] == (4 if stuck else 2) and not o["queued"] and o["quota"] == 0 and not o["restart"]
              and not o["wrong"] and "tags.view.json" in o["said"] and o["alarm"][:1] == ["tags.view.json"], o)
        check("S3: ... and the next request writes it: `--last 2` marks the secret and the turn after it, those and no others",
              o["cli2"] == 0 and o["right"] == ["MY SECRET", "secret kept", "mark that private", "done"]
              and o["gen"] == ((1, 1) if stuck else (None, 0)), o)
    def s3_same(mod):
        """The view write fails; then the SAME history again (Claude Code's own retry): nothing new to note."""
        m = Mind(mod, new_dir("s3-same"))
        h = hist(6)
        m.req(h + [u("go")])

        def full(p, *x, **k):
            if "tags.view.json" in str(p):
                raise OSError(errno.ENOSPC, "No space left on device")
            return os.open(p, *x, **k)
        mod.os = FakeOs(open=full)
        h = h + [u("go"), a("ok"), u("more")]
        m.req(h)
        mod.os = os
        gone = not (m.d / "tags.view.json").exists()
        m.req(h)
        return gone, [v["n"] for v in (m.disk("tags.view.json").get("views") or {}).values()]
    o = s3_same(NOW)
    check("S3: the retry of the same request writes the file that failed", o == (True, [15]), o)
    tree, prob = tp.plant_tree(root, "plant-no-retry", {"proxy/ferry_tags.py": [(
        "            self._view_on_disk = False                    # tried again at the next request\n", "")]})
    oc = s3_same(load(tree))
    check("CONTROL (must FAIL it): with the failure not remembered the file stays away", not prob and oc == (True, []), (prob, oc))
    old = before("_withdraw_view")
    if old:
        oc = s3_run(old, False)
        check("CONTROL (must FAIL S3): before, the CLI counts in the earlier history and marks a turn that was not meant",
              oc["cli"] == 0 and oc["wrong"] and "MY SECRET" not in oc["wrong"], oc)
    if os.name != "nt":
        mask = os.umask(0o022)
        try:
            m = Mind(NOW, new_dir("s3-mode"))
            tmp = m.d / f"tags.view.json.tmp.{os.getpid()}"
            tmp.write_text("left by a kill", encoding="utf-8")
            os.chmod(tmp, 0o644)
            m.req(hist(6) + [u("go")])
            modes = [oct((m.d / f).stat().st_mode & 0o777) for f in ("tags.view.json", "tags.json")]
        finally:
            os.umask(mask)
        check("S3: tags.view.json is 0600 under umask 022, even written over a 0644 leftover of a kill", modes == ["0o600"] * 2, modes)
        tree, prob = tp.plant_tree(root, "plant-mode", {"proxy/ferry_tags.py": [
            ("            os.chmod(tmp, 0o600)\n            os.replace(tmp, self.view_path)", "            os.replace(tmp, self.view_path)"),
            ("os.O_TRUNC | getattr(os, \"O_NOFOLLOW\", 0), 0o600)", "os.O_TRUNC | getattr(os, \"O_NOFOLLOW\", 0), 0o666)")]})
        mask = os.umask(0o022)
        try:
            m = Mind(load(tree), new_dir("s3-mode-plant"))
            m.req(hist(6) + [u("go")])
            mode = oct((m.d / "tags.view.json").stat().st_mode & 0o777)
        finally:
            os.umask(mask)
        check("CONTROL (must FAIL it): created with default bits and no chmod it is world-readable", not prob and mode == "0o644",
              (prob, mode))

    # =====================================================================================
    print("M1 one page key, two texts: a pointer never stands for a text it does not hold")
    # =====================================================================================
    def note(x):
        return u(f"<system-reminder>{x}</system-reminder>")

    def mixed(x):
        return u(f"please read the plan <system-reminder>{x}</system-reminder>")

    def m1_mind(mod, page):
        """A set holding [page("orders ONE"), its reply], ka-thunked. -> (mind, its history, the pointers)."""
        m = Mind(mod, new_dir("m1"))
        h = [page("orders ONE"), a("read it")] + hist(8)
        m.req(h + [u("go")])
        m.req(h + [u("go"), a("k"), u("g2")], op={"op": "add", "tag": "s1", "selector": {"grep": "orders ONE"}})
        m.req(h + [u("go"), a("k"), u("g2"), a("k"), u("g3")], op={"op": "ka-thunk", "set": "s1"})
        g = list(m.t.state["sets"]["s1"]["groups"].values())[0]
        return m, h, g["pointers"]

    def held_text(m, ptr):
        f, n = ptr.split("#L")
        return json.loads((m.d / "archive" / f).read_text(encoding="utf-8").split("\n")[int(n) - 1])["content"][0]["text"]

    def m1_run(mod, page, text):
        """The set's keys turn up in another conversation, saying `text`."""
        m, h, ptrs = m1_mind(mod, page)
        h2 = hist(5, start=20) + [page(text), a("read it")] + [u("go")]
        m.req(h2, sess="other")
        o = {"on_wire": any(text in json.dumps(x) for x in m.wire), "ptr_text": held_text(m, ptrs[0])}
        ms = m.dec.messages
        arg = m.t.curation_pins(m.dec, ms, m.wire, lambda x: 0) or {}
        o["live"] = [held_text(m, p) for x, p in ((x, (arg.get("pointer_of") or {}).get(id(x))) for x in ms) if p]
        known = m.t.curation_known(ms, hash_messages(ms), ms) or {}
        o["switch"] = [held_text(m, p) for x, p in ((x, (known.get("pointer_of") or {}).get(id(x))) for x in ms) if p]
        m.req(h2 + [a("k"), u("more")], sess="other", op={"op": "ka-thunk", "set": "s1"})
        g = list(m.t.state["sets"]["s1"]["groups"].values())[0]
        o.update(after=held_text(m, g["pointers"][0]), gone=not any(text in json.dumps(x) for x in m.wire),
                 lines=sum(1 for f in (m.d / "archive").glob("archive_*.jsonl")
                           for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()))
        return o
    for page, what in ((note, "a page that is only a reminder"), (mixed, "words and a reminder")):
        full_one, full_two = (page(x)["content"][0]["text"] for x in ("orders ONE", "orders TWO"))
        o = m1_run(NOW, page, "orders TWO")
        check(f"M1 {what}: the same key with another text stays on the wire, and curation (live, and under the kill switch) gets "
              "no pointer for it: only its reply's, which is the same text", o["on_wire"] and o["ptr_text"] == full_one
              and o["live"] == o["switch"] == ["read it"], o)
        check(f"M1 {what}: after another ka-thunk the pointer names THAT text, each text is archived once, and it is off the wire",
              o["after"] == full_two and o["gone"] and o["lines"] == 4, o)
        s = m1_run(NOW, page, "orders ONE")
        check(f"M1 {what}: the same key with the SAME text is still withheld and still reuses its pointer (no second line)",
              not s["on_wire"] and s["live"] == s["switch"] == [full_one, "read it"] and s["lines"] == 2, s)
    m, h, ptrs = m1_mind(NOW, note)
    for f in (m.d / "archive").glob("archive_*.jsonl"):
        f.rename(f.with_suffix(".moved"))
    m2 = Mind(NOW, m.d)
    m2.req(h + [u("go"), a("k"), u("g2"), a("k"), u("g3"), a("k"), u("g4")])
    check("M1: with the archive file unreadable the page is not taken for archived: it stays on the wire",
          any("orders ONE" in json.dumps(x) for x in m2.wire))
    old = before("def volatile_page(")
    if old:
        oc = m1_run(old, note, "orders TWO")
        check("CONTROL (must FAIL M1): before, the other text leaves the wire and is indexed at `orders ONE`, and is nowhere in "
              "the archive", not oc["on_wire"] and "orders ONE" in oc["live"][0] and "orders ONE" in oc["switch"][0]
              and "orders ONE" in oc["after"], oc)

    # =====================================================================================
    print("M3 a re-thunk with no record of this conversation waits one request")
    # =====================================================================================
    RT = {"op": "re-thunk", "set": "lore", "budget": "50k"}

    def lore_on(wire):
        return sum("SETX" in json.dumps(x) for x in wire)

    def m3_run(mod, how):
        m, h = lore_mind(mod, new_dir(f"m3-{how}"))
        sess, before_, cut = "S", lore_on(m.wire), 16
        if how == "fork":
            sess = "S-fork"
        elif how == "lost":                               # the view file is gone (an update that was killed)
            (m.d / "tags.view.json").unlink()
            m = Mind(mod, m.d)
        elif how == "compact":                            # a new, short history that still carries the set, no prefix
            h, cut = [u("SUMMARY of it all"), a("ok")] + hist(6, lambda i: "SETX" if i >= 2 else ""), 0
        h = h + [u("back")]
        oid = m.req(h, cut=cut, sess=sess, op=RT)
        first = {"outcome": m.outcome(oid), "on": lore_on(m.wire)}
        h = h + [a("k"), u("again")]
        m.req(h, cut=cut, sess=sess)
        r = (m.receipts(oid) or [{}])[-1]
        return {"before": before_, "first": first, "outcome": r.get("outcome"), "in_place": r.get("in_place"),
                "mapped_in": r.get("mapped_in"), "on": lore_on(m.wire), "held": m.disk().get("held_ops"),
                "moves": len(m.t.state.get("set_op_ts") or [])}
    for how in ("fork", "lost", "compact"):
        o = m3_run(NOW, how)
        want = (4, 0) if how == "compact" else (0, 4)
        check(f"M3 {how}: queued on the first request, applied on the next, all 4 groups on the wire again "
              f"(in_place, mapped_in = {want}); counted once by the thrash gate", o["before"] == 0
              and o["first"] == {"outcome": "queued", "on": 0} and o["outcome"] == "applied"
              and (o["in_place"], o["mapped_in"]) == want and o["on"] == 8 and not o["held"] and o["moves"] == 2, o)
    m, h = lore_mind(NOW, new_dir("m3-plain"))
    oid = m.req(h + [u("back")], cut=16, op=RT)
    check("M3: with a record it is decided at once, as before", m.outcome(oid) == "applied" and lore_on(m.wire) == 8,
          (m.outcome(oid), lore_on(m.wire)))
    old = before("no request of this conversation recorded yet")
    if old:
        oc = m3_run(old, "fork")
        check("CONTROL (must FAIL M3): before, a fork's re-thunk reads `applied`, 4 in place, and nothing comes back",
              oc["first"] == {"outcome": "applied", "on": 0} and oc["in_place"] == 4 and oc["on"] == 0, oc)
    # "the latest MAIN record of the session": the owner key ends in the model, and a live conversation changes it
    m, h = lore_mind(NOW, new_dir("m3-model"))
    m.req(hist(5, start=50) + [u("a side request")], tools=[])     # not main, same session: noted last
    oid = m.req(h + [u("back")], cut=16, op=RT, model="m2")
    check("M3: main under another model takes the latest main record of its session, not the side request's and not "
          "nothing", m.outcome(oid) == "applied" and m.receipts(oid)[-1].get("mapped_in") == 4 and lore_on(m.wire) == 8,
          m.receipts(oid))
    tree, prob = tp.plant_tree(root, "plant-own-only", {"proxy/ferry_tags.py": [(
        "        if d.session and (mine is None or d.main):", "        if False:  # PLANTED: its own record only")]})
    m, h = lore_mind(load(tree), new_dir("m3-model-plant"))
    m.req(hist(5, start=50) + [u("a side request")], tools=[])
    oid = m.req(h + [u("back")], cut=16, op=RT, model="m2")
    check("CONTROL (must FAIL it): with only its own record it has none and waits", not prob and m.outcome(oid) == "queued",
          (prob, m.receipts(oid)))

    # =====================================================================================
    print("K an update across the change of the page keys")
    # =====================================================================================
    def think(t, on=True):
        return {"role": "assistant", "content": ([{"type": "thinking", "thinking": "", "signature": "SIG " + t}] if on else [])
                + [{"type": "text", "text": t}]}

    def k_old():
        """An old proxy's store: sessions SA and SB, each with a reply that carries thinking; SA's is private."""
        m = Mind(PRE, new_dir("keys"))
        ha = hist(4) + [u("A ask"), think("A reply")] + hist(2, start=10)
        hb = hist(4, start=30) + [u("B ask"), think("B reply")]
        m.req(ha + [u("go")], sess="SA", legacy=True)
        m.req(ha + [u("go"), a("k"), u("n1")], sess="SA", legacy=True, op={"op": "add", "tag": "private",
                                                                            "selector": {"grep": "A reply"}})
        m.req(hb + [u("go")], sess="SB", legacy=True)
        return m.d, ha + [u("go"), a("k"), u("n1"), a("k")], hb + [u("go"), a("k")]

    def of(m, keys):
        return [m.dec.messages[i]["content"][-1]["text"] for i, k in enumerate(m.dec.keys) if k in keys]
    if PRE:
        d, ha, hb = k_old()
        m = Mind(NOW, d)
        rc, out = m.cli("add", "private", "--ord", "9-10", sess="SB")   # counted in SB's OLD view, before any request
        oid = out.split()[1].rstrip(":") if rc == 0 else None
        m.req(ha + [u("n2")], sess="SA")
        first = (m.outcome(oid), of(m, m.t._private_keys()), m.disk().get("page_keys"), "unkeyed" in m.disk())
        va = [v for o, v in m.disk("tags.view.json")["views"].items() if o.startswith("SA|")]
        check("K: the first request (session A) moves A's private mark to today's key, on disk, and notes A's view with "
              "today's keys; B's op waits for B", first == ("queued", ["A ask", "A reply"], NOW.PAGE_KEY_VERSION, False)
              and [v["keys"] for v in va] == [m.dec.keys], (rc, out[:200], first))
        bare = [x if x != think("A reply") else think("A reply", False) for x in ha] + [u("n2")]
        got = m.t.curation_private(bare, hash_messages(bare), bare) or {}
        check("K: with the thinking stripped (a model change) curation still gets both pages as private", got.get("idx") == [8, 9], got)
        m.req(hb + [u("n1")], sess="SB")
        views = m.disk("tags.view.json")["views"]
        check("K: B's op, stamped with an old key from its old view, lands on B's turn and on nothing else; B's view then holds "
              "today's keys", m.outcome(oid) == "applied" and of(m, m.t._private_keys()) == ["B ask", "B reply"]
              and [v["keys"] for o, v in views.items() if o.startswith("SB|")] == [m.dec.keys], (m.outcome(oid), of(m, m.t._private_keys())))

        # Two writers and `unkeyed`, the list of recorded keys whose page no request has shown yet.
        d, ha, _hb = k_old()
        A, B = Mind(NOW, d), Mind(NOW, d)
        waiting = len(B.t.state["unkeyed"]["keys"])
        A.req(ha + [u("n2")], sess="SA")                  # A places its session's keys and saves
        B.t.state["bindings"]["abababababababab.1"] = {"tags": ["mine"], "private": False, "pointer": None}
        B.t.flush()                                       # B, which had placed nothing, writes
        st = B.disk()
        check("K: a merge does not put placed keys back on the waiting list, nor their old names in the store",
              waiting > 0 and "unkeyed" not in st and private_n(st) == 2 and "abababababababab.1" in st["bindings"]
              and of(A, {k for k, b in st["bindings"].items() if b.get("private")}) == ["A ask", "A reply"],
              (waiting, st.get("unkeyed"), list(st["bindings"])))
        older = json.loads(json.dumps(st))                # a store an older Ferry wrote meanwhile: its keys, its version
        older["page_keys"], older["pins"] = 2, {"efefefefefefefef.1": {"keys": ["efefefefefefefef.1"], "tokens_est": 1}}
        (d / "tags.json").write_text(json.dumps(older), encoding="utf-8")
        B.t.flush()
        st = B.disk()
        check("K: what an older Ferry added waits for its page; the keys our store had already do not",
              st.get("unkeyed") == {"from": 2, "keys": ["efefefefefefefef.1"]} and st["page_keys"] == NOW.PAGE_KEY_VERSION
              and list(st["pins"]) == ["efefefefefefefef.1"], (st.get("unkeyed"), st["page_keys"], list(st["pins"])))

    # =====================================================================================
    print("G a group is private whole, whatever a model change did to its other pages")
    # =====================================================================================
    def g_run(mod):
        m = Mind(mod, new_dir("group"))
        rest = hist(4) + [u("go"), a("k")]
        m.req([u("SECRET question"), think("SECRET diagnosis")] + rest + [u("n0")])
        m.req([u("SECRET question"), think("SECRET diagnosis")] + rest + [u("n0"), a("k"), u("n1")],
              op={"op": "add", "tag": "private", "selector": {"grep": "SECRET"}})
        first = {"role": "user", "content": [{"type": "text", "text": x} for x in ("rebuilt", "by Claude Code", "SECRET question")]}
        h = [first, think("SECRET diagnosis", False)] + rest + [u("n0"), a("k"), u("n1"), a("k")]      # another model's form
        full = h + [u("n2")]
        got = m.t.curation_private(full, hash_messages(full), full) or {}
        oid = m.req(full, op={"op": "yeet", "selector": {"grep": "SECRET"}})
        recs = [json.loads(x) for f in (m.d / "archive").glob("archive_*.jsonl") for x in f.read_text(encoding="utf-8").splitlines()]
        return m, full, got.get("idx"), m.outcome(oid), [r.get("private") for r in recs]
    m, full, idx, out, flags = g_run(NOW)
    check("G: page 1 rebuilt and the reply's thinking gone: curation gets both pages as private, and no other",
          idx == [0, 1], idx)
    check("G: archived by a yeet, both records carry the private flag", out == "applied" and flags == [True, True], (out, flags))
    landed = {}
    batch = {"file": "archive_20261225.jsonl", "first": 7, "start": 0, "n": 4}
    keys = m.t.page_keys_of(hash_messages(full))
    m.t.reconcile_curation(batch, keys, [11, 12, 13, 14], set(), lambda p: landed.update(p) or (0, 0), raw=full)
    mine = {p: n for p, n in landed.items() if p in {f"archive_20261225.jsonl#L{x}" for x in range(7, 11)}}
    check("G: a curation that was running when the mark came: the lines of both pages are rewritten at its end, no other",
          sorted(mine) == ["archive_20261225.jsonl#L7", "archive_20261225.jsonl#L8"], landed)
    plain_ = [u("one"), a("ok"), u("two"), a("ok"), u("three")]
    pk = NOW.Tags.page_keys_of(hash_messages(plain_))
    dec = NOW.private_decision({pk[3]: {"private": True}, "feedfeedfeedfeed.1": {"private": True}}, plain_,
                               hash_messages(plain_), plain_)
    check("G: with a private key that names no page here, only the group of the page that is marked is private, not the history",
          dec["idx"] == [2, 3], dec)
    open_ = [u("one"), a("checking"), a("again"), u("three")]    # two assistant pages: not a closed group
    ok_ = NOW.Tags.page_keys_of(hash_messages(open_))
    decs = [NOW.private_decision(dict({ok_[2]: {"private": True}}, **x), open_, hash_messages(open_), open_)["idx"]
            for x in ({}, {"feedfeedfeedfeed.1": {"private": True}})]
    check("G: in a group that is not closed the marked page alone; the whole group while a private key is unaccounted for",
          decs == [[2], [0, 1, 2]], decs)
    old = before("def private_indices(")
    if old:
        _m, _f, idx, out, flags = g_run(old)
        check("CONTROL (must FAIL G): before, the rebuilt page 1 is not private: its gist would be written, its record unflagged",
              idx == [1] and flags == [None, True], (idx, out, flags))

    # =====================================================================================
    print("L a late private mark on a page whose reminders changed since it was archived")
    # =====================================================================================
    TODO = {"type": "text", "text": "<system-reminder>todo list</system-reminder>"}

    def said(*blocks):
        return {"role": "user", "content": list(blocks)}
    WORDS = {"type": "text", "text": "PRIVBEACON my question"}
    FORMS = {"unchanged": (said(WORDS, TODO), said(WORDS, TODO)),
             "the reminder block gone": (said(WORDS, TODO), said(WORDS)),
             "a reminder block added in front": (said(WORDS), said(TODO, WORDS)),
             "the reminder inside the text changed": (said({"type": "text", "text": WORDS["text"] + "<system-reminder>A</system-reminder>"}),
                                                      said({"type": "text", "text": WORDS["text"] + "<system-reminder>B</system-reminder>"})),
             "the reminder on a line of its own inside the text gone": (
                 said({"type": "text", "text": WORDS["text"] + "\n<system-reminder>A</system-reminder>\n"}), said(WORDS)),
             "a list of one text now a string": (said(WORDS), {"role": "user", "content": WORDS["text"]})}

    def l_run(mod, was, now_):
        """[was, a reply with thinking] archived by a real curation; later the page is `now_`, the thinking gone, and marked."""
        d = new_dir("late")
        h = hist(3) + [was, think("PRIVBEACON answer")] + hist(3, start=10)
        prefix = cur.FerryCurationProducer(data_dir=str(d)).produce(h, 0, 10, "")
        m = Mind(mod, d, prefix_text=lambda: prefix)
        h = hist(3) + [now_, think("PRIVBEACON answer", False)] + hist(3, start=10)
        m.req(h + [u("go")])
        oid = m.req(h + [u("go"), a("k"), u("n1")], op={"op": "add", "tag": "private", "selector": {"grep": "PRIVBEACON"}})
        got = m.t.private_pointers()
        lines = [ln for ln in prefix.splitlines() if any(ln.endswith(p) for p in got)]
        return m.outcome(oid), [("PRIVBEACON" in ln) for ln in lines], sum("PRIVBEACON" in ln for ln in prefix.splitlines())
    for what, (was, now_) in FORMS.items():
        o = l_run(NOW, was, now_)
        check(f"L {what}: both index lines of the group are found, and no other", o == ("applied", [True, True], 2), o)
    old = before("def bare(c):")
    if old:
        o = l_run(old, *FORMS["the reminder on a line of its own inside the text gone"])
        check("CONTROL (must FAIL L): before outer blanks were left out, the line break beside the reminder hid the question's line",
              o[1] == [True] and o[2] == 2, o)
    old = before("def said_key(")
    if old:
        o = l_run(old, *FORMS["the reminder block gone"])
        check("CONTROL (must FAIL L): before, the question's own line is not found and keeps its gist", o[1] == [True] and o[2] == 2, o)

    # =====================================================================================
    print("R the archived records are read once")
    # =====================================================================================
    class Log:
        def __init__(self):
            self.lines = []

        def __getattr__(self, level):
            return lambda msg, *_a, **_k: self.lines.append((level, str(msg)))

    def r_run(mod, groups=30):
        """`groups` hidden groups with a reminder. -> how often the archive is opened to read records, per request."""
        d, opened = new_dir("records"), []

        def counting(p, mode="r", *x, **k):
            if mode == "rb" and str(p).endswith(".jsonl") and "archive_" in str(p):
                opened.append(str(p))
            return open(p, mode, *x, **k)
        mod.open = counting

        def pages():
            out = []
            for i in range(groups + 3):
                g = grp(i, "RECSET" if i < groups else "")
                g[0]["content"][0]["text"] += "<system-reminder>todo</system-reminder>"
                out += g
            return out
        h, o = pages(), {}

        def step(m, name, op=None):
            nonlocal h
            n = len(opened)
            m.req(h + [u(f"go {name}")], op=op)
            h = h + [u(f"go {name}"), a("k")]
            o[name] = (len(opened) - n, not any("RECSET" in json.dumps(x) for x in m.wire))
        try:
            m = Mind(mod, d)
            step(m, "first")
            step(m, "add", {"op": "add", "tag": "rec", "selector": {"grep": "RECSET"}})
            step(m, "thunk", {"op": "ka-thunk", "set": "rec"})
            step(m, "next")
            m = Mind(mod, d)
            step(m, "restart")
            step(m, "after")
            f = next((d / "archive").glob("archive_*.jsonl"))
            whole = f.read_bytes()
            torn = b"\n".join(x[:40] if i == 0 else x for i, x in enumerate(whole.split(b"\n")))
            f.write_bytes(torn)
            log = Log()
            m = Mind(mod, d, log=log)
            step(m, "torn")
            step(m, "torn again")
            f.unlink()
            log2 = Log()
            m = Mind(mod, d, log=log2)
            step(m, "gone")
            o["unread"] = (m.dec.thunked_est, m.t.state["sets"]["rec"]["state"], len(m.alarmed("back on the wire")))
            step(m, "gone again")
            f.write_bytes(whole)
            step(m, "back")
            o["said"] = [sum(level == "error" and "archive_" in x for level, x in g.lines) for g in (log, log2)]
        finally:
            del mod.open
        return o
    o = r_run(NOW)
    check("R: 30 hidden groups with reminders: one read when they are first compared, one after a restart, none on the requests "
          "between; the set stays off the wire", o["thunk"][0] <= 1 and o["next"][0] + o["thunk"][0] == 1
          and o["restart"] == (1, True) and o["after"] == (0, True), o)
    check("R: a torn line or a missing file: read once at most, not again; said once each; its pages are on the wire",
          o["torn"] == (1, False) and o["torn again"] == (0, False) and o["gone"] == (0, False) and o["gone again"] == (0, False)
          and o["said"] == [1, 1], o)
    check("R: ... for as long as it cannot be read: the set is not given up, no alarm, and what is on the wire is not counted as hidden",
          o["unread"] == (0, "thunked", 0), o["unread"])
    check("R: the file is back: read again, and the set leaves the wire again", o["back"] == (1, True), o)
    old = before("def _warm_records(")
    if old:
        oc = r_run(old)
        check("CONTROL (must FAIL R): before, one read per group, and a torn line is looked for on every request",
              oc["restart"][0] == 30 and oc["torn again"][0] >= 1, oc)

    # =====================================================================================
    print("S a hidden page that no longer says what its archived record says")
    # =====================================================================================
    def s_pages(r, n=10, block=True, only=None):
        """n groups of the set, then 3 others. The reminder `r` is a block of its own or stands inside the text;
        `only`: the groups that carry it, the others of the set carry `todo A`."""
        out = []
        for i in range(n + 3):
            mine = r if only is None or i in only else "todo A"
            g, t = grp(i, "REMSET" if i < n else ""), f"<system-reminder>{mine}</system-reminder>"
            if mine and i < n and block:
                g[0]["content"].append({"type": "text", "text": t})
            elif mine and i < n:
                g[0]["content"][0]["text"] += t
            out += g
        return out

    def s_mind(mod, block=True):
        m, h = Mind(mod, new_dir("reminders"), csv=True), s_pages("todo A", block=block)
        m.req(h + [u("go")])
        m.req(h + [u("go"), a("k"), u("n1")], op={"op": "add", "tag": "rem", "selector": {"grep": "REMSET"}})
        m.req(h + [u("go"), a("k"), u("n1"), a("k"), u("n2")], op={"op": "ka-thunk", "set": "rem"})
        return m, [u("go"), a("k"), u("n1"), a("k"), u("n2"), a("k")]

    def s_state(m):
        st = m.t.state["sets"]["rem"]
        return {"on": sum("REMSET" in json.dumps(x) for x in m.wire), "state": st["state"], "returned": st.get("returned"),
                "lines": sum(1 for f in (m.d / "archive").glob("archive_*.jsonl") for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()),
                "said": len([r for r in m.receipts() if r.get("op") == "returned"]), "alarms": len(m.alarmed("back on the wire")),
                "counted": m.dec.thunked_est > 0}
    HIDDEN = {"on": 0, "state": "thunked", "returned": None, "lines": 20, "said": 0, "alarms": 0, "counted": True}
    BACK = {"on": 20, "state": "closed", "returned": 10, "lines": 20, "said": 1, "alarms": 1, "counted": False}
    for block in (True, False):
        m, x = s_mind(NOW, block)
        got, how = [s_state(m)], "a block of its own" if block else "inside the text"
        for r in (None, "todo B", "todo B", "todo A"):
            x = x + [u(f"next {len(x)}"), a("k")]
            m.req(s_pages(r, block=block) + x[:-1])
            got.append(s_state(m))
        check(f"S: a reminder ({how}) that is gone: the set stays hidden, the archived record holds every word of the page",
              got[:2] == [HIDDEN, HIDDEN], got[:2])
        check("S: ... another reminder: the whole set is on the wire; ONE receipt, ONE alarm naming the set, the set's state says so, "
              "nothing is archived, and nothing counts it as hidden any more", got[2:] == [BACK] * 3
              and "rem (10 groups" in m.alarmed("back on the wire")[0]["sets"], (got[2:], m.alarmed("back on the wire")))
        rc, out = m.cli("set", "show", "rem")
        check("S: ... `set show` says it", rc == 0 and "10 group(s) BACK ON THE WIRE" in out, out[:300])
        x = x + [u("hide it"), a("k")]
        m.req(s_pages("todo B", block=block) + x[:-1], op={"op": "ka-thunk", "set": "rem"})
        now_ = s_state(m)
        check("S: ... ka-thunk again archives the pages as they are now and hides them", now_ == dict(HIDDEN, lines=40, said=1, alarms=1), now_)
    m, x = s_mind(NOW)
    before_ = m.dec.thunked_est
    x = x + [u("three"), a("k")]
    m.req(s_pages("todo B", only=(2, 3, 4)) + x[:-1])
    st, one = m.t.state["sets"]["rem"], s_state(m)
    check("S: three of ten groups changed: those three are on the wire, the set is still thunked and says 3; the numbers count seven",
          (one["on"], one["state"], one["returned"], one["said"]) == (6, "thunked", 3, 1)
          and 0 < m.dec.thunked_est < before_ and m.t._thunk_est(st, hidden_only=True) == m.dec.thunked_est
          and m.t._thunk_est(st) == before_, (one, before_, m.dec.thunked_est))
    m, x = s_mind(NOW)
    real = os.replace

    def no_store(p, q):
        if str(q).endswith("tags.json"):
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(p, q)
    NOW.os, seen = FakeOs(replace=no_store), []
    for k in range(3):
        x = x + [u(f"full {k}"), a("k")]
        m.req(s_pages("todo B") + x[:-1])
        seen.append(s_state(m))
    NOW.os = os
    check("S: tags.json cannot be written: on the wire all the same, said once, nothing archived", seen == [BACK] * 3, seen)
    def s_other(mod):
        """Another conversation, then a subagent of this one, hold the set's words with another reminder. -> what each
        of them has on its wire, then this conversation's own next request."""
        m, x = s_mind(mod)
        out = {}
        for who, kw in (("other session", {"sess": "S-other"}), ("subagent", {"agent": "ag-1"})):
            for k in range(2):
                m.req([u(f"hello from the {who}"), a("hi")] + s_pages("todo B") + [u(f"q{k}")], **kw)
            now_ = s_state(m)
            out[who] = (now_["on"], now_["state"], now_["said"], now_["alarms"])
        m.req(s_pages("todo A") + x + [u("mine")])
        return dict(out, own=s_state(m))
    o = s_other(NOW)
    check("S: another conversation, or a subagent, with the same words and another reminder has them on ITS wire; the set stays "
          "hidden for the conversation that hid it: no receipt, no alarm, no state change",
          o == {"other session": (20, "thunked", 0, 0), "subagent": (20, "thunked", 0, 0), "own": HIDDEN}, o)
    def s_again(mod):
        """B holds the same words with its own reminder and hides the set too; then A's next two requests."""
        m, x = s_mind(mod)
        hb = [u("hello from B"), a("hi")] + s_pages("todo B")
        m.req(hb + [u("b1")], sess="SB")
        oid = m.req(hb + [u("b1"), a("k"), u("b2")], sess="SB", op={"op": "ka-thunk", "set": "rem"})
        b_on, on = sum("REMSET" in json.dumps(p) for p in m.wire), []
        for k in range(2):
            x = x + [u(f"a{k}"), a("k")]
            m.req(s_pages("todo A") + x[:-1])
            on.append(sum("REMSET" in json.dumps(p) for p in m.wire))
        told = [r for r in m.receipts() if r.get("op") == "returned"]
        return {"b": (m.outcome(oid), b_on), "a_on": on, "told": [(r["set"], r["owner"].split("|")[0]) for r in told],
                "state": m.t.state["sets"]["rem"]["state"]}
    o = s_again(NOW)
    check("S: another session hides the same set with its own text: hidden there; A's pages are on A's wire, and A gets ONE receipt "
          "naming the set; the set stays thunked for the other", o == {"b": ("applied", 0), "a_on": [20, 20], "told": [("rem", "S")],
                                                                      "state": "thunked"}, o)
    old = before("hidden_before")
    if old:
        oc = s_again(old)
        check("CONTROL (must FAIL it): before, A was not told", oc["a_on"] == [20, 20] and not oc["told"], oc)
    old = before('"hidden_by"')
    if old:
        oc = s_other(old)
        check("CONTROL (must FAIL it): before, the other conversation gave this one's set up",
              oc["other session"][1:3] == ("closed", 1) and oc["own"]["on"] == 20, oc)
    old = before("def _rearchive(")
    if old:
        m, x = s_mind(old)
        m.req(s_pages("todo B") + x + [u("b")])
        oc = s_state(m)
        check("CONTROL (must FAIL S): before, the set came back on the wire in silence, and its state and numbers said thunked",
              oc["on"] == 20 and oc["state"] == "thunked" and oc["counted"] and not oc["said"] and not oc["alarms"], oc)

    # =====================================================================================
    print("H a re-thunk that never meets a record of its conversation is not held for ever")
    # =====================================================================================
    def h_run(mod, how, n=6):
        """A re-thunk, then requests none of which leaves a record the next one can use."""
        m, h = lore_mind(mod, new_dir(f"hold-{how[:3]}"))
        oid, first, on = m.queue(RT), None, 0
        for i in range(n):
            if how == "sessions":
                m.req(h + [u("z")], cut=16, sess=f"F{i}")
            elif how == "page 1":
                m.req([u(f"now {i}")] + h[1:] + [u("z")], cut=16)
            elif i % 2 == 0:                              # another history under the same owner, no prefix, no set
                m.req([u("other")] + hist(5, start=60) + [u("s")])
                continue
            else:
                m.req(h + [u("z")], cut=16)
            if first is None and str(m.outcome(oid)) == "applied":
                first, on = i + 1, lore_on(m.wire)
        r = (m.receipts(oid) or [{}])[-1]
        return {"at": first, "on": on, "from": r.get("decided_from"), "holds": [x.get("holds") for x in m.receipts(oid)],
                "outcome": m.outcome(oid), "held": len(m.t.state.get("held_ops") or [])}
    for how in ("sessions", "page 1", "alternating"):
        o = h_run(NOW, how)
        check(f"H {how}: applied on the 4th request, the whole set on the wire, and the receipt says from which record",
              o["at"] == 4 and o["on"] == 8 and "after 3 holds, from the newest main record" in str(o["from"]) and not o["held"], o)
    old = before("HOLDS_MAX")
    if old:
        oc = [h_run(old, how) for how in ("sessions", "page 1", "alternating")]
        check("CONTROL (must FAIL H): before, still held after six requests, in all three", all(o["at"] is None and o["held"] == 1
              for o in oc), oc)

    # =====================================================================================
    print("O ops on one set keep their order when the first is held")
    # =====================================================================================
    def o_run(mod):
        """No record of the session: `re-thunk lore` waits; `ka-thunk lore` and a move of another set come with it."""
        m, h = lore_mind(mod, new_dir("order"))
        m.req(h + [u("other set")], cut=16, op={"op": "add", "tag": "side", "selector": {"grep": "turn 9"}})
        h = h + [u("other set"), a("k")]
        ids = [m.queue(x) for x in (RT, {"op": "ka-thunk", "set": "lore"}, {"op": "ka-thunk", "set": "side"})]
        m.req(h + [u("go")], cut=0, sess="S-new")
        first = [m.outcome(x) for x in ids]
        m.req(h + [u("go"), a("k"), u("on")], cut=0, sess="S-new")
        order = [r["op_id"] for r in m.receipts() if r.get("op_id") in ids and r["outcome"] == "applied"]
        return {"first": first, "then": [m.outcome(x) for x in ids], "in_order": order.index(ids[0]) < order.index(ids[1]),
                "on": lore_on(m.wire), "held": len(m.t.state.get("held_ops") or [])}
    o = o_run(NOW)
    check("O: the ka-thunk asked after a held re-thunk waits behind it; another set's op does not; both apply on the next request, "
          "in order: the set ends hidden, as asked last", o["first"] == ["queued", "queued", "applied"]
          and o["then"] == ["applied"] * 3 and o["in_order"] and o["on"] == 0 and not o["held"], o)
    def o_add(mod):
        """`ka-thunk A` waits for a curation; `add A` of one more group, `rm A` of another and an unrelated add come after it."""
        m = Mind(mod, new_dir("order-add"))
        h = hist(10, lambda i: "ORDA" if i < 3 else "")
        m.req(h + [u("s0")])
        m.req(h + [u("s0"), a("k"), u("s1")], op={"op": "add", "tag": "A", "selector": {"grep": "ORDA"}})
        h = h + [u("s0"), a("k"), u("s1"), a("k")]
        ids = [m.queue(x) for x in ({"op": "ka-thunk", "set": "A"}, {"op": "add", "tag": "A", "selector": {"grep": "turn 7"}},
                                    {"op": "add", "tag": "B", "selector": {"grep": "turn 8"}},
                                    {"op": "add", "tag": "private", "selector": {"grep": "turn 7"}})]
        m.busy = True
        m.req(h + [u("s2")])
        m.busy, first = False, [m.outcome(x) for x in ids]
        m.req(h + [u("s2"), a("k"), u("s3")])
        g = m.t.state["sets"]["A"]["groups"]
        return {"first": first, "then": [m.outcome(x) for x in ids], "groups": len(g), "hidden": sum(bool(x.get("hidden")) for x in g.values()),
                "added on the wire": any("turn 7" in json.dumps(x) for x in m.wire), "set off": not any("ORDA" in json.dumps(x) for x in m.wire)}
    o = o_add(NOW)
    check("O: an `add` to a set with a held ka-thunk waits behind it, so the group added after is not hidden with it; an add to "
          "another set, and `add private`, do not wait", o == {"first": ["queued", "queued", "applied", "applied"], "then": ["applied"] * 4,
                                                            "groups": 4, "hidden": 3, "added on the wire": True, "set off": True}, o)
    old = before("def _set_of(")
    if old:
        oc = o_add(old)
        check("CONTROL (must FAIL O): before, the add overtakes the held ka-thunk and its group is hidden too",
              oc["first"][1] == "applied" and oc["hidden"] == 4 and not oc["added on the wire"], oc)
    old = before("IN THE ORDER THEY WERE ASKED")
    if old:
        oc = o_run(old)
        check("CONTROL (must FAIL O): before, the ka-thunk overtakes the re-thunk and the set ends on the wire",
              oc["first"][1] == "applied" and not oc["in_order"] and oc["on"] == 8, oc)

    # =====================================================================================
    print("Y the bytes before the name")
    # =====================================================================================
    def y_run(mod):
        """What a forced and an unforced write of tags.json do, in order. A failing fsync is a failed write."""
        m = Mind(mod, new_dir("fsync"))
        m.req(hist(6) + [u("go")])
        did = []

        def fsync(fd):
            did.append(("fsync", os.fstat(fd).st_ino, os.fstat(fd).st_size))
            return os.fsync(fd)

        def replace(x, y):
            did.append(("replace", os.stat(x).st_ino, os.stat(x).st_size))
            return os.replace(x, y)
        out = {}
        for force in (True, False):
            did.clear()
            m.t._dirty, m.t._last_flush = True, 0.0
            mod.os = FakeOs(fsync=fsync, replace=replace)
            ok = m.t.persist(force=force)
            mod.os = os
            out[force] = (ok, [x[0] for x in did], len({x[1:] for x in did}))

        def full(fd):
            raise OSError(errno.ENOSPC, "No space left on device")
        was = (m.d / "tags.json").read_bytes()
        mod.os = FakeOs(fsync=full)
        out["full"] = (m.t.persist(force=True), (m.d / "tags.json").read_bytes() == was)
        mod.os = os
        return out
    o = y_run(NOW)
    check("Y: forced: the whole temp file is fsynced, then renamed; the ledger's own write is not fsynced; a failing fsync leaves "
          "the old file and says so", o == {True: (True, ["fsync", "replace"], 1), False: (True, ["replace"], 1), "full": (False, True)}, o)
    old = before("(a power cut after the rename left an empty tags.json)")
    if old:
        oc = y_run(old)
        check("CONTROL (must FAIL Y): before, no fsync at all", oc[True][1] == ["replace"], oc)

    # =====================================================================================
    print("W two processes write one tag store")
    # =====================================================================================
    def w_run(mod):
        """B holds the store as it was; A marks a turn private and pins another; then B decides something and writes."""
        A = Mind(mod, new_dir("two"))
        h = hist(8)
        A.req(h + [u("go")])
        B = Mind(mod, A.d)
        A.req(h + [u("go"), a("k"), u("n1")], op={"op": "add", "tag": "private", "selector": {"grep": "turn 3"}})
        oid = A.req(h + [u("go"), a("k"), u("n1"), a("k"), u("n2")], op={"op": "pin", "selector": {"grep": "turn 5"}})
        B.t.state["bindings"].setdefault("abababababababab.1", {"tags": ["mine"], "private": False, "pointer": None})
        B.t.flush()                                       # B's own write, its request having begun before A's op
        st = A.disk()
        A.req(h + [u("go"), a("k"), u("n1"), a("k"), u("n2"), a("k"), u("n3")])
        return {"private": private_n(st), "pins": len(st.get("pins") or {}), "mine": "abababababababab.1" in st["bindings"],
                "op": oid in (st.get("applied_ops") or []), "A": private_n(A.t.state), "said": len(B.alarmed("two writers")),
                "B": private_n(B.t.state)}
    o = w_run(NOW)
    check("W: after B's write A's private mark, pin and decided ops are on disk, and B's own change too; B knows the mark; said "
          "once", o == {"private": 2, "pins": 1, "mine": True, "op": True, "A": 2, "said": 1, "B": 2}, o)
    m = Mind(NOW, new_dir("two-rm"))
    h = hist(8)
    m.req(h + [u("go")])
    m.req(h + [u("go"), a("k"), u("n1")], op={"op": "add", "tag": "private", "selector": {"grep": "turn 3"}})
    other = m.disk()
    other["bindings"]["cdcdcdcdcdcdcdcd.1"] = {"tags": ["private"], "private": True, "pointers": []}
    m.t.state["bindings"] = {}                            # this process removed its mark (rm private) ...
    (m.d / "tags.json").write_text(json.dumps(other), encoding="utf-8")      # ... and another one wrote meanwhile
    m.t.flush()
    check("W: a mark this process removed stays removed; the other's new one is kept",
          [k for k, b in m.disk()["bindings"].items() if b.get("private")] == ["cdcdcdcdcdcdcdcd.1"], m.disk()["bindings"])
    (m.d / "tags.json").write_text("{torn", encoding="utf-8")
    ok = m.t.flush()
    check("W: a file that cannot be read is not written over: the write is refused and alarmed",
          ok is False and (m.d / "tags.json").read_text(encoding="utf-8") == "{torn" and m.alarmed("state not written"), ok)
    old = before("def _merge_other_writer(")
    if old:
        oc = w_run(old)
        check("CONTROL (must FAIL W): before, B's write takes A's private mark off the disk, and A's next request adopts that",
              oc["private"] == 0 and oc["A"] == 0 and not oc["said"], oc)

    # =====================================================================================
    print("V two failures at once: the note that the view file is stale is never lost")
    # =====================================================================================
    def view_stuck(fail_from=1, store_too=False):
        """The view file can be neither rewritten (from the n-th try on) nor removed; store_too: nor tags.json written."""
        tries = []

        def op_(p, *x, **k):
            if "tags.view.json" in str(p):
                tries.append(1)
                if len(tries) >= fail_from:
                    raise OSError(errno.ENOSPC, "No space left on device")
            return os.open(p, *x, **k)

        def rm_(p, *x, **k):
            if str(p).endswith("tags.view.json"):
                raise PermissionError(errno.EACCES, "in use by another process")
            return os.unlink(p, *x, **k)

        def mv_(x, y):
            if store_too and str(y).endswith("tags.json"):
                raise OSError(errno.ENOSPC, "No space left on device")
            return os.replace(x, y)
        return FakeOs(open=op_, unlink=rm_, replace=mv_)

    def v_rollback(mod):
        """A stale view file from before a rollback; back on this proxy, the first request's op cannot be saved and is
        rolled back; on the second only the view file still fails. May the CLI count in the stale file?"""
        d = new_dir("v-gen")
        h = hist(6)
        Mind(mod, d).req(h + [u("go")])
        h = h + [u("go"), a("k")] + hist(3, start=20)
        Mind(PRE, d).req(h + [u("later")])
        m = Mind(mod, d)
        mod.os = view_stuck(store_too=True)
        oid = m.req(h + [u("later")], op={"op": "add", "tag": "private", "selector": {"grep": "turn 20"}}, mark=False)
        mod.os = view_stuck()
        m.req(h + [u("later"), a("k"), u("more")])
        mod.os = os
        rc, out = m.cli("add", "private", "--last", "1")
        return m.outcome(oid), m.disk().get("view_gen"), rc

    def v_overlay(mod):
        """The view file fails at the request's SECOND write of it (the overlay's): is tags.json told before the forward?"""
        m, h = lore_mind(mod, new_dir("v-overlay"))
        mod.os = view_stuck(fail_from=2)
        m.req(h + [u("back")], cut=16, mark=False)
        mod.os = os
        return m.disk().get("view_gen")
    if PRE:
        o = v_rollback(NOW)
        check("V: an op rolled back does not take the note with it: tags.json disowns the stale file and the CLI refuses (exit 4)",
              o == ("applied", 1, 4), o)
        tree, prob = tp.plant_tree(root, "plant-gen-lost", {"proxy/ferry_tags.py": [(
            '        if gen:\n            self.state["view_gen"] = gen\n', "")]})
        oc = v_rollback(load(tree))
        check("CONTROL (must FAIL it): rolled back with the op, the CLI counts in the stale file", not prob and oc[2] == 0, (prob, oc))
    check("V: the overlay's own write of the view file fails: tags.json says so before the request is forwarded",
          v_overlay(NOW) == 1, v_overlay(NOW))
    tree, prob = tp.plant_tree(root, "plant-overlay-owed", {"proxy/ferry_tags.py": [(
        "                self._write_views()                       # before the forward: the next op's re-thunk reads it\n"
        "                if self._save_owed:\n                    self.persist(force=True)\n",
        "                self._write_views()  # PLANTED: what it owes is left for later\n")]})
    oc = v_overlay(load(tree))
    check("CONTROL (must FAIL it): left for later, tags.json does not know", not prob and oc is None, (prob, oc))

    # =====================================================================================
    print("W2 two processes: a change to a record both know")
    # =====================================================================================
    def w2_two(mod, setup):
        """A applied `setup`; B has read the store as it is then. -> (A, B, the history so far)."""
        A = Mind(mod, new_dir("two-chg"))
        h = hist(10, lambda i: "WSET" if 2 <= i < 5 else "")
        A.req(h + [u("s0")])
        h = h + [u("s0"), a("k")]
        for i, op in enumerate(setup):
            A.req(h + [u(f"s{i + 1}")], op=op)
            h = h + [u(f"s{i + 1}"), a("k")]
        return A, Mind(mod, A.d), h

    def w2_thunk(mod):
        """A ka-thunks a set both know; B, meanwhile, changed the same set elsewhere (a note on it), then writes."""
        A, B, h = w2_two(mod, [{"op": "add", "tag": "ws", "selector": {"grep": "WSET"}}])
        oid = A.req(h + [u("t")], op={"op": "ka-thunk", "set": "ws"})
        B.t.state["sets"]["ws"]["note"] = "B's"
        B.t.flush()
        st = A.disk()["sets"]["ws"]
        A.req(h + [u("t"), a("k"), u("t2")])
        return {"receipt": A.outcome(oid), "state": st["state"], "hidden": [bool(g.get("hidden")) for g in st["groups"].values()],
                "B's": st.get("note"), "on_wire": sum("WSET" in json.dumps(x) for x in A.wire)}
    o = w2_thunk(NOW)
    check("W2: A ka-thunked an existing set, B then wrote: the set is still thunked and off the wire, as the receipt says, and B's "
          "own change to it is there too", o == {"receipt": "applied", "state": "thunked", "hidden": [True] * 3, "B's": "B's",
                                                 "on_wire": 0}, o)
    A, B, h = w2_two(NOW, [{"op": "pin", "selector": {"grep": "turn 7"}}, {"op": "add", "tag": "private", "selector": {"grep": "turn 8"}}])
    A.req(h + [u("t")], op={"op": "unpin", "selector": {"grep": "turn 7"}})
    A.req(h + [u("t"), a("k"), u("t2")], op={"op": "rm", "tag": "private", "selector": {"grep": "turn 8"}})
    B.t.flush()
    st = B.disk()
    check("W2: what A removed is removed for B too (the pin), except a private mark: that one stays",
          not st["pins"] and private_n(st) == 2 and private_n(B.t.state) == 2, (list(st["pins"]), private_n(st)))
    A, B, h = w2_two(NOW, [{"op": "add", "tag": "ws", "selector": {"grep": "WSET"}}])
    stale = json.loads(json.dumps(A.disk()))
    A.req(h + [u("t")], op={"op": "ka-thunk", "set": "ws"})
    A.req(h + [u("t"), a("k"), u("t2")], op={"op": "add", "tag": "private", "selector": {"grep": "turn 8"}})
    stale["pins"] = {"efefefefefefefef.1": {"keys": ["efefefefefefefef.1"], "tokens_est": 1}}
    (A.d / "tags.json").write_text(json.dumps(stale), encoding="utf-8")      # an older Ferry: its memory over whatever is there
    A.t.flush()
    st = A.disk()
    check("W2: a writer that never saw A's last op cannot undo it: the set stays thunked, the mark stays; the pin it added is kept",
          st["sets"]["ws"]["state"] == "thunked" and private_n(st) == 2 and list(st["pins"]) == ["efefefefefefefef.1"],
          (st["sets"]["ws"]["state"], private_n(st), list(st["pins"])))
    M3 = [  # base, mine, theirs, merged
        ({"a": 1}, {"a": 1}, {"a": 2}, {"a": 2}), ({"a": 1}, {"a": 2}, {"a": 1}, {"a": 2}), ({"a": 1}, {"a": 2}, {"a": 3}, {"a": 2}),
        ({"a": 1, "b": 1}, {"a": 2, "b": 1}, {"a": 1, "b": 2}, {"a": 2, "b": 2}), ({"a": 1, "b": 1}, {"a": 1, "b": 2}, {"b": 1}, {"b": 2}),
        ({"a": 1}, {}, {"a": 1, "c": 3}, {"c": 3}), ({"a": [1]}, {"a": [1, 2]}, {"a": [1, 3]}, {"a": [1, 2]}),
        (NOW.ABSENT, {"a": 1}, {"b": 2}, {"a": 1, "b": 2}), ({"a": 1}, {"a": 1}, NOW.ABSENT, NOW.ABSENT),
        ({"a": 1}, NOW.ABSENT, {"a": 1}, NOW.ABSENT), ({"a": 1}, {"a": 2}, NOW.ABSENT, {"a": 2})]
    wrong = [(b, mi, t, NOW.merge3(b, mi, t)) for b, mi, t, want in M3 if NOW.merge3(b, mi, t) != want]
    check(f"W2: merge3, {len(M3)} cases: one side's change is taken, both change different fields: both, the same one: ours", not wrong, wrong)
    old = before("def merge3(")
    if old:
        oc = w2_thunk(old)
        check("CONTROL (must FAIL W2): before, the receipt says applied and B's write has undone it: the set is on the wire",
              oc["receipt"] == "applied" and oc["state"] != "thunked" and oc["on_wire"] == 6, oc)

    # =====================================================================================
    print("U a private mark an older Ferry left half done")
    # =====================================================================================
    def u_run(mod):
        """Curated with a reminder; the reminder goes; marked private under the Ferry before said_key; then `mod` takes over."""
        d, store = new_dir("finish"), {}
        h = hist(3) + [FORMS["the reminder block gone"][0], a("PRIVBEACON answer")] + hist(3, start=10)
        store["p"] = cur.FerryCurationProducer(data_dir=str(d)).produce(h, 0, 10, "")
        h = hist(3) + [FORMS["the reminder block gone"][1], a("PRIVBEACON answer")] + hist(3, start=10) + [u("go"), a("k")]

        def gists():
            return sum("PRIVBEACON" in ln for ln in store["p"].splitlines())
        m = Mind(MARKER, d, prefix_text=lambda: store["p"])
        m.req(h + [u("n0")])
        oid = m.req(h + [u("n0"), a("k"), u("n1")], op={"op": "add", "tag": "private", "selector": {"grep": "PRIVBEACON"}})
        out = {"marked": m.outcome(oid), "gists": [gists()]}
        looked = []
        m = Mind(mod, d, prefix_text=lambda: looked.append(1) or store["p"])
        m.req([u("another session")] + hist(6, start=40), sess="S2")      # carries none of the marked pages
        x = [u("n0"), a("k"), u("n1"), a("k")]
        for i in range(3):
            m.req(h + x + [u(f"n{i + 2}")])
            x = x + [u(f"n{i + 2}"), a("k")]
        ptrs = m.t.private_pointers()
        store["p"], _n = cur.scrub_private_slugs(store["p"], ptrs)       # what the next curation does with them
        done = m.t.reconcile_curation(None, [], [], set(), lambda p: (1, 1))
        out["gists"].append(gists())
        out.update(looked=len(looked), pointers=len(ptrs), receipts=done, last=str(m.receipts(oid)[-1].get("gist_removed_at")),
                   private=private_n(m.disk()))
        return out
    MARKER = before("def said_key(")
    if MARKER:
        o = u_run(NOW)
        check("U: marked by the older Ferry, the question's line kept its gist; after the update both lines are found at the first "
              "request that carries the page, looked for once, and the next curation removes them and says so in the op's receipt",
              o["marked"] == "applied" and o["gists"] == [2, 0] and o["looked"] == 1 and o["pointers"] == 2 and o["receipts"] == 1
              and "next-curation (done" in o["last"] and o["private"] == 2, o)
    old = before("def _finish_private(")
    if old and MARKER:
        oc = u_run(old)
        check("CONTROL (must FAIL U): before, nobody looks again: the question's gist stays", oc["gists"] == [2, 1] and not oc["looked"], oc)

    # =====================================================================================
    print("P a tags.json taken over between two requests does not take private marks away")
    # =====================================================================================
    def p_run(mod, how):
        """A marks a turn private; then the file is replaced before A's next request. -> marks in memory, on disk, alarms."""
        A, _B, h = w2_two(mod, [{"op": "add", "tag": "ws", "selector": {"grep": "WSET"}}])
        stale = A.disk()
        A.req(h + [u("t")], op={"op": "add", "tag": "private", "selector": {"grep": "turn 8"}})
        rc = None
        if how == "older Ferry":                          # its memory, a pin of its own in it, over whatever is there
            stale["pins"] = {"efefefefefefefef.1": {"keys": ["efefefefefefefef.1"], "tokens_est": 1}}
            (A.d / "tags.json").write_text(json.dumps(stale), encoding="utf-8")
        else:                                             # the operator declares a fresh start
            (A.d / "tags.json").write_text("{torn", encoding="utf-8")
            rc, _out = A.cli("reset", "--confirm")
        full = h + [u("t"), a("k"), u("t2")]
        A.req(full, mark=False)
        got = A.t.curation_private(full, hash_messages(full), full) or {}
        return {"rc": rc, "memory": private_n(A.t.state), "disk": private_n(A.disk()), "curation": got.get("idx") or [],
                "said": len(A.alarmed("two writers")), "pins": len(A.t.state.get("pins") or {}), "marker": "reset" in A.disk()}
    o = p_run(NOW, "older Ferry")
    check("P: an older Ferry wrote its memory over the file: our private pages stay private, in memory, for curation (16, 17) and "
          "on disk again before the request is forwarded; its own pin is taken; an alarm says two writers",
          o == {"rc": None, "memory": 2, "disk": 2, "curation": [16, 17], "said": 1, "pins": 1, "marker": False}, o)
    o = p_run(NOW, "reset")
    check("P: `reset --confirm` still forgets them: that is what it says it does", o["rc"] == 0 and o["memory"] == o["disk"] == 0
          and not o["curation"] and not o["said"], o)
    old = before("def _keep_private(")
    if old:
        oc = p_run(old, "older Ferry")
        check("CONTROL (must FAIL P): before, the file was adopted whole and the marks were gone, in silence",
              oc["memory"] == oc["disk"] == 0 and not oc["curation"] and not oc["said"], oc)

    # =====================================================================================
    print("D ka-thunks while tags.json cannot be written")
    # =====================================================================================
    def d_run(mod, held):
        """Two ka-thunks (held for a curation, or fresh in the spool), then five requests on a full disk, then a well one."""
        m = Mind(mod, new_dir("owed"))
        h = hist(12, lambda i: "DSETA" if i < 3 else "DSETB" if i < 6 else "")
        m.req(h + [u("s0")])
        h = h + [u("s0"), a("k")]
        for tag in ("DSETA", "DSETB"):
            m.req(h + [u(f"add {tag[-1]}")], op={"op": "add", "tag": tag.lower(), "selector": {"grep": tag}})
            h = h + [u(f"add {tag[-1]}"), a("k")]
        ids = [m.queue({"op": "ka-thunk", "set": s}) for s in ("dseta", "dsetb")]
        if held:
            m.busy = True
            m.req(h + [u("held")])
            h = h + [u("held"), a("k")]
            m.busy = False

        def full(x, y):
            if str(y).endswith("tags.json"):
                raise OSError(errno.ENOSPC, "No space left on device")
            return os.replace(x, y)

        def lines():
            return sum(1 for f in (m.d / "archive").glob("archive_*.jsonl") for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip())
        mod.os, grew = FakeOs(replace=full), []
        try:
            for k in range(5):
                m.req(h + [u(f"full {k}")])
                h = h + [u(f"full {k}"), a("k")]
                grew.append(lines())
        finally:
            mod.os = os
        waiting = [m.outcome(x) for x in ids]
        m.req(h + [u("well")])
        return {"grew": grew, "waiting": waiting, "then": [m.outcome(x) for x in ids], "last": lines(),
                "on": sum("DSET" in json.dumps(x) for x in m.wire)}
    for held in (False, True):
        o = d_run(NOW, held)
        check(f"D: two ka-thunks {'held for a curation' if held else 'in the spool'}, five requests on a full disk: their 12 pages are "
              "archived by the first try and not again; the ops wait; the first request that can write applies both",
              len(set(o["grew"])) == 1 and o["grew"][0] <= 12 and o["waiting"] == ["queued" if held else None] * 2
              and o["then"] == ["applied"] * 2 and o["last"] <= 24 and o["on"] == 0, o)
    old = before("NOTHING IS DECIDED WHILE A WRITE IS OWED")
    if old:
        import curation                                   # with the ledger of then: the last 4 entries heal this one too
        with_four, curation.REPLAY_BATCHES = curation.REPLAY_BATCHES, 1
        try:
            oc = [d_run(old, held)["grew"] for held in (False, True)]
        finally:
            curation.REPLAY_BATCHES = with_four
        check("CONTROL (must FAIL D): before, both were archived again on every request", all(g == [12, 24, 36, 48, 60] for g in oc), oc)

    # =====================================================================================
    print("E a re-key that breaks half way, and a set given up by a request that dies")
    # =====================================================================================
    def e_rekey(mod):
        """An older Ferry's keys in a pin, a set and the bindings; two bindings of one page meet, and merging them raises.
        -> (is every key as it was, then the keys after a request where nothing raises)."""
        m = Mind(mod, new_dir("half-rekey"))
        h = hist(2) + [u("K ask"), think("K reply")] + hist(4, start=5) + [u("go")]
        now_ = mod.Tags.page_keys_of(hash_messages(h))
        was = mod.Tags.page_keys_of(legacy_hashes(h, hash_messages(h)))
        m.req(hist(6, start=70) + [u("other")], sess="S2")          # the store exists; this history is not seen yet
        st = m.t.state
        st["pins"] = {was[4]: {"keys": was[4:6], "tokens_est": 1}}
        st["sets"] = {"ks": dict(mod.Tags._new_set(), groups={was[4]: {"keys": was[4:6], "chars": 8, "pointers": None,
                                                                       "hidden": False, "mapped_in": False}}, members={})}
        blank = {"pointer": None, "tokens_est": 1, "pin_reason": None}
        st["bindings"] = {was[4]: dict(blank, tags=["ks"], private=False), was[5]: dict(blank, tags=["ks"], private=False),
                          now_[5]: dict(blank, tags=["seen"], private=False)}
        st["unkeyed"] = {"from": 1, "keys": sorted(was[4:6])}

        def names():
            s_ = m.t.state
            return json.dumps([s_["pins"], s_["sets"]["ks"]["groups"], sorted(s_["bindings"]), s_.get("unkeyed")], sort_keys=True)
        start, real = names(), mod.Tags._merged_binding

        def boom(_a, _b):
            raise RuntimeError("PLANTED")
        mod.Tags._merged_binding = staticmethod(boom)
        try:
            m.req(h)
        finally:
            mod.Tags._merged_binding = staticmethod(real)
        half = names()
        m.req(h + [a("k"), u("go on")])
        s_ = m.t.state
        moved = (list(s_["pins"]) == [now_[4]] and list(s_["sets"]["ks"]["groups"]) == [now_[4]] and "unkeyed" not in s_
                 and {now_[4], now_[5]} <= set(s_["bindings"]) and set(s_["bindings"][now_[5]]["tags"]) == {"ks", "seen"})
        return was[4] != now_[4] and was[5] != now_[5], half == start, moved
    o = e_rekey(NOW)
    check("E: the re-key raises half way: every key in the pin, the set, the bindings and the waiting list is as it was; the next "
          "request moves them all", o == (True, True, True), o)
    tree, prob = tp.plant_tree(root, "plant-by-section", {"proxy/ferry_tags.py": [(
        "        moved_secs, out = {sec: renamed(st[sec]) for sec in hit}, {}\n",
        "        for sec in hit:  # PLANTED: section by section\n            st[sec] = renamed(st[sec])\n        moved_secs, out = {}, {}\n")]})
    oc = e_rekey(load(tree))
    check("CONTROL (must FAIL E): renamed section by section, the pin and the set have moved and the bindings have not",
          not prob and oc[:2] == (True, False), (prob, oc))

    def e_back(mod):
        """A set goes back on the wire (_put_back) and the proxy dies right after, before anything else is saved."""
        m, x = s_mind(mod)
        real = mod.Tags._note_overlay

        def killed(self, *_a):
            raise Killed
        mod.Tags._note_overlay = killed
        try:
            m.req(s_pages("todo B") + x + [u("dies")])
        except Killed:
            pass
        finally:
            mod.Tags._note_overlay = real
        st = m.disk()["sets"]["rem"]
        disk = (st["state"], st.get("returned"), sum(bool(g.get("hidden")) for g in st["groups"].values()))
        again = Mind(mod, m.d)
        again.req(s_pages("todo B") + x + [u("dies")])
        return disk, sum(r.get("op") == "returned" for r in again.receipts())
    o = e_back(NOW)
    check("E: a set given up is on disk before the request goes on: killed right there, a restart knows it and says nothing twice",
          o == (("closed", 10, 0), 1), o)
    tree, prob = tp.plant_tree(root, "plant-back-unsaved", {"proxy/ferry_tags.py": [(
        "                if done:\n                    self._dirty = True\n                    self.persist(force=True)\n"
        "            for name, (n, est) in done.items():\n",
        "                if done:\n                    self._dirty = True  # PLANTED: not written\n"
        "            for name, (n, est) in done.items():\n")]})
    oc = e_back(load(tree))
    check("CONTROL (must FAIL it): not written, the restart finds the set hidden and gives it up a second time",
          not prob and oc == (("thunked", None, 10), 2), (prob, oc))

    # =====================================================================================
    print("Q a reset is honoured once")
    # =====================================================================================
    def q_reset(m):
        """The operator's fresh start: the store is broken, `reset --confirm` writes an empty one. -> that file's text."""
        (m.d / "tags.json").write_text("{torn", encoding="utf-8")
        rc, out = m.cli("reset", "--confirm")
        text = (m.d / "tags.json").read_text(encoding="utf-8")
        assert rc == 0 and json.loads(text).get("reset"), (rc, out)
        return text

    def q_state(m):
        st = m.disk()
        return {"memory": private_n(m.t.state), "disk": private_n(st), "said": len(m.alarmed("two writers")),
                "marker": "reset" in m.t.state or "reset" in st, "seen": len(st.get("reset_seen") or [])}
    MARK = {"op": "add", "tag": "private", "selector": {"grep": "turn 3"}}

    def q_copy(mod):
        """(a) reset; a copy of the empty store is taken; a turn is marked private; the copy is put back."""
        m, h = Mind(mod, new_dir("reset-copy")), hist(6)
        m.req(h + [u("go")])
        copy = q_reset(m)
        m.req(h + [u("go"), a("k"), u("n1")], op=MARK)
        marked = q_state(m)
        (m.d / "tags.json").write_text(copy, encoding="utf-8")
        m.req(h + [u("go"), a("k"), u("n1"), a("k"), u("n2")])
        return marked, q_state(m)

    def q_old(mod):
        """(b) reset while an older Ferry runs, which keeps the marker for ever; the update; a mark; the old one writes again."""
        d, h = new_dir("reset-old"), hist(6)
        old_ = Mind(PRE, d)
        old_.req(h + [u("go")])
        (d / "tags.json").write_text("{torn", encoding="utf-8")
        r = subprocess.run([sys.executable, str(REPO / "proxy" / "ferry_tag.py"), "--data", str(d), "reset", "--confirm"],
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        old_.req(h + [u("go"), a("k"), u("n1")])
        old_.t.flush()
        still = "reset" in old_.disk()
        m = Mind(mod, d)
        m.req(h + [u("go"), a("k"), u("n1"), a("k"), u("n2")], op=MARK)
        marked = q_state(m)
        old_.t.flush()
        full = h + [u("go"), a("k"), u("n1"), a("k"), u("n2"), a("k"), u("n3")]
        m.req(full)
        after = q_state(m)
        old_.t.flush()                                    # and once more, just before a write of ours
        m.t.flush()
        return (r.returncode, still), marked, after, q_state(m)
    KEPT = {"memory": 2, "disk": 2, "said": 1, "marker": False, "seen": 1}
    o = q_copy(NOW)
    check("Q: (a) the reset is honoured, a mark is made, and a copy of the file from right after the reset is put back: the mark "
          "stays, an alarm says so, the marker is gone from the store and its id is kept", o == (dict(KEPT, said=0), KEPT), o)
    if PRE:
        o = q_old(NOW)
        check("Q: (b) an older Ferry that keeps the marker for ever writes over a mark made after the update, before our request and "
              "before our own write: the mark stays both times, and the note of the reset with it",
              o == ((0, True), dict(KEPT, said=0), KEPT, KEPT), o)
    def q_told(mod):
        """Two pages private; a reset; then the file is replaced by one that lacks the reset's id; then a restart."""
        m, h = Mind(mod, new_dir("reset-told")), hist(6)
        m.req(h + [u("go")])
        m.req(h + [u("go"), a("k"), u("n1")], op=MARK)
        empty = json.loads(q_reset(m))
        m.req(h + [u("go"), a("k"), u("n1"), a("k"), u("n2")])
        told = [k.get("private") for k in m.alarmed("a reset forgot")]
        del empty["reset"]                                # another writer's file: no marker, no note of it
        (m.d / "tags.json").write_text(json.dumps(empty), encoding="utf-8")
        m.req(h + [u("go"), a("k"), u("n1"), a("k"), u("n2")], mark=False)      # (the same history: nothing else to save)
        return told, len(m.disk().get("reset_seen") or []), len(m.alarmed("a reset forgot"))
    o = q_told(NOW)
    check("Q: a reset that is honoured says how many private pages it forgot (2), once; a file that lacks the reset's id gets it "
          "back at the next request, before the forward", o == ([2], 1, 1), o)
    old = before("tags-reset-private")
    if old:
        oc = q_told(old)
        check("CONTROL (must FAIL it): before, neither: nobody was told, and the id was not written back",
              oc[0] == [] and oc[1] == 0, oc)
    m, h = Mind(NOW, new_dir("reset-twice")), hist(6)
    m.req(h + [u("go")])
    q_reset(m)
    m.req(h + [u("go"), a("k"), u("n1")], op=MARK)
    one = q_state(m)
    q_reset(m)
    m.req(h + [u("go"), a("k"), u("n1"), a("k"), u("n2")])
    two = q_state(m)
    check("Q: a second reset, within the same second or not, is another one: honoured", one["memory"] == 2 and two == {
        "memory": 0, "disk": 0, "said": 0, "marker": False, "seen": 2}, (one, two))
    m, h = Mind(NOW, new_dir("reset-load")), hist(6)
    m.req(h + [u("go")])
    q_reset(m)
    m = Mind(NOW, m.d)                                    # the proxy was restarted after the reset
    m.req(h + [u("go"), a("k"), u("n1")])
    at_load = q_state(m)
    check("Q: found at start: noted, and the first write drops the marker and keeps the note", at_load == {
        "memory": 0, "disk": 0, "said": 0, "marker": False, "seen": 1}, at_load)
    old = before("reset_seen")
    if old:
        oc = q_copy(old)[1], q_old(old)[2] if PRE else None
        check("CONTROL (must FAIL Q): before, the old marker was honoured again both times: the marks gone, nobody told",
              all(x is None or (x["memory"] == x["disk"] == 0 and not x["said"]) for x in oc), oc)
    for where, needle, plant in (
            ("adoption", '        marker, new = self._take_reset(st, ours)\n',
             '        mark_ = st.get("reset")\n        marker, new = self._take_reset(st, ours)\n'
             '        st.update({"reset": mark_} if mark_ else {})  # PLANTED: left in the state\n'),
            ("load", "            if self._take_reset(st, ())[0]:               # nothing in memory to forget; noted as seen, and owed:\n",
             '            mark_ = st.get("reset")\n            if self._take_reset(st, ())[0]:\n'
             '                st["reset"] = mark_  # PLANTED: left in the state\n')):
        tree, prob = tp.plant_tree(root, f"plant-marker-{where}", {"proxy/ferry_tags.py": [(needle, plant)]})
        mod = load(tree)
        m = Mind(mod, new_dir(f"marker-{where}"))
        m.req(h + [u("go")])
        q_reset(m)
        m = Mind(mod, m.d) if where == "load" else m
        m.req(h + [u("go"), a("k"), u("n1")])
        check(f"CONTROL (must FAIL Q): a marker left in the state at {where} is written back to the file", not prob
              and q_state(m)["marker"] and "reset" in m.disk(), (prob, q_state(m)))

    # =====================================================================================
    print("X an op that waits, and a mind that sends only heartbeats")
    # =====================================================================================
    BEAT = u(mn.KA)

    def x_mind(mod, name):
        """A working set for the heartbeat rule, and a set ka-thunked behind the prefix. -> (mind, history)."""
        # `prompt`: a rule with only a text_prefix fires on the exact prompt of a declared KIND, and none is declared here
        m, h = Mind(mod, new_dir(name), block={"rules": [dict(mn.HB, prompt=mn.KA)]}), hist(12, lambda i: "SETX" if 2 <= i < 6 else "")
        m.req(h + [u("s0")])
        h = h + [u("s0"), a("k")]
        for i, op in enumerate(({"op": "add", "tag": "for:heartbeat", "selector": {"grep": "turn 9"}}, LORE, {"op": "ka-thunk", "set": "lore"})):
            m.req(h + [u(f"s{i + 1}")], op=op)
            h = h + [u(f"s{i + 1}"), a("k")]
        m.req(h + [u("swept")], cut=16)
        return m, h + [u("swept"), a("k")]

    m, h = x_mind(NOW, "plain")
    m.req(h + [BEAT], cut=16)
    check("X setup: with nothing waiting a heartbeat is minimal (its working set and itself, 3 pages)", len(m.wire) == 3, len(m.wire))

    def x_run(mod):
        """A new session id (no record of what is behind the prefix), a re-thunk, then heartbeats only."""
        m, h = x_mind(mod, "beats")
        out, oid = [], m.queue(RT)
        for _ in range(3):
            m.req(h + [BEAT], cut=16, sess="S-new")
            out.append((len(m.wire) > 10, m.outcome(oid)))
            h = h + [BEAT, a("fresh")]
        return out
    o = x_run(NOW)
    check("X: the first heartbeat finds the re-thunk held and goes FULL, which leaves the record; the second decides it and is "
          "minimal again", o == [(True, "queued"), (False, "applied"), (False, "applied")], o)
    old = before("def _op_waits(")
    if old:
        oc = x_run(old)
        check("CONTROL (must FAIL X): before, every heartbeat was minimal and the op was still held after three",
              oc == [(False, "queued")] * 3, oc)

    def x_loop(mod):
        """An op held for a curation in the middle of a heartbeat's tool loop."""
        m, h = x_mind(mod, "loop")
        m.req(h + [BEAT], cut=16)
        first = len(m.wire) > 10
        h = h + [BEAT, {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_x1", "name": "Bash", "input": {"command": mn.KCMD}}]},
                 {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_x1", "content": "age_s=14"}]}]
        m.busy = True
        m.req(h, cut=16, op={"op": "ka-thunk", "set": "for:heartbeat"})
        m.busy = False
        return first, len(m.wire) > 10, ([r["outcome"] for r in m.receipts() if r.get("op") == "minimal"] or [None])[-1]
    o = x_loop(NOW)
    check("X: in the middle of a heartbeat's loop: it breaks out, with the usual receipt", o == (
        False, True, "minimal: broke out on a waiting op"), o)
    m, h = x_mind(NOW, "others")
    m.t.state["held_ops"] = [{"op": "re-thunk", "set": "lore", "op_id": "op-other", "expect": {"n": 1, "key": "x", "owner": "S-gone|-|m"}}]
    m.req(h + [BEAT], cut=16)
    others = len(m.wire) > 10
    m, h = x_mind(NOW, "owed")
    m.queue(RT)

    def x_full(x, y):
        if str(y).endswith("tags.json"):
            raise OSError(errno.ENOSPC, "No space left on device")
        return os.replace(x, y)
    NOW.os = FakeOs(replace=x_full)
    m.t._save_owed = True
    m.req(h + [BEAT], cut=16)
    NOW.os = os
    check("X: an op of another session, or one that waits for a write of tags.json, does not make a heartbeat FULL",
          (others, len(m.wire) > 10) == (False, False), (others, len(m.wire)))

    def x_stuck(mod, how, beats=6):
        """An op that no request can decide (a curation that never ends; receipts that cannot be written), heartbeats only,
        and after them a second op. -> (which of the first heartbeats were FULL, alarms), then with the second op."""
        m, h = x_mind(mod, f"stuck-{how}")
        if how == "curation":
            m.busy = True
        else:
            m.t._append_receipts = lambda _rs: False
        out = []
        for n in range(2):
            m.queue({"op": "re-thunk" if how == "curation" else "pin", **({"set": "lore", "budget": "50k"} if how == "curation"
                     else {"selector": {"grep": f"turn {n}"}})})
            full = []
            for _ in range(beats):
                m.req(h + [BEAT], cut=16)
                full.append(len(m.wire) > 10)
                h = h + [BEAT, a("fresh")]
            out.append((full, len(m.alarmed("an op is still waiting"))))
        return out
    THREE = [True] * 3 + [False] * 3
    for how in ("curation", "receipts"):
        o = x_stuck(NOW, how)
        check(f"X: an op that no request can decide ({how}): three FULL heartbeats, then minimal again and one alarm; a second op "
              "gets its own three", o == [(THREE, 1), (THREE, 2)], o)
        old = before("FULL_PER_OP")
        if how == "receipts":
            m, h = x_mind(NOW, "stuck-many")
            m.t._append_receipts = lambda _rs: False
            full = []
            for n in range(6):                            # a new op before every third heartbeat, none can be decided
                m.queue({"op": "pin", "selector": {"grep": f"turn {n}"}})
                for _ in range(3):
                    m.req(h + [BEAT], cut=16)
                    full.append(len(m.wire) > 10)
                    h = h + [BEAT, a("fresh")]
                if n == 4:
                    m.t._full_at = [t - 3601 for t in m.t._full_at]     # an hour later
            check("X: ... and new ops while the fault lasts do not buy three more each for ever: nine an hour", full[:15] == [True] * 9 + [False] * 6
                  and full[15:] == [True] * 3, full)
            uncapped = before("FULL_MAX")
            if uncapped:
                m, h = x_mind(uncapped, "stuck-many-old")
                m.t._append_receipts = lambda _rs: False
                n_full = 0
                for n in range(5):
                    m.queue({"op": "pin", "selector": {"grep": f"turn {n}"}})
                    for _ in range(3):
                        m.req(h + [BEAT], cut=16)
                        n_full += len(m.wire) > 10
                        h = h + [BEAT, a("fresh")]
                check("CONTROL (must FAIL it): before, each new op bought three more", n_full == 15, n_full)
        if old:
            oc = x_stuck(old, how)
            check("CONTROL (must FAIL it): before, every heartbeat was FULL, and nobody was told", oc[0] == ([True] * 6, 0), oc)
finally:
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
