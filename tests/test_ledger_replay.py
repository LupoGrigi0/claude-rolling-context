#!/usr/bin/env python3
"""Two curations unfinished at a crash: neither batch is archived twice (curation.py, REPLAY_BATCHES).

A curation archives its turns first and its index is durable only when a later request uses it. Killed in
between, the proxy archives the same turns again after the restart, unless the ledger shows that they are
there. It looked at the last entry alone. With two lanes the replayed batch is often not the last.

  RULE  in process. A replay: the batch of an EARLIER run, up to three others after it, that nothing durable names and that
        was not found before. A genuine repeat is written, in one run and after a restart: an archive does not decide what was
        worth saying twice (review of d52aab7). The archive must still have the lines. A ledger without runs: as it was
  REPEAT a real proxy: the same short exchange said and hidden three times. control: 4 entries back whatever the run
  KILL  a real proxy with the tags layer, a main loop and a subagent. SIGKILL when both have archived, or while the
        second is about to; then both conversations send again, in either order or at once. Each turn stands in the
        archive once, each index line points to its own page, the archive reconciles, and a page made private AFTER
        the crash has all its copies named by its mark
        control: the tree before the look back, from history

Run: python3 tests/test_ledger_replay.py      (stdlib only, POSIX: SIGKILL)
"""
import json
import os
import re
import shutil
import signal
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
import curation  # noqa: E402
from _tags_s3 import Checker, Mind, asst, honest, user, work  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-ledger-replay-")).resolve()
PROCS = []
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))    # interrupted: the `finally` below stops the proxies
rec = tp.Recorder(tokens_for_body=honest)
BLOCK = {"enabled": True, "kill_switch": str(root / "no-switch"), "capacity_margin_tokens": 1000}


def turns(name, n):
    return [{"role": "user", "content": f"{name}{i} words"} for i in range(n)]


def lines(p):
    return sum(len(f.read_text(encoding="utf-8").splitlines()) for f in p.archive_dir.glob("archive_*.jsonl"))


def ledger_of(p):
    return next(p.archive_dir.glob("*.batches"))


def fresh(name):
    return curation.FerryCurationProducer(root / name)


def restarted(p):
    """The next run of Ferry on the same data."""
    curation.RUN_ID += "+"
    curation._replays.clear()
    return curation.FerryCurationProducer(p.data_dir)


