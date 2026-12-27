#!/usr/bin/env python3
"""A fault anywhere in the carry of instruction files costs the carry, never a request or a curation (review of 516e995, F1).

A copy of the tree in which EVERY function of proxy/lead_context.py, lead_head.py and lead_records.py begins with a switch
(found with ast, so a new function is in at once). For each of them a REAL proxy runs on it, against a recording stub; the switch
raises, while a session with a record, one without a transcript and a subagent each send a history over the
trigger, then go on. Expected each time: every request answered and its body upstream, every curation done, and the
alarm "the carry failed", with the class of the error and never its text; and NO SILENCE: every curated body has the files, or a line
that says that they are missing. Then:

  START    the store or the transcripts cannot be set up: Ferry runs, /health says enabled: false, the alarm stands
  THREAD   no thread can be started
  SLOW     a transcript that takes long to read: a request waits a second at most
  HANG     one that hangs for good, also when the provider answers 400 and the request itself curates: everything is answered in
           time, every curation lands, few threads wait, the alarm says so
  FULL     the alarm cannot be written: the requests go out all the same
  RESTART  Ferry starts again and the disk needs six seconds: every request has its file, message 0 as before
  LATE     a head that is not known and does not come in time: a line in that request, the alarm and the log at once
  400      the retry after a refused request waits two seconds for the carry, all in all; its alarm is there with it
  ONE      one session's transcript hangs: the sessions of the others are given their files
           controls: the tree before (387b20a) fails each of these four
  TWO      six requests of one conversation at the same moment, the head not known: each has the files. Control: 501420f
  AFTER    the faults gone: the file is at the head, no alarm
Control: the tree before 4287050 loses requests with a fault in about() and in place().

Private temp root, removed unless a check failed. Hark, 2025-12-26.
"""
import ast
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_min as T  # noqa: E402
from _tags_min import tp, fx, Mind, Checker, honest  # noqa: E402
from _carry import folded, AGAIN, Project, Transcript, asst, block, said  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-carry-faults-")).resolve()
PROCS, FAULT, HIT = [], root / "fault", root / "hit"
rec = tp.Recorder(tokens_for_body=honest)
proj = Project(root / "work" / "proj")
MODULES = ("lead_context.py", "lead_head.py", "lead_records.py")
SWITCH = f'''import os, time
def at(name):
    try:
        with open({str(FAULT)!r}) as f:
            how, _, who = f.read().partition(" ")
    except OSError:
        return
    if name in who.split(","):
        if name == who.split(",")[0]:
            with open({str(HIT)!r}, "a") as f:
                f.write("x")
        if how in ("sleep", "hang"):
            return time.sleep(6 if how == "sleep" else 10 ** 6)
        raise ValueError("PLAN" + "TED words of somebody")          # (put together: a traceback holds the line of the source)
'''


def plant(tree):
    """The switch at the start of every function. -> their names."""
    (tree / "proxy" / "carry_fault.py").write_text(SWITCH, encoding="utf-8")
    names = []
    for m in MODULES:
        p = tree / "proxy" / m
        mod = ast.parse(p.read_text(encoding="utf-8"))
        for holder, prefix in [(mod, ""), *((c, c.name + ".") for c in mod.body if isinstance(c, ast.ClassDef))]:
            for f in holder.body:
                if isinstance(f, ast.FunctionDef):
                    doc = isinstance(f.body[0], ast.Expr) and isinstance(f.body[0].value, ast.Constant)
                    f.body.insert(int(doc), ast.parse(f"__import__('carry_fault').at({prefix + f.name!r})").body[0])
                    names.append(prefix + f.name)
        p.write_text(ast.unparse(ast.fix_missing_locations(mod)), encoding="utf-8")
    return names


def fault(name="", how="raise"):
    HIT.unlink(missing_ok=True)
    FAULT.write_text(f"{how} {name}", encoding="utf-8") if name else FAULT.unlink(missing_ok=True)


def mind(name, tree, **kw):
    return Mind(root, name, {"enabled": True, "kill_switch": str(root / "no" / "switch"), "pin_budget_tokens": 4000, "capacity_margin_tokens": 1000}, rec, PROCS,
                tree=tree, trigger=20000, target=12000, env={"FERRY_CARRY_INSTRUCTIONS": "1", **kw})


