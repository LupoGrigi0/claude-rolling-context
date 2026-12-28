"""A REAL proxy process for the tags suites that need the WIRE (what the upstream got).

Shared by test_tags_off.py (T28a), test_tags_failopen.py (T5) and
test_tags_matching.py (T4). The pattern is test_tags_core.py's real-proxy half,
lifted out so the three suites do not carry three copies of it:

  * Recorder: a stub upstream on port 0 that keeps every POST body it receives
    (path, message count, sha256, the parsed messages), so the evidence is the
    RECEIVER's record, never the sender's. `tokens_for(n_messages)` says what
    input_tokens the SSE usage reports: a suite that needs a curation makes it
    report over the trigger for a long history.
  * plant_tree: a copy of the repo's proxy/, hooks/, core/, bin/ and the tags
    fixtures under a private root, with exact-once source edits applied. Every
    needle must be found exactly once or the plant is refused: a control whose
    plant silently missed would measure nothing.
  * start_proxy: `python3 server.py` from a tree's proxy/ dir, a private HOME,
    FERRY_DATA, ROLLING_CONTEXT_HOME (the machine-wide switch flag lives there),
    curation "ferry", the stub as upstream, FERRY_TAGS_JSON = the block. Waits
    for /health; raises CouldNotLook if the process never answers.

Nothing here reads anything outside its temp root and the repo.
"""
import csv
import hashlib
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
from _isolate import home_env  # noqa: E402

TREE_DIRS = ("proxy", "hooks", "core", "bin", "tests/fixtures/tags")


class CouldNotLook(Exception):
    """A verdict, not a failure: the thing to be measured never came up."""


