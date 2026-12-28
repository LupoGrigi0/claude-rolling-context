#!/usr/bin/env python3
"""thrash-rig-multi.py -- drive ONE Ferry proxy with SEVERAL conversations at once, for hours.

The sibling of thrash-rig.py, which has one conversation: 8 hours of it never showed that two conversations
overwrote each other in the thrash detector (review, 2026-12-26). Here main sessions and subagents run side by
side, each in its own thread at its own speed, with side calls in between. All are healthy but one: its system
text alone is 1.4 x the target, over the thrash ceiling (1.25 x), so no curation can ever land it.

The fake upstream is honest: input_tokens = characters of the body it received (system, tools, messages) // 4.
Ferry keeps its real limits (4 curations in 300 s, 10 s apart, for main sessions and as much for subagents); the
speeds are chosen so that the demand is --load of that in the busier lane. A client /compacts at --max-history-chars; a healthy subagent is finished
after --agent-life turns and a new one takes its place. Nothing here touches a mind.

   python3 thrash-rig-multi.py --hours 8                          # one mind and five subagents, one of them sick
   python3 thrash-rig-multi.py --hours 8 --sick main              # the sick one is a main session
   python3 thrash-rig-multi.py --hours 8 --mains 3                # three main sessions that share the main lane
   python3 thrash-rig-multi.py --turns 1500 --max-cycles 100000   # a quick look, Ferry's cap lifted

PREDICTED END STATE, per conversation:
  - a healthy one is never locked out; it is curated at least 0.6 x as often as its growth asks for; it never
    reaches --window tokens, and is never over the trigger for longer than --max-hold seconds at a stretch;
  - a healthy main session that has the main lane to itself is never over the trigger for longer than its own
    curation takes: the turn that crosses it, the curation, the turn it lands on. Whatever its subagents do;
  - the sick one is locked out within --sick-within of its own curations, and again within as many each time
    its growth ends the lockout (server.py _thrash_maybe_clear, exit 2);
  - no body holds a word of another conversation;
  - /health curation_locked_out only when the sick one is a main session; no curation-not-landing alarm;
and for the proxy: every request 200, no error row but lockouts, the archive whole, memory as in thrash-rig.py: a
run with some 400 curations or more is judged by what each one still costs once the store is full (< 0.1 MB); a shorter one is not.
VERDICT: GREEN if all hold; FAIL naming what does not; NO-VERDICT if the rig could not run.
Hark, 2026-12-26.
"""
import calendar
import argparse
import csv
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(os.environ.get("FERRY_REPO") or Path(__file__).resolve().parent.parent)
ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("--conversations", type=int, default=6, help="how many at once, main sessions and subagents (3 to 90)")
ap.add_argument("--mains", type=int, default=0, help="how many of them are main sessions (default 1; 2 with --sick main)")
ap.add_argument("--sick", choices=("agent", "main"), default="agent", help="which kind the one over the ceiling is")
ap.add_argument("--sick-within", type=int, default=5, help="curations of its own within which the sick one must be locked out")
ap.add_argument("--hours", type=float, default=0, help="stop after this many hours")
ap.add_argument("--turns", type=int, default=0, help="stop after this many turns in all (default 2000 without --hours)")
ap.add_argument("--trigger", type=int, default=100000)
ap.add_argument("--target", type=int, default=75000)
ap.add_argument("--step", type=int, default=200, help="tokens a turn adds")
ap.add_argument("--load", type=float, default=0.6, help="demand for curations, as a share of Ferry's own cap")
ap.add_argument("--max-cycles", type=int, default=4, help="ROLLING_CONTEXT_MAX_CYCLES, Ferry's cap per 300 s")
ap.add_argument("--slow-curation", type=float, default=0, help="seconds every curation is held (FERRY_TEST_HOOKS), so that turns arrive during it")
ap.add_argument("--window", type=int, default=200000, help="tokens no healthy conversation may reach")
ap.add_argument("--max-hold", type=float, default=600, help="longest stretch over the trigger allowed to a healthy one, seconds")
ap.add_argument("--max-history-chars", type=int, default=1500000, help="the client compacts past this")
ap.add_argument("--agent-life", type=int, default=600, help="turns after which a healthy subagent is finished")
ap.add_argument("--sample-secs", type=float, default=60, help="memory/latency sampling period")
ap.add_argument("--seed", type=int, default=1)
ap.add_argument("--json-out", default=None, help="write the verdict as JSON to this path")
ap.add_argument("--keep", action="store_true")
a = ap.parse_args()
if not 3 <= a.conversations <= 90 or a.trigger <= a.target:
    ap.error("3 to 90 conversations, and a trigger above the target")
