"""Shared SYNTHETIC fixture + server harness for the v1 proof pass (ship card rows O1..O16).

Nothing here is real transcript content. Every text is generated from a fixed word list plus planted canary
strings, so a test can grep the server's responses and logs for them:

    CANARY_PUBLIC   in ordinary (non-private) event content: may be served by /event/<seq>, never logged
    CANARY_PRIVATE  in private-by-name events (D-01): must never be served anywhere, never logged
    CANARY_ARCHIVE  in Ferry archive BODIES: must never be served
    CANARY_PRIVGIST in Ferry's index gist for a PRIVATE archive line: must never be served
    CANARY_SIDE     in a sidechain (agent) record: must never reach the main chain

`build(dir, **opts)` writes <dir>/ferry-data/{metrics.csv, archive/archive_20261130.jsonl, proxy-state.json},
<dir>/t.jsonl and <dir>/profile.json, and returns the expected numbers (curation time, relief reading, ...).

`Server(...)` starts server.py (or, when the env var OBS_CONTROL names a row, tests/_control_server.py, which
applies that row's deliberate breakage first) on 127.0.0.1 with an ephemeral port, a temp HOME, and returns
its port. `stop()` terminates ONLY that pid and returns (stdout, stderr).
"""
import csv
import datetime
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
UI = os.path.dirname(HERE)
REPO = os.path.dirname(os.path.dirname(UI))          # this checkout: a Ferry clone with proxy/pagekey.py
SERVER = os.path.join(UI, "server.py")
CONTROL_SERVER = os.path.join(HERE, "_control_server.py")
sys.path.insert(0, UI)
sys.path.insert(0, HERE)

CANARY_PUBLIC = "ZQXPUBLIC4a1c"
CANARY_PRIVATE = "ZQXPRIVATE9c1e"
CANARY_ARCHIVE = "ZQXARCHBODY77d2"
CANARY_PRIVGIST = "ZQXPRIVGIST31b0"
CANARY_SIDE = "ZQXSIDECHAIN5e5e"
ALL_CANARIES = (CANARY_PUBLIC, CANARY_PRIVATE, CANARY_ARCHIVE, CANARY_PRIVGIST, CANARY_SIDE)

T0 = 1795996800.0            # 2026-11-30T00:00:00Z
MODEL = "claude-test"
TARGET, TRIGGER = 600000, 800000
ARCHIVE_NAME = "archive_20261130.jsonl"

WORDS = ("the river carries small boats past the old mill while a quiet wind turns the long grass and "
         "somebody counts the bridges one by one before the evening light goes soft over a field").split()