def log_of(m):
    return (m.root / m.name / "debug.log").read_text(encoding="utf-8", errors="replace")


def settle(m, row=None):
    """The curation this request may have started is over. It starts after the request's own row is written, which is after the answer."""
    if row is not None:
        tp.wait_until(lambda: T.nrows(m) > row, timeout=10)
    log, size, still = m.root / m.name / "debug.log", -1, 0        # (and the log has said nothing for a quarter of a second: on a busy machine
    while still < 5:                                              # the curation is started a while after the row, and the next request came first)
        time.sleep(0.05)
        now = log.stat().st_size
        size, still = now, still + 1 if now == size else 0
    tp.wait_until(lambda: (t := log_of(m)).count("[BG] Starting compression") <= t.count("[BG] Compression ready") + t.count("Not enough old messages")
                  + t.count("[BG] Compression failed"), timeout=30)


def silent(body):
    """Is this body curated, without the files and without a word about it?"""
    t = json.dumps(body)
    return "[ROLLING_CONTEXT_SUMMARY]" in json.dumps(body[0]) and "BEACON" not in t and "[Ferry: the instruction files" not in t and "[Ferry: instructions from" not in t


class Tally:
    """What became of the requests."""

    def __init__(self):
        self.sent = self.lost = self.curated = self.silent = 0
        self.longest = 0.0

    def send(self, m, hist, sid, agent=""):
        n, row, t0, self.sent = len(rec.got), T.nrows(m), time.monotonic(), self.sent + 1
        try:
            tp.send(m.px.port, fx.payload(hist, model="claude-opus-5-5"), session=sid, extra_headers={"x-claude-code-agent-id": agent} if agent else None)
        except Exception as e:
            self.lost += 1
            self.why = f"{type(e).__name__}: {e}"
        self.longest = max(self.longest, time.monotonic() - t0)
        settle(m, row)
        body = rec.got[-1]["messages"] if len(rec.got) > n else None
        self.lost += body is None
        self.curated += body is not None and "[ROLLING_CONTEXT_SUMMARY]" in json.dumps(body[0])
        self.silent += body is not None and silent(body)
        return body


def user(tag, chars=6000):
    return {"role": "user", "content": f"{tag} " + "w" * chars}


count = 0


def long_(f, tag, n=16):
    hist = [said(proj.env(), block(f), words=tag), asst("ok")]
    for i in range(n):
        hist += [user(f"{tag} {i}"), asst(f"ok {i}")]
    return hist


def again(m, tree_, name, tally):
    """One session until it is curated; Ferry stops and starts again with the fault; two requests more."""
    f = proj.write("CLAUDE.md", "BEACON again")
    sid = Transcript(m.root / m.name / "home" / ".claude", cwd=str(proj.dir)).start().record(f).sid
    hist = long_(f, "again")
    how = FAULT.read_text(encoding="utf-8")
    fault()
    for i in range(3):
        before = tally.send(m, [*hist, user("one", 50)], sid)
        hist += [user(f"more {i}", 50), asst()]
    time.sleep(0.4)
    m.stop()
    FAULT.write_text(how, encoding="utf-8")
    m = mind(name, tree_)
    after = [tally.send(m, [*hist, user(f"after {i}", 50)], sid) for i in range(2)]
    return m, before, after