a.mains = a.mains or (1 if a.sick == "agent" else 2)
if a.mains > (a.conversations + 1) // 2:
    ap.error("at most every second conversation is a main session")
if not a.hours and not a.turns:
    a.turns = 2000
GAP = a.trigger - a.target
CLIENT_ERRORS = 5
TOOLS = [{"name": f"synthetic_tool_{i:02d}", "description": f"Synthetic tool {i}. " + "Use only when needed. " * 6,
          "input_schema": {"type": "object", "properties": {"path": {"type": "string"}, "limit": {"type": "integer"}}, "required": ["path"]}}
         for i in range(20)]

work = Path(tempfile.mkdtemp(prefix="thrash-multi-"))
data, home = work / "data", work / "home"
data.mkdir()
(home / ".claude").mkdir(parents=True)
lock = threading.Lock()                   # what the threads share: the conversations' numbers, the lists below
stop = threading.Event()
fails, samples, latencies, strangers = [], [], [], []


# ---- the conversations -------------------------------------------------------------------------------------------
class Conversation:
    """One place at the table: a main session, or a subagent of the session before it (and its successors)."""
    SPEEDS = (1.0, 0.2, 0.5, 0.33, 0.5, 0.25)

    def __init__(self, i):
        self.i, self.agent = i, i % 2 == 1 or i // 2 >= a.mains
        parent = i - i % 2 if i // 2 < a.mains else 0                 # a subagent is of the session before it, or of the first
        self.session = f"s{parent:02d}-rig0-multi"                    # the first 8 characters are what Ferry names
        self.sick = i == (1 if a.sick == "agent" else 0)
        self.speed = 0.2 if self.sick else self.SPEEDS[i % 6] if i != 1 else 0.33
        self.R = random.Random(a.seed * 1000 + i)
        self.mark = f"@c{i:02d}@"                                     # in every message: whose words these are
        share = 1.4 if self.sick else self.R.uniform(0.05, 0.4)
        self.system = f"{self.mark} " + "Follow the project's conventions. " * int(a.target * share * 4 // 34)
        self.generation = self.turns = self.sides = self.compacts = self.life = 0
        self.prefixes, self.curations = set(), 0                      # what the upstream saw: different prefixes
        self.tokens = self.most = 0                                   # of its own turns, as the upstream counted
        self.over_since, self.longest_over = None, 0.0
        self.compacted_at, self.longest_after = -1e9, 0.0             # over the trigger soon after a /compact: see over()
        self.due, self.latency = 0, []
        self.locked, self.locks = False, []                           # (hours, curations it took)
        self.at_unlock = 0
        self.start()

    def over(self, now):
        """How long it has been over the trigger. Apart, and allowed LANDING_TIMEOUT (90 s): a stretch that begins within that time of a
        /compact. If the /compact comes at the very moment a curation is done, that curation can never land, and Ferry waits it out before it
        starts another (seen once in 325 stretches, 2026-12-27; it takes a client that fills its window again within 90 s)."""
        if self.over_since - self.compacted_at < 90:
            self.longest_after = max(self.longest_after, now - self.over_since)
        else:
            self.longest_over = max(self.longest_over, now - self.over_since)

    @property
    def agent_id(self):
        return f"a{self.i:02d}{self.generation:05d}" if self.agent else ""

    @property
    def name(self):
        return f"{'subagent' if self.agent else 'session'} {self.i}{' (SICK)' if self.sick else ''}"

    def start(self):
        """A history that is already some way on, so that not all of them reach the trigger at once."""
        self.hist, self.n = [], 0
        frame = (len(self.system) + len(json.dumps(TOOLS))) // 4
        full = max(20 * a.step, int(a.trigger * self.R.uniform(0.3, 0.8)) - frame) if not self.sick else 60 * a.step
        for _ in range(full // a.step):
            self.grow()
        self.size = frame + full                                      # a model of its context, for `due`

    def grow(self):
        """The reply to the last turn, and the next one: together --step tokens."""
        half = max(a.step * 2, 60)
        self.n += 1
        if self.hist:
            self.hist.append({"role": "assistant", "content": [{"type": "text", "text": f"{self.mark} g{self.generation} reply {self.n} ".ljust(half, "s")}]})
        self.hist.append({"role": "user", "content": f"{self.mark} g{self.generation} turn {self.n} ".ljust(half, "l")})

    def next_turn(self):
        if self.agent and not self.sick and self.life >= a.agent_life:
            self.generation, self.life = self.generation + 1, 0       # finished; another one is started
            self.over_since = None
            self.start()
        elif sum(len(m["content"]) if isinstance(m["content"], str) else len(m["content"][0]["text"]) for m in self.hist) > a.max_history_chars:
            tail = self.hist[-9:]                                     # a /compact: a summary, and the last few messages
            self.hist = [{"role": "user", "content": f"{self.mark} This session is being continued; summary {self.compacts} " + "z" * 4000},
                         {"role": "assistant", "content": [{"type": "text", "text": f"{self.mark} understood"}]}] + tail
            self.size = (len(self.system) + len(json.dumps(TOOLS)) + 4000) // 4 + 5 * a.step
            self.compacts += 1
            self.compacted_at = time.time()
        self.grow()
        self.life += 1
        self.size += a.step
        if self.size > a.trigger and not self.sick:
            self.due, self.size = self.due + 1, a.target


people = [Conversation(i) for i in range(a.conversations)]
by_header = lambda session, agent: next(c for c in people if c.session == session and c.agent == bool(agent)) if not agent else people[int(agent[1:3])]  # noqa: E731
# Curations wanted per turn: a healthy one grows through trigger - target; the sick one is let go after half of
# that and takes three to be locked out again.
want = max(sum(c.speed * (6 if c.sick else 1) * a.step / GAP for c in people if c.agent == lane) for lane in (False, True))
RATE = min(5.0, a.load * a.max_cycles / 300 / want)          # turns per second of a conversation with speed 1


def hold_limit(c):
    """The longest stretch over the trigger a healthy conversation may show, in seconds."""
    if c.agent or a.mains > 1:
        return a.max_hold                                             # it shares its lane, and the lane's slots
    return 2 * 1.5 / (RATE * c.speed) + a.slow_curation + 5           # two of the longest pauses between its turns, and the curation


# ---- the upstream ------------------------------------------------------------------------------------------------
def size_of(content):
    return len(content) if isinstance(content, str) else sum(len(b.get("text", "")) for b in content)


class Upstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *x):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        body = json.loads(raw)
        c = by_header(self.headers.get("X-Claude-Code-Session-Id", ""), self.headers.get("x-claude-code-agent-id", ""))
        msgs, tools = body.get("messages", []), body.get("tools") or []
        tokens = (sum(size_of(m["content"]) for m in msgs) + size_of(body.get("system") or "") + (len(json.dumps(tools)) if tools else 0)) // 4
        first = msgs[0]["content"] if msgs else ""
        first = first if isinstance(first, str) else "".join(b.get("text", "") for b in first)
        others = {x.decode() for x in re.findall(rb"@c\d\d@", raw)} - {c.mark}
        # A subagent's successor has words of its own (g1, g2 ...). Until 2026-12-27 it said the same as the one before: Ferry
        # rightly matched that one's curation, so no later subagent ever needed one, and a mix-up of the two could not be seen.
        agent = self.headers.get("x-claude-code-agent-id", "")
        others |= {f"{c.mark} g{x.decode()}" for x in re.findall(c.mark.encode() + rb" g(\d+) ", raw) if agent and int(x) != int(agent[3:])}
        with lock:
            if "[ROLLING_CONTEXT_SUMMARY]" in first and hash(first) not in c.prefixes:
                c.prefixes.add(hash(first))
                c.curations += 1
            if tools:
                c.tokens, c.most = tokens, max(c.most, tokens)
            if others:
                strangers.append((c.name, sorted(others)))
        cached = max(tokens - 2000, 0)
        events = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "m", "content": [],
                   "usage": {"input_tokens": tokens - cached, "output_tokens": 1, "cache_read_input_tokens": cached}}},
                  {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                  {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ok"}},
                  {"type": "content_block_stop", "index": 0},
                  {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}}, {"type": "message_stop"}]
        out = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


up = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
up.daemon_threads = True
threading.Thread(target=up.serve_forever, daemon=True).start()

# ---- the proxy ---------------------------------------------------------------------------------------------------
_s = socket.socket()
_s.bind(("127.0.0.1", 0))
PORT = _s.getsockname()[1]
_s.close()
(home / "preferences.json").write_text(json.dumps({"instanceId": "thrash-rig-multi", "ferry": {"port": PORT, "trigger": a.trigger, "target": a.target}}))
env = {k: v for k, v in os.environ.items() if not k.startswith(("ROLLING_CONTEXT_", "FERRY_", "ANTHROPIC_", "CLAUDE_"))}
env.update(HOME=str(home), CLAUDE_CONFIG_DIR=str(home / ".claude"), FERRY_DATA=str(data), ROLLING_CONTEXT_HOME=str(work / "rch"),
           ROLLING_CONTEXT_CURATION="ferry", ROLLING_CONTEXT_PORT=str(PORT), ROLLING_CONTEXT_UPSTREAM=f"http://127.0.0.1:{up.server_port}",
           ROLLING_CONTEXT_LOG=str(work / "proxy.log"), ROLLING_CONTEXT_TRIGGER=str(a.trigger), ROLLING_CONTEXT_TARGET=str(a.target),
           ROLLING_CONTEXT_MAX_CYCLES=str(a.max_cycles), FERRY_ALLOW_CLAUDE_MODELS="1", PYTHONFAULTHANDLER="1")
