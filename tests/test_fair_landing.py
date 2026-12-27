#!/usr/bin/env python3
"""A curation is judged by its own landing, and only for what it could have evicted.

Two false strikes in the thrash detector, both on a proxy that converged:
  L1   a request sent while a second curation runs carries the FIRST one's prefix; its size was
       taken for the second one's landing;
  T27  a message that arrives while a curation runs is on the wire at the landing. Traced in an
       8 h run (trigger 100k, target 75k, ceiling 93,750): the curation started at 292,802, one
       12k turn arrived, the landing read 101,914 where ~89k is normal: third strike, lockout.

The rule (Crossing, 2026-12-25): a landing counts only on a request that carries the watched
curation's own prefix, and the tokens of messages that joined after it started are taken off,
by that request's own tokens per character.

Every conversation (session, agent) has its own watch, strikes and lockout: tests/test_fair_landing_sim.py
plays several of them against the tree before that.

A history that no stored prefix fits at all is not a strike but the alarm `curation-not-landing`,
after two curations its own conversation did not use (parts 1b and 3).

Part 1 calls the detector with the traced numbers and every way a curation can fail to land.
Part 2 is a real proxy and a stub upstream whose tokens are chars/4 of what it received plus a
constant nobody can evict. CONTROLS: the same story on the tree from history before the rule, and
a proxy that really does not converge.

Run: python3 tests/test_fair_landing.py      (stdlib only)
"""
import importlib.util
import json
import logging
import os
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
from _tags_s3 import Mind, Checker, work, user, asst, honest  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-fair-landing-"))
os.environ.setdefault("ROLLING_CONTEXT_HOME", str(root / "rch"))
os.environ.setdefault("ROLLING_CONTEXT_LOG", str(root / "debug.log"))
PROCS = []
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))   # interrupted: the `finally` below stops the proxies


class Lines(logging.Handler):
    def __init__(self):
        super().__init__()
        self.said = []

    def emit(self, r):
        self.said.append(r.getMessage())


