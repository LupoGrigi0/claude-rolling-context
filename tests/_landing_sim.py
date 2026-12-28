"""A world for the landing rule: one tree's REAL request handler in this process, a virtual clock, a gate on
the curation thread, and a stub upstream that knows the true tokens of every message. After every curation
the truth is known: how large the request that carries its prefix is without what arrived after it started.

From the adversarial review of the rule (2026-12-26), rewritten for the suite. Run by test_fair_landing_sim.py
once per tree:  python3 tests/_landing_sim.py <tree> <work dir> [lanes | two | counts]   -> one JSON object on the
last line. `lanes` and `two` are the stories of test_two_lanes.py, `counts` those of test_late_by_count.py.

Message sizes are declared, not counted: each message starts with a mark <stream.number>, and TOK says how
many tokens it really has. That is how images, thinking and dense text get a size no character shows.
"""
import http.client
import importlib.util
import json
import logging
import os
import random
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TREE, WORK = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
STORIES = sys.argv[3] if len(sys.argv) > 3 else "landing"
TRIGGER, TARGET = 40000, 30000
CEILING = TARGET * 1.25
TOK = {}                                  # mark -> true tokens
THOUGHT = {}                              # mark -> how many of them are thinking
FORGETS = [False]                         # the provider drops the thinking of finished turns (some models do)
BODIES = []                               # ((session, agent), body) as the upstream received them
MARK = re.compile(r"<\d+\.\d+>")
FRAME = re.compile(r"<frame (\d+)>")      # the system text of every request says what it and the tools weigh


def tokens_of(msg):
    c = msg["content"]
    text = c if isinstance(c, str) else next((b["text"] for b in c if b.get("type") == "text"), "")
    m = MARK.match(text)
    return TOK[m[0]] if m else len(text) // 3


def weights(msgs):
    """The true tokens of each message on this wire."""
    out = [tokens_of(m) for m in msgs]
    if FORGETS[0]:
        begun = max((i for i, m in enumerate(msgs) if m["role"] == "user" and not (
            isinstance(m["content"], list) and any(b.get("type") == "tool_result" for b in m["content"]))), default=0)
        for i, m in enumerate(msgs[:begun]):
            mark = isinstance(m["content"], list) and next((MARK.match(b["text"]) for b in m["content"] if b.get("type") == "text"), None)
            out[i] -= THOUGHT.get(mark[0], 0) if mark else 0
    return out


def total_of(body):
    return int(FRAME.match(body["system"][0]["text"])[1]) + sum(weights(body["messages"]))


class Quiet(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass


class Stub(Quiet):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        who = (self.headers.get("X-Claude-Code-Session-Id", ""), self.headers.get("x-claude-code-agent-id", ""))
        BODIES.append((who, body))
        events = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "m", "content": [],
                   "usage": {"input_tokens": total_of(body), "output_tokens": 1}}},
                  {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}}, {"type": "message_stop"}]
        out = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


stub = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=stub.serve_forever, daemon=True).start()
for key in list(os.environ):
    if key.startswith(("ROLLING", "FERRY", "ANTHROPIC", "CLAUDE")):
        del os.environ[key]
os.makedirs(WORK + "/home/.claude")
os.makedirs(WORK + "/data")
os.environ.update(HOME=WORK + "/home", USERPROFILE=WORK + "/home", CLAUDE_CONFIG_DIR=WORK + "/home/.claude", FERRY_DATA=WORK + "/data",
                  ROLLING_CONTEXT_CURATION="ferry", ROLLING_CONTEXT_PORT="1", ROLLING_CONTEXT_HOME=WORK,
                  ROLLING_CONTEXT_UPSTREAM=f"http://127.0.0.1:{stub.server_port}", ROLLING_CONTEXT_LOG=WORK + "/debug.log",
                  ROLLING_CONTEXT_TRIGGER=str(TRIGGER), ROLLING_CONTEXT_TARGET=str(TARGET), FERRY_ALLOW_CLAUDE_MODELS="1")
if STORIES == "two":
    os.environ["FERRY_TAGS_JSON"] = json.dumps({"enabled": True, "kill_switch": WORK + "/no-switch", "capacity_margin_tokens": 1000})