class Recorder:
    """The stub upstream. `got` is the list of bodies received, oldest first."""

    def __init__(self, tokens_for=lambda n_msgs: 1000, tokens_for_body=None, events_for=None):
        self.got = []            # {path, n, sha, messages}
        self.tokens_for = tokens_for
        # Optional: input_tokens computed from the received messages themselves (a suite
        # that needs curation to size its bite on the body it actually shipped).
        self.tokens_for_body = tokens_for_body
        # Optional per-request answers for /v1/messages POSTs (count_tokens untouched):
        # each queued (status, body_bytes) is popped by the next such POST; empty -> 200 SSE.
        self.statuses = []
        # Optional: the SSE events for a /v1/messages POST, computed from the parsed body
        # (stage 4: an OpenRouter-shaped usage, a longest-common-prefix cache model).
        self.events_for = events_for
        rec = self

        class Stub(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(n)
                parsed = json.loads(raw)
                msgs = parsed.get("messages", [])
                rec.got.append({"path": self.path, "n": len(msgs),
                                "sha": hashlib.sha256(raw).hexdigest(), "messages": msgs,
                                "payload": parsed, "raw": raw})
                if "count_tokens" not in self.path and rec.statuses:
                    st, body = rec.statuses.pop(0)
                    self.send_response(st)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if "count_tokens" in self.path:
                    body = json.dumps({"input_tokens": 4242, "stub": "probe-reply-verbatim"}).encode()
                    ctype = "application/json"
                elif rec.events_for is not None:
                    ev = rec.events_for(parsed, self.path)
                    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev).encode()
                    ctype = "text/event-stream"
                else:
                    toks = (rec.tokens_for_body(msgs) if rec.tokens_for_body is not None
                            else rec.tokens_for(len(msgs)))
                    ev = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant",
                           "model": "m", "content": [], "usage": {"input_tokens": toks, "output_tokens": 1}}},
                          {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
                          {"type": "message_stop"}]
                    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev).encode()
                    ctype = "text/event-stream"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                # tools/ferry-canary's forwarded probe (GET /v1/models): a plain 200.
                body = json.dumps({"data": [], "stub": True}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = HTTPServer(("127.0.0.1", 0), Stub)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def last(self):
        return self.got[-1] if self.got else None


def queued_id(out):
    """The op id of ferry_tag.py's `queued <id>: ...` line, wherever it stands (a warning about tags comes first). Or None."""
    return next((x.split()[1].rstrip(":") for x in out.splitlines() if x.startswith("queued op-")), None)


def unasked(args, rc, out):
    """For a suite with the module in process and NO proxy: ferry_tag.py rightly says that it could ask nobody whether tags are on (exit
    6; tests/test_tags_off_said.py). Such a suite is about the op itself: the answer as it is when tags are on."""
    at = out.find("queued op-")
    return (1 if args and args[0] == "status" else 0, out[at:]) if rc == 6 and at >= 0 else (rc, out)


def typed_in(tree, session, args):
    """-> (args, env) for a ferry_tag.py call whose turn is meant in `session`, for a suite that is not about who asked: --session, or for a CLI
    from before 2026-12-27 the variable Claude Code sets."""
    ops = ("pin", "unpin", "name", "add", "rm", "yeet", "set", "ka-thunk", "re-thunk")
    known = "--session" in (Path(tree) / "proxy" / "ferry_tag.py").read_text(encoding="utf-8")
    if known and args and args[0] in ops and args[:2] != ("set", "show"):
        return (*args, "--session", session), dict(os.environ)
    return args, dict(os.environ, CLAUDE_CODE_SESSION_ID=session)


_RAN = [0]


def ran(out, args, tool="Bash", command=None):
    """The two pages Claude Code adds when the one who speaks in a history has run `ferry_tag.py args`: the call, and its answer `out`. Ferry
    finds out by the two together whose op it is (a helper has the mind's session id). `command`: another one that shows the same answer."""
    command = command if command is not None else "python3 ferry_tag.py " + " ".join(str(a) for a in args)
    _RAN[0] += 1
    tid = f"toolu_ran_{_RAN[0]:04d}"
    return [{"role": "assistant", "content": [{"type": "tool_use", "id": tid, "name": tool, "input": {"command": command}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": out}]}]


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def plant_tree(root, name, edits=None):
    """-> (tree, problems). `edits` = {relative file: [(needle, replacement), ...]}; each
    needle must occur EXACTLY ONCE in the file or it is listed in `problems` and the
    file is left as copied."""
    tree = Path(root) / name
    for d in TREE_DIRS:
        shutil.copytree(REPO / d, tree / d, ignore=shutil.ignore_patterns("__pycache__"))
    problems = []
    for rel, pairs in (edits or {}).items():
        f = tree / rel
        src = f.read_text(encoding="utf-8")
        out = src
        for needle, repl in pairs:
            c = src.count(needle)
            if c != 1:
                problems.append(f"{rel}: needle found {c} times: {needle[:60]!r}")
                continue
            out = out.replace(needle, repl, 1)
        if out != src:
            f.write_text(out, encoding="utf-8")
    return tree, problems


def history_tree_before(root, name, needle, rel):
    """A "before the fix" tree taken from HISTORY, never from a branch name (a branch moves:
    taking origin/master as "before" broke master twice): the parent of the commit that
    introduced `needle` into `rel`, found with `git log -S`; while HEAD itself does not carry
    the needle (the change is not committed yet) HEAD IS the before-tree. The TREE_DIRS of that
    commit are extracted under root/name. -> (tree, sha) or (None, why)."""
    def git(*a, **kw):
        return subprocess.run(["git", "-C", str(REPO), *a], capture_output=True, **kw)
    r = git("show", f"HEAD:{rel}", text=True)
    if r.returncode != 0:
        return None, f"git show failed: {r.stderr.strip()[:200]}"
    if needle not in r.stdout:
        sha = git("rev-parse", "HEAD", text=True).stdout.strip()
    else:
        lg = git("log", "-S", needle, "--format=%H", "--reverse", "--", rel, text=True)
        intro = (lg.stdout.split() or [None])[0]
        if not intro:
            return None, "git log -S found no introducing commit"
        sha = git("rev-parse", f"{intro}^", text=True).stdout.strip()
    ar = git("archive", "--format=tar", sha, *TREE_DIRS)
    if ar.returncode != 0:
        return None, f"git archive failed: {ar.stderr.decode()[:200]}"
    tree = Path(root) / name
    tree.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(ar.stdout)) as tf:
        tf.extractall(tree, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
    if needle in (tree / rel).read_text(encoding="utf-8"):
        return None, f"the history tree {sha[:10]} already carries the change"
    return tree, sha


def history_tree(root, name, symbol, path, dirs=TREE_DIRS):
    """A tree from HISTORY, never a branch name: the parent of the commit that `git log -S
    <symbol> -- <path>` names as bringing `symbol` in (its OLDEST such commit), unpacked
    by git archive (TREE_DIRS) under root/name. -> (tree or None, parent sha, intro sha).
    The control a fix commit is proven against: the same claim run on the tree just
    before the fix must FAIL."""
    def _git(*a, **kw):
        return subprocess.run(["git", "-C", str(REPO), *a], capture_output=True, **kw)
    intro = _git("log", "--format=%H", "-S", symbol, "--", path, text=True).stdout.split()
    if not intro:
        return None, "", ""
    parent = _git("rev-parse", intro[-1] + "^", text=True).stdout.strip()
    if not parent:
        return None, "", intro[-1]
    tree = Path(root) / name
    tree.mkdir(parents=True, exist_ok=True)
    have = [d for d in dirs if _git("cat-file", "-e", f"{parent}:{d}").returncode == 0]
    arch = _git("archive", parent, *have)
    ok = arch.returncode == 0 and subprocess.run(["tar", "-x", "-C", str(tree)], input=arch.stdout).returncode == 0
    return (tree if ok else None), parent, intro[-1]


class Proxy:
    def __init__(self, proc, port, data, rch, home):
        self.proc, self.port, self.data, self.rch, self.home = proc, port, data, rch, home

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def start_proxy(root, name, block, upstream_port, procs, tree=REPO, data=None,
                trigger=800000, target=600000, extra_env=None, allow_claude_models=True):
    """A real proxy from `tree`/proxy/server.py. -> Proxy. Raises CouldNotLook."""
    root = Path(root)
    data = Path(data) if data else root / name / "ferry-data"
    data.mkdir(parents=True, exist_ok=True)
    phome = root / name / "home"
    (phome / ".claude").mkdir(parents=True, exist_ok=True)
    rch = root / name / "rch"
    port = free_port()
    (phome / "preferences.json").write_text(json.dumps(
        {"instanceId": name, "ferry": {"port": port, "trigger": trigger, "target": target}}))
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("ROLLING_CONTEXT_", "FERRY_", "ANTHROPIC_")) and k != "CLAUDE_CONFIG_DIR"}
    env.update(home_env(phome), CLAUDE_CONFIG_DIR=str(phome / ".claude"), FERRY_DATA=str(data),
               ROLLING_CONTEXT_CURATION="ferry", ROLLING_CONTEXT_PORT=str(port),
               ROLLING_CONTEXT_UPSTREAM=f"http://127.0.0.1:{upstream_port}",
               ROLLING_CONTEXT_TRIGGER=str(trigger), ROLLING_CONTEXT_TARGET=str(target),
               ROLLING_CONTEXT_LOG=str(root / name / "debug.log"), ROLLING_CONTEXT_HOME=str(rch))
    if block is not None:
        env["FERRY_TAGS_JSON"] = json.dumps(block)
    # The suites using this helper send claude-* models to a loopback (non-Anthropic) stub; the core
    # model-leak guard would row and alarm on them. They declare the opt-out; only
    # tests/test_model_leak.py passes allow_claude_models=False.
    if allow_claude_models:
        env["FERRY_ALLOW_CLAUDE_MODELS"] = "1"
    env.update(extra_env or {})          # e.g. ROLLING_CONTEXT_MIN_INTERVAL for a multi-cycle suite
    logf = open(root / name / "proxy.log", "a")
    p = subprocess.Popen([sys.executable, "server.py"], cwd=str(Path(tree) / "proxy"), env=env,
                         stdout=logf, stderr=subprocess.STDOUT)
    procs.append(p)
    for _ in range(80):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1)
            return Proxy(p, port, data, rch, phome)
        except Exception:
            if p.poll() is not None:
                break
            time.sleep(0.25)
    raise CouldNotLook(f"proxy {name} never answered /health (see {root / name / 'proxy.log'})")


def stop_all(procs):
    for p in procs:
        if p.poll() is None:
            p.terminate()
    for p in procs:
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()


def health(port):
    return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=10).read())