def detector():
    print("1. the detector, with the traced numbers")
    spec = importlib.util.spec_from_file_location("srv_landing", REPO / "proxy" / "server.py")
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    sys.modules["srv_landing"] = srv
    said = Lines()
    log = logging.getLogger("fair-landing")
    log.addHandler(said)
    log.setLevel(logging.INFO)
    log.propagate = False
    srv.TRIGGER_TOKENS, srv.TARGET_TOKENS = 100000, 75000
    srv.THRASH_TOLERANCE, srv.THRASH_STRIKES = 1.25, 3
    ME = ("sess", "")
    C, GATE = srv._conv(ME, True), srv._hysteresis      # this conversation's record; the gate of the main lane

    def msg(i, chars):
        return {"role": "user" if i % 2 == 0 else "assistant", "content": f"{i:06d}" + "x" * (chars - 6)}

    # 400 messages when the curation starts; its prefix replaces the first 330. ~89k tokens land.
    base = [msg(i, 4500) for i in range(400)]
    head = ["h0"] + [f"h{i}" for i in range(1, 600)]
    prefix = [msg(0, 20000), msg(1, 100)]
    tools = [{"name": "t", "description": "d" * 4000}]
    N = len(base)

    def start(strikes=0, who=ME, n=N):
        entry = {"prefix": None, "pending": None}
        C.update(strikes=strikes, locked_out=False, last_landing=None, floor_at_lockout=None)
        srv._watch_landing(entry, head[:n], who)
        said.said.clear()
        return entry

    def request(total, entry, hist, seen=None, who=ME, turn=True, wire=None):
        payload = {"tools": tools, "messages": prefix + hist[330:] if wire is None else wire}
        return srv._note_injected(total, entry, seen or srv._landing_over(who), hist, head[:len(hist)], who, payload, turn,
                                  None, log, None)

    old = {"prefix": prefix}
    late = base + [msg(400, 200), msg(401, 42000)]            # the reply, and one large turn
    share = 42200 / (20100 + 70 * 4500 + 42200 + len('{"name": "t", "description": ""}') + 4000)

    e = start(strikes=2)
    e["prefix"] = prefix
    marks = request(101914, e, late)
    net = C["last_landing"]
    check(f"T27, traced: 101,914 on the wire is a landing of {net:,}: no third strike, no lockout, strikes back to 0",
          C["strikes"] == 0 and not C["locked_out"] and abs(net - 101914 * (1 - share)) <= 2 and 85000 < net < 93750, (net, C["strikes"]))
    check("... the row's marks carry the net size and what was taken off; the log line both sizes",
          marks == [f"landing={net}", f"late={101914 - net}", "late_from=estimate(no-count-at-the-start)"]
          and any(f"{net:,} (request 101,914, ~{101914 - net:,} of it" in x for x in said.said), (marks, said.said))
    e = start(strikes=2)
    e["prefix"] = prefix
    request(101914, e, base)
    check("CONTROL: the same size with nothing late is over the ceiling: third strike, lockout",
          C["strikes"] == 3 and C["locked_out"] and C["floor_at_lockout"] == 101914)

    e = start()
    seen = srv._landing_over(ME)
    marks = request(150000, old, late, seen)
    check("L1: a request with the older prefix while the curation runs is no landing", C["strikes"] == 0 and marks == []
          and C["watch"]["entry"] is e)
    check("... it still releases the gate for the next curation, as before", GATE["awaiting"] is False)
    e["prefix"] = prefix
    request(101914, e, late)
    check("... and the curation's own request is judged after it", C["strikes"] == 0 and C["watch"] is None
          and C["last_landing"] == net)
    e = start()
    seen = srv._landing_over(ME)                                # matched before the promotion, answered after it
    e["prefix"] = prefix
    request(150000, old, late, seen)
    check("... nor is one that was matched before the curation was promoted", C["strikes"] == 0 and C["watch"] is not None)

    e = start()
    e["prefix"] = prefix
    request(130000, e, late)
    n1, line = C["last_landing"], [x for x in said.said if "strike 1/3" in x]
    check("CONTROL: really over the target, large late turn or not: a strike, with both sizes",
          C["strikes"] == 1 and n1 > 93750 and line and f"curation landed at {n1:,} (request 130,000, ~{130000 - n1:,}" in line[0],
          (n1, said.said))
    for _ in range(2):
        srv._watch_landing(e, head[:N], ME)
        request(130000, e, late)
    check("... three of them lock out; the floor named is the net one", C["locked_out"] and C["floor_at_lockout"] == n1
          and C["raw_at_lockout"] == 130000 and f"floor >= {n1:,}" in C["lockout_note"])
    srv._thrash_maybe_clear(130000, log, who=ME)
    check("... and the request that locked it does not unlock it (exit 2 compares whole sizes)", C["locked_out"])
    srv._thrash_maybe_clear(142500, log, who=ME)
    check("... growth past it does", not C["locked_out"])

    e = start()
    e["prefix"] = prefix
    request(90000, e, base[:380])
    check("a rewind (fewer messages than at the start): nothing is taken off", C["last_landing"] == 90000 and C["strikes"] == 0)
    e = start()
    e["prefix"] = prefix
    request(101914, e, late, wire=prefix + late[330:401])
    check("a late message that is not on the wire is not taken off", C["last_landing"] > 101000, C["last_landing"])

    # A curation that is over and never carried by this history.
    e = start()
    e["prefix"] = prefix
    marks = request(150000, old, late)
    check("finished, and the same history still goes out with the older prefix, over the ceiling: a strike",
          C["strikes"] == 1 and marks[0] == "landing=unused" and any("not in use on this history" in x for x in said.said), marks)
    e = start()
    e["nothing"] = True
    request(150000, old, late)
    check("... the same when it found nothing to evict", C["strikes"] == 1)
    e = start(strikes=1)
    e["prefix"] = prefix
    request(80000, old, late)
    check("... under the ceiling it is no verdict: the strikes stay, the watch too", C["strikes"] == 1 and C["watch"] is not None)
    for what, kw, hist in (("another session", {"who": ("other", "")}, late), ("a subagent", {"who": ("sess", "agent-1")}, late),
                           ("a shorter history (a /compact, a rewind)", {}, base[:300])):
        e = start()
        e["prefix"] = prefix
        request(150000, old, hist, **kw)
        check(f"... {what} says nothing about it", C["strikes"] == 0 and C["watch"] is not None)
    e = start()
    e["prefix"] = prefix
    srv._note_injected(150000, old, srv._landing_over(ME), late, ["compacted"] + head[1:len(late)], ME,
                       {"messages": prefix + late[330:]}, True, None, log, None)
    check("... nor does a history with another first message", C["strikes"] == 0 and C["watch"] is not None)
    e = start()
    e["prefix"] = prefix
    request(150000, dict(old, recurate=True), late)
    check("... nor a forced private re-curation's prefix", C["strikes"] == 0 and C["watch"] is not None)
    e = start()
    srv._forget_landing(old)
    kept = C["watch"] is not None
    srv._forget_landing(e)
    request(150000, old, late)
    check("a curation that failed or was discarded is forgotten, and only that one", kept and C["watch"] is None and C["strikes"] == 0)
    e = start()
    e["prefix"] = prefix
    request(130000, e, late, turn=False)
    check("a count_tokens probe or a refused request is no landing, and does not use it up",
          C["strikes"] == 0 and C["watch"] is not None and GATE["awaiting"] is False)

    # The gate's own timeout: nothing waits on the watch, and the watch survives it.
    e = start()
    srv._hysteresis.update(awaiting_since=1000.0, last_cycle_at=0.0, recent=[], last_trigger_ctx=None)
    held = srv._hysteresis_gate(120000, 1010.0, log)[0]
    freed = srv._hysteresis_gate(120000, 1000.0 + srv.LANDING_TIMEOUT + 1, log)[0]
    e["prefix"] = prefix
    request(130000, e, late)
    check("the gate still times out on a landing nobody saw, and that landing is judged when it comes",
          held is False and freed is True and C["strikes"] == 1)
    a, b = start(), {"prefix": prefix}
    srv._watch_landing(b, head[:N], ME)
    check("a new curation replaces one that never landed", C["watch"]["entry"] is b and C["watch"]["entry"] is not a)

    # ---- every conversation for itself (review A) ----
    def landing(who, total):
        e = {"prefix": prefix}
        srv._watch_landing(e, head[:N], who)
        return lambda: request(total, e, base, who=who)

    def clean():
        srv._conversations.clear()
        srv._alarm = srv._standing = None

    MAIN, FORK, AGENT = ("sess", ""), ("fork", ""), ("sess", "agent-1")
    for what, a, b in (("two main loops", MAIN, FORK), ("a main loop and its subagent", MAIN, AGENT)):
        clean()
        for _ in range(3):
            x, y = landing(a, 130000), landing(b, 130000)     # both start before either lands
            x(), y()
        check(f"{what}, both over, taking turns: each is judged and locked out after its own three",
              all(srv._conv(w)["locked_out"] and srv._conv(w)["strikes"] == 3 for w in (a, b)), dict(srv._conversations))
    clean()
    for _ in range(3):
        x, y = landing(AGENT, 130000), landing(MAIN, 80000)
        x(), y()
    a = dict(srv._alarm or {})
    check("a helper that thrashes beside a healthy mind: the helper is locked out, the mind is not, nor are the strikes wiped",
          srv._conv(AGENT)["locked_out"] and not srv._conv(MAIN)["locked_out"] and srv._conv(MAIN)["strikes"] == 0
          and (a.get("kind"), a.get("session"), a.get("agent")) == ("thrash", "sess", "agent-1"), a)
    srv._thrash_maybe_clear(5000, log, who=MAIN)
    check("... the mind's small context does not end the helper's lockout, its own does",
          srv._conv(AGENT)["locked_out"] and (srv._thrash_maybe_clear(5000, log, who=AGENT), not srv._conv(AGENT)["locked_out"])[1]
          and srv._alarm is None, srv._alarm)
    # Side calls share the session (and a helper's its agent id).
    clean()
    srv._session_tools.update({"sess": 20, "agent:agent-1": 5})
    for what, want, args in (("the loop", True, ("/v1/messages?beta=true", MAIN, 20, True)),
                             ("a title: no tools", False, ("/v1/messages", MAIN, 0, True)),
                             ("not streaming", False, ("/v1/messages", MAIN, 20, False)),
                             ("count_tokens", False, ("/v1/messages/count_tokens", MAIN, 20, True)),
                             ("a helper's loop, fewer tools than the mind's", True, ("/v1/messages", AGENT, 5, True)),
                             ("a helper's side call", False, ("/v1/messages", AGENT, 1, True)),
                             ("a loop that never showed a tool", True, ("/v1/messages", FORK, 0, True))):
        check(f"own loop or not: {what}", srv._is_loop_request(*args) is want)
    srv._session_tools.clear()
    for _ in range(3):
        landing(MAIN, 130000)()
    srv._thrash_maybe_clear(900, log, who=MAIN, loop=False)
    a = srv._conv(MAIN)["locked_out"]
    srv._thrash_maybe_clear(900, log, who=MAIN, loop=True)
    check("a small side call does not end the lockout, the loop's own small context does", a and not srv._conv(MAIN)["locked_out"])
    clean()
    e = {"prefix": prefix}
    srv._watch_landing(e, head[:N], MAIN)
    request(60000, e, base, turn=False)                   # what the handler passes for a side call
    a = srv._conv(MAIN)["watch"] is not None and srv._conv(MAIN)["last_landing"] is None
    request(130000, e, base)
    check("a side call with the prefix, small without the tools, is not the landing; the loop's next turn is",
          a and srv._conv(MAIN)["strikes"] == 1 and srv._conv(MAIN)["last_landing"] == 130000, srv._conv(MAIN))

    clean()
    for _ in range(3):
        x, y = landing(MAIN, 130000), landing(AGENT, 80000)
        x(), y()
    check("the reverse: the mind is locked out, its healthy helper is not", srv._conv(MAIN)["locked_out"] and not srv._conv(AGENT)["locked_out"])
    for _ in range(3):
        landing(AGENT, 130000)()
    check("both locked out: the alarm is the mind's", (srv._alarm or {}).get("agent") == "" and len(srv._locked_conversations()) == 2, srv._alarm)
    srv._conv(MAIN)["seen"] -= srv.CONVERSATION_GONE + 1
    srv._conversation_seen()
    b = (srv._alarm or {}).get("agent")
    srv._conv(AGENT)["seen"] -= srv.CONVERSATION_GONE + 1
    srv._conversation_seen()
    c = srv._alarm
    srv._raise_alarm("carry: look", kind="carry", files=[])
    srv._conversation_seen(MAIN, head[:N], True)
    check("a lockout is reported while its conversation lives: gone for an hour, the helper's is shown, then none; back, it takes the slot again",
          b == "agent-1" and c is None and (srv._alarm or {}).get("kind") == "thrash" and srv._conv(MAIN)["locked_out"], (b, c, srv._alarm))
    clean()
    e = {"prefix": prefix}
    srv._watch_landing(e, head[:N], MAIN)
    request(130000, e, base, who=FORK)
    check("a fork carries the prefix first: the verdict is the conversation's that was curated", srv._conv(MAIN)["strikes"] == 1 and srv._conv(FORK) is None)
    clean()
    for k in range(srv.CONVERSATIONS_MAX + 5):
        srv._watch_landing({}, head[:N], (f"s{k}", ""))
    check("the number of records is bounded, the oldest go first", len(srv._conversations) == srv.CONVERSATIONS_MAX and ("s0", "") not in srv._conversations)

    # ---- two answers at the same moment ----
    clean()
    e, real, gate = {"prefix": prefix}, srv._late_tokens, threading.Barrier(2, timeout=0.5)

    def slow(*a, **k):                                    # both would be past the look at the watch by now
        try:
            gate.wait()
        except threading.BrokenBarrierError:
            pass
        return real(*a, **k)
    srv._watch_landing(e, head[:N], MAIN)
    srv._late_tokens = slow
    try:
        two = [threading.Thread(target=request, args=(130000, e, base)) for _ in range(2)]
        [t.start() for t in two], [t.join() for t in two]
    finally:
        srv._late_tokens = real
    check("two requests with the landing's prefix answered at once: one strike", srv._conv(MAIN)["strikes"] == 1, srv._conv(MAIN)["strikes"])
    clean()

    # ---- what has no characters (review B) ----
    def user_(*blocks):
        return {"role": "user", "content": list(blocks)}

    def tokens(total, old_, new_):
        wire = old_ + new_
        return srv._late_tokens(total, wire, len(old_), {"messages": wire}, wire)

    text = lambda n, c="x": {"type": "text", "text": c * n}  # noqa: E731
    think = {"role": "assistant", "content": [{"type": "thinking", "thinking": "", "signature": "s"}, text(100)]}
    pic = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBOR"}}
    n = tokens(100000, [think] * 60 + [user_(text(40000))], [user_(text(30000))])
    check(f"a wire full of thinking: 30,000 late characters are at most 12,000 tokens, not {100000 * 30000 // 76000:,}", n == 12000, n)
    n = tokens(20000 + 40 * 1500, [user_(text(1500), pic)] * 40 + [user_(text(10000))], [user_(text(10000))])
    check("a wire full of screenshots: the late text at the rate of the text", abs(n - 20000 * 10000 / 80000) <= 1, n)
    n = tokens(20000 + 2 * 1500, [user_(text(70000))], [user_(text(10000), pic), user_({"type": "tool_result", "tool_use_id": "t", "content": [pic]})])
    check("late screenshots are late too, a tool's as well", abs(n - (20000 * 10000 / 80000 + 3000)) <= 1, n)
    n = tokens(30000, [user_(text(40000))], [user_(text(10000, "語"))])
    check("a script with a token per character is not cut short by the bound", n == 30000 * 10000 // 50000, n)


def not_landing():
    print("\n1b. curations that never land: an alarm, not a strike")
    srv = sys.modules["srv_landing"]
    ME, KIND = ("sess-one", ""), "curation-not-landing"
    H = [f"h{i}" for i in range(500)]

    def fresh():
        srv._conversations.clear()
        srv._standing = srv._standing_who = srv._alarm = None

    def miss(who=ME, hashes=H, n=400, promoted=True, stored=True, turn=True, why="no match", forget=False, **entry):
        """One curation, and the next raw request of `who`."""
        e = srv.store.add() if stored else {}
        e.update({"prefix": [{}] if promoted else None, "original_hashes": ["x"] * 330}, **entry)
        srv._watch_landing(e, H[:n], ME)
        if forget:
            srv._forget_landing(e)
        srv._conversation_seen(who, hashes, True)
        for _ in range(2):                                # two requests: a curation counts once
            srv._note_raw(srv._landing_over(who), who, hashes, 173000, turn, why)
        return e

    def kind():
        return (srv._alarm or {}).get("kind")

    fresh()
    miss()
    one = kind()
    miss()
    a = srv._alarm or {}
    check("one unused curation raises nothing, two raise the alarm; no strike, no lockout",
          one is None and a.get("kind") == KIND and srv._conv(ME)["strikes"] == 0 and not srv._conv(ME)["locked_out"], a)
    check("... naming each: start, sizes, reason", all("on 400 messages, replaces 330: no match" in a.get(k, "")
                                                       for k in ("curation_1", "curation_2")) and a["tokens"] == 173000, a)
    check("... and it is persistent: a plain 200 does not clear it", KIND in srv._PERSISTENT_ALARMS)
    srv._prefix_used(("sess-one", "agent-7"))
    still = kind()
    srv._prefix_used(ME)
    check("a subagent's prefix does not clear it, the first main turn with a prefix does", still == KIND and kind() is None
          and srv._standing is None)
    miss()
    check("... and counting starts again", kind() is None)
    fresh()
    for why, kw in (("evicted from the store", {"stored": False}), ("match refused", {"_refused_for": {"h0"}}),
                    ("its prefix, instruction files included, is no smaller", {"why": "its prefix, instruction files included, is no smaller than what it replaces"})):
        fresh()
        miss(**kw), miss(**kw)
        check(f"the reason is named: {why}", why in (srv._alarm or {}).get("curation_2", ""), srv._alarm)

    for what, kw in (("a fork or another session goes on instead", {"who": ("sess-two", "")}),
                     ("only subagents speak", {"who": ("sess-one", "agent-7")}),
                     ("a /compact (another first message)", {"hashes": ["compacted"] + H[1:300]}),
                     ("a rewind (a shorter history)", {"hashes": H[:300]}),
                     ("tags discarded the result, or it failed", {"forget": True}),
                     ("it is still running, or found nothing to evict", {"promoted": False}),
                     ("a probe, or a request the upstream refused", {"turn": False})):
        fresh()
        for _ in range(3):
            miss(**kw)
        check(f"no alarm: {what}", kind() is None and srv._standing is None, srv._alarm)
    fresh()
    for _ in range(3):                                    # the mind goes quiet after each: no request at all
        srv._watch_landing({"prefix": [{}]}, H[:400], ME)
    check("no alarm: the mind goes quiet, or the session ends", kind() is None)
    fresh()
    miss()
    srv._conversation_seen(ME, ["compacted"] + H[1:100], True)
    srv._watch_landing({"prefix": [{}]}, ["compacted"] + H[1:100], ME)
    srv._note_raw(srv._landing_over(ME), ME, ["compacted"] + H[1:120], 50000, True, "no match")
    check("no alarm: one before a /compact and one after it are not two in a row", kind() is None)

    # The first message changes with every request (review D).
    fresh()
    for k in range(2):
        miss(hashes=[f"first-{k}"] + H[1:])
    check("a history whose first message changes with every request raises it, and the reason says so", kind() == KIND
          and "the first message of the history is another one" in srv._alarm["curation_2"], srv._alarm)
    # Its end (review C).
    small = ["compacted"] + H[1:50]
    srv._conversation_seen(ME, small, False)
    a = kind()
    srv._conversation_seen(ME, small, True)
    check("it ends when the conversation starts anew (a /compact), not at a side call of the same session", a == KIND and kind() is None, (a, kind()))
    for what, who in (("a main loop", ME), ("a subagent", ("sess-one", "agent-7"))):
        fresh()
        for _ in range(2):
            e = srv.store.add()
            e.update(prefix=[{}], original_hashes=["x"])
            srv._watch_landing(e, H[:400], who)
            srv._note_raw(srv._landing_over(who), who, H, 173000, True, "no match")
        a = kind()
        srv._conversation_seen(("another", ""), H, True)
        b = kind()
        srv._conv(who)["seen"] -= srv.CONVERSATION_GONE + 1
        srv._conversation_seen(("another", ""), H, True)
        check(f"it ends an hour after {what} was last seen, whoever speaks", (a, b, kind()) == (KIND, KIND, None), (a, b, kind()))
    # A stored prefix the tags layer removes at op time (private-recurate) is not a landing that failed.
    fresh()
    e = srv.store.add()
    e.update(prefix=[{"role": "user", "content": "p"}, {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_P", "name": "x", "input": {}}]}],
             original_hashes=["x"])
    srv._watch_landing(e, H[:400], ME)
    srv._recurate_prune([], [], {"toolu_P"})
    check("_recurate_prune forgets the landing of what it removes", not any(x is e for x in srv.store.compressions) and srv._conv(ME)["watch"] is None)

    # The one slot.
    fresh()
    srv._raise_alarm("curation failing", kind="curation-failing")
    miss(), miss()
    a = dict(srv._alarm)
    check("another alarm keeps the slot and names this one beside it", a["kind"] == "curation-failing" and a["also"] == KIND
          and "curation_2" in a["also_detail"], a)
    srv._clear_alarm()
    check("... when that one clears, this one takes the slot", kind() == KIND and "also" not in srv._alarm)
    srv._raise_alarm("model-leak", kind="model-leak")
    a = dict(srv._alarm)
    srv._prefix_used(ME)
    check("a later alarm takes the slot from it and still shows it; a prefix clears only this one",
          a.get("also") == KIND and kind() == "model-leak" and "also" not in srv._alarm, (a, srv._alarm))
    srv._clear_alarm()
    check("... and it does not come back", kind() is None)
    fresh()


# ---- part 2 -------------------------------------------------------------------------------
TRIG, TARG = 130000, 75000              # the trace's trigger was 100k: here a landing must not start the next cycle itself
CEIL = int(TARG * 1.25)
SAY = {"extra": 18000}                  # tokens nobody can evict and no character shows
rec = tp.Recorder(tokens_for_body=lambda ms: honest(ms) + SAY["extra"])


def log_of(name):
    p = root / name / "debug.log"
    return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""


def story(name, tree, late, extra=14000, cycles=3):
    """`cycles` curations; during each, one turn of each size in `late` (tokens) arrives. (`extra` was 18,000 until
    2026-12-27: the first landing was then truly 2,700 over the ceiling, which the estimate passed and the count did not.)"""
    SAY["extra"] = extra
    m = Mind(root, name, None, rec, PROCS, tree=tree, trigger=TRIG, target=TARG,
             env={"FERRY_TEST_HOOKS": "1", "FERRY_TEST_SLOW_CURATION": "4", "ROLLING_CONTEXT_MIN_INTERVAL": "0"})
    m.hist = work(250, "old", chars=4400) + [user("go")]
    landed = []
    for c in range(1, cycles + 1):
        m.send()                                          # over the trigger: curation c starts
        for i, size in enumerate(late):
            m.hist += [asst("ok"), user(f"late {c}.{i} " + "word " * (size * 4 // 5))]
            m.send()                                      # while it runs: the body as it was
        tp.wait_until(lambda: log_of(name).count("[BG] Compression ready") >= c
                      or "CURATION DISABLED" in log_of(name), timeout=60)
        m.hist += [asst("r"), user(f"landed {c}")]
        n = len(m.rows("request"))
        landed.append(honest(m.send()) + extra)
        tp.wait_until(lambda: len(m.rows("request")) > n)
        m.hist += [asst("ok")] + work(48, f"n{c}", chars=4400) + [user("go")]
    rows = [[x for x in tp.marks(r) if x.startswith(("landing=", "late="))] for r in tp.request_rows(m.data)]
    o = {"landed": landed, "marks": [x for x in rows if x], "locked": tp.health(m.px.port).get("curation_locked_out"),
         "held": sum(any(x in (g["note"] or "") for x in ("already running", "has not landed yet")) for g in m.rows("gate")), "ready": log_of(name).count("[BG] Compression ready"),
         "strikes": [ln.split("] ", 1)[-1].strip()[:170] for ln in log_of(name).splitlines() if "-- strike " in ln]}
    m.stop()
    return o


def never_matches():
    """A history whose old messages change with every request: no stored chain ever fits."""
    SAY["extra"] = 0
    m = Mind(root, "never", None, rec, PROCS, trigger=20000, target=12000,
             env={"ROLLING_CONTEXT_MIN_INTERVAL": "0", "ROLLING_CONTEXT_LANDING_TIMEOUT": "1"})

    def view(k):
        return [user("the first message stays"), asst("ok")] + [
            dict(x, content=f"PAGETEXT stamp {k} " + x["content"]) if x["role"] == "user" else x
            for x in work(100, "w", chars=1100)] + [user("go")]

    def ask(hist):
        n = len(m.rows("request"))
        m.hist = hist
        w = m.send()
        tp.wait_until(lambda: len(m.rows("request")) > n)
        return w

    def ready(c):
        return tp.wait_until(lambda: log_of("never").count("[BG] Compression ready") >= c, timeout=60)

    o = {"raw": [], "alarm": []}
    for k in (1, 2, 3):
        o["raw"].append(ask(view(k)) == m.hist)
        o["alarm"].append((tp.health(m.px.port).get("alarm") or {}).get("kind"))
        o["ready"] = ready(k)
        time.sleep(1.2)                                   # past the landing timeout: the next request curates again
    h = tp.health(m.px.port)
    o["seen"], o["locked"] = h.get("alarm") or {}, h["curation_locked_out"]
    o["rows"] = sum("kind=curation-not-landing" in (x["note"] or "") for x in m.rows("alarm"))
    o["status"] = json.loads((m.data / "status.json").read_text(encoding="utf-8"))
    o["strikes"] = log_of("never").count("-- strike ")     # before curation 3 lands: that is a real landing, judged as one
    w = ask(view(3) + [asst("answer"), user("next")])     # the history stops changing: curation 3 fits
    o["landed"] = len(w) < len(m.hist)
    tp.wait_until(lambda: tp.health(m.px.port).get("alarm") is None, timeout=5)
    o["after"] = tp.health(m.px.port).get("alarm")
    m.stop()
    return o


try:
    detector()
    not_landing()
    old_tree, sha = tp.history_tree_before(root, "old", "_watch_landing", "proxy/server.py")
    check(f"the control tree is the parent of the change, from history ({str(sha)[:10]})", old_tree is not None, sha)

    print("\n2. a real proxy")
    for name, late, what in (("one", [18000], "one large turn during every curation (the traced shape)"),
                             ("two", [9000, 9000], "a slow curation, two late turns during each")):
        o = story(name, REPO, late)
        check(f"{what}: setup, every late turn was held by a running curation and every landing reads over {CEIL:,}",
              o["ready"] == 3 and o["held"] >= 3 * len(late) and all(x > CEIL for x in o["landed"]), o)
        nets = [int(x[0].split("=")[1]) for x in o["marks"]]
        check(f"{what}: zero strikes, no lockout; three landings, net {nets}",
              not o["strikes"] and not o["locked"] and len(nets) == 3 and all(0 < n <= CEIL for n in nets), o)
    o = story("one-old", old_tree, [18000])
    check("CONTROL (the tree before): the same story strikes three times and locks curation out",
          len(o["strikes"]) == 3 and o["locked"] is True, o)
    o = story("over", REPO, [4000], extra=55000)
    check("CONTROL: a floor that keeps every landing over the target, a late turn each time: three strikes, lockout",
          len(o["strikes"]) == 3 and o["locked"] is True and all("curation landed at" in x for x in o["strikes"]), o)
    print("\n3. a history no stored chain ever matches")
    o = never_matches()
    check("three curations, every request raw, no strike and no lockout", o["ready"] and all(o["raw"]) and not o["strikes"]
          and o["locked"] is False, o)
    check("the alarm stands after the second unused curation, once", o["alarm"][:2] == [None, None] and o["rows"] == 1
          and o["seen"].get("kind") == "curation-not-landing" and "no match" in o["seen"].get("curation_1", "")
          and o["seen"]["curation_1"] != o["seen"]["curation_2"], o)
    check("... in status.json too, and with no page text in it", o["status"].get("kind") == "curation-not-landing"
          and "PAGETEXT" not in json.dumps([o["status"], o["seen"]]), o["status"])
    check("the first turn that carries a prefix clears it", o["landed"] and o["after"] is None, (o["landed"], o["after"]))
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