sys.dont_write_bytecode = True
sys.path.insert(0, TREE + "/proxy")
spec = importlib.util.spec_from_file_location("srv", TREE + "/proxy/server.py")
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)
LOG = []


class Clock:
    now = 1e6

    def __getattr__(self, name):
        return getattr(time, name)

    def monotonic(self):
        return Clock.now

    def time(self):
        return Clock.now


class Keep(logging.Handler):
    def emit(self, rec):
        if rec.levelno >= logging.INFO:
            LOG.append(rec.getMessage())


srv.time = Clock()
srv.log.handlers, srv.log.propagate = [Keep()], False
srv.log.setLevel(logging.INFO)
BUSY, IDLE = [0], threading.Condition()    # requests whose handler is still at work after the client has its answer
_post = srv.ProxyHandler.do_POST


def do_post(self):
    try:
        _post(self)
    finally:
        with IDLE:
            BUSY[0] -= 1
            IDLE.notify_all()


srv.ProxyHandler.do_POST = do_post
srv.ProxyHandler.log_message = lambda *a: None
proxy = srv.ThreadedHTTPServer(("127.0.0.1", 0), srv.ProxyHandler)
threading.Thread(target=proxy.serve_forever, daemon=True).start()
GATE = threading.Event()                  # closed: a curation has started and does not finish
CURATIONS = []                            # {"count", "prefix", "judged", "net", "stream"}
_background = srv._do_background_compression


def background(entry, messages, auth, **kw):
    c = {"count": len(kw["raw_hashes"][1]), "prefix": None, "judged": False}
    CURATIONS.append(c)
    GATE.wait(30)
    _background(entry, messages, auth, **kw)
    done = entry.get("pending") or entry.get("prefix")
    c["prefix"] = done[0]["content"] if done else None


srv._do_background_compression = background


def fresh(seed):
    """Another world: nothing stored, no strike, no alarm, 28 hours later."""
    GATE.set()
    settle()
    srv.store._compressions = []
    for x in (CURATIONS, LOG, BODIES):
        x.clear()
    if hasattr(srv, "_conversations"):
        srv._conversations.clear()
    else:
        srv._not_landed.clear()
        srv._convergence.update(watch=None, strikes=0, locked_out=False, floor_at_lockout=None, raw_at_lockout=None, lockout_note=None)
    for lane in (srv._hysteresis, getattr(srv, "_helpers", None), srv._convergence):
        if lane is not None:
            lane.update(awaiting=False, awaiting_since=0.0, last_cycle_at=0.0, recent=[], last_trigger_ctx=None, failed_at=0.0, failures=0)
    srv._compression_failed_at = srv._curation_failures = 0           # (before there were lanes)
    getattr(srv, "_side_held", {}).clear()
    srv._standing = srv._alarm = None
    srv._session_tools.clear()
    Clock.now += 1e5
    return random.Random(seed)


def settle():
    for e in list(srv.store.compressions):
        if e.get("thread") is not None and GATE.is_set():
            e["thread"].join(20)


class Stream:
    """One conversation. `frame`: tokens of system and tools; `hidden`: tokens of thinking in each reply and of an
    image in each user turn (low, high), which no character shows."""
    number = 0

    def __init__(self, R, session, agent="", frame=8000, turn=(500, 3000), hidden=(0, 0), density=3.5, roles=("user", "assistant"), loop=0.0):
        self.loop = loop                                  # how many of its turns answer a tool instead of beginning anew
        self.roles = roles                                # whose messages have hidden tokens: an image, thinking
        Stream.number += 1
        self.id, self.R, self.who, self.turn, self.hidden, self.density = Stream.number, R, (session, agent), turn, hidden, density
        self.n, self.hist, self.at = 0, [], None
        self.resize(frame)

    def resize(self, frame):
        self.system = f"<frame {frame}>" + "S" * int(frame * 3.5)

    def message(self, role, tokens, hidden=0):
        self.n += 1
        hidden = hidden if role in self.roles else 0
        mark = f"<{self.id}.{self.n}>"
        TOK[mark] = tokens + hidden
        THOUGHT[mark] = hidden if role == "assistant" else 0
        blocks = [{"type": "text", "text": mark + "word sum " * int(tokens * self.density / 9)}]
        if hidden and role == "user":
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}})
        elif hidden:
            blocks.insert(0, {"type": "thinking", "thinking": "", "signature": "s"})
        return {"role": role, "content": blocks}

    def grow(self):
        """A reply and the next user turn."""
        low, high = self.hidden
        if self.hist:
            self.hist.append(self.message("assistant", self.R.randint(20, 200), self.R.randint(low, high)))
        self.hist.append(self.message("user", self.R.randint(*self.turn), self.R.randint(low, high)))
        if self.loop and len(self.hist) > 1 and self.R.random() < self.loop:
            use = f"toolu_{self.id}_{self.n}"
            self.hist[-2]["content"].append({"type": "tool_use", "id": use, "name": "Bash", "input": {}})
            self.hist[-1]["content"].insert(0, {"type": "tool_result", "tool_use_id": use, "content": "ok"})


