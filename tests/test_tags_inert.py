"""T1: with no `tags` block, every body tags-v1 forwards is byte-identical to master's.

Two proxies, same raw histories, one recording stub upstream. The stub keeps every
POST body it receives, keyed by the port that sent it, so the assertion is on the
bytes the UPSTREAM got, not on anything either proxy says about itself (the
sender's record is never the evidence). Three replays: a plain slab, a session of
doorbell rings, and a tool-dense history; a 1-message delta at the end of each.

MASTER is a second checkout of the commit tags-v1 branched from (2091138), found at
FERRY_MASTER_CHECKOUT, else at ~/.cache/crc-master when that is a checkout of it, else
`git worktree` is asked for one under this run's temp root -- and a worktree THIS
suite created is removed (`git worktree remove --force` + `prune`) in a finally, with
the temp root, so a run leaves nothing registered in the repo's .git/worktrees
(stage-0 review finding 4: every run_all left one). If no checkout can be had the
verdict is COULD-NOT-LOOK (exit 3), never a pass.

Control (must FAIL identity): the same run with tags ENABLED and the built-in ring
rule, once stage 1 exists. Until then the control is a planted one-byte change to
the forwarded body on the tags-v1 side, asserted to break identity: it proves the
recorder sees the bytes it compares.

Hark, 2026-12-13. Card row T1; DESIGN §11 stage 0; Crossing's F3-header method.
"""
import hashlib, importlib.util, json, os, shutil, subprocess, sys, tempfile, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
from _isolate import home_env  # noqa: E402

BASE_COMMIT = "2091138"
results = []
def check(name, ok, detail=""):
    results.append((name, ok)); print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))