def rule():
    print("RULE: a replay after a crash")
    K = curation.REPLAY_BATCHES
    for between in range(K + 1):
        p = fresh(f"back-{between}")
        first = p._archive_turns(turns("a", 5))
        for k in range(between):
            p._archive_turns(turns(f"other{k}-", 3))
        n, p = lines(p), restarted(p)
        again = p._archive_turns(turns("a", 5))
        if between < K:
            check(f"{between} batch(es) after it: the replay gets the original lines, nothing is written", again == first and lines(p) == n, (first, again))
        else:
            check(f"{between} batches after it: written again", again != first and lines(p) == n + 5, (first, again))
    p = fresh("both")
    a, b = p._archive_turns(turns("a", 3)), p._archive_turns(turns("b", 2))
    p = restarted(p)
    check("two unfinished at the crash: both are found, in either order", (p._archive_turns(turns("b", 2)), p._archive_turns(turns("a", 3))) == (b, a) and lines(p) == 5)
    check("the same curation tried once more in this run finds it still", p._archive_turns(turns("a", 3)) == a and lines(p) == 5)

    print("RULE: what is said twice stands there twice")
    p = fresh("repeats")
    a = p._archive_turns(turns("status?", 2))
    check("at once, in one run: the same curation tried again, as ever", p._archive_turns(turns("status?", 2)) == a)
    for between in (1, 2, 3):
        for k in range(between):
            p._archive_turns(turns(f"x{between}{k}", 1))
        n = lines(p)
        again = p._archive_turns(turns("status?", 2))
        check(f"... with {between} other batch(es) between: written, with its own lines", again[1:3] == (n + 1, n + 2), again)
    p = fresh("once")
    p._archive_turns(turns("a", 2))
    p._archive_turns(turns("b", 1))
    p = restarted(p)
    p._archive_turns(turns("a", 2))
    p._archive_turns(turns("c", 1))
    n = lines(p)
    check("a replay found once is not found again: what comes then is a repeat", p._archive_turns(turns("a", 2))[1] == n + 1)
    for c, (what, name, text) in enumerate((("a stored prefix names its lines", "proxy-state.json", "- [user] status?0 words -> {f}#L1"),
                                            ("... in a collapsed range", "proxy-state.json", "- [older] 9 turns -> {f}#L1-L9"),
                                            ("a set names them", "tags.json", '{{"pointers": ["{f}#L2"]}}'))):
        for between in (0, 2):
            p = fresh(f"named-{c}-{between}")
            a = p._archive_turns(turns("status?", 2))
            for k in range(between):
                p._archive_turns(turns(f"o{k}", 1))
            (p.data_dir / name).write_text(text.format(f=a[0]), encoding="utf-8")
            n, p = lines(p), restarted(p)
            check(f"after a restart, {between} batch(es) after it, {what}: a genuine repeat, written", p._archive_turns(turns("status?", 2))[1] == n + 1)
    p = fresh("others-named")
    a = p._archive_turns(turns("a", 2))
    p._archive_turns(turns("b", 2))
    (p.data_dir / "proxy-state.json").write_text(f"-> {a[0]}#L3 -> {a[0]}#L4 -> {a[0]}#L12 -> archive_20200101.jsonl#L1", encoding="utf-8")
    p = restarted(p)
    check("only other lines are named: a replay", p._archive_turns(turns("a", 2)) == a)
    p = fresh("unreadable-state")
    p._archive_turns(turns("a", 2))
    (p.data_dir / "proxy-state.json").write_bytes(b"\xff\xfe")
    p = restarted(p)
    check("the state cannot be read: in doubt, written", p._archive_turns(turns("a", 2))[1] == 3)

    print("RULE: the ledger and the archive")
    other = '{"role": "user", "content": "z"}'
    for c, (what, spoil) in enumerate((("the archive was cut", lambda ls: ls[:1]), ("another file stands in its place", lambda ls: [other] * len(ls)), ("the archive is gone", None))):
        for later in (False, True):
            p = fresh(f"cut-{c}-{later}")
            path = p.archive_dir / p._archive_turns(turns("a", 3))[0]
            if spoil:
                path.write_text("".join(x + "\n" for x in spoil(path.read_text(encoding="utf-8").splitlines())), encoding="utf-8")
            else:
                path.unlink()
            n = lines(p)
            p = restarted(p) if later else p
            got = p._archive_turns(turns("a", 3))
            have = path.read_text(encoding="utf-8").splitlines()[got[1] - 1:got[2]]
            check(f"{what}, the ledger is whole ({'after a restart' if later else 'the same run'}): the turns are written, and the pointer finds them",
                  lines(p) == n + 3 and [json.loads(x)["content"] for x in have] == [t["content"] for t in turns("a", 3)], got)
    p = fresh("old-ledger")
    b = [p._archive_turns(turns(x, 2)) for x in "ab"][1]
    led = ledger_of(p)
    entries = [json.loads(x) for x in led.read_text(encoding="utf-8").splitlines()]
    check("an entry names its run", all(e["run"] == curation.RUN_ID for e in entries))
    led.write_text("".join(json.dumps({k: v for k, v in e.items() if k != "run"}) + "\n" for e in entries), encoding="utf-8")
    p = restarted(p)
    check("an older Ferry's ledger, without it: the last entry is found, no other, as then", p._archive_turns(turns("b", 2)) == b and p._archive_turns(turns("a", 2))[1] == 5)
    p = fresh("bad-earlier")
    first = p._archive_turns(turns("a", 2))
    with open(ledger_of(p), "a", encoding="utf-8") as f:
        f.write("{not json\n7\n")
    p._archive_turns(turns("b", 2))
    p = restarted(p)
    check("earlier entries that are none are passed over", p._archive_turns(turns("a", 2)) == first)
    p = fresh("bad-last")
    p._archive_turns(turns("a", 2))
    n = lines(p)
    with open(ledger_of(p), "a", encoding="utf-8") as f:
        f.write("{not json\n")
    p = restarted(p)
    p._archive_turns(turns("a", 2))
    check("the last one cannot be parsed: nothing is concluded, the turns are written", lines(p) == n + 2)
    p = fresh("torn")
    first = p._archive_turns(turns("a", 4))
    p._archive_turns(turns("b", 3))
    path = p.archive_dir / first[0]
    with open(path, "a", encoding="utf-8") as f:
        f.write('{"role": "user", "content": "cut o')
    p = restarted(p)
    got = p._archive_turns(turns("c", 2))
    check("a torn tail is still repaired by the last entry: the next batch stands right behind it", got[1:3] == (8, 9)
          and all(json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()), got)

    print("RULE: private")
    p = fresh("private-later")
    a = p._archive_turns(turns("a", 2))
    p = restarted(p)
    got = p._archive_turns(turns("a", 2), private=[True, False])
    flags = [json.loads(x).get("private") for x in (p.archive_dir / a[0]).read_text(encoding="utf-8").splitlines()]
    check("known limit (RUNBOOK): made private between the crash and the replay, the turns are found and the first record keeps no mark", got == a and flags == [None, None], (got, flags))