if a.max_cycles > 4:
    env["ROLLING_CONTEXT_MIN_INTERVAL"] = "0"
if a.slow_curation:
    env.update(FERRY_TEST_HOOKS="1", FERRY_TEST_SLOW_CURATION=str(a.slow_curation))
px = subprocess.Popen([sys.executable, str(REPO / "proxy" / "server.py")], env=env, cwd=str(REPO), stdout=subprocess.DEVNULL,
                      stderr=open(work / "proxy.stderr", "wb"))


def health():
    return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=10).read())


def rss_mb():
    try:
        return int(open(f"/proc/{px.pid}/status").read().split("VmRSS:")[1].split()[0]) / 1024
    except (IndexError, OSError):
        return None


for _ in range(80):
    try:
        first_health = health()
        break
    except Exception:
        time.sleep(0.25)
else:
    print("NO-VERDICT: the proxy never answered /health")
    px.kill()
    sys.exit(3)
rss0 = rss_mb()
if rss0 is None or "locked_conversations" not in first_health:
    print("NO-VERDICT: " + ("no /proc to read the memory from" if rss0 is None else "this Ferry does not report locked_conversations (before 2026-12-26)"))
    px.kill()
    sys.exit(3)
t0 = time.time()
(work / "rss.csv").write_text("elapsed_s,rss_mb,last_latency_ms\n")