def text(n, k, canary=None):
    w = [WORDS[(k * 7 + j) % len(WORDS)] for j in range(n)]
    if canary:
        w.insert(n // 2, canary)
    return " ".join(w) + "."


def iso(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def control():
    """The row whose deliberate breakage is active in this process (OBS_CONTROL), or None."""
    return os.environ.get("OBS_CONTROL") or None


# ------------------------------------------------------------------ fixture

def chain_hashes(lines):
    """The page hashes Ferry stores for these archived messages (this checkout's proxy/pagekey.py, v3): what makes a chain
    this conversation's, and its notes servable."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("fixture_pagekey", os.path.join(REPO, "proxy", "pagekey.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.hash_messages([{"role": a["role"], "content": a["content"]} for a in lines])


def write_ledger(path, spans):
    """Ferry's batch ledger beside an archive file: which lines it wrote in one go."""
    with open(path + ".batches", "w") as f:
        for a, b in spans:
            f.write(json.dumps({"sha256": "synthetic", "first": a, "last": b, "batch_chars": 1, "ts": iso(T0)}) + "\n")


# Turn k: which tool the mind calls. Turns 1-3 are private by name (D-01), incl. the two near-miss shapes.
TOOLS = {
    0: ("Bash", {"command": "ls -la /tmp/synthetic-dir"}, False),
    1: ("mcp__hacs__add_diary_entry", {"instanceId": "Synthetic-0000", "entry": "diary " + CANARY_PRIVATE}, True),
    2: ("Bash", {"command": "cat /home/synthetic/diary.md"}, True),                      # near-miss: by path
    3: ("Read", {"file_path": "/home/synthetic/private_PIA/notes.md"}, True),            # near-miss: private_PIA
    4: ("Agent", {"description": "synthetic subtask", "prompt": "count the bridges"}, False),
}
# Spec 43 D.1, Lodestone's diary-via-script shape (build(lodestone=True)): no tool NAME says diary. Each turn
# trips ONE clause of the rule, so a rule missing any clause leaks that turn's canary.
LODESTONE_TOOLS = {
    5: ("Write", {"file_path": "C:\\Users\\syn\\notes\\diary-1124.py",            # path clause: diary-*.py
                  "content": "import hacs\nentry = 'synthetic %s'\n" % CANARY_PRIVATE}, True),
    6: ("Bash", {"command": "python C:\\Users\\syn\\notes\\diary-1124.py"}, True),   # path clause, no content
    7: ("Write", {"file_path": "/home/syn/tools/post.py",                                # call clause: add_diary_entry
                  "content": "hacs.add_diary_entry(instanceId='Syn-0000', entry='%s')\n" % CANARY_PRIVATE}, True),
    9: ("Edit", {"file_path": "/home/syn/tools/wake.py", "old_string": "pass",         # call clause: recover_context
                 "new_string": "recover_context(instanceId='Syn-0000')  # %s" % CANARY_PRIVATE}, True),
}
N_TURNS = 10
CUR_TURN = 7            # the curation lands 30 s before turn 7 starts
RELIEF_TURN = 8         # the first main-chain reading below target is turn 8's first call


def reading(k, which):
    """Main-chain readings: from 40k (the frame) climbing 60k per call past the trigger, until relief at
    RELIEF_TURN (560k, under the 600k target), then +9k per call."""
    if k < RELIEF_TURN:
        return 40000 + 60000 * (2 * k + (1 if which == "b" else 0))
    return 560000 + 9000 * (2 * (k - RELIEF_TURN) + (1 if which == "b" else 0))


def turn_t(k, shift=0.0):
    t = T0 + 60.0 * k
    return t + (shift if k >= RELIEF_TURN else 0.0)


def build(root, relief_shift=0.0, blank_usage=False, extras=False, with_stream=True, profile=None, lodestone=False):
    """Write the synthetic world under root. relief_shift moves the relief turn (and after) later in time.
    blank_usage: one assistant call has usage with no input fields, and one metrics request row has a blank
    context_tokens (O10). extras: an unknown metrics column + an unknown event type (O11)."""
    data = os.path.join(root, "ferry-data")
    os.makedirs(os.path.join(data, "archive"), exist_ok=True)
    recs, parent = [], None
    calls = []                       # (t, ctx, rid, kind)
    tool_ids = {}
    u = lambda i: "uu-%04d" % i
    n = [0]

    def nid():
        n[0] += 1
        return u(n[0])

    for k in range(N_TURNS):
        t = turn_t(k, relief_shift)
        uid = nid()
        recs.append({"type": "user", "uuid": uid, "parentUuid": parent, "isSidechain": False, "sessionId": "s-syn",
                     "timestamp": iso(t), "origin": {"kind": "human"},
                     "message": {"role": "user", "content": text(120 + 10 * (k % 3), k, CANARY_PUBLIC)}})
        parent = uid
        name, inp, priv = TOOLS.get(k, ("Bash", {"command": "echo synthetic-%d" % k}, False))
        if lodestone and k in LODESTONE_TOOLS:
            name, inp, priv = LODESTONE_TOOLS[k]
        tid = "toolu_syn_%02d" % k
        tool_ids[k] = tid
        aid = nid()
        ctx_a = reading(k, "a")
        usage_a = {"input_tokens": 3, "cache_creation_input_tokens": 500, "cache_read_input_tokens": ctx_a - 503,
                   "output_tokens": 400}
        if blank_usage and k == 5:
            usage_a = {"output_tokens": 400}           # usage with NO input fields: blank, never 0
            ctx_a = None
        recs.append({"type": "assistant", "uuid": aid, "parentUuid": parent, "isSidechain": False,
                     "sessionId": "s-syn", "timestamp": iso(t + 2), "requestId": "req_syn_%02d_a" % k,
                     "message": {"role": "assistant", "model": MODEL, "id": "msg_%02d_a" % k, "stop_reason": "tool_use",
                                 "content": [{"type": "thinking", "thinking": "", "signature": "sig"},
                                             {"type": "tool_use", "id": tid, "name": name, "input": inp}],
                                 "usage": usage_a}})
        parent = aid
        calls.append((t + 2, ctx_a, "req_syn_%02d_a" % k, "main"))
        if name == "Agent":
            # a sidechain (the agent's own loop): big readings that must never reach the main chain
            sp = None
            for j in range(3):
                sid = nid()
                recs.append({"type": "assistant", "uuid": sid, "parentUuid": sp, "isSidechain": True,
                             "sessionId": "s-syn", "timestamp": iso(t + 3 + j), "requestId": "req_side_%d" % j,
                             "message": {"role": "assistant", "model": MODEL, "id": "msg_side_%d" % j,
                                         "stop_reason": "end_turn",
                                         "content": [{"type": "text", "text": text(40, j, CANARY_SIDE)}],
                                         "usage": {"input_tokens": 1, "cache_creation_input_tokens": 0,
                                                   "cache_read_input_tokens": 30000 + j, "output_tokens": 9}}})
                sp = sid
        rid = nid()
        body = (text(300, k, CANARY_PRIVATE) if priv else text(300, k, CANARY_PUBLIC))
        recs.append({"type": "user", "uuid": rid, "parentUuid": parent, "isSidechain": False, "sessionId": "s-syn",
                     "timestamp": iso(t + 5),
                     "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid,
                                                              "content": body}]}})
        parent = rid
        bid = nid()
        ctx_b = reading(k, "b")
        recs.append({"type": "assistant", "uuid": bid, "parentUuid": parent, "isSidechain": False,
                     "sessionId": "s-syn", "timestamp": iso(t + 8), "requestId": "req_syn_%02d_b" % k,
                     "message": {"role": "assistant", "model": MODEL, "id": "msg_%02d_b" % k, "stop_reason": "end_turn",
                                 "content": [{"type": "text", "text": text(150, k + 3, CANARY_PUBLIC)}],
                                 "usage": {"input_tokens": 3, "cache_creation_input_tokens": 300,
                                           "cache_read_input_tokens": ctx_b - 303, "output_tokens": 250}}})
        parent = bid
        calls.append((t + 8, ctx_b, "req_syn_%02d_b" % k, "main"))
    with open(os.path.join(root, "t.jsonl"), "w") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")

    # metrics.csv: proxy_start, one request row per main call (1 s before the reply), the side call after the
    # curation (Forge's shape), agent rows, the curation, archive_write; optional extras.
    t_cur = turn_t(CUR_TURN, relief_shift) - 30.0
    rows = [{"ts_iso": iso(T0 - 60), "event": "proxy_start",
             "note": "mode=ferry, trigger=%d, target=%d" % (TRIGGER, TARGET)}]
    for (t, ctx, rid, kind) in calls:
        inj = "injected" if abs(t - (turn_t(RELIEF_TURN, relief_shift) + 2)) < 0.5 else ""
        r = {"ts_iso": iso(t - 1), "event": "request", "context_tokens": "" if ctx is None else str(ctx),
             "model": MODEL, "note": inj, "stream": "main", "session": "s-syn"}
        if blank_usage and ctx is None:
            r["note"] = ""
        rows.append(r)
    rows.append({"ts_iso": iso(t_cur + 20), "event": "request", "context_tokens": "590000", "model": MODEL,
                 "note": "injected", "stream": "side", "session": "s-syn"})
    for j in range(3):
        rows.append({"ts_iso": iso(turn_t(4) + 3 + j), "event": "request", "context_tokens": str(30000 + j),
                     "model": MODEL, "note": "interleaved", "stream": "agent:a1:main", "session": "s-syn"})
    rows.append({"ts_iso": iso(t_cur), "event": "curation", "cycle": "1", "context_tokens": "812000",
                 "tokens_evicted": "240000", "note": "turns=8"})
    rows.append({"ts_iso": iso(t_cur + 1), "event": "archive_write", "cycle": "1", "archive_lines": "8",
                 "archive_bytes": "9000", "note": ARCHIVE_NAME})
    if extras:
        rows.append({"ts_iso": iso(t_cur + 2), "event": "teleport", "note": "synthetic unknown event",
                     "flux_capacitor": "1.21"})
    rows.sort(key=lambda r: r["ts_iso"])
    for i, r in enumerate(rows, 1):
        r["seq"] = str(i)
    from server import EXPECTED_COLUMNS
    cols = list(EXPECTED_COLUMNS) + (["session", "stream"] if with_stream else []) + (["flux_capacitor"] if extras else [])
    with open(os.path.join(data, "metrics.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in cols})

    # Ferry's archive: turns 0..3 (incl. the three private ones). Bodies carry CANARY_ARCHIVE (and the private
    # ones CANARY_PRIVATE). Index gists: ordinary text, except private lines whose gist carries CANARY_PRIVGIST.
    alines, entries = [], []
    for k in range(4):
        name, inp, priv = TOOLS[k]
        alines.append({"role": "assistant", "archived_ts": iso(t_cur),
                       "content": [{"type": "tool_use", "id": tool_ids[k], "name": name, "input": inp}]})
        entries.append(("assistant", len(alines), ("diary " + CANARY_PRIVGIST) if priv else "listing a synthetic dir %d" % k))
        alines.append({"role": "user", "archived_ts": iso(t_cur),
                       "content": [{"type": "tool_result", "tool_use_id": tool_ids[k],
                                    "content": text(200, k, CANARY_PRIVATE if priv else CANARY_ARCHIVE)}]})
        entries.append(("user", len(alines), ("result " + CANARY_PRIVGIST) if priv else "a synthetic result %d" % k))
    with open(os.path.join(data, "archive", ARCHIVE_NAME), "w") as f:
        for a in alines:
            f.write(json.dumps(a) + "\n")
    write_ledger(os.path.join(data, "archive", ARCHIVE_NAME), [(1, len(alines))])
    idx = ["Synthetic framing. Run /opt/synthetic/bin/ferry-fetch to read archived turns.",
           "=== ARCHIVED TURNS (synthetic) ==="]
    idx += ["- [%s] %s → %s#L%d" % (role, gist, ARCHIVE_NAME, line) for role, line, gist in entries]
    idx += ["=== END ==="]
    with open(os.path.join(data, "proxy-state.json"), "w") as f:
        json.dump([{"prefix": [{"role": "user", "content": "\n".join(idx)},
                               {"role": "assistant", "content": "ok"}],
                    "original_hashes": chain_hashes(alines)}], f)
    with open(os.path.join(root, "profile.json"), "w") as f:
        json.dump(profile if profile is not None else {"glyph": "◇", "color": "#2d6a4f"}, f)
    relief_t = turn_t(RELIEF_TURN, relief_shift) + 2
    return {"root": root, "data": data, "transcript": os.path.join(root, "t.jsonl"),
            "profile": os.path.join(root, "profile.json"),
            "t_cur": t_cur, "relief_t": relief_t, "relief_ctx": reading(RELIEF_TURN, "a"),
            "expected_relief_s": round(relief_t - t_cur, 1),
            "latest_ctx": reading(N_TURNS - 1, "b"),
            "private_tool_ids": [tool_ids[k] for k in (1, 2, 3)],
            "lodestone_tool_ids": {tool_ids[k]: "%s %s" % (LODESTONE_TOOLS[k][0], k) for k in LODESTONE_TOOLS}
            if lodestone else {},
            "side_rids": ["req_side_%d" % j for j in range(3)]}


# ------------------------------------------------------------------ server harness

class Server:
    """server.py on 127.0.0.1:ephemeral with a temp HOME. Under OBS_CONTROL the control launcher is used."""

    def __init__(self, data=None, transcript=None, args=(), quiet=True, profile="", env_extra=None, use_control=True,
                 ferry_repo=REPO):
        self.home = tempfile.mkdtemp(prefix="obs-proof-home-")
        env = {k: v for k, v in os.environ.items() if not k.startswith("FERRY_UI_")}
        env["HOME"] = self.home
        env.update(env_extra or {})
        argv = ["--bind", "127.0.0.1", "--port", "0", "--profile", profile or ""]
        if ferry_repo and "--ferry-repo" not in args:      # whose page keys (this checkout's): without them nothing says whose a curation is
            argv += ["--ferry-repo", ferry_repo]
        if data is not None:
            argv += ["--data-dir", data]
        if transcript is not None:
            argv += ["--transcript", transcript]
        if quiet:
            argv.append("--quiet")
        argv += list(args)
        prog = CONTROL_SERVER if (use_control and control()) else SERVER
        self.p = subprocess.Popen([sys.executable, prog] + argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, env=env)
        line = self.p.stdout.readline()
        m = re.search(r":(\d+)/", line or "")
        if not m:
            out, err = self.stop()
            raise RuntimeError("server did not start: %s" % (err or "")[-400:])
        self.port = int(m.group(1))
        self.first_line = line

    def get(self, path, method="GET", headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        c.request(method, path, headers=headers or {})
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body

    def json(self, path):
        code, body = self.get(path)
        return code, json.loads(body)

    def stop(self, sig=None):
        if self.p.poll() is None:
            if sig is None:
                self.p.terminate()
            else:
                self.p.send_signal(sig)
            try:
                self.p.wait(15)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait(5)
        out = self.p.stdout.read()
        err = self.p.stderr.read()
        self.p.stdout.close()
        self.p.stderr.close()
        shutil.rmtree(self.home, ignore_errors=True)
        return out, err


def endpoints(srv):
    """Every GET endpoint, and /event/<seq> for every seq the events list names. Returns {path: (code, bytes)}."""
    out = {}
    for p in ("/", "/index.html", "/api/v1/meta", "/api/v1/series", "/api/v1/witness", "/api/v1/witness?range=all",
              "/api/v1/events", "/api/v1/window", "/api/v1/archive", "/api/v1/voice", "/healthz", "/favicon.ico",
              "/common.js"):
        out[p] = srv.get(p)
    code, body = out["/api/v1/events"]
    seqs = []
    if code == 200:
        seqs = [e["seq"] for e in json.loads(body).get("events", []) if e.get("seq") is not None]
    for s in seqs:
        out["/api/v1/event/%d" % s] = srv.get("/api/v1/event/%d" % s)
    for s in range(1, 3):
        out["/api/v1/event/%d?x" % (10 ** 6 + s)] = srv.get("/api/v1/event/%d" % (10 ** 6 + s))
    for f in sorted(os.listdir(os.path.join(UI, "tabs"))):
        out["/tabs/" + f] = srv.get("/tabs/" + f)
    for m in ("POST", "PUT", "DELETE", "PATCH"):
        out[m + " /api/v1/meta"] = srv.get("/api/v1/meta", method=m)
    return out


def tree_hash(paths):
    """sha256 over every file under the given paths (relative name + bytes + mode), plus the listing."""
    h = hashlib.sha256()
    n = 0
    for root in paths:
        if os.path.isfile(root):
            items = [root]
        else:
            items = []
            for d, dirs, files in os.walk(root):
                dirs.sort()
                for f in sorted(files):
                    items.append(os.path.join(d, f))
        for p in items:
            st = os.lstat(p)
            h.update(p.encode() + b"\0" + str(st.st_mode).encode() + b"\0" + str(st.st_size).encode() + b"\0")
            if os.path.isfile(p) and not os.path.islink(p):
                with open(p, "rb") as f:
                    h.update(hashlib.sha256(f.read()).digest())
            n += 1
    return h.hexdigest(), n


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def port_open(host, port, timeout=1.0):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class Tmp:
    def __enter__(self):
        self.d = tempfile.mkdtemp(prefix="obs-proof-")
        return self.d

    def __exit__(self, *a):
        shutil.rmtree(self.d, ignore_errors=True)


# ------------------------------------------------------------------ browser (CDP) runner

NODE = shutil.which("node")
CHROME = next((c for c in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
               if shutil.which(c)), None)


def node_cmd():
    """node, with --experimental-websocket when this node has no global WebSocket (node 20)."""
    if not NODE:
        return None
    r = subprocess.run([NODE, "-e", "process.exit(typeof WebSocket === 'function' ? 0 : 1)"], capture_output=True)
    if r.returncode == 0:
        return [NODE]
    r = subprocess.run([NODE, "--experimental-websocket", "-e", "process.exit(typeof WebSocket === 'function' ? 0 : 1)"],
                       capture_output=True)
    return [NODE, "--experimental-websocket"] if r.returncode == 0 else None


def cdp(mode, port, *args, timeout=600):
    """Run tests/cdp_check.mjs <mode> <port> ...; returns its JSON. SkipTest (COULD-NOT-RUN) without Chrome/node."""
    nc = node_cmd()
    if not CHROME or not nc:
        raise unittest.SkipTest("COULD-NOT-RUN: %s" % ("no Chrome" if not CHROME else "no node with WebSocket"))
    env = dict(os.environ, OBS_CHROME=CHROME)
    # ONE headless Chrome at a time on this machine, across every parallel row of the proof pass (the box is
    # small and shared: a Chrome swarm took it down on 2026-12-24). cdp_check.mjs starts its Chrome and kills
    # it before it exits, so holding the lock for the run holds it for that Chrome's whole life.
    import fcntl
    with open(os.path.join(tempfile.gettempdir(), "obs-cdp-%d.lock" % os.getuid()), "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        r = subprocess.run(nc + [os.path.join(HERE, "cdp_check.mjs"), mode, str(port)] + [str(a) for a in args],
                           capture_output=True, text=True, timeout=timeout, env=env)
    lines = [l for l in r.stdout.splitlines() if l.startswith("{")]
    if r.returncode != 0 or not lines:
        if "COULD-NOT-RUN" in (r.stderr or ""):
            raise unittest.SkipTest(r.stderr.strip()[-300:])
        raise AssertionError("cdp_check %s failed (rc=%s): %s" % (mode, r.returncode, (r.stderr or "")[-600:]))
    return json.loads(lines[-1])
