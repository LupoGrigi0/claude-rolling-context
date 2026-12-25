#!/usr/bin/env python3
"""A change between claude-opus-5-5 and claude-opus-5-6 must not lose the stored prefix.

THE INCIDENT (2026-12-24). Between these two Claude Code strips the previous model's
thinking blocks from the whole history. Ferry's message hash covered them, so
every assistant hash changed, no stored chain matched, and the full raw history went out:
60k injected, then 173k raw on the first request after the change (and, on a long session,
past the window: 1,097,681 tokens).

MEASURED with real Claude Code 2.1.353 against a stub (`--model` on a resume, and
`--fallback-model` after 529 / 404, which changes model inside one process):
  * claude-opus-5-5 <-> claude-opus-5-6 drops `thinking` and `redacted_thinking` blocks and
    nothing else: same message count, same order, no message dropped or merged, content stays
    a list. ONLY this pair: to sonnet-5 a system message is reworded, to haiku-4-5, sonnet-4-6
    and opus-4-6 system messages are folded away and messages[0] is split differently. No
    stored prefix is expected to survive those, and nothing here claims it (docs/RUNBOOK.md);
  * back on the first model the same thinking blocks are sent again (and the second
    model's are dropped);
  * a reply that held only thinking is never sent, before or after: Claude Code leaves it
    out and merges its neighbours whatever the model. So no alignment is needed here.
strip() below is that measurement.

Every claim is made on a real proxy process and read from what the stub upstream received.
CONTROLS run the same story on the tree from HISTORY just before the fix.

Run: python3 tests/test_match_model_switch.py      (stdlib only)
"""
import hashlib
import importlib.util
import json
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
from _tags_s3 import Mind, Checker, payload, pairs_ok, contains, summary_of, find_run  # noqa: E402
import pagekey  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-model-switch-"))
os.environ.setdefault("ROLLING_CONTEXT_HOME", str(root / "rch"))
os.environ.setdefault("ROLLING_CONTEXT_LOG", str(root / "debug.log"))
PROCS = []
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))   # interrupted: the `finally` below stops the proxies
A, B = "claude-opus-5-5", "claude-opus-5-6"
TRIG, TARG = 10000, 6000
FLAG = {"over": 0, "quiet": False}         # over: report at least this many tokens; quiet: report few (no curation)
rec = tp.Recorder(tokens_for_body=lambda ms: 100 if FLAG["quiet"] else max(FLAG["over"], len(json.dumps(ms)) // 4))


# ---- histories ----------------------------------------------------------------------------
def th(n, kind="thinking"):
    if kind == "redacted":
        return {"type": "redacted_thinking", "data": f"cmVkYWN0ZWQ{n}"}
    return {"type": "thinking", "thinking": "" if n % 2 else f"weighing {n}", "signature": f"c2lnbmF0dXJl{n}" * 6}


def user(t):
    return {"role": "user", "content": t}


def asst(*blocks):
    return {"role": "assistant", "content": list(blocks)}


def text(t):
    return {"type": "text", "text": t}


def turns(n, tag, think=True, tools=True):
    """n closed groups: plain ones, and every third a tool loop. Shapes seen in the measurement."""
    out = []
    for i in range(n):
        s = int(hashlib.sha256(f"{tag}{i}".encode()).hexdigest()[:6], 16)
        t = (lambda k=0: [th(s + k, "redacted" if i % 5 == 4 else "thinking")] if think else [])
        out.append(user(f"{tag}-{i} " + "lorem ipsum " * 40))
        if tools and i % 3 == 2:
            tid = f"toolu_{tag}_{i}"
            out += [asst(*t(), text("looking"), *t(1), {"type": "tool_use", "id": tid, "name": "Bash",
                                                        "input": {"command": f"echo {tag}{i}"}}),
                    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": f"{tag}{i}"}]}]
        out.append(asst(*t(2), text(f"ok {tag}-{i}")))
    return out


def strip(hist):
    """What Claude Code sends after opus-5-5 <-> opus-5-6 (measured): the same messages, no thinking."""
    return [dict(m, content=[b for b in m["content"] if b.get("type") not in pagekey.THINKING_TYPES])
            if isinstance(m.get("content"), list) else m for m in hist]


class Rig(Mind):
    """Mind, with the model as an argument, and the request row that came out."""
    def __init__(self, name, tree=REPO, block=None, trigger=TRIG, target=TARG, env=None):
        super().__init__(root, name, block, rec, PROCS, tree=tree, trigger=trigger, target=target, env=env)

    def ask(self, hist, model=A, over=False):
        """-> (the wire the stub received, injected?)."""
        n = len(self.rows("request"))
        FLAG["over"] = self.trigger + 500 if over else 0
        tp.send(self.px.port, dict(payload(hist), model=model), session="sess-switch")
        FLAG["over"] = 0
        tp.wait_until(lambda: len(self.rows("request")) > n)
        return rec.last["messages"], "injected" in tp.marks(self.rows("request")[-1])

    def curate(self, hist, model=A):
        n = self.landed()
        out = self.ask(hist, model, over=True)
        ok = tp.wait_until(lambda: self.landed() > n, timeout=60)
        return out + (ok,)

    def landed(self):
        log = self.root / self.name / "debug.log"
        return log.read_text(encoding="utf-8").count("[BG] Compression ready") if log.exists() else 0

    def move_to(self, tree):
        """The same data dir under another Ferry."""
        self.tree = Path(tree)
        self.restart()

    def state(self):
        p = self.data / "proxy-state.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []

    def log_text(self):
        return (self.root / self.name / "debug.log").read_text(encoding="utf-8")


def tail_exact(wire, hist, n):
    """The wire is a prefix pair, then EXACTLY the raw messages after the n matched ones."""
    return bool(summary_of(wire)) and wire[2:] == hist[n:] and pairs_ok(wire)


def more(hist, n):
    return hist[:-1] + [user(hist[-1]["content"]), asst(th(9000 + n), text(f"answer {n}")), user(f"next {n}")]


try:
    old, sha = tp.history_tree_before(root, "old", "_legacy_hashes", "proxy/server.py")
    check(f"the control tree is the parent of the fix, from history ({sha[:10]})", old is not None, sha)

    # =============================================================================================
    print("\n1. the switch: injected prefix + exactly the raw tail; and back")
    # =============================================================================================
    H1 = turns(30, "t") + [user("event")]
    seen = {}
    for name, tree in (("old", old), ("new", REPO)):
        m = Rig(f"switch-{name}", tree)
        _w, _i, ran = m.curate(H1)
        h2 = more(H1, 1)
        same = m.ask(h2, A)
        n = len(m.state()[0]["original_hashes"]) if m.state() else 0
        h3 = more(h2, 2)
        switched = m.ask(strip(h3), B)
        h4 = more(h3, 3)
        back = m.ask(h4, A)
        seen[name] = dict(ran=ran, same=same, n=n, switched=switched, back=back, h2=h2, h3=h3, h4=h4, m=m)
        m.stop()
    n_, o_ = seen["new"], seen["old"]
    check("same model: injected, on both trees", n_["same"][1] and o_["same"][1] and n_["ran"] and o_["ran"])
    check(f"after the switch the prefix is injected (chain of {n_['n']} messages, with thinking and tool loops)",
          n_["switched"][1] and n_["n"] > 6, n_["n"])
    check("... and the tail is exactly the raw messages after the matched ones",
          tail_exact(n_["switched"][0], strip(n_["h3"]), n_["n"]))
    check("... the same prefix as before the switch", n_["switched"][0][:2] == n_["same"][0][:2])
    check("back on the first model (thinking sent again) it is injected, tail exact",
          n_["back"][1] and tail_exact(n_["back"][0], n_["h4"], n_["n"]))
    check("CONTROL (old tree): the first request after the switch is the full raw history",
          not o_["switched"][1] and o_["switched"][0] == strip(o_["h3"]), len(o_["switched"][0]))
    check("... and back on the first model it matches again (the way out docs/RUNBOOK.md gives a stuck mind)",
          o_["back"][1] and tail_exact(o_["back"][0], o_["h4"], o_["n"]))

    # The switch on the VERY NEXT request after a curation: nothing has matched its chain yet, so what
    # the promotion stored is all there is.
    m = Rig("next-request")
    ran = m.curate(H1)[2]
    w, inj = m.ask(strip(more(H1, 1)), B)
    st = m.state()[0]
    check("curated on A, the very next request on B: injected, tail exact",
          ran and inj and tail_exact(w, strip(more(H1, 1)), len(st["original_hashes"])))
    check("... an entry is stored with both hash lists and its lineage", st["original_hashes"] != st.get("match_hashes")
          and st.get("match_hashes") == pagekey.hash_messages(H1)[:len(st["original_hashes"])]
          and (st.get("lineage") or "").startswith(f"{len(st['original_hashes'])}:"), st.get("lineage"))
    seam = [subprocess.run([sys.executable, str(REPO / "tools" / "reconcile-archive.py"), "--seam", "--data",
                            str(m.data.parent)], capture_output=True, text=True, timeout=60)]
    arch = sorted((m.data / "archive").glob("archive_*.jsonl"))[0]
    arch_lines = arch.read_text(encoding="utf-8").splitlines(keepends=True)
    hole = next(i for i, ln in enumerate(arch_lines) if '"thinking"' in ln)
    m.stop()
    arch.write_text("".join(arch_lines[:hole] + arch_lines[hole + 1:]), encoding="utf-8")
    seam.append(subprocess.run(seam[0].args, capture_output=True, text=True, timeout=60))
    check("reconcile-archive --seam finds every evicted message with thinking in the archive",
          seam[0].returncode == 0 and "SEAM: 0 of 1 " in seam[0].stdout, (seam[0].stdout[-500:], seam[0].stderr[-300:]))
    check("CONTROL: ... and says so when one is gone", seam[1].returncode == 1 and "SEAM: 1 of 1 " in seam[1].stdout,
          seam[1].stdout[-500:])

    # =============================================================================================
    print("\n2. no thinking in the history: nothing changes, byte for byte")
    # =============================================================================================
    P1 = turns(30, "p", think=False) + [user("event")]
    p2 = P1 + [asst(text("a1")), user("next 1")]
    p3 = p2 + [asst(text("a2")), user("next 2")]
    bodies, states = {}, {}
    for name, tree in (("old", old), ("new", REPO)):
        m = Rig(f"plain-{name}", tree)
        k = len(rec.got)
        _w, _i, ran = m.curate(P1)
        inj = [m.ask(p2)[1], m.ask(p3, B)[1]]
        check(f"setup ({name} tree): curated, then injected on both models", ran and inj == [True, True], (ran, inj))
        # Ferry prints its own checkout's path (bin/ferry-fetch) into the prefix: the one difference allowed.
        bodies[name] = [g["raw"].replace(str(tree).encode(), b"<checkout>") for g in rec.got[k:]]
        states[name] = m.state()
        m.stop()
    check("three requests (a curation, two injections, one on another model): identical bodies on both trees",
          bodies["old"] == bodies["new"] and len(bodies["new"]) == 3,
          [next((x[max(0, i - 60):i + 60], y[max(0, i - 60):i + 60]) for i in range(len(x)) if x[i:i + 1] != y[i:i + 1])
           for x, y in zip(bodies["old"], bodies["new"]) if x != y])
    check("the stored chain is the same list on both trees, and here both hash lists are equal",
          states["old"][0]["original_hashes"] == states["new"][0]["original_hashes"] == states["new"][0]["match_hashes"])

    # =============================================================================================
    print("\n3. the upgrade: a proxy-state.json the OLD code wrote")
    # =============================================================================================
    def by_old(name):
        """A state file, an archive and a history made by the old tree. -> (rig stopped, history, chain length)."""
        m = Rig(name, old)
        m.curate(H1)
        h = more(H1, 1)
        w, inj = m.ask(h)
        st = m.state()
        assert inj and st and "match_hashes" not in st[0], "the old tree did not write what this section needs"
        return m, h, len(st[0]["original_hashes"])

    m, h, n = by_old("up-same")
    before = m.state()[0]["original_hashes"]
    m.move_to(REPO)
    w, inj = m.ask(more(h, 2))
    check("upgraded, same model, same history: injected, tail exact (no wall)",
          inj and tail_exact(w, more(h, 2), n))
    st = m.state()[0]
    check("the stored chain now has thinking-free hashes too; the old ones are kept as they were",
          st["original_hashes"] == before and st.get("match_hashes") == pagekey.hash_messages(h[:n])
          and st["match_hashes"] != before)
    w, inj = m.ask(strip(more(h, 2)), B)
    check("then the switch: injected", inj and tail_exact(w, strip(more(h, 2)), n))
    check("/health says which keys this proxy makes (docs/RUNBOOK.md reads it)",
          tp.health(m.px.port).get("page_key_version") == pagekey.PAGE_KEY_VERSION)
    m.move_to(old)
    w, inj = m.ask(more(h, 2))
    check("ROLLBACK: the old tree still matches the state the new one wrote", inj and tail_exact(w, more(h, 2), n))
    m.stop()

    m, h, n = by_old("up-and-switch")
    m.move_to(REPO)
    check("a started proxy has saved the conversion once it serves, before any request",
          tp.wait_until(lambda: m.state()[0].get("match_hashes") == pagekey.hash_messages(h[:n]), timeout=5),
          str(m.state()[0].get("match_hashes"))[:200])
    w, inj = m.ask(strip(more(h, 2)), B)
    check("upgrade AND switch at once: injected (the chain was re-hashed at load from the archived originals)",
          inj and tail_exact(w, strip(more(h, 2)), n), m.log_text()[-600:])
    m.stop()

    m, h, n = by_old("up-no-archive")
    m.px.stop()
    shutil.rmtree(m.data / "archive")
    (m.data / "archive").mkdir()
    keep = root / "up-no-archive-state.json"
    shutil.copy(m.data / "proxy-state.json", keep)
    m.move_to(REPO)
    w1, inj1 = m.ask(more(h, 2))
    w2, inj2 = m.ask(strip(more(h, 3)), B)
    check("no archive: the chain still matches by its legacy hashes", inj1 and tail_exact(w1, more(h, 2), n))
    check("... and that one match converted it: the switch after it is injected", inj2 and tail_exact(w2, strip(more(h, 3)), n))
    m.px.stop()
    shutil.copy(keep, m.data / "proxy-state.json")
    m.move_to(REPO)
    w3, inj3 = m.ask(strip(more(h, 2)), B)
    check("NOT COVERED, stated: no archive AND a switch before the first match -> raw (nothing proves the chain)",
          not inj3 and w3 == strip(more(h, 2)))
    m.stop()

    # =============================================================================================
    print("\n4. two stored chains: a stale, shorter prefix must not stand in for the long one")
    # =============================================================================================
    # The incident's refused request was logged `injected` at 1,097,681 tokens. Chain 1 covers early
    # turns that carried no thinking, chain 2 everything after them.
    E = turns(24, "e", think=False) + [user("event e")]
    inc = {}
    for name, tree in (("old", old), ("new", REPO)):
        m = Rig(f"two-{name}", tree)
        r1 = m.curate(E)
        g = E + [asst(text("a"))] + turns(60, "f")[:-1] + [asst(th(1), text("z")), user("event f")]
        r2 = m.curate(g)                          # goes out injected with chain 1; its tail is curated
        g2 = more(g, 5)
        w2, i2 = m.ask(g2)
        w3, i3 = m.ask(strip(g2), B)
        inc[name] = dict(chains=[len(e["original_hashes"]) for e in m.state()], ok=(r1[2], r2[2], r2[1], i2),
                         before=len(json.dumps(w2)), after=len(json.dumps(w3)), inj=i3, wire=w3, g2=g2, w2=w2)
        m.stop()
    o_, n_ = inc["old"], inc["new"]
    check("setup: two chains stored, the second injected before the switch", all(o_["ok"]) and all(n_["ok"])
          and len(o_["chains"]) == 2 == len(n_["chains"]), (o_["chains"], n_["chains"]))
    check(f"CONTROL (old tree): at the switch the row says `injected` and the body is {o_['after'] / o_['before']:.1f}x "
          f"larger: chain 1 matched and the bulk went raw", o_["inj"] and o_["after"] > 1.5 * o_["before"]
          and o_["wire"][2:] == strip(o_["g2"])[o_["chains"][0]:], (o_["before"], o_["after"]))
    check("new tree: chain 2 matches; the wire is the pre-switch wire without its thinking",
          n_["inj"] and n_["wire"] == strip(n_["w2"]) and tail_exact(n_["wire"], strip(n_["g2"]), sum(n_["chains"])),
          (n_["before"], n_["after"], n_["chains"]))

    # =============================================================================================
    print("\n5. find_match: identical turns, mixed chains")
    # =============================================================================================
    spec = importlib.util.spec_from_file_location("srv_switch", REPO / "proxy" / "server.py")
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)

    def stored(msgs, legacy_only=False, before=None):
        """A store holding the chain `msgs`; `before`: the history that preceded it (its lineage)."""
        s = srv.CompressionStore()
        e = s.add()
        new = pagekey.hash_messages(msgs)
        e["original_hashes"], e["prefix"] = pagekey.legacy_hashes(msgs, new), [user("P")]
        e["match_hashes"] = None if legacy_only else new
        if before is not None:
            e["lineage"] = srv._lineage(pagekey.hash_messages(before + msgs), len(before) + len(msgs))
        return s, e

    def found(s, msgs):
        return s.find_match(pagekey.hash_messages(msgs), msgs)[1]

    beat = [m_ for i in range(6) for m_ in (user("keepalive?"), asst(th(i), text("ok")))]
    s, _e = stored(beat[6:10], before=beat[:6])
    check("a chain of identical turns lands on ITS turns, not on the first look-alikes (their thinking tells)",
          s.find_match(pagekey.hash_messages(beat), beat)[1] == 10)
    bare = strip(beat)
    check("... with the thinking stripped its lineage tells: the same place in the same history", found(s, bare) == 10)
    s2, e2 = stored(beat[6:10])
    check("... and a chain with no lineage is refused there (taken for look-alikes it would drop what precedes them)",
          found(s2, bare) == -1)
    check("... until its thinking proves it once: then it has a lineage, and the stripped history matches",
          found(s2, beat) == 10 and e2["lineage"] == _e["lineage"] and found(s2, bare) == 10)
    work = [user("a compact summary"), asst(th(80), text("understood")), user("a decision"), asst(th(81), text("noted"))]
    after = work + [m_ for i in range(6) for m_ in (user("keepalive?"), asst(th(90 + i), text("ok")))] + [user("go on")]
    check("after a /compact: new keepalives, other thinking -> the old chain does not match", found(s, after) == -1)
    check("... nor with the new thinking stripped, or none written", found(s, strip(after)) == -1)
    plain = [user("keepalive?"), asst(text("ok"))] * 2
    s, _e = stored(plain, before=strip(work))
    check("a chain that never had thinking: its own history matches, another one does not",
          found(s, strip(work) + plain * 3) == 8 and found(s, [user("subagent task"), asst(text("on it"))] + plain * 3) == -1)
    long_idle = [user("keepalive?"), asst(text("ok"))] * 8
    s, _e = stored(long_idle[4:8], before=long_idle[:4])
    check("the same position is not enough: another conversation that idles as long is refused",
          found(s, long_idle) == 8 and found(s, [user("new session")] + long_idle[1:]) == -1)
    s, _e = stored([user("do it"), asst(th(1), text("Done."))])
    check("rewound and answered again in the same words: other thinking, another message",
          found(s, [user("do it"), asst(th(2), text("Done.")), user("next")]) == -1)
    ab = turns(4, "ab")
    s, _e = stored(ab)
    redone = ab[:-1] + [asst(th(777), *[b for b in ab[-1]["content"] if b["type"] == "text"])]
    check("... in a chain of distinct turns too", found(s, redone + [user("next")]) == -1 and found(s, ab) == len(ab))
    # What makes a chain's own words enough (_anchored): THREE messages, each there exactly ONCE. No lineage
    # here, thinking on one side only, another conversation before it: only the anchor decides.
    hb, ok_ = user("keepalive?"), lambda k: asst(th(k), text("ok"))
    two_kinds = [hb, ok_(1), user("any mail?"), asst(th(2), text("none"))]
    elsewhere = [user("new session"), asst(text("hello"))]
    for chain, want, what in (
            (two_kinds + [hb, ok_(3), user("any mail?"), asst(th(4), text("none"))], False,
             "four different messages, none of them once: refused"),
            ([hb, ok_(1), hb, ok_(2), user("task x"), asst(th(3), text("done x"))], False,
             "two that occur once: refused"),
            ([hb, ok_(1), hb, ok_(2), user("task x"), asst(th(3), text("done x")), user("task y"), ok_(4)], True,
             "three that occur once, and it starts on a repeated one: matched")):
        s, _e = stored(chain)
        now = strip(elsewhere + chain) + [user("go")]
        check(f"anchor: {what}", found(s, now) == (len(now) - 1 if want else -1), found(s, now))
    # A chain the old code stored on model B, right after a switch: A's thinking was already gone. Then the
    # upgrade, and the session is back on A, which sends its thinking again.
    a_part = turns(3, "a")
    s, e = stored(strip(a_part), legacy_only=True)
    now = a_part + strip(turns(3, "b")) + [user("go")]
    check("a legacy chain made just after an earlier switch matches back on the first model",
          s.find_match(pagekey.hash_messages(now), now)[1] == len(a_part)
          and e["match_hashes"] == pagekey.hash_messages(a_part))
    # On B with both kinds in one chain: A's part stripped, B's thinking present, a legacy entry.
    s, e = stored(strip(a_part) + turns(3, "b"), legacy_only=True)
    now = strip(a_part) + turns(3, "b") + [user("go")]
    check("... and one that spans the switch matches while still on the second model, and is converted",
          s.find_match(pagekey.hash_messages(now), now)[1] == len(now) - 1
          and e["match_hashes"] == pagekey.hash_messages(now[:-1]))
    # The archive scan at load. Three files: the newest cannot be read, the time is up inside the next.
    def lines(msgs):
        return "".join(json.dumps(m_) + "\n" for m_ in msgs)

    adir = root / "slow" / "archive"
    adir.mkdir(parents=True)
    cut = len(a_part) // 2
    (adir / "archive_20261201.jsonl").write_text(lines(a_part[:cut]), encoding="utf-8")
    (adir / "archive_20261202.jsonl").write_text(lines(a_part[cut:]), encoding="utf-8")
    (adir / "archive_20261203.jsonl").mkdir()             # opening it is an OSError, as an unreadable file is
    p = str(root / "slow" / "proxy-state.json")
    s, e = stored(a_part, legacy_only=True)
    s._persist_path = p
    s.persist()
    on_disk, gone = Path(p).read_bytes(), strip(a_part) + [user("go")]
    s2 = srv.CompressionStore(persist_path=p)
    check("one unreadable archive file does not stop the others from being read", found(s2, gone) == len(a_part))
    # Loading happens in every process that imports server.py. What a running proxy wrote meanwhile stays.
    Path(p).write_bytes(on_disk)
    s2 = srv.CompressionStore(persist_path=p)
    check("loading (and converting) a state file writes nothing", Path(p).read_bytes() == on_disk
          and s2.compressions[0]["match_hashes"] == pagekey.hash_messages(a_part))
    # Out of time after one line at every start: each start gets further, and it ends.
    clock, real = [0.0], srv.time.monotonic
    srv.time.monotonic = lambda: clock.__setitem__(0, clock[0] + 1.0) or clock[0]
    left = []
    try:
        for _start in range(len(a_part) + 2):
            s2 = srv.CompressionStore()
            s2._persist_path = p
            s2._rehash_from_archive = lambda b=2.5, f=s2._rehash_from_archive: f(budget=b)
            s2._load()
            left.append(sum(x != y for x, y in zip(s2.compressions[0]["match_hashes"], pagekey.hash_messages(a_part))))
            s2.save_conversion()
    finally:
        srv.time.monotonic = real
    check(f"an archive too long for one start is read across several: hashes left {left}",
          left[0] > left[-1] == 0 and left == sorted(left, reverse=True), left)
    s, _e = stored(turns(3, "a") + turns(3, "b"))
    other = turns(3, "a") + turns(3, "c") + [user("go")]
    check("a different reply is still a different message", s.find_match(pagekey.hash_messages(other), other) == (None, -1))

    # =============================================================================================
    print("\n5b. a mind on identical keepalives")
    # =============================================================================================
    HB = "[keepalive] nothing to do: reply ok " + "standing instructions " * 30

    def idle(n, k, think=True):
        return [m_ for i in range(n) for m_ in (user(HB), asst(*([th(k + i)] if think else []), text("ok")))]

    # (a) An all-keepalive chain is stored; then /compact, new work, and the same keepalives again.
    m = Rig("compact")
    h = turns(30, "early") + [user(HB)]
    m.curate(h)
    h += [asst(th(500), text("ok"))] + idle(60, 1000) + [user("go")]
    for k in range(3):
        m.curate(h)
        h = h[:-1] + idle(30, 3000 + 100 * k) + [user("go")]
    FLAG["quiet"] = True                                   # from here on nothing is curated: only matching is measured
    _w, inj = m.ask(h)
    only_beats = [len(set(e["match_hashes"])) <= 2 for e in m.state()]
    check("setup: a chain of nothing but keepalives is stored, and in use", inj and any(only_beats), only_beats)
    post = [user("SUMMARY-BY-COMPACT " + "s" * 9000), asst(th(9000), text("resuming")),
            user("LUPO-DECISION ship on Friday " + "d" * 9000), asst(th(9001), text("noted"))] \
        + idle(200, 9100) + [user("what did Lupo decide?")]
    w, inj = m.ask(post)
    check("after a /compact the whole new history goes out, the summary and the decision included",
          not inj and w == post, (inj, len(w), len(post)))
    w, inj = m.ask(strip(post), B)
    check("... on another model (thinking stripped) too", not inj and w == strip(post), (inj, len(w)))
    side = [user("subagent task: read the map"), asst(text("on it"))] + idle(200, 0, think=False) + [user("report")]
    w, inj = m.ask(side)
    check("... and another conversation through the same proxy is left alone", not inj and w == side, (inj, len(w)))
    check("each refusal is a metrics row", any("match refused" in (r_["note"] or "") for r_ in m.rows("gate")),
          [r_["note"] for r_ in m.rows("gate")][-5:])
    FLAG["quiet"] = False
    m.stop()

    # (b) The mind that really idles: hundreds of identical keepalives, several curations, no /compact.
    def idle_story(name, tree, think, model=A, view=list):
        """-> per cycle (injected, raw messages the prefix stands for, messages on the wire), locked out?"""
        # A target with room for the index itself: with this suite's usual 6,000 the index of a few
        # hundred turns alone is over it, and the thrash detector would be right to stop.
        m = Rig(name, tree, trigger=20000, target=12000, env={"FERRY_INDEX_DETAIL_LINES": "20"})
        h, out = idle(100, 20000, think) + [user(HB)], []
        for k in range(4):
            ran = m.curate(view(h), model)[2]
            h += [asst(*([th(21000 + k)] if think else []), text("ok")), user(HB)]
            w, inj = m.ask(view(h), model)
            out.append((ran and inj, len(h) - (len(w) - 2) if inj else 0, len(w)))
            h += [asst(*([th(22000 + k)] if think else []), text("ok"))] + idle(100, 23000 + 1000 * k, think) + [user(HB)]
        locked = tp.health(m.px.port).get("curation_locked_out")
        n = len(h)
        m.stop()
        return out, locked, n

    for name, think, model, view, what in (("idle-think", True, A, list, "with thinking"),
                                           ("idle-plain", False, A, list, "no thinking in the replies"),
                                           ("idle-stripped", True, B, strip, "on another model, thinking stripped")):
        out, locked, n = idle_story(name, REPO, think, model, view)
        ends = [e_ for _i, e_, _w in out]
        check(f"an idle mind, {what}: {n} messages, 4 curations, every one injected and each covering more, no lockout",
              all(i_ for i_, _e, _w in out) and ends == sorted(set(ends)) and not locked, (out, locked))
    # What the tree before this branch does with it (Crossing asked): printed, not judged.
    for name, think in (("idle-old-think", True), ("idle-old-plain", False)):
        print(f"  (old tree, {'with' if think else 'no'} thinking: {idle_story(name, old, think)})")

    # =============================================================================================
    print("\n6. tags: pins, sets and private marks across the upgrade and the switch")
    # =============================================================================================
    KS = root / "fleet" / "tags-kill-switch"
    KS.parent.mkdir(parents=True, exist_ok=True)
    BLOCK = {"enabled": True, "kill_switch": str(KS), "capacity_margin_tokens": 1000}

    def group(tag, k):
        tid = f"toolu_{tag}"
        return [user(f"{tag}-ASK please " + "q" * 200),
                asst(th(k), text(f"{tag}-CALL"), {"type": "tool_use", "id": tid, "name": "Bash",
                                                  "input": {"command": f"echo {tag}-INPUT"}}),
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": f"{tag}-RESULT"}]},
                asst(th(k + 1), text(f"{tag}-REPLY"))]

    PIN, PRIV, YEET, LATE = group("PIN", 100), group("PRIV", 200), group("YEET", 300), group("LATE", 400)
    TH = turns(2, "x") + PIN + PRIV + YEET + LATE + turns(4, "y") + [user("event")]

    def tags_story(name, first, then, switch):
        """Tag on model A under `first`; move to `then`; curate on A or (switch) on B; look."""
        m = Rig(name, first, BLOCK)
        o = {"m": m}
        m.ask(TH)
        for v, tag in (("pin", "PIN"), ("private", "PRIV"), ("yeet", "YEET")):
            args = (["add", "private"] if v == "private" else [v]) + ["--grep", f"{tag}-ASK"]
            oid, _ = m.queue(*args)
            o[v] = oid
        m.ask(TH)
        o["applied"] = [m.status(o[v])[1].get("outcome") for v in ("pin", "private", "yeet")]
        if then is not first:
            m.move_to(then)
        model, view = (B, strip) if switch else (A, list)
        h = TH[:-1] + [user("event"), asst(th(7), text("go on"))] + turns(24, "z") + [user("event 2")]
        w0, _ = m.ask(view(h), model)
        o["withheld"] = not contains(w0, "YEET-RESULT")
        _w, _i, o["ran"] = m.curate(view(h), model)
        h = more(h, 6)
        o["wire"], o["inj"] = m.ask(view(h), model)
        o["index"] = summary_of(o["wire"])
        o["pin"] = find_run(o["wire"], view(PIN)) is not None
        o["gist"] = [x for x in ("PRIV-ASK", "PRIV-CALL", "PRIV-RESULT", "PRIV-REPLY") if x in o["index"]]
        o["late_before"] = "LATE-REPLY" in o["index"]
        return o, h, view, model

    KEEP = dict(applied=["applied"] * 3)
    for name, first, then, switch, what in (
            ("t-switch", REPO, REPO, True, "tagged on A, switched to B"),
            ("t-up", old, REPO, False, "tagged under the old Ferry, upgraded"),
            ("t-up-switch", old, REPO, True, "tagged under the old Ferry, upgraded AND switched at once")):
        o, h, view, model = tags_story(name, first, then, switch)
        check(f"{what}: setup (3 ops applied, curated, injected)", o["applied"] == KEEP["applied"] and o["ran"] and o["inj"]
              and o["late_before"], (o["applied"], o["ran"], o["inj"]))
        check(f"{what}: no gist of any PRIVATE page, reply included", o["index"] and not o["gist"], o["gist"])
        if name == "t-up-switch":
            check("NOT COVERED, stated: a pin and a yeet recorded only under legacy keys do not follow an upgrade and "
                  "a switch at once: the pin is not re-inserted, the yeeted group is sent again (nothing is lost)",
                  not o["pin"] and not o["withheld"], (o["pin"], o["withheld"]))
        else:
            check(f"{what}: the pin rides again after the curation, the yeeted group stays off the wire",
                  o["pin"] and o["withheld"], (o["pin"], o["withheld"]))
        o["m"].stop()

    o, h, view, model = tags_story("t-control", old, old, True)
    check("CONTROL (old tree): at the switch the private replies get a gist, the pin is gone, the yeeted group is back",
          "PRIV-REPLY" in o["gist"] and not o["pin"] and not o["withheld"], (o["gist"], o["pin"], o["withheld"]))
    o["m"].stop()

    late = {}
    for name, tree in (("old", old), ("new", REPO)):
        m = Rig(f"t-late-{name}", tree, BLOCK)
        h = TH[:-1] + turns(24, "z") + [user("event 2")]
        m.curate(h)
        h = more(h, 6)
        w, _ = m.ask(h)
        had = "LATE-REPLY" in summary_of(w)
        m.queue("add", "private", "--now", "--grep", "LATE-ASK")
        w, _ = m.ask(strip(more(h, 7)), B)                      # archived on A, made private on B
        w2, inj = m.ask(more(h, 7), A)
        late[name] = (had, [x for x in ("LATE-ASK", "LATE-CALL", "LATE-REPLY") if x in summary_of(w2)], inj)
        m.stop()
    check("late `private --now` after a switch: every gist line of the group goes, in every stored prefix",
          late["new"] == (True, [], True), late["new"])
    check("CONTROL (old tree): the replies' gist lines stay (their archive records carry the thinking the page lost)",
          late["old"][0] and "LATE-REPLY" in late["old"][1], late["old"])

    # ROLLBACK: the old Ferry looks the replies up under the keys it computes itself.
    for name, first, via, what in (("t-back-new", REPO, None, "tagged under the new Ferry"),
                                   ("t-back-old", old, REPO, "tagged under the old one, one turn under the new one")):
        m = Rig(name, first, BLOCK)
        m.ask(TH)
        oid, _ = m.queue("add", "private", "--grep", "PRIV-ASK")
        m.ask(TH)
        applied = m.status(oid)[1].get("outcome")
        if via:
            m.move_to(via)
            m.ask(TH)
        m.move_to(old)
        h = TH[:-1] + turns(24, "z") + [user("event 2")]
        ran = m.curate(h)[2]
        w, inj = m.ask(more(h, 6))
        shown = [x for x in ("PRIV-ASK", "PRIV-CALL", "PRIV-RESULT", "PRIV-REPLY") if x in summary_of(w)]
        check(f"rolled back after a page was {what}: no gist of it, replies included",
              applied == "applied" and ran and inj and "LATE-REPLY" in summary_of(w) and not shown, (applied, ran, inj, shown))
        m.stop()

    # ---- the sidecar itself -------------------------------------------------------------------
    import ferry_tags as ft
    from _tags_fixtures import make, turn
    msgs = [user("hb"), asst(th(1), text("ok")), user("hb"), asst(text("ok")), user("hb"), asst(th(2), text("ok")), user("go")]
    new_k, old_k = pagekey.page_keys(msgs), pagekey.legacy_page_keys(msgs)
    t, _d, _r, _a = make(root, "rekey")
    t.state.pop("page_keys")
    t.state["bindings"] = {k: {"tags": ["private"], "private": True, "pointers": [f"p{i}"]} for i, k in enumerate(old_k)
                           if i in (2, 3, 5)}
    t.state["pins"] = {old_k[0]: {"keys": old_k[0:2], "tokens_est": 1}}
    t.state["sets"] = {"s": {"groups": {old_k[4]: {"keys": old_k[4:6]}}, "members": {old_k[5]: "resident"}}}
    t._note_older_keys(t.state)                          # what loading a store of an older Ferry does
    d = t.classify(msgs, pagekey.hash_messages(msgs), "/v1/messages", {}, payload(msgs))
    t.consume(d, payload(msgs))
    st = t.state
    check("re-key: the old `ok.1` (the reply without thinking) becomes `ok.2`, not the first reply's key",
          {k for k, b in st["bindings"].items() if not b.get("alias_of")} == {new_k[2], new_k[3], new_k[5]}
          and st["bindings"][new_k[3]]["pointers"] == ["p3"], st["bindings"])
    check("... a private page with thinking stays bound under the old key as well, for a rollback; counted once",
          st["bindings"].get(old_k[5], {}).get("alias_of") == new_k[5] and st["bindings"][old_k[5]]["private"]
          and t.health()["private"] == 3, st["bindings"])
    check("... pins, set groups and member states moved with it",
          st["pins"][old_k[0]]["keys"] == new_k[0:2] and st["sets"]["s"]["groups"][old_k[4]]["keys"] == new_k[4:6]
          and st["sets"]["s"]["members"] == {new_k[5]: "resident"} and st["page_keys"] == pagekey.PAGE_KEY_VERSION)
    snap, writes = json.dumps(st["bindings"], sort_keys=True), []
    real_persist, t.persist = t.persist, lambda force=False: writes.append(force) or real_persist(force)
    t._rekey(d)
    t.persist = real_persist
    check("... once: a second request changes nothing and writes nothing",
          json.dumps(t.state["bindings"], sort_keys=True) == snap and not writes, writes)
    bare_ = strip(msgs)
    dec = ft.private_decision({new_k[0]: {"private": True}, new_k[5]: {"private": True},
                               old_k[5]: {"private": True, "alias_of": new_k[5]}}, bare_,
                              pagekey.hash_messages(msgs), bare_)
    # Since 2026-12-25 a closed group with one private page is private whole (ferry_tags.private_indices):
    # pages 1 and 4 come with 0 and 5; the group between them (2, 3), nobody's, stays as it is.
    check("... and spreads nothing past the groups the two marks are in", dec and dec["idx"] == [0, 1, 4, 5], dec)
    t._op_unprivate(d, {}, [(4, 6), (2, 4)])
    check("`rm private` removes both", not any(b.get("private") for b in t.state["bindings"].values())
          and old_k[5] not in t.state["bindings"], t.state["bindings"])
    # Tagged under the old Ferry on A; upgraded and switched; `rm private` asked on B, then on A.
    mine = [user("PRIV ask"), asst(th(61), text("PRIV reply")), user("go")]
    t.state["bindings"] = {k: {"tags": ["private"], "private": True, "pointer": None}
                           for k in pagekey.legacy_page_keys(mine)[:2]}
    said = []
    for view in (strip(mine), mine):
        dv = t.classify(view, pagekey.hash_messages(view), "/v1/messages", {}, payload(view))
        t._rekey(dv)
        said.append(t._op_unprivate(dv, {}, [(0, 2)]))
    check("`rm private` on the other model says a private page was not reachable, and where to run it again",
          said[0]["outcome"] == "applied" and said[0].get("unmatched_private") == 1
          and "run it again on the model it was tagged on" in said[0]["note"], said[0])
    check("... on the model it was tagged on it is done, and the receipt is plain",
          "unmatched_private" not in said[1] and "run it again" not in said[1]["note"]
          and not any(b.get("private") for b in t.state["bindings"].values()), (said[1], t.state["bindings"]))
    # A history first seen long after the upgrade (`page_keys` is already today's): its keys move too.
    late_msgs = [user("another day"), asst(th(31), text("noted")), user("go")]
    lk, nk = pagekey.legacy_page_keys(late_msgs), pagekey.page_keys(late_msgs)
    t.state["bindings"][lk[1]] = {"tags": ["later"], "private": False, "pointer": None}
    dl = t.classify(late_msgs, pagekey.hash_messages(late_msgs), "/v1/messages", {}, payload(late_msgs))
    t._rekey(dl)
    check("an old key met only later is moved as well", t.state["page_keys"] == pagekey.PAGE_KEY_VERSION
          and t.state["bindings"].get(nk[1], {}).get("tags") == ["later"] and lk[1] not in t.state["bindings"],
          t.state["bindings"])
    for order in ((lk[1], nk[1]), (nk[1], lk[1])):
        for priv in (lk[1], nk[1]):
            t.state["bindings"] = {k: {"tags": ["private"] if k == priv else ["x"], "private": k == priv,
                                       "pointers": [f"p-{k == priv}"]} for k in order}
            t._rekey(dl)
            b_ = t.state["bindings"].get(nk[1], {})
            check(f"two bindings of one page meet, the {'old' if priv == lk[1] else 'new'} one private, "
                  f"{'old' if order[0] == lk[1] else 'new'} one first: private, nothing dropped",
                  b_.get("private") is True and set(b_["tags"]) == {"private", "x"}
                  and set(b_["pointers"]) == {"p-True", "p-False"}, b_)
    # Two groups in the same words: the pointers of the one whose thinking is the page's own.
    twins = [user("hb"), asst(th(41), text("ok")), user("hb"), asst(th(42), text("ok"))]
    ta, da, _r, _a = make(root, "twins")
    (da / "archive").mkdir(exist_ok=True)
    (da / "archive" / "archive_20261201.jsonl").write_text(lines(twins), encoding="utf-8")
    index = "\n".join(f"- [{m_['role']}] x → archive_20261201.jsonl#L{i + 1}" for i, m_ in enumerate(twins))
    ptr = [f"archive_20261201.jsonl#L{i}" for i in range(1, 5)]
    check("pointers of a group that has a look-alike: its own records", ta._find_pointers(index, twins[2:]) == ptr[2:]
          and ta._find_pointers(index, twins[:2]) == ptr[:2], ta._find_pointers(index, twins[2:]))
    check("... stripped, they cannot be told apart: the first, which says the same", ta._find_pointers(index, strip(twins[2:]))
          == ptr[:2])
    d2, _w = turn(t, msgs)
    t.state["ledger"][d2.owner]["counts"] = {h_: 9 for h_ in pagekey.legacy_hashes(msgs, pagekey.hash_messages(msgs))}
    d3 = t.classify(msgs, pagekey.hash_messages(msgs), "/v1/messages?beta=true",
                    {"x-claude-code-session-id": "sess-rules"}, dict(payload(msgs), system=[{"type": "text", "text": "sys"}]))
    check("the seen ledger an older Ferry wrote still says these pages were seen", d3.owner == d2.owner and not d3.new_idx,
          (d3.owner, d2.owner, d3.new_idx))
    check("an op stamped with an old key before the upgrade still names its page",
          ft.Tags._history_changed(d, {"selector": {"ord": "6"}, "expect": {"n": 7, "key": old_k[5]}}) is None
          and "is page" in (ft.Tags._history_changed(d, {"selector": {"ord": "6"}, "expect": {"n": 7, "key": "nope.1"}}) or ""))
    raw = strip(PRIV) + [user("go")]
    dec = ft.private_decision({k: {"private": True} for k in pagekey.legacy_page_keys(PRIV)}, raw,
                              pagekey.hash_messages(raw), raw)
    check("private_decision with only legacy keys and a stripped history: the whole group is private",
          dec and dec["idx"] == [0, 1, 2, 3], dec)
    dec = ft.private_decision({new_k[2]: {"private": True}}, msgs, pagekey.hash_messages(msgs), msgs)
    check("... and with every key accounted for, only the marked page's own closed group is", dec and dec["idx"] == [2, 3], dec)
    old_ok = {old_k[3]: {"private": True}}                   # `ok` with no thinking, never re-keyed (tags off, or the kill switch)
    dec = ft.private_decision(old_ok, msgs, pagekey.hash_messages(msgs), msgs)
    check("a legacy key whose ordinal moved: its page is private (so is the look-alike the key names today: closed)",
          dec and 3 in dec["idx"], dec)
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
