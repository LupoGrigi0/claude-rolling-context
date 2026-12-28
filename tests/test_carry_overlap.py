#!/usr/bin/env python3
"""The carry of instruction files, two curations at the same time and pages made private in the middle: all at once (2025-12-26).

test_curation_results.py has overlapping curations and privacy, test_carry_claude_md.py the carry. Here a REAL proxy with the carry on has
two conversations, each with a CLAUDE.md, a transcript and a page of its own that nobody is to read. B's request is refused (400) and its
emergency curation (F13) runs while A's ordinary one is between its own work and the reading of its results. In that window a page
of A and a page of B are made private.
  other's   B's curation is done within A's window
  first     A's is done while B's has only begun
Then, for each conversation, on every curated body: its own file at the head, once, and nothing of the other's; no word of a private page,
on the wire, in the store of either layer or in the log; the turn has its two lines without words. No alarm of the carry. The same after a restart, with
message 0 byte for byte as before.
Control: c113981, from history, where a curation read the other one's results.

(A tree with pauses planted, and the lane open: with_pauses.) Synthetic text. Private temp root, removed unless a check failed. Hark.
"""
import json
import secrets
import shutil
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
from _carry import Project, Transcript, asst, block, said  # noqa: E402
from _tags_s3 import Checker, Mind  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-carry-overlap-")).resolve()
PROCS, FLAG = [], {"over": False}
TRIG, TARG = 12000, 8000
rec = tp.Recorder(tokens_for_body=lambda ms: max(TRIG + 500, len(json.dumps(ms)) // 4) if FLAG["over"] else 1000)
BLOCK = {"enabled": True, "kill_switch": str(root / "no-switch"), "capacity_margin_tokens": 1000, "set_op_max_per_window": 50}
TOO_LONG = (400, b'{"type":"error","error":{"type":"invalid_request_error","message":"prompt is too long: 250000 tokens > 200000 maximum"}}')
PAUSE = ("import time as _t, json as _j, os as _o\n"
         "{i}_h = _o.environ['FERRY_DATA'] + '/HOLD-{place}-' + ('A' if 'CONVA' in _j.dumps(messages) else 'B')\n"
         "{i}if _o.path.exists(_h):\n"
         "{i}    open(_h.replace('HOLD', 'IN'), 'w').close()\n"
         "{i}    _w = _t.monotonic()\n"
         "{i}    while _o.path.exists(_h) and _t.monotonic() - _w < 90:\n"
         "{i}        _t.sleep(0.01)\n")
PLACES = (("proxy/server.py", '    log.info(f"[BG] Starting compression of {len(messages)} messages...")\n', "before", 4),
          ("proxy/server.py", "        if compressed is None:\n            # Nothing worth compressing", "after", 8),
          ("proxy/curation.py", "        evicted = messages[start_idx:keep_from_idx]\n        if not evicted:\n            return existing_payload", "inside", 8))


def with_pauses(tree):
    for rel, needle, place, ind in PLACES:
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
    c = wire[0]["content"]
    c = c if isinstance(c, str) else "\n".join(b.get("text", "") for b in c)
    return [ln for ln in c.split("\n") if ln.startswith("- [") and "→ archive_" in ln]


class Conversation:
    def __init__(self, m, who):
        self.m, self.who, self.word = m, who, "BEACON" + secrets.token_hex(6)
        proj = Project(root / m.name / f"work-{who}")
        f = proj.write("CLAUDE.md", f"FILE-{who} keep the ledger honest\n" + f"rule of {who}\n" * 20)
        self.t = Transcript(root / m.name / "home" / ".claude", cwd=str(proj.dir)).start().record(f)
        self.hist = [said(proj.env(), block(f), words=f"CONV{who} start"), asst(), *text(f"CONV{who}-a", 3), fx.user(f"{self.word} what I told no one PRIV{who}"),
                     fx.assistant(f"{self.word} kept"), *text(f"CONV{who}-b", 18), fx.user("go")]
        self.bodies = []

    def send(self, over=False):
        """-> the last body that went out for it."""
        n, FLAG["over"] = len(rec.got), over
        try:
            tp.send(self.m.px.port, fx.payload(self.hist), session=self.t.sid)
        except urllib.error.HTTPError:
            pass
        finally:
            FLAG["over"] = False
        mine = [g["messages"] for g in rec.got[n:] if "count_tokens" not in g["path"] and f"CONV{self.who}" in json.dumps(g["messages"])]
        self.bodies.append(mine[-1])
        return mine[-1]

    def more(self, tag, n=0):
        self.hist = [*self.hist, fx.assistant("k"), *text(f"CONV{self.who}-{tag}", n), fx.user(f"next CONV{self.who}-{tag}")]
        return self

    def seen(self, body):
        """-> what is right or wrong with a body of this conversation."""
        other = "B" if self.who == "A" else "A"
        t, head = json.dumps(body), json.dumps(body[0])
        return dict(curated=bool(index_of(body)), file=head.count(f"FILE-{self.who}") == t.count(f"FILE-{self.who}") == 1, others=f"FILE-{other}" in t or f"CONV{other}" in t,
                    words=t.count(self.word), private_line=sum(ln.startswith("- [private, ") for ln in index_of(body)))


GOOD = dict(curated=True, file=True, others=False, words=0, private_line=2)                 # (the turn is two pages: what was said and the answer)


def overlap(name, tree, how):
    m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=TRIG, target=TARG, env={"FERRY_CARRY_INSTRUCTIONS": "1"})
    a, b, o = Conversation(m, "A"), Conversation(m, "B"), {}
    log = root / name / "debug.log"
    ready = lambda: log.read_text(encoding="utf-8", errors="replace").count("Compression ready")
    hold = lambda place, who: (m.data / f"HOLD-{place}-{who}").write_text("", encoding="utf-8")
    go = lambda place, who: (m.data / f"HOLD-{place}-{who}").unlink()
    reached = lambda place, who: tp.wait_until(lambda: (m.data / f"IN-{place}-{who}").exists(), timeout=30)
    a.send()
    hold("before", "B")
    rec.statuses[:] = [TOO_LONG]
    retry, hist = {}, b.hist

    def refused():
        retry["body"] = b.send()
    tb = threading.Thread(target=refused)
    tb.start()
    o["setup"] = [reached("before", "B")]                  # B's emergency curation has begun
    rec.statuses[:] = []
    hold("after", "A")
    n = ready()
    a.send(over=True)                                      # A's ordinary one, on its own trigger
    o["setup"].append(reached("after", "A"))
    ops = []
    for c in (a, b):                                       # the window: a page of each is private from here on
        ops.append(m.queue(*tp.typed_in(m.tree, c.t.sid, ("add", "private", "--grep", f"PRIV{c.who}"))[0])[0])
        c.more("w").send()
    o["ops"] = [m.status(x)[0] for x in ops]
    if how == "first":
        hold("inside", "B")
    go("before", "B")
    if how == "first":
        o["setup"].append(reached("inside", "B"))
        go("after", "A")
        o["setup"].append(tp.wait_until(lambda: ready() > n, timeout=30))
        go("inside", "B")
        tb.join(60)
    else:
        tb.join(60)
        go("after", "A")
        o["setup"].append(tp.wait_until(lambda: ready() > n + 1, timeout=30))
    o["the refused request, sent again"] = b.seen(retry["body"])
    time.sleep(0.3)
    for c in (a, b):
        o[c.who] = c.seen(c.more("x").send())
    before = {c.who: c.bodies[-1][0] for c in (a, b)}
    time.sleep(1.8)                                        # (Ferry looks twice, 1.5 s apart)
    o["alarm"] = (tp.health(m.px.port).get("alarm") or {}).get("kind")
    m.restart()
    for c in (a, b):
        w = c.more("y").send()
        o[f"{c.who} after a restart"] = dict(c.seen(w), same=w[0] == before[c.who])
    for c in (a, b):                                       # and one more ordinary curation of each
        n = ready()
        c.more("z", 16).send(over=True)
        tp.wait_until(lambda: ready() > n, timeout=30)
        o[f"{c.who} curated again"] = c.seen(c.more("zz").send())
    time.sleep(1.8)
    o["alarm later"] = (tp.health(m.px.port).get("alarm") or {}).get("kind")
    m.stop()
    names = ("proxy-state.json", "carry-heads.json", "tags.json", "tags.view.json", "tags.receipts.jsonl", "tags.pins.json", "metrics.csv")
    files = [p for p in (m.data / x for x in names) if p.exists()] + [log]
    o["written"] = sorted({p.name for p in files for c in (a, b) if c.word in p.read_text(encoding="utf-8", errors="replace")})
    o["text of a file in the store"] = any("keep the ledger honest" in p.read_text(encoding="utf-8", errors="replace") for p in files)
    o["errors"] = [ln[24:200] for ln in log.read_text(encoding="utf-8", errors="replace").splitlines() if "Compression failed" in ln or "after-curation failed" in ln or "[CARRY]" in ln and "ERROR" in ln]
    _ = hist
    return o


try:
    now, _p = tp.plant_tree(root, "now")
    with_pauses(now)
    before, sha, _i = tp.history_tree(root, "before", "class CurationResults", "proxy/curation.py")
    with_pauses(before)
    for how, what in (("other's", "B's emergency curation done within A's ordinary one"), ("first", "A's ordinary curation done while B's emergency one is at work")):
        o = overlap(f"now-{how[:5]}", now, how)
        check(f"{what}: both ran at the same time, both pages were made private in the middle", all(o["setup"]) and len(o["setup"]) >= 3 and o["ops"] == [0, 0], (o["setup"], o["ops"]))
        for part in ("the refused request, sent again", "A", "B", "A curated again", "B curated again"):
            check(f"...{part}: its own file at the head, once; nothing of the other conversation; no word of the private page, two lines without words", o[part] == GOOD, o[part])
        for c in "AB":
            check(f"...{c} after a restart: the same, message 0 byte for byte", o[f"{c} after a restart"] == dict(GOOD, same=True), o[f"{c} after a restart"])
        check("...no private word in a store, a list or the log, no file's text in the stores, no alarm, no error", o["written"] == [] and not o["text of a file in the store"] and o["alarm"] is None
              and o["alarm later"] is None and o["errors"] == [], {k: o[k] for k in ("written", "text of a file in the store", "alarm", "alarm later", "errors")})
        c = overlap(f"ctl-{how[:5]}", before, how)
        check(f"CONTROL (must FAIL it): the tree before ({str(sha)[:7]}) leaves private words in A's index and in proxy-state.json", c["A"]["words"] > 0 and "proxy-state.json" in c["written"],
              (c["setup"], c["A"], c["written"]))
finally:
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