# ---- recording stub upstream -------------------------------------------------------------
BODIES = {}   # port-of-caller -> [sha256 of body]
class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); raw = self.rfile.read(n)
        tag = self.headers.get("X-T1-Side", "?")
        BODIES.setdefault(tag, []).append(hashlib.sha256(raw).hexdigest())
        body = json.dumps({"id": "msg_t1", "type": "message", "role": "assistant", "model": "m",
                           "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
                           "usage": {"input_tokens": 1000, "output_tokens": 1}}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
stub = HTTPServer(("127.0.0.1", 0), Stub); UP = stub.server_port
threading.Thread(target=stub.serve_forever, daemon=True).start()

# ---- the two proxies ---------------------------------------------------------------------
work = Path(tempfile.mkdtemp(prefix="t1-"))
CACHED = Path.home() / ".cache" / "crc-master"
def git(*args, cwd=REPO):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
def is_base_checkout(d):
    return (d / "proxy" / "server.py").exists() and git("rev-parse", "--short", "HEAD", cwd=d).stdout.strip().startswith(BASE_COMMIT)
if os.environ.get("FERRY_MASTER_CHECKOUT"):
    master_src = Path(os.environ["FERRY_MASTER_CHECKOUT"])
elif is_base_checkout(CACHED):
    master_src = CACHED
else:
    master_src = work / "master"
MADE_WORKTREE = False
if not (master_src / "proxy" / "server.py").exists():
    r = git("worktree", "add", "-q", str(master_src), BASE_COMMIT)
    if r.returncode != 0:
        shutil.rmtree(work, ignore_errors=True)
        print(f"COULD-NOT-LOOK: no master checkout at {master_src} and worktree add failed: {r.stderr.strip()[:200]}"); sys.exit(3)
    MADE_WORKTREE = True

def teardown():
    """Everything a run made: proxies, the worktree it added (never one it found), the temp root."""
    stop_all()
    if MADE_WORKTREE:
        git("worktree", "remove", "--force", str(master_src)); git("worktree", "prune")
    if not [n for n, ok in results if not ok]:
        shutil.rmtree(work, ignore_errors=True)
    else:
        print(f"(kept {work} for inspection: a check failed)")

head = git("rev-parse", "--short", "HEAD", cwd=master_src).stdout.strip()
check(f"master checkout is {BASE_COMMIT}", head.startswith(BASE_COMMIT), head)

PROCS = []   # every proxy started, terminated on every exit path (stage-0 review finding 11)
def stop_all():
    for p in PROCS:
        if p.poll() is None:
            p.terminate()
    for p in PROCS:
        try: p.wait(timeout=10)
        except subprocess.TimeoutExpired: p.kill()

def start(src, port, side):
    data = work / f"data-{side}"; home = work / f"home-{side}"; data.mkdir(); home.mkdir()
    (home / "preferences.json").write_text(json.dumps({"instanceId": side, "ferry": {"port": port, "trigger": 10**9, "target": 10**8}}))
    env = dict(os.environ); env.update(home_env(home))
    env.update(FERRY_DATA=str(data), ROLLING_CONTEXT_CURATION="ferry", ROLLING_CONTEXT_PORT=str(port),
               ROLLING_CONTEXT_UPSTREAM=f"http://127.0.0.1:{UP}", ROLLING_CONTEXT_LOG=str(data / "proxy.log"))
    env.pop("FERRY_TAGS_JSON", None)
    p = subprocess.Popen([sys.executable, str(src / "proxy" / "server.py")], env=env, cwd=str(src),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    PROCS.append(p)
    for _ in range(60):
        try: urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1); return p, data
        except Exception: time.sleep(0.25)
    stop_all(); print(f"COULD-NOT-LOOK: proxy {side} never answered /health"); sys.exit(3)

import socket
def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
PM, PB = free_port(), free_port()
try:
  pm, dm = start(master_src, PM, "master"); pb, db = start(REPO, PB, "branch")
  check("no tags.json* under the branch's FERRY_DATA before replay", not list(db.glob("tags.json*")))

  # ---- fixtures ------------------------------------------------------------------------------
  RING = ("Another Claude session sent a message:\n<cross-session-message from=\"uds:/run/user/1063/cc-socks/1.sock\" from-name=\"hacs-ringer-aa\" from-mode=\"prompting\">\n"
          "[doorbell] hacs: 1 new message(s) from x. Read with: hacs read <id>  (ids: 1). Reply with: hacs send <to> <subject> <body>. Answering is your choice.\n</cross-session-message>\n"
          "This came from another Claude session — not typed by your user, but very likely working on their behalf.")
  def slab(n):
      out = []
      for i in range(n):
          out.append({"role": "user", "content": f"turn {i}: " + ("lorem ipsum " * 40)})
          out.append({"role": "assistant", "content": [{"type": "text", "text": f"reply {i}"}]})
      return out
  def rings(n):
      out = []
      for i in range(n):
          out.append({"role": "user", "content": [{"type": "text", "text": RING}]})
          out.append({"role": "assistant", "content": [{"type": "text", "text": "Noted."}]})
      return out
  def tools(n):
      out = []
      for i in range(n):
          out.append({"role": "user", "content": f"do thing {i}"})
          out.append({"role": "assistant", "content": [{"type": "tool_use", "id": f"tu{i}", "name": "Bash", "input": {"command": f"echo {i}"}}]})
          out.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"tu{i}", "content": f"{i}\n"}]})
          out.append({"role": "assistant", "content": [{"type": "text", "text": f"done {i}"}]})
      return out
  FIX = {"slab_120": slab(60), "ring_session": slab(10) + rings(20) + slab(5), "tool_dense": tools(40)}

  def send(port, side, payload):
      req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages", data=json.dumps(payload).encode(),
                                   headers={"Content-Type": "application/json", "X-T1-Side": side, "x-api-key": "t1"}, method="POST")
      urllib.request.urlopen(req, timeout=30).read()

  n_total = 0
  for name, hist in FIX.items():
      payload = {"model": "claude-opus-5-5", "max_tokens": 16, "system": [{"type": "text", "text": "sys"}], "messages": hist}
      for side, port in (("master", PM), ("branch", PB)):
          send(port, side, payload); n_total += 1
          send(port, side, {**payload, "messages": hist[-1:]}); n_total += 1   # a 1-message delta
  m, b = BODIES.get("master", []), BODIES.get("branch", [])
  check(f"same number of bodies reached the upstream ({len(m)} vs {len(b)}, expected {n_total // 2} each)", len(m) == len(b) == n_total // 2)
  same = sum(1 for x, y in zip(m, b) if x == y)
  check(f"forwarded bodies byte-identical: {same}/{len(m)}", len(m) > 0 and same == len(m))
  check("still no tags.json* under the branch's FERRY_DATA after replay", not list(db.glob("tags.json*")))
  extra = sorted(p.name for p in db.iterdir()) ; base = sorted(p.name for p in dm.iterdir())
  check(f"branch wrote no file master does not ({extra} vs {base})", set(extra) <= set(base) | {"proxy.log"})

  # metrics rows differ only in ts_iso/seq and the stage-0 marks
  import csv
  def rows(d):
      with open(d / "metrics.csv") as f: return [r for r in csv.DictReader(f) if r["event"] == "request"]
  rm, rb = rows(dm), rows(db)
  diffs = set()
  for a, c in zip(rm, rb):
      for k in a:
          if a[k] != c.get(k, a[k]): diffs.add(k)
  check(f"request rows differ only in ts_iso/seq/note marks (differing: {sorted(diffs)})", diffs <= {"ts_iso", "seq", "note"})
  notes_ok = all(("cache_read=" in c["note"] and "raw_chars=" in c["note"]) for c in rb)
  check("every branch request row carries cache_read= and raw_chars= (stage-0 marks)", notes_ok)

  # ---- control: the recorder must SEE a one-byte difference -----------------------------------
  BODIES.clear()
  send(PM, "master", {**payload, "messages": FIX["slab_120"]}); send(PB, "branch", {**payload, "messages": FIX["slab_120"], "metadata": {"user_id": "x"}})
  check("CONTROL: a one-byte payload difference breaks identity (recorder sees bytes)", BODIES["master"][0] != BODIES["branch"][0])

finally:
  teardown()
check("teardown: every proxy this suite started has exited", all(p.poll() is not None for p in PROCS), [p.poll() for p in PROCS])
wt = git("worktree", "list", "--porcelain").stdout
check("teardown: no worktree under this run's temp root stays registered in the repo (finding 4)",
      str(work) not in wt and (not MADE_WORKTREE or str(master_src) not in wt), [l for l in wt.splitlines() if "t1-" in l])
check("teardown: the temp root is gone (kept only when a check failed)",
      not work.exists() or any(not ok for _, ok in results), work)
fails = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(fails)} passed, {len(fails)} failed")
sys.exit(1 if fails else 0)