def sample():
    mb = rss_mb()
    if mb is not None:
        row = (time.time() - t0, mb, latencies[-1] if latencies else float("nan"))
        samples.append(row)
        with open(work / "rss.csv", "a") as f:
            f.write(f"{row[0]:.1f},{row[1]:.1f},{row[2]:.1f}\n")


def sampler():
    sample()
    while not stop.wait(a.sample_secs):
        sample()


main_locked_seen, unknown_locks = [], []


def watch_locks():
    """/health once a second: who is locked out, and how many curations of its own that took."""
    while not stop.wait(1):
        try:
            h = health()
        except Exception:
            continue                                                  # the turns report a proxy that is gone
        now = {(x["session"], x["agent"]) for x in h["locked_conversations"]}
        with lock:
            if h["curation_locked_out"]:
                main_locked_seen.append(time.time() - t0)
            mine = {(c.session[:8], c.agent_id[:8]): c for c in people}
            unknown_locks.extend(k for k in now if k not in mine and k not in unknown_locks)
            for key, c in mine.items():
                if (key in now) != c.locked:
                    c.locked = key in now
                    if c.locked:
                        c.locks.append((round((time.time() - t0) / 3600, 2), c.curations - c.at_unlock))
                    else:
                        c.at_unlock = c.curations


# ---- the clients -------------------------------------------------------------------------------------------------
def ask(c, messages, system, tools):
    body = {"model": "claude-opus-5-5", "max_tokens": 8, "stream": True, "system": system, "messages": messages}
    if tools:
        body["tools"] = tools
    head = {"Content-Type": "application/json", "x-api-key": "rig", "X-Claude-Code-Session-Id": c.session, "anthropic-version": "2023-06-01",
            "User-Agent": "claude-cli/2.1.353 (external, cli)", "x-app": "cli"}
    if c.agent:
        head["x-claude-code-agent-id"] = c.agent_id
    started = time.perf_counter()
    r = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{PORT}/v1/messages", data=json.dumps(body).encode(), headers=head, method="POST"), timeout=60)
    r.read()
    if r.status != 200:
        raise RuntimeError(f"HTTP {r.status}")
    return (time.perf_counter() - started) * 1000


def client(c):
    every = 1 / (RATE * c.speed)
    due = time.time() + c.R.uniform(0, every)
    while not stop.wait(max(0.0, due - time.time())):
        due = max(due + every * c.R.uniform(0.5, 1.5), time.time())
        try:
            with lock:
                c.next_turn()
            ms = ask(c, c.hist, c.system, TOOLS)
            now = time.time()
            with lock:
                c.turns += 1
                c.latency.append(ms)
                latencies.append(ms)
                if c.tokens > a.trigger:
                    c.over_since = c.over_since or now
                    c.over(now)
                else:
                    if c.over_since:
                        c.over(now)
                    c.over_since = None
                done = a.turns and sum(x.turns for x in people) >= a.turns
            if c.R.random() < 0.2:                                    # a title: one message, no tools
                ask(c, [{"role": "user", "content": f"{c.mark} a title for this"}], f"{c.mark} title", None)
                c.sides += 1
            if c.R.random() < 0.1:                                    # a call over the whole history without the tools
                ask(c, c.hist, f"{c.mark} suggest", None)
                c.sides += 1
            if done:
                stop.set()
        except Exception as e:
            with lock:
                fails.append(f"{c.name}, turn {c.turns}: {type(e).__name__}: {e}")
                n = len(fails)
            print(f"CLIENT ERROR at {time.strftime('%H:%M:%S', time.gmtime())}Z, {fails[-1]}\n{traceback.format_exc()}", flush=True)
            if px.poll() is not None or n >= CLIENT_ERRORS:
                stop.set()
            time.sleep(1)


print(f"{len(people)} conversations, a turn every {1 / RATE:.1f} s for the fastest; {REPO}; work dir {work}", flush=True)
beside = [threading.Thread(target=f, daemon=True) for f in (sampler, watch_locks)]
clients = [threading.Thread(target=client, args=(c,), daemon=True) for c in people]
for t in beside + clients:
    t.start()