def send(port, pl, path="/v1/messages?beta=true", session="sess-proxy", extra_headers=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(pl).encode(),
                                 headers={"Content-Type": "application/json", "x-api-key": "t",
                                          "X-Claude-Code-Session-Id": session, **(extra_headers or {})},
                                 method="POST")
    return urllib.request.urlopen(req, timeout=120).read()


def curations(data, log):
    """Curations so far, each one READY: its prefix can be used some ms AFTER its archive row, and a request in between rightly goes
    out with the old one (test_tags_sets on a busy machine, 2026-12-28; test_tags_yeet before it). One that fails after its
    archive row is never ready: 2 s, then it counts all the same."""
    n, until = sum(r["event"] == "archive_write" for r in rows_of(data)), time.monotonic() + 2
    while n and time.monotonic() < until:
        try:
            if Path(log).read_text(encoding="utf-8", errors="replace").count("[BG] Compression ready") >= n:
                break
        except OSError:
            pass
        time.sleep(0.02)
    return n


def rows_of(data):
    p = Path(data) / "metrics.csv"
    return list(csv.DictReader(open(p, encoding="utf-8"))) if p.exists() else []


def request_rows(data):
    return [r for r in rows_of(data) if r["event"] == "request"]


def marks(row):
    return [m.strip() for m in (row.get("note") or "").split(",")]


def wait_until(pred, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.1)
    return pred()


def views_of(data):
    """The recorded views, wherever this tree keeps them: tags.view.json (2026-12-25 on), else tags.json."""
    for name in ("tags.view.json", "tags.json"):
        p = Path(data) / name
        v = (json.loads(p.read_text(encoding="utf-8")).get("views") if p.exists() else None)
        if v:
            return v
    return {}


def overlay_of(data, session=None):
    """The last recorded overlay of a main owner (of `session` when given): {evicted, wire_est, ...}."""
    p = Path(data) / "tags.view.json"
    ov = json.loads(p.read_text(encoding="utf-8")).get("overlays") or {} if p.exists() else {}
    mine = [v for o, v in ov.items() if v.get("main") and (session is None or o.startswith(session + "|"))]
    return mine[-1] if mine else {}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def finding(desc, cond, ctx=None):
    """A card clause the product does NOT meet yet, written as the check that would prove it:
    evaluated and PRINTED on every run, never counted (it is the card's finding, not this
    suite's pass or failure). When the product changes the line says HOLDS NOW: move the
    condition into the suite's counted checks then. -> bool(cond)."""
    if cond:
        print(f"  FINDING HOLDS NOW (not counted; move it into the checks): {desc}")
    else:
        print(f"  FINDING NOT PROVEN (not counted): {desc}" + (f"  ({str(ctx)[:600]})" if ctx is not None else ""))
    return bool(cond)