TOOLS = [{"name": n, "description": "d", "input_schema": {"type": "object"}} for n in ("Bash", "Read", "Edit")]


def post(s, seconds, system, tools, messages):
    """One request of this conversation, answered, and everything after the answer done."""
    Clock.now += seconds
    body = json.dumps({"model": "claude-opus-5-5", "stream": True, "max_tokens": 10, "system": [{"type": "text", "text": system}],
                       "tools": tools, "messages": messages}).encode()
    head = {"content-type": "application/json", "x-api-key": "k", "X-Claude-Code-Session-Id": s.who[0]}
    if s.who[1]:
        head["x-claude-code-agent-id"] = s.who[1]
    with IDLE:
        BUSY[0] += 1
    con = http.client.HTTPConnection("127.0.0.1", proxy.server_port, timeout=30)
    con.request("POST", "/v1/messages?beta=true", body, head)
    con.getresponse().read()
    con.close()
    with IDLE:
        IDLE.wait_for(lambda: BUSY[0] == 0, 20)
    settle()


def side_calls(s):
    """What Claude Code sends beside a turn, under the same session: a title over one message, and a call over the
    whole history without the tools, which weigh most of the frame."""
    post(s, 1, "<frame 300>title", [], [s.message("user", 100)])
    post(s, 1, "<frame 3000>" + "S" * 9000, [], s.hist)


def send(s, seconds):
    """A turn of its own loop; then the truth about it."""
    post(s, seconds, s.system, TOOLS, s.hist)
    _who, wire = BODIES[-1]
    first = wire["messages"][0]["content"]
    c = next((x for x in CURATIONS if x["prefix"] is not None and x["prefix"] == first), None)
    if c is not None and not c["judged"]:
        late = {MARK.match(next(b["text"] for b in m["content"] if b["type"] == "text"))[0] for m in s.hist[c["count"]:]}
        off = sum(n for m, n in zip(wire["messages"], weights(wire["messages"])) if isinstance(m["content"], list)
                  and any(b.get("type") == "text" and (MARK.match(b["text"]) or [None])[0] in late for b in m["content"]))
        c.update(judged=True, stream=s.id, net=total_of(wire) - off)
    return c


def step(s, seconds=100, late=0):
    """A turn; if it starts a curation, `late` more turns arrive before that is done."""
    s.grow()
    n = len(CURATIONS)
    GATE.clear()
    send(s, seconds)
    for _ in range(late if len(CURATIONS) > n else 0):
        s.grow()
        send(s, 5)
    GATE.set()
    settle()


def lockouts():
    return sum("CURATION DISABLED ***" in x for x in LOG)


def locked(s):
    """Is THIS conversation locked out? (Before each had its own: any lockout is everybody's.)"""
    own = getattr(srv, "_conversations", None)
    return srv._convergence["locked_out"] if own is None else bool(own.get(s.who, {}).get("locked_out"))


def over(s, n=3):
    """The truth: this conversation's last n landings were all over the ceiling."""
    mine = [c["net"] for c in CURATIONS if c["judged"] and c.get("stream") == s.id]
    return len(mine) >= n and all(x > CEILING for x in mine[-n:])


def alarm():
    return (srv._alarm or {}).get("kind"), (srv._alarm or {}).get("also")