class Two:
    """One proxy; a main loop and a subagent of it, each over the trigger with one request."""

    def __init__(self, name, tree):
        self.m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=20000, target=12000, env={
            "FERRY_TEST_HOOKS": "1", "FERRY_TEST_SLOW_CURATION": "2", "FERRY_TEST_SLOW_ARCHIVE": "2" if "about" in name else ""})
        self.log = root / name / "debug.log"
        self.hist = {"main": work(2, "main-a", chars=900) + [user("SECRETPAGE what I told no one"), asst("SECRETPAGE kept")]
                     + work(50, "main-b", chars=1800) + [user("go")],
                     "helper": work(52, "helper-a", chars=1800) + [user("go")]}

    def said(self, what):
        return self.log.read_text(encoding="utf-8", errors="replace").count(what) if self.log.exists() else 0

    def send(self, who):
        tp.send(self.m.px.port, fx.payload(self.hist[who]), session="sess-two",
                extra_headers={"x-claude-code-agent-id": "agent-1"} if who == "helper" else None)

    def curate(self, *who):
        """Each sends what it has and is curated. More than one: at the same moment."""
        n = self.said("[BG] Compression ready")
        ts = [threading.Thread(target=self.send, args=(w,)) for w in who]
        [t.start() for t in ts]
        [t.join() for t in ts]
        return tp.wait_until(lambda: self.said("[BG] Compression ready") >= n + len(who), timeout=60)

    def batches(self):
        return [json.loads(x) for f in sorted((self.m.data / "archive").glob("*.batches")) for x in f.read_text(encoding="utf-8").splitlines()]

    def kill(self):
        self.m.px.proc.send_signal(signal.SIGKILL)
        self.m.px.proc.wait(timeout=10)


def text_of(content):
    return content if isinstance(content, str) else "".join(b.get("text", "") for b in content if isinstance(b, dict))


def story(name, tree, order):
    """-> what stands in the archive after a crash with two curations unfinished, and after both were made again."""
    t, o = Two(name, tree), {}
    # Both are at work before either is done: any later request would promote a finished one and save it.
    # The main loop's by a clear distance first, so that its batch is not the last one in the ledger.
    t.send("main")
    o["setup"] = [tp.wait_until(lambda: t.said("[BG] Starting compression") == 1, timeout=30)]
    time.sleep(0.5)
    t.send("helper")
    if "about" in name:                                   # killed while the second one waits for the archive
        o["setup"].append(tp.wait_until(lambda: len(t.batches()) == 1, timeout=30))
    else:
        o["setup"].append(tp.wait_until(lambda: t.said("[BG] Compression ready") == 2, timeout=30))
    o["setup"] += [t.said("[BG] Starting compression") == 2, "main-a" in (t.m.archive_lines() or [""])[0]]
    t.kill()
    o["at the crash"] = (len(t.batches()), (t.m.data / "proxy-state.json").exists())
    t.m.restart(env={"FERRY_TEST_SLOW_ARCHIVE": "", "FERRY_TEST_SLOW_CURATION": ""})
    o["again"] = [t.curate(*who) for who in order]
    o["batches"] = len(t.batches())
    lines = [json.loads(x) for x in t.m.archive_lines()]
    texts = [text_of(r["content"]) for r in lines]
    o["twice"] = len(texts) - len(set(texts))
    o["wrong"], o["index"] = [], {}
    for who in ("main", "helper"):
        t.hist[who] += [asst("ok"), user(f"{who} goes on")]
        t.send(who)
        first = text_of(rec.last["messages"][0]["content"])
        found = re.findall(r"^- \[(\w+)\] (.*?) → archive_\d+\.jsonl#L(\d+)$", first, re.M)
        o["index"][who] = len(found)
        for role, gist, at in found:
            r = lines[int(at) - 1]
            if r["role"] != role or not " ".join(text_of(r["content"]).split()).startswith(gist.strip()):
                o["wrong"].append((who, at, gist[:40]))
    op = t.m.queue("add", "private", "--grep", "SECRETPAGE")[0]
    t.hist["main"] += [asst("ok"), user("and on")]
    t.send("main")
    o["op"] = tp.wait_until(lambda: t.m.status(op)[0] == 0, timeout=10)
    marks = {p.split("#L")[1] for b in t.m.side().get("bindings", {}).values() if b.get("private") for p in b.get("pointers") or []}
    copies = {str(i + 1) for i, x in enumerate(texts) if "SECRETPAGE" in x}
    o["secret"] = (len(copies), sorted(copies - marks))
    o["reconciles"] = t.m.reconcile()[0]
    t.m.stop()
    return o