stop.wait(a.hours * 3600 if a.hours else None)
stop.set()
for t in clients + beside:
    t.join(90)
elapsed = time.time() - t0
sample()
if px.poll() is not None:
    print(f"PROXY GONE: exit code {px.returncode} (negative = killed by that signal); last samples (s, MB, ms):")
    for s in samples[-5:]:
        print("  ", tuple(round(x, 1) for x in s))
    for name in ("proxy.log", "proxy.stderr"):
        p = work / name
        print(f"last lines of {name}:", *(p.read_text(errors="replace").splitlines()[-20:] if p.exists() else ["(none)"]), sep="\n  | ")
    print("VERDICT: FAIL (proxy died)")
    sys.exit(1)

# ---- the verdict -------------------------------------------------------------------------------------------------
time.sleep(2)
last = health()
rss1 = rss_mb()
px.terminate()
px.wait(timeout=20)
rows = list(csv.DictReader(open(data / "metrics.csv", encoding="utf-8")))
notes = lambda event: [r["note"] or "" for r in rows if r["event"] == event]  # noqa: E731
lockout_rows = [n for n in notes("error") if n.startswith("thrash lockout")]
other_errors = [n for n in notes("error") if not n.startswith("thrash lockout")]
archives = sorted((data / "archive").glob("archive_*.jsonl")) if (data / "archive").exists() else []
lines = bad = 0
for f in archives:
    for ln in open(f, encoding="utf-8"):
        lines += 1
        try:
            json.loads(ln)
        except ValueError:
            bad += 1


def slope(points):
    """MB per hour, least squares."""
    if len(points) < 2:
        return 0.0
    mx, my = sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points)
    return sum((p[0] - mx) * (p[1] - my) for p in points) / max(sum((p[0] - mx) ** 2 for p in points), 1e-9) * 3600


def pct(v, q):
    v = sorted(v)
    return v[int(round(q * (len(v) - 1)))] if v else 0.0


# MEMORY IS JUDGED PER CURATION, once the store is full. Ferry keeps the last 256 curations (MAX_STORED_COMPRESSIONS), about 0.7 MB
# each here, so memory climbs until then however long that takes: two 8 h runs (237 and 275 curations, 2026-12-27) were called a
# leak by their slope, and a fast one stood at 233 to 240 MB from the 400th to the 650th. The leak Forge found in December was 0.27 MB.
STORE = 256
curated_at = sorted(calendar.timegm(time.strptime(r["ts_iso"], "%Y-%m-%dT%H:%M:%SZ")) - t0 for r in rows if r["event"] == "curation")
full = [(sum(c <= x[0] for c in curated_at), x[1]) for x in samples if len(curated_at) > STORE * 1.2 and x[0] >= curated_at[int(STORE * 1.2)]]
after = full[-1][0] - full[0][0] if full else 0
growth = slope(full) / 3600 if after >= 100 else None                 # MB per curation: slope() is per 3600 of its x
memory = (f"memory {rss0:.0f} -> {rss1:.0f} MB, max {max(s[1] for s in samples):.0f}, {len(curated_at)} curations; "
          + (f"{growth:+.3f} MB per curation over the last {after}, with a full store" if growth is not None
             else f"NOT JUDGED: a verdict needs about {int(STORE * 1.2) + 100} curations"))