def warm(streams):
    """Each has a prefix of its own: a mind that has been at work for a while."""
    for _ in range(120):
        for s in streams:
            step(s)
        if all(any(c.get("stream") == s.id for c in CURATIONS) for s in streams):
            return True
    return False


# ---- the scenarios ----------------------------------------------------------------------------------
def turns(agent, thrash, n=60):
    """Two conversations take turns, one every 100 s. `thrash`: which of them get a frame over the ceiling."""
    out = []
    for seed in (1, 2, 3):
        R = fresh(seed)
        two = [Stream(R, "main"), Stream(R, "main" if agent else "other", "agent-1" if agent else "")]
        ok, start = warm(two), len(CURATIONS)
        for k in thrash:
            two[k].resize(39000)
        for _ in range(n):
            for s in two:
                step(s)
            if lockouts() and len(thrash) < 2 or lockouts() > 1:
                break
        well = next((s for k, s in enumerate(two) if k not in thrash), None)
        state = [locked(s) for s in two]
        if well is not None:                              # afterwards: is the healthy one still curated?
            before = len(CURATIONS)
            for _ in range(60):
                step(well)
        out.append({"ready": ok, "curations": len(CURATIONS) - start if well is None else before - start, "locked": state,
                    "goes_on": None if well is None else len(CURATIONS) - before})
    return out


def with_side_calls():
    """A mind over the ceiling, with side calls after every turn. -> when it was locked out, and what became of that."""
    out = []
    for seed in (1, 2, 3):
        R = fresh(seed)
        s = Stream(R, "main")
        ok = warm([s])
        s.resize(39000)
        start, n = len(CURATIONS), None
        for _ in range(40):
            GATE.clear()                                  # the side calls arrive while a curation runs, and after it
            s.grow()
            send(s, 100)
            side_calls(s)
            GATE.set()
            settle()
            side_calls(s)
            if locked(s):
                n = len(CURATIONS) - start
                break
        small = sum("below target" in x for x in LOG)
        for _ in range(5):
            side_calls(s)
        out.append({"ready": ok, "locked_after": n, "still": locked(s), "ended_by_a_small_one": sum("below target" in x for x in LOG) - small})
    return out


def hidden():
    """A frame over the ceiling, thinking and screenshots in every turn, three late turns during each curation."""
    out = []
    for seed in (1, 2, 3, 4):
        R = fresh(seed)
        s = Stream(R, "main", hidden=(500, 2500), turn=(300, 1500))
        ok = warm([s])
        s.resize(39000)
        start, truth = len(CURATIONS), None
        for _ in range(150):
            step(s, late=3)
            if truth is None and over(s):
                truth = len(CURATIONS) - start
            if locked(s):
                break
        out.append({"ready": ok, "truth": truth, "locked_after": len(CURATIONS) - start if locked(s) else None})
    return out