def streams(m, tally, pinned=False):
    """Three sessions of their own (or one with its first turn pinned): over the trigger, then two requests more. -> the last bodies."""
    global count
    count += 1
    cfg, out = m.root / m.name / "home" / ".claude", []
    own = Project(cfg).write("CLAUDE.md", "BEACON user rules")
    for kind in ("pinned",) if pinned else ("record", "lost", "agent"):
        f = proj.write("CLAUDE.md", f"BEACON of {kind}")
        t, agent = Transcript(cfg, cwd=str(proj.dir)), "a1b2c3" if kind == "agent" else ""
        if kind != "lost":
            t.start().record(own, f)
        if agent:
            Transcript(cfg, sid=t.sid, agent=agent, cwd=str(proj.dir)).start().record(own, f, full=True)
        hist = [said(proj.env(), block(own, f), words=f"WORDS{count} {kind}"), asst("ok")]
        if agent:                                             # (gone on with behind its report: the block is folded into that result)
            hist = [said(words="a task"), {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_fold", "name": "Report", "input": {}}]}, folded(block(own, f), words=f"WORDS{count} {kind}"), asst("ok")]
        if pinned:
            tally.send(m, [*hist, user("small", 100)], t.sid)
            m.session = t.sid
            m.queue("pin", "--grep", f"WORDS{count}")
            f2 = proj.write("CLAUDE.md", "BEACON the newer one")
            t.record(f2)
            hist += [user("small", 100), asst(), said(block(f2, opening=AGAIN), words="resumed"), asst()]
        for i in range(16):
            hist += [user(f"{kind}{count} {i}"), asst(f"ok {i}")]
        tally.send(m, [*hist, user("one", 50)], t.sid, agent)
        for i in range(2):
            hist += [user(f"more {i}", 50), asst("ok")]
            body = tally.send(m, [*hist, user("and", 50)], t.sid, agent)
        out.append(body)
    return out


def carry_alarm(m):
    a = tp.health(m.px.port).get("alarm") or {}
    return [x for x in a.get("files") or [] if x.startswith("the carry failed")], a


try:
    tree, _p = tp.plant_tree(root, "planted")
    names = plant(tree)
    fault()
    m = mind("run", tree)
    t = Tally()
    bodies = streams(m, t)
    check(f"setup: with no fault all three are curated, two carry their file, the one without a transcript says that it does not; {len(names)} functions have the switch", t.lost == 0 and t.curated == 6 and len(names) > 30
          and ["BEACON" in json.dumps(b[0]["content"][:-1]) for b in bodies] == [True, False, True] and t.silent == 0, (t.lost, t.curated, len(names)))
    m.stop()
    never = []
    for k, name in enumerate(names):
        if name.endswith("__init__"):
            continue
        fault(name if name != "Heads.without" else "Heads.without,Heads.head")      # (it is asked only when something else has failed)
        for pinned in (False, True, "restart"):
            m, t = mind(f"f{k}{pinned}", tree), Tally()
            if pinned == "restart":
                m, _b, _a = again(m, tree, f"f{k}{pinned}", t)
            else:
                streams(m, t, pinned)
            time.sleep(0.25)
            said_, al = carry_alarm(m)
            m.stop()
            if HIT.exists():
                break
        else:
            never.append(name)
            continue
        fault()
        lg, all_ = log_of(m), json.dumps(al) + log_of(m)
        check(f"{name}: {t.sent} requests, all answered and upstream, {t.curated} on a curated prefix; none without the files is silent; the alarm says that the carry failed", t.lost == t.silent == 0
              and t.curated == {False: 6, True: 2, "restart": 4}[pinned] and "Compression failed" not in lg and al.get("kind") == "carry" and said_ and "ValueError in" in said_[0]
              and "PLANTED" not in all_, (t.lost, t.silent, getattr(t, "why", ""), t.curated, t.sent, al, "PLANTED" in all_))
    check("every function was reached", not never, never)
    fault("Heads.choose")
    m, t = mind("after", tree), Tally()
    streams(m, t)
    was = carry_alarm(m)[0]
    fault()
    h = tp.health(m.px.port)
    sid = Transcript(m.root / m.name / "home" / ".claude", cwd=str(proj.dir)).start().record(proj.write("CLAUDE.md", "BEACON after")).sid
    hist = [said(proj.env(), block(proj.write("CLAUDE.md", "BEACON after")), words="after"), asst()]
    for i in range(16):
        hist += [user(f"after {i}"), asst()]
    t.send(m, [*hist, user("one", 50)], sid)
    body = t.send(m, [*hist, user("one", 50), asst(), user("two", 50)], sid)
    check("AFTER: another session, the fault gone: its file is at the head; what failed stays said until that step of its session works, or for an hour",
          "BEACON after" in json.dumps(body[0]["content"][:-1]) and was and carry_alarm(m)[0] == was and t.lost == 0, (was, carry_alarm(m)))
    m.stop()

    for name in ("Heads.__init__", "Transcripts.__init__"):
        fault(name)
        m = mind("start-" + name[:4], tree)
        t = Tally()
        streams(m, t)
        h = tp.health(m.px.port)
        said_, al = carry_alarm(m)
        check(f"START: {name}: Ferry runs, {t.curated} of {t.sent} requests curated, /health says off, the alarm stands", t.lost == 0 and t.curated == 6
              and h["carry"]["enabled"] is False and al.get("kind") == "carry" and said_ == ["the carry failed: ValueError in Heads"], (t.lost, t.curated, al, h["carry"]))
        m.stop()
        fault()
        m = mind("start-" + name[:4], tree)
        streams(m, t)
        time.sleep(0.3)
        check("...started again without the fault: it runs, that alarm is gone", tp.health(m.px.port)["carry"]["enabled"] and not carry_alarm(m)[0], carry_alarm(m))
        m.stop()

    nothread, prob = tp.plant_tree(root, "no-thread", {"proxy/lead_head.py": [("            t.start()\n", "            raise RuntimeError(\"can't start new thread\")\n")]})
    m = mind("no-thread", nothread)
    t = Tally()
    streams(m, t)
    said_, al = carry_alarm(m)
    check("THREAD: no thread for the carry: all requests go out, every curation lands, an alarm", not prob and t.lost == 0 and t.curated == 6 and "the carry failed: RuntimeError in _carry_look" in said_
          and "Compression failed" not in log_of(m), (prob, t.lost, al))
    m.stop()

    m, t = mind("slow", tree), Tally()
    cfg, f = m.root / m.name / "home" / ".claude", proj.write("CLAUDE.md", "BEACON slow")
    hist = [said(proj.env(), block(f), words="slow"), asst()]
    for i in range(16):
        hist += [user(f"slow {i}"), asst()]
    one, two = Transcript(cfg).start().record(f).sid, Transcript(cfg).start().record(f).sid
    t.send(m, [*hist, user("one", 50)], one)
    t.send(m, [*hist, user("one", 50), asst(), user("two", 50)], one)
    quick, t.longest = t.longest, 0.0
    fault("Transcript.read", "sleep")                         # a fork: the same prefix, and its head is not known yet
    body = t.send(m, [*hist, user("one", 50), asst(), user("two", 50)], two)
    check(f"SLOW: a transcript that takes 6 s to read: the request goes on without the file after {t.longest:.1f} s ({quick:.1f} s with a known head)", t.lost == 0
          and 0.9 < t.longest < quick + 1.6 and HIT.exists() and "BEACON slow" not in json.dumps(body[0]), t.longest)
    fault()
    tp.wait_until(lambda: "BEACON slow" in json.dumps(t.send(m, [*hist, user("one", 50), asst(), user("two", 50)], two)[0]), timeout=15)
    check("...and has it once it was read", "BEACON slow" in json.dumps(rec.got[-1]["messages"][0]) and t.lost == 0)
    m.stop()

    def hung(name, tree_):
        """The transcripts stop answering; then a body the provider refuses. -> what became of them."""
        m, t = mind(name, tree_), Tally()
        cfg, f = m.root / m.name / "home" / ".claude", proj.write("CLAUDE.md", "BEACON hang")
        tr = Transcript(cfg).start().record(f)
        fault("Transcript.read", "hang")
        hist = [said(proj.env(), block(f), words="hang"), asst()]
        for i in range(6):
            hist += [user(f"hang {i}"), asst()]
            t.send(m, [*hist, user("q", 50)], tr.sid)
        for i in range(12):
            hist += [user(f"more {i}"), asst()]
        rec.statuses.append((400, b'{"type":"error"}'))
        n, t0 = len(rec.got), time.monotonic()
        try:
            tp.send(m.px.port, fx.payload([*hist, user("q", 50)], model="claude-opus-5-5"), session=tr.sid)
        except Exception as e:
            t.lost, t.why = t.lost + 1, f"{type(e).__name__}: {e}"
        t.after400, t.bodies = time.monotonic() - t0, [len(b["messages"]) for b in rec.got[n:]]
        t.line, t.at_once = "are missing from this request" in json.dumps(rec.got[-1]["messages"][0]), "went out without the instruction files" in json.dumps(tp.health(m.px.port).get("alarm"))
        for i in range(12):
            t.send(m, [*hist, user("q", 50), asst(), user(f"on {i}", 50)], tr.sid)
        time.sleep(max(0, 11 - (time.monotonic() - t0)))
        t.send(m, [*hist, user("q", 50), asst(), user("last", 50)], tr.sid)
        t.threads = len(os.listdir(f"/proc/{m.px.proc.pid}/task")) if os.path.isdir("/proc") else 0
        t.alarm, t.log = tp.health(m.px.port).get("alarm") or {}, log_of(m)
        fault()
        m.stop()
        return t
    t = hung("hang", tree)
    check(f"HANG: all {t.sent} requests answered, the longest in {t.longest:.1f} s; the one the provider refused curates and is sent again after {t.after400:.1f} s; {t.threads} threads; the alarm says it",
          t.lost == 0 and t.after400 < 4 and len(t.bodies) == 2 and t.bodies[1] < t.bodies[0] and t.longest < 14 and t.line and t.at_once and "Compression failed" not in t.log and t.threads < 90
          and any("does the disk answer" in x for x in t.alarm.get("files") or []), (t.lost, getattr(t, "why", ""), t.after400, t.bodies, t.longest, t.threads, t.line, t.at_once, t.alarm))

    full, prob = tp.plant_tree(root, "full", {"proxy/server.py": [("def _raise_alarm(why, **detail):\n    global _alarm\n",
                                                                  "def _raise_alarm(why, **detail):\n    global _alarm\n    raise OSError(28, 'No space left on device')\n")]})
    plant(full)
    for name in ("Heads.check", "Heads.head", "Heads.why"):
        fault(name)
        m, t = mind("full-" + name[-5:], full), Tally()
        streams(m, t)
        check(f"FULL: {name} fails and the alarm cannot be written: every request answered, every curation landed", not prob and t.lost == 0 and t.curated == 6
              and "Compression failed" not in log_of(m) and "[CARRY] no alarm: OSError" in log_of(m), (prob, t.lost, t.curated))
        m.stop()
    fault()

    last, last_sha = tp.history_tree_before(root, "last", "def choose_aside(", "proxy/lead_head.py")
    plant(last)
    trees = (("now", tree), ("before", last))

    def verdict(what, ok, now, before):
        """The tree of today does it, the one before does not."""
        check(what, ok(now), now)
        check(f"CONTROL (must FAIL it): the tree before ({str(last_sha)[:7]})", not ok(before), before)

    out = {}
    for label, tree_ in trees:
        fault("Transcript.read", "sleep")
        name = f"restart-{label}"
        m, t = mind(name, tree_), Tally()
        m, w0, w = again(m, tree_, name, t)
        out[label] = dict(lost=t.lost, file=["BEACON again" in json.dumps(x[0]) for x in w], same=[x[0] == w0[0] for x in w], alarm=(tp.health(m.px.port).get("alarm") or {}).get("files"))
        fault()
        m.stop()
    verdict("RESTART: the disk needs 6 s: both requests carry the file, message 0 byte for byte as before the restart, no alarm", lambda o: o == dict(
        lost=0, file=[True, True], same=[True, True], alarm=None), out["now"], out["before"])

    for label, tree_ in trees:
        m, t = mind(f"late-{label}", tree_), Tally()
        cfg, f = m.root / m.name / "home" / ".claude", proj.write("CLAUDE.md", "BEACON late")
        one, two = (Transcript(cfg).start().record(f).sid for _ in range(2))
        hist = long_(f, "late")
        for tail in ([], [user("one", 50), asst()]):
            t.send(m, [*hist, *tail, user("x", 50)], one)
        fault("Transcript.read", "sleep")
        b = t.send(m, [*hist, user("one", 50), asst(), user("x", 50)], two)
        al = json.dumps(tp.health(m.px.port).get("alarm"))
        out[label] = dict(line="are missing from this request" in json.dumps(b[0]), alarm="went out without the instruction files" in al and two[:8] in al,
                          log="went out without the instruction files" in log_of(m))
        fault()
        m.stop()
    verdict("LATE: a head that is not known, the disk needs 6 s: the first such request says so in its text, by the alarm and in the log", lambda o: all(o.values()), out["now"], out["before"])

    t2 = hung("hang-before", last)
    check(f"CONTROL (must FAIL it): before, the retry after a 400 waited {t2.after400:.1f} s and its alarm was not there with it", t2.after400 > 5 and not t2.at_once and not t2.line, t2.after400)

    for label, tree_ in trees:
        p_ = tree_ / "proxy" / "lead_records.py"
        src, a_ = p_.read_text(encoding="utf-8"), "        paths = self._paths()\n"
        assert src.count(a_) == 1
        p_.write_text(src.replace(a_, f"        import os, time\n        while self.sid[0] == '0' and os.path.exists({str(root / 'hung')!r}):\n            time.sleep(0.05)\n" + a_), encoding="utf-8")
        m, t = mind(f"one-{label}", tree_), Tally()
        cfg, f = m.root / m.name / "home" / ".claude", proj.write("CLAUDE.md", "BEACON one")
        sids = ["0" + uuid.uuid4().hex[:7] + str(uuid.uuid4())[8:], *("a" + str(uuid.uuid4())[1:] for _ in range(3))]
        for sid in sids:
            Transcript(cfg, sid=sid).start().record(f)
        (root / "hung").write_text("x", encoding="utf-8")
        last_ = {}
        for sid in sids:                                     # (the hanging one first: its curation waits for the carry)
            hist = long_(f, sid[:6])
            for i in range(3):
                hist += [user(f"q{i}", 50), asst()]
                last_[sid] = t.send(m, [*hist, user("x", 50)], sid)
        out[label] = [("BEACON one" in json.dumps(last_[sid][0]), "[ROLLING_CONTEXT_SUMMARY]" in json.dumps(last_[sid][0])) for sid in sids]
        (root / "hung").unlink()
        m.stop()
    verdict("ONE: one session's transcript hangs: the three others are curated and have their file", lambda o: o == [(False, True)] + [(True, True)] * 3, out["now"], out["before"])

    joined, joined_sha = tp.history_tree_before(root, "joined", "def _start_aside(", "proxy/lead_head.py")
    out = {}
    for label, tree_ in (("now", tree), ("before", joined)):
        p_ = tree_ / "proxy" / "lead_head.py"
        src = p_.read_text(encoding="utf-8")
        assert src.count("t.start()") == 1
        p_.write_text(src.replace("t.start()", "(__import__('time').sleep(0.02), t.start())"), encoding="utf-8")       # (a busy machine)
        m, t = mind(f"two-{label}", tree_), Tally()
        f = proj.write("CLAUDE.md", "BEACON two")
        sid = Transcript(m.root / m.name / "home" / ".claude", cwd=str(proj.dir)).start().record(f).sid
        hist = long_(f, "two")
        for i in range(2):
            t.send(m, [*hist, user("x", 50)], sid)
        got, alarms, lost = [], [], []
        for _ in range(10):
            m.stop()
            (Path(m.data) / "carry-heads.json").unlink()
            m = mind(f"two-{label}", tree_)
            n, bar = len(rec.got), threading.Barrier(6)

            def one():
                bar.wait()
                try:
                    tp.send(m.px.port, fx.payload([*hist, user("x", 50)], model="claude-opus-5-5"), session=sid)
                except Exception as e:
                    lost.append(repr(e))
            ths = [threading.Thread(target=one) for _ in range(6)]
            for th in ths:
                th.start()
            for th in ths:
                th.join()
            got += [b["messages"] for b in rec.got[n:]]
            alarms.append((tp.health(m.px.port).get("alarm") or {}).get("files"))
        m.stop()
        out[label] = dict(bodies=len(got), lost=len(lost), without=sum("BEACON two" not in json.dumps(b[0]) for b in got), silent=sum(map(silent, got)), alarms=[a for a in alarms if a])
    check("TWO: six requests at the same moment after each of ten restarts without a store: all sixty have the file, no alarm", out["now"] == dict(
        bodies=60, lost=0, without=0, silent=0, alarms=[]), out["now"])
    check(f"CONTROL (must FAIL it): the tree before ({str(joined_sha)[:7]}) sends some without the file and without a word", out["before"]["silent"] > 0, out["before"])

    before, sha = tp.history_tree_before(root, "before", "def _carry_do(", "proxy/server.py")
    plant(before)
    for name in ("Heads.about", "place"):
        fault(name)
        m = mind("ctl-" + name[-5:], before)
        t = Tally()
        streams(m, t)
        check(f"CONTROL (must FAIL it): the tree before ({str(sha)[:7]}) loses requests with a fault in {name}", t.lost > 0 and not carry_alarm(m)[0], (t.lost, carry_alarm(m)))
        m.stop()
    fault()
finally:
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