sick = next(c for c in people if c.sick)
checks = []
for c in people:
    line = (f"{c.name}: {c.turns} turns, {c.sides} side calls, {c.curations} curations, most {c.most:,} tokens, longest over the trigger "
            f"{c.longest_over:.0f} s{f' ({c.longest_after:.0f} s after a /compact)' if c.longest_after else ''}, p50 {pct(c.latency, .5):.0f} ms, p99 {pct(c.latency, .99):.0f} ms"
            + (f", {c.compacts} compacts" if c.compacts else "") + (f", {c.generation + 1} agents" if c.generation else ""))
    c.wrong = []
    if c.sick:
        late = [x for x in c.locks if x[1] > a.sick_within]
        c.wrong = (["never locked out"] if not c.locks else []) + ([f"took more than {a.sick_within} curations: {late[:5]}"] if late else [])
        line += f"; locked out {len(c.locks)} time(s), (hours, curations each): {c.locks[:6]}{' ...' if len(c.locks) > 6 else ''}"
    else:
        c.wrong = ([f"LOCKED OUT {c.locks}"] if c.locks else []) + ([f"curated {c.curations} times, {c.due} were due"] if c.curations < int(0.6 * c.due) else []) \
            + ([f"reached {a.window:,} tokens"] if c.most >= a.window else []) + ([f"over the trigger for more than {hold_limit(c):.0f} s"] if c.longest_over > hold_limit(c) else []) \
            + ([f"over the trigger for {c.longest_after:.0f} s after a /compact"] if c.longest_after > max(95, hold_limit(c)) else [])
        line += f" (limit {hold_limit(c):.0f} s; {c.due} curations due)"
    checks.append((line + (f"  <-- {'; '.join(c.wrong)}" if c.wrong else ""), not c.wrong and c.turns > 0))
wrong_rows = [n for n in lockout_rows if f"[session {sick.session[:8]}{' agent ' + sick.agent_id[:8] if sick.agent else ''}]" not in n]
checks += [
    (f"every lockout Ferry wrote down is the sick one's ({len(lockout_rows)} rows; others: {wrong_rows[:3] or 'none'}; unknown in /health: {unknown_locks[:3] or 'none'})",
     bool(lockout_rows) and not wrong_rows and not unknown_locks),
    (f"/health curation_locked_out was {'seen' if main_locked_seen else 'never'} true; the sick one is a {'subagent' if sick.agent else 'main session'}",
     bool(main_locked_seen) == (not sick.agent)),
    (f"no body holds another conversation's words: {strangers[:3] or 'none'}", not strangers),
    (f"no curation-not-landing alarm ({sum('curation-not-landing' in n for n in notes('alarm'))})", not any("curation-not-landing" in n for n in notes("alarm"))),
    (f"every request 200: {len(fails)} failures {fails[:3] or ''}", not fails),
    (f"error rows other than lockouts: {len(other_errors)} {other_errors[:2] or ''}", not other_errors),
    (f"the archive: {lines} lines in {len(archives)} file(s), {bad} unparseable", bad == 0 and lines > 0),
    (memory, growth is None or growth < 0.1),
    (f"held for want of a slot: {sum('cycles in the last' in n for n in notes('gate'))} gate rows; for the proxy p50 {pct(latencies, .5):.0f} ms, "
     f"p99 {pct(latencies, .99):.0f} ms; alarm at the end: {(last.get('alarm') or {}).get('kind')}", True),
]
for line, good in checks:
    print(("PASS " if good else "FAIL ") + line)
ok = all(good for _line, good in checks)
if a.json_out:
    Path(a.json_out).write_text(json.dumps({"ok": ok, "checks": [{"name": n, "pass": bool(g)} for n, g in checks], "conversations": [
        {"name": c.name, "sick": c.sick, "turns": c.turns, "curations": c.curations, "due": c.due, "locks": c.locks, "most_tokens": c.most,
         "longest_over_trigger_s": c.longest_over, "p50_ms": pct(c.latency, .5), "p99_ms": pct(c.latency, .99), "wrong": c.wrong} for c in people],
        "rss_mb": [rss0, rss1], "slope_mb_per_hour": slope(samples), "mb_per_curation_full_store": growth}, indent=1))
print(f"\n{sum(c.turns for c in people)} turns in {elapsed:.0f} s, {sum(c.curations for c in people)} curations; work dir {work}" + ("" if a.keep or not ok else " (removed)"))
print("VERDICT:", "GREEN" if ok else "FAIL")
if ok and not a.keep:
    shutil.rmtree(work, ignore_errors=True)
sys.exit(0 if ok else 1)