def verdicts(roles, tokens):
    """A mind near the ceiling whose turns all carry tokens that no character shows (an image in the user's, thinking in the
    reply), three late turns during each curation. The strikes are taken back each time: every landing gets a verdict.
    -> how many were truly over and passed as good, truly under and struck; median of (judged - true)."""
    out = {"over": 0, "passed": 0, "under": 0, "struck": 0, "off": 0}
    off = []
    for frame in (20000, 24000, 27000):
        for seed in (1, 2):
            s = Stream(fresh(seed), "main", hidden=(tokens, tokens), turn=(300, 1500), roles=roles)
            warm([s])
            s.resize(frame)
            told = sum(c["judged"] for c in CURATIONS)
            for _ in range(30):
                step(s, late=3)
                own = getattr(srv, "_conversations", None)
                rec = srv._convergence if own is None else own[s.who]
                rec.update(strikes=0, locked_out=False)
                judged = [c for c in CURATIONS if c["judged"]]
                if len(judged) == told + 1:
                    true, said = judged[-1]["net"], rec["last_landing"]
                    off.append(said - true)
                    out["over" if true > CEILING else "under"] += 1
                    out["passed"] += true > CEILING >= said
                    out["struck"] += said > CEILING >= true
                told = len(judged)
    out["off"] = sorted(off)[len(off) // 2]
    return out


def rewrite(s, i):
    """Message i is another one with every request."""
    if len(s.hist) > i:
        m = s.hist[i]
        s.hist[i] = dict(m, content=[dict(b, text=b["text"] + "z") if b["type"] == "text" else b for b in m["content"]])


def unused(i, agent=""):
    """-> (the stream, curations until the alarm or None)."""
    R = fresh(5 + i)
    s = Stream(R, "main", agent, turn=(1500, 3000))
    for _ in range(80):
        rewrite(s, i)
        step(s)
        if "curation-not-landing" in alarm():
            return s, len(CURATIONS)
    return s, None


def never_used():
    out = {"first_message": unused(0)[1]}
    s, n = unused(2)
    s.hist = []
    s.grow()
    send(s, 100)
    out["old_message"], out["after_compact"] = n, alarm()[0]
    _s, n = unused(2, "agent-1")
    mind = Stream(random.Random(9), "main", frame=4000, turn=(100, 300))
    kinds = []
    for _ in range(10):                                   # the helper is finished; the mind works on, small
        mind.grow()
        send(mind, 600)
        kinds.append(alarm()[0])
    out["helper"], out["helper_gone"] = n, kinds
    return out


def lockouts_of(s):
    """How often THIS conversation was locked out. (Before each had its own, no line named one: any is everybody's.)"""
    name = f"[session {s.who[0][:8]}{' agent ' + s.who[1][:8] if s.who[1] else ''}]"
    return sum("CURATION DISABLED ***" in x and (name in x or not hasattr(srv, "_conversations")) for x in LOG)


def worlds(seeds):
    """Random worlds of one to three conversations, healthy and not. What was said against what was true. Missed: five true
    landings in a row over the ceiling without a lockout (three make one; two more for those as near the ceiling as the
    estimate is exact). Counted from the last lockout: one that has grown is let go for another try (_thrash_maybe_clear,
    exit 2) and has three strikes again. (Until 2026-12-27 this counted across lockouts, and called ten minds missed that
    had each been locked out twice, after three landings each time.)"""
    out = {"false": [], "missed": [], "locked": 0, "again": 0, "errors": 0}
    for seed in seeds:
        R = fresh(1000 + seed)
        streams = [Stream(R, "main")]
        streams += [Stream(R, *R.choice([("main", f"agent-{k}"), (f"other-{k}", "")])) for k in range(R.choice([0, 1, 1, 2]))]
        for s in streams:
            s.resize(int(TARGET * R.choice([.1, .3, .5, .5, 1.3])))
            s.hidden, s.density = R.choice([(0, 0), (0, 0), (0, 1500)]), R.choice([3.0, 3.5, 4.0])
        wait, late = R.choice([10, 60, 100, 200]), R.choice([0, 0, 1, 2])
        said, run, locks, told = {s.id: False for s in streams}, {s.id: 0 for s in streams}, {s.id: 0 for s in streams}, 0
        for _ in range(110):
            s = R.choice(streams)
            step(s, R.uniform(.5, 1.5) * wait, late if R.random() < .5 else 0)
            for x in streams:
                now = locked(x)
                if now and not said[x.id]:
                    out["locked"] += 1
                    if not over(x):
                        out["false"].append([seed, x.who, [c["net"] for c in CURATIONS if c.get("stream") == x.id][-3:]])
                said[x.id] = now
            judged = [c for c in CURATIONS if c["judged"]]
            for c in judged[told:]:
                run[c["stream"]] = run[c["stream"]] + 1 if c["net"] > CEILING else 0
            told = len(judged)
            for x in streams:
                if lockouts_of(x) > locks[x.id]:
                    locks[x.id], run[x.id] = lockouts_of(x), 0
                    out["again"] += locks[x.id] > 1
            gone = [x.who for x in streams if run[x.id] >= 5]
            if gone:
                out["missed"].append([seed, gone])
                break
        out["errors"] += sum("Traceback" in x or "Upstream error" in x for x in LOG)
    return out


# ---- `late` by the provider's counts --------------------------------------------------------------------
def window(trigger, target):
    global TRIGGER, TARGET, CEILING
    TRIGGER, TARGET, CEILING = trigger, target, target * 1.25
    srv.TRIGGER_TOKENS, srv.TARGET_TOKENS = trigger, target
    srv.compressor.trigger_tokens, srv.compressor.target_tokens = trigger, target


def near(frames, seeds, steps, late=3, **kw):
    """Landings around the ceiling. -> [[true, judged], ...], and how often `late` was from counts."""
    pairs = []
    by = 0
    for share in frames:
        for seed in seeds:
            s = Stream(fresh(seed), "main", **kw)
            warm([s])
            s.resize(int(TARGET * share))
            told = sum(c["judged"] for c in CURATIONS)
            for _ in range(steps):
                step(s, late=late)
                own = srv._conversations[s.who]
                own.update(strikes=0, locked_out=False)
                judged = [c for c in CURATIONS if c["judged"]]
                if len(judged) == told + 1:
                    pairs.append([int(judged[-1]["net"]), own["last_landing"]])
                told = len(judged)
            by += sum("by count)" in x for x in LOG)
    return {"ceiling": CEILING, "pairs": pairs, "by_count": by}


def far(share, seeds, steps, late=3, **kw):
    """-> for each seed: curations from the moment the frame has this size until the lockout, or None."""
    out = []
    for seed in seeds:
        s = Stream(fresh(seed), "main", **kw)
        warm([s])
        s.resize(int(TARGET * share))
        start = len(CURATIONS)
        for _ in range(steps):
            step(s, late=late)
            if locked(s):
                break
        out.append(len(CURATIONS) - start if locked(s) else None)
    return out


def counts():
    out = {}
    small = dict(turn=(300, 1500))
    mid = dict(turn=(800, 4000), loop=0.7)
    big = dict(turn=(6000, 24000), loop=0.7)
    think, both = dict(hidden=(500, 3000), roles=("assistant",)), dict(hidden=(500, 4000))
    window(40000, 30000)
    out["small, thinking"] = near((.67, .8, .9), (1, 2), 25, **small, **think)
    out["small, text only"] = near((.9, 1.0, 1.1), (1, 2), 25, **small)
    window(100000, 75000)
    out["200k, thinking and images"] = near((.8, .9, 1.0), (1, 2), 25, **mid, **both)
    FORGETS[0] = True
    out["200k, thinking that is dropped"] = near((.95, 1.03, 1.1), (1, 2, 3), 25, **mid, **think)
    out["200k, dropped, far"] = far(1.35, (1, 2), 60, **mid, **think)
    FORGETS[0] = False
    out["200k, far"] = far(1.35, (1, 2), 60, **mid, **both)
    out["200k, healthy"] = far(.3, (1, 2), 60, **mid, **both)
    window(800000, 600000)
    large = dict(hidden=(4000, 24000))
    out["1M, thinking and images"] = near((.8, .9, 1.0), (1,), 24, **big, **large)
    out["1M, far"] = far(1.35, (1,), 40, **big, **large)
    out["1M, healthy"] = far(.3, (1,), 40, **big, **large)
    out["errors"] = sum("Traceback" in x or "Upstream error" in x for x in LOG)
    return out


# ---- two lanes: a main loop and its helpers -------------------------------------------------------------
def size(s):
    return int(FRAME.match(s.system)[1]) + sum(map(tokens_of, s.hist))


def brink(s, room=1500):
    """A history just under the trigger, sent once."""
    while size(s) < TRIGGER - room:
        s.grow()
    send(s, 1)


def push(s, tokens):
    """One large turn: over the trigger now."""
    s.hist += [s.message("assistant", 100), s.message("user", tokens)]


def started():
    time.sleep(0.05)                                      # (a new thread's first instruction)
    return len(CURATIONS)


def wait_of(s, seconds=5):
    """This main loop goes over the trigger. -> how long until its curation starts, and what it was told meanwhile."""
    n, at, waited = started(), len(LOG), 0
    push(s, 12000)
    send(s, seconds)
    while started() == n and waited < 600:
        s.grow()
        send(s, 20)
        waited += 20
    return {"waited": waited, "size": size(s), "held": sorted({x.split("HOLDING", 1)[1][3:45] for x in LOG[at:] if "HOLDING" in x})}


def cast(seed, helpers=1):
    """-> (a main loop just under the trigger, helpers whose frame alone is almost the trigger)."""
    R = fresh(seed)
    mind = Stream(R, "main", turn=(300, 900))
    out = [Stream(R, "main", f"agent-{k}", frame=39000, turn=(300, 900)) for k in range(helpers)]
    for h in out:
        for _ in range(8):
            h.grow()
    brink(mind)
    return mind, out


def helper_in_the_way():
    out = {}
    mind, (a, b) = cast(1, 2)                             # the slots are used up
    for _ in range(8):
        step(a, 11)
        step(b, 11)
    out["slots"] = dict(wait_of(mind), helpers=len(CURATIONS) - 1)
    mind, (a,) = cast(2)                                  # it curated and is silent since: no landing
    step(a, 11)
    n = started()
    out["landing"] = dict(wait_of(mind), helpers=n)
    mind, (a,) = cast(3)                                  # its curation is still running
    GATE.clear()
    a.grow()
    send(a, 11)
    n = started()
    push(mind, 12000)
    send(mind, 5)
    out["running"] = {"helpers": n, "both": started() - n == 1}
    GATE.set()
    settle()
    mind, (a,) = cast(4)                                  # its curations fail
    kind = type(srv.compressor)
    real = kind.compress

    def fails(self, messages, *args, **kw):
        if f"<{a.id}." in json.dumps(messages):
            raise RuntimeError("simulated curation fault")
        return real(self, messages, *args, **kw)
    kind.compress = fails
    try:
        step(a, 11)
        out["failing"] = dict(wait_of(mind), failed=sum("[BG] Compression failed" in x for x in LOG))
    finally:
        kind.compress = real
    return out


def side_starts():
    """A whole history over the trigger, without the tools: how many such calls in a row until one starts a curation."""
    mind, _none = cast(5, 0)
    push(mind, 12000)
    trail = []
    for _ in range(5):
        post(mind, 1, "<frame 3000>" + "S" * 9000, [], mind.hist)
        trail.append(started())
    mind, _none = cast(6, 0)
    push(mind, 12000)
    post(mind, 1, "<frame 3000>" + "S" * 9000, [], mind.hist)
    n = started()
    send(mind, 1)
    return {"side_calls": trail, "then_the_loop": [n, started()]}


def index_of(wire):
    first = wire["messages"][0]["content"]
    return first if isinstance(first, str) else "".join(b.get("text", "") for b in first)


def true_lines(wire, s):
    """Every line of the injected index against the archive. -> (lines, what is wrong)."""
    lines, wrong, archive = 0, [], {}
    for ln in index_of(wire).splitlines():
        m = re.match(r"- \[(private, \d+ tokens|\w+)\] (?:(.*) )?→ (archive_\d+\.jsonl)#L(\d+)$", ln)
        if not m:
            continue
        lines += 1
        if m[3] not in archive:
            with open(f"{WORK}/data/archive/{m[3]}", encoding="utf-8") as f:
                archive[m[3]] = [json.loads(x) for x in f]
        rec = archive[m[3]][int(m[4]) - 1]
        text = next(b["text"] for b in rec["content"] if b["type"] == "text")
        if not text.startswith(f"<{s.id}.") or (not m[1].startswith("private") and (
                m[1] != rec["role"] or " ".join(text.split())[:80].rstrip() != (m[2] or "").rstrip())):
            wrong.append(ln[:120])
    return lines, wrong


def two_at_once():
    """A main loop's curation and a helper's, both running; a page of the main loop's is made private meanwhile. The
    main loop's compress() is done first, and the helper's before anything of the first result is read."""
    import subprocess
    R = fresh(7)
    mind, helper = Stream(R, "main", turn=(300, 900)), Stream(R, "main", "agent-1", turn=(300, 900))
    others = [Stream(R, "main", "agent-2", turn=(300, 900)), Stream(R, "other", turn=(300, 900))]
    for s in (mind, helper, *others):
        s.grow()
        s.grow()
        s.hist[2]["content"][0]["text"] = s.hist[2]["content"][0]["text"].replace("word", "SECRETWORD" if s is mind else "PLAINWORD", 1)
        brink(s)
    kind = type(srv.compressor)
    real, done = kind.compress, {True: threading.Event(), False: threading.Event()}

    def ordered(self, messages, *args, **kw):
        mine = f"<{mind.id}." in json.dumps(messages)
        if not mine:
            done[True].wait(20)
        result = real(self, messages, *args, **kw)
        done[mine].set()
        done[not mine].wait(20)
        return result
    kind.compress = ordered
    try:
        GATE.clear()
        for s in (mind, helper, *others):
            push(s, 12000)
            send(s, 5)
        together = started()
        lanes = sorted(str(e.get("lane")) for e in srv.store.compressions if e["thread"] is not None and e["thread"].is_alive())
        r = subprocess.run([sys.executable, TREE + "/proxy/ferry_tag.py", "--data", WORK + "/data", "add", "private", "--grep", "SECRETWORD", *(
            ["--session", mind.who[0]] if "--session" in open(TREE + "/proxy/ferry_tag.py", encoding="utf-8").read() else [])],
                           capture_output=True, text=True, timeout=60)
        mind.grow()
        send(mind, 5)                                     # the op is applied, both still running
        GATE.set()
        settle()
    finally:
        kind.compress = real
        GATE.set()
    out = {"together": together, "lanes": lanes, "queued": (r.stdout + r.stderr)[:200]}
    wires = {}
    for name, s in (("mind", mind), ("helper", helper)):
        s.grow()
        send(s, 5)
        wires[name] = BODIES[-1][1]
        lines, wrong = true_lines(wires[name], s)
        out[name] = {"lines": lines, "wrong": wrong[:3], "secret": "SECRETWORD" in index_of(wires[name]),
                     "private": index_of(wires[name]).count("- [private, ")}
    with open(WORK + "/data/tags.receipts.jsonl", encoding="utf-8") as f:
        out["receipts"] = [json.loads(x).get("outcome") for x in f if '"private"' in x][:3]
    # the archive: every line in exactly one batch, nobody inside while another writes
    adir = WORK + "/data/archive"
    out["ledger"] = []
    for name in sorted(os.listdir(adir)):
        if name.endswith(".jsonl"):
            with open(f"{adir}/{name}", encoding="utf-8") as f:
                n = sum(1 for x in f if json.loads(x))
            with open(f"{adir}/{name}.batches", encoding="utf-8") as f:
                spans = sorted((x["first"], x["last"]) for x in map(json.loads, f))
            out["ledger"].append(bool(spans) and spans[0][0] == 1 and spans[-1][1] == n
                                 and all(a[1] + 1 == b[0] for a, b in zip(spans, spans[1:])))
    out["inside"] = sys.modules["curation"].ARCHIVE_LOCK_STATS["max_inside"]
    # the state file, as the next proxy reads it
    with open(WORK + "/data/proxy-state.json", encoding="utf-8") as f:
        saved = f.read()
    again = srv.CompressionStore(persist_path=WORK + "/data/proxy-state.json")
    out["state"] = {"entries": len(json.loads(saved)), "secret": "SECRETWORD" in saved,
                    "found": [again.find_match(srv._hash_messages(s.hist), s.hist)[1] > 0 for s in (mind, helper)]}
    import csv
    with open(WORK + "/data/metrics.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    out["cycles"] = [x["cycle"] for x in rows if x["event"] == "curation"]
    out["plans"] = len({x["note"] for x in rows if x["event"] == "plan"})
    out["count"] = srv.compressor.compression_count
    return out


if __name__ == "__main__" and STORIES == "lanes":
    print(json.dumps({"in_the_way": helper_in_the_way(), "side": side_starts()}))
elif __name__ == "__main__" and STORIES == "counts":
    print(json.dumps(counts()))
elif __name__ == "__main__" and STORIES == "two":
    print(json.dumps(two_at_once()))
elif __name__ == "__main__":
    print(json.dumps({
        "two_minds": turns(False, (0, 1)), "mind_and_helper": turns(True, (0, 1)),
        "helper_thrashes": turns(True, (1,)), "mind_thrashes": turns(True, (0,)),
        "side_calls": with_side_calls(), "hidden": hidden(), "images": verdicts(("user",), 1500),
        "thinking": verdicts(("assistant",), 1500), "never_used": never_used(), "worlds": worlds(range(24))}))