def twice(name, tree):
    """"status?" / "all well", said and hidden, twice, with something else hidden between; the same once more after a restart.
    -> how often it stands in the archive, and the pointers of all that was hidden."""
    m, o = Mind(root, name, dict(BLOCK, set_op_max_per_window=50), rec, PROCS, tree=tree, trigger=200000, target=60000), {}
    say = [user("status?"), asst("all well STATUSPAGE")]
    m.hist = work(3, "a")

    def hide(group, tag):
        a = len(m.hist) + 1
        m.hist += group + work(3, tag) + [user(f"go {tag}")]
        m.send()
        op = m.queue("yeet", "--ord", f"{a}-{a + len(group) - 1}")[0]
        m.hist += [asst("k"), user(f"on {tag}")]
        m.send()
        m.hist += [asst("k")]
        return m.status(op)[0]
    o["ops"] = [hide(say, "b"), hide([user("OTHER"), asst("other")], "c"), hide(say, "d")]
    o["in one run"] = m.archive_hits("STATUSPAGE")
    m.restart()
    o["ops"] += [hide([user("THIRD"), asst("third")], "e"), hide(say, "f")]
    o["after a restart"] = m.archive_hits("STATUSPAGE")
    o["pointers"] = sorted(p for st in (m.side().get("sets") or {}).values() for g in st["groups"].values() for p in g["pointers"])
    o["reconciles"] = m.reconcile()[0]
    m.stop()
    return o


ORDERS = {"the main loop first": (("main",), ("helper",)), "the subagent first": (("helper",), ("main",)), "both at once": (("main", "helper"),)}
try:
    rule()
    print("REPEAT")
    o = twice("twice", REPO)
    check("a short exchange said and hidden three times, others between, a restart before the last: three times in the archive, each hidden page "
          "with a pointer of its own", o["ops"] == [0] * 5 and (o["in one run"], o["after a restart"]) == (2, 3) and len(set(o["pointers"])) == 10 and o["reconciles"] == 0, o)
    wide, sha = tp.history_tree_before(root, "wide", "def _replay_of(", "proxy/curation.py")
    oc = twice("twice-wide", wide)
    check(f"CONTROL (must FAIL it): {str(sha)[:10]}, which looked 4 entries back whatever the run, has it {oc['after a restart']} time(s)",
          oc["ops"] == [0] * 5 and oc["after a restart"] < 3, oc)
    print("KILL")
    before, sha = tp.history_tree_before(root, "before", "REPLAY_BATCHES = ", "proxy/curation.py")
    check(f"the control tree is the parent of the first look back, from history ({str(sha)[:10]})", before is not None, sha)
    for k, (what, order) in enumerate(ORDERS.items()):
        o = story(f"both-{k}", REPO, order)
        check(f"both had archived, killed; {what}: setup, two batches and no state on disk at the crash, both curated again",
              all(o["setup"]) and o["at the crash"] == (2, False) and all(o["again"]) and o["op"] and min(o["index"].values()) > 5, o)
        check("... each turn stands in the archive once; every index line points to its own page; the archive reconciles",
              o["batches"] == 2 and o["twice"] == 0 and not o["wrong"] and o["reconciles"] == 0, o)
        check("... a page made private now: its mark names every copy of it", o["secret"] == (2, []), o["secret"])
    o = story("about-to", REPO, ORDERS["the subagent first"])
    check("killed while the second was about to write: one batch then, two after both were made again, nothing twice", all(o["setup"])
          and o["at the crash"] == (1, False) and all(o["again"]) and o["batches"] == 2 and o["twice"] == 0 and not o["wrong"]
          and o["reconciles"] == 0 and o["secret"] == (2, []), o)
    o = story("both-old", before, ORDERS["the main loop first"])
    check("CONTROL (must FAIL it): before, turns stood there twice, and a copy of the private page had no mark", all(o["setup"]) and all(o["again"])
          and o["twice"] > 5 and o["batches"] > 2 and o["secret"][0] == 4 and len(o["secret"][1]) == 2, o)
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
