"""T1: with no `tags` block, every body tags-v1 forwards is byte-identical to master's.

Two proxies, the same raw histories, one recording stub upstream. The stub keeps the
sha256 of every POST body it receives, keyed by the side that sent it, so the
assertion is on the bytes the UPSTREAM got, not on anything either proxy says about
itself (the sender's record is never the evidence). Three fixtures from
tests/fixtures/tags/ (card T1): `slab_1200.json`, `ring_session.json`,
`tool_dense.json`, each replayed in BOTH regimes -- the full history (the stub
reports 900k input tokens for it, over the 800k trigger, so both proxies CURATE),
the history plus two new turns (the curated prefix is injected: the body on the
wire is Ferry's, not the client's), and a 1-message delta (never curates).

The two proxies run ONE AFTER THE OTHER FROM THE SAME PATH (work/tree): the curated
prefix names this tree's own bin/ferry-fetch (curation.FERRY_FETCH, from __file__),
so two proxies at two paths would differ in that path alone and the comparison would
be on the path, not the code. Each fixture gets a FRESH proxy process per side: the
hysteresis gate (10 s minimum between cycles, "awaiting landing") is per process and
would hold the second fixture's curation. Known flake window: the archive file is
named by the UTC date, so a run that crosses midnight between two passes differs.

MASTER is a second checkout of the commit tags-v1 branched from (2091138), found at
FERRY_MASTER_CHECKOUT, else at ~/.cache/crc-master when that is a checkout of it, else
`git worktree` is asked for one under this run's temp root -- and a worktree THIS
suite created is removed (`git worktree remove --force` + `prune`) in a finally, with
the temp root, so a run leaves nothing registered in the repo's .git/worktrees
(stage-0 review finding 4: every run_all left one). If no checkout can be had the
verdict is COULD-NOT-LOOK (exit 3), never a pass. Master IS master: the checkout is
clean (`git status --porcelain` empty) and every proxy/*.py in it hashes to the blob
at 2091138 (`git hash-object` == `git rev-parse 2091138:proxy/<f>`), not just HEAD.

Control (must FAIL identity): the same run with tags ENABLED and the built-in ring
rule, once stage 1 exists. Until then the control is a PLANTED COPY of the branch
tree run from the same path as the branch side: one byte appended at the
`body = json.dumps(payload).encode()` forward site (so the client's payload is the
same and only the PROXY's output differs -- a different client payload would prove
only that sha256 differs for different inputs), plus an extra "foo=1" mark in
_stage0_marks. Both identity checks must FAIL against the plant: the recorder sees
the bytes it compares and the note check sees a mark that is not one of the two.

THE OTHER TWO OFF FORMS (2026-12-19, card UNBUILT clauses): the same three-regime replay with a
block `enabled: false`, and with proxy/ferry_tags.py REMOVED from a tree copy (no block, no store),
each body-for-body against master's; plus enabled:false with an op queued by the CLI (the wire is
master's, the spool untouched). No tags.json*, tags.ops.jsonl* or tags.receipts.jsonl* anywhere.
Controls: tags ON + one CLI op changes a body and tags_files() sees the spool and receipts by their
real names (ring_session's hand-typed ring text predates the captured api form, so the built-in
ring rule does not match it: measured); the `enabled is True` gate planted open with the same
enabled:false block + op changes a body; the guarded import planted to re-raise with the module
absent leaves no listener.

Hark, 2026-12-13. Card row T1; DESIGN §11 stage 0; Crossing's F3-header method.
Regenerate the fixtures: python3 tests/test_tags_inert.py --regen
"""
import csv, hashlib, json, os, re, shutil, socket, subprocess, sys, tempfile, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
from _isolate import home_env  # noqa: E402

# The master this branch is measured against: FERRY_T1_BASE if set, else the merge-base of
# HEAD with origin/master (else master). A hardcoded hash went stale the first time master
# moved (2091138 -> 795bd10) and made the guard refuse a correct checkout.
def _base_commit():
    if os.environ.get("FERRY_T1_BASE"):
        return os.environ["FERRY_T1_BASE"]
    for ref in ("origin/master", "master"):
        r = subprocess.run(["git", "-C", str(REPO), "merge-base", "HEAD", ref], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()[:7]
    print("COULD-NOT-LOOK: no merge-base with master"); sys.exit(3)
BASE_COMMIT = _base_commit()
FIXDIR = REPO / "tests" / "fixtures" / "tags"
results = []
def check(name, ok, detail=""):
    results.append((name, ok)); print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))

# ---- fixtures (card T1) -------------------------------------------------------------------
RING = ("Another Claude session sent a message:\n<cross-session-message from=\"uds:/run/user/1063/cc-socks/1.sock\" from-name=\"hacs-ringer-aa\" from-mode=\"prompting\">\n"
        "[doorbell] hacs: 1 new message(s) from x. Read with: hacs read <id>  (ids: 1). Reply with: hacs send <to> <subject> <body>. Answering is your choice.\n</cross-session-message>\n"
        "This came from another Claude session — not typed by your user, but very likely working on their behalf.")
def slab(n, start=0):
    out = []
    for i in range(start, start + n):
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
GEN = {"slab_1200": lambda: slab(600), "ring_session": lambda: slab(10) + rings(200) + slab(5, 10), "tool_dense": lambda: tools(300)}
if "--regen" in sys.argv:
    FIXDIR.mkdir(parents=True, exist_ok=True)
    for name, g in GEN.items():
        (FIXDIR / f"{name}.json").write_text(json.dumps(g(), indent=0) + "\n")
    print(f"regenerated {len(GEN)} fixtures under {FIXDIR}")
FIX = {}
for name in GEN:
    f = FIXDIR / f"{name}.json"
    if not f.exists():
        print(f"COULD-NOT-LOOK: fixture {f} missing (python3 {Path(__file__).name} --regen)"); sys.exit(3)
    FIX[name] = json.loads(f.read_text())
check("fixtures: slab_1200 has 1,200 messages, ring_session 430, tool_dense 1,200",
      (len(FIX["slab_1200"]), len(FIX["ring_session"]), len(FIX["tool_dense"])) == (1200, 430, 1200),
      {k: len(v) for k, v in FIX.items()})

# ---- recording stub upstream -------------------------------------------------------------
BODIES = {}   # side -> [(sha256 of body, message count)]
class Stub(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); raw = self.rfile.read(n)
        side = self.headers.get("X-T1-Side", "?")
        n_msgs = len(json.loads(raw).get("messages", []))
        BODIES.setdefault(side, []).append((hashlib.sha256(raw).hexdigest(), n_msgs))
        # The full fixture reads as 900k tokens (over the 800k trigger: both proxies
        # curate); anything shorter as 1k. SSE, as Claude Code's streaming requests get.
        toks = 900000 if n_msgs > 300 else 1000
        ev = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "m",
               "content": [], "usage": {"input_tokens": toks, "output_tokens": 1}}},
              {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
              {"type": "message_stop"}]
        body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev).encode()
        self.send_response(200); self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
stub = HTTPServer(("127.0.0.1", 0), Stub); UP = stub.server_port
threading.Thread(target=stub.serve_forever, daemon=True).start()

# ---- the master checkout -----------------------------------------------------------------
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

PROCS = []   # every proxy started, terminated on every exit path (stage-0 review finding 11)
def stop_all():
    for p in PROCS:
        if p.poll() is None:
            p.terminate()
    for p in PROCS:
        try: p.wait(timeout=10)
        except subprocess.TimeoutExpired: p.kill()

def teardown():
    """Everything a run made: proxies, the worktree it added (never one it found), the temp root."""
    stop_all()
    if MADE_WORKTREE:
        git("worktree", "remove", "--force", str(master_src)); git("worktree", "prune")
    if not [n for n, ok in results if not ok]:
        shutil.rmtree(work, ignore_errors=True)
    else:
        print(f"(kept {work} for inspection: a check failed)")

# master IS master (card T1): HEAD, a clean tree, and every proxy/*.py equal to the blob at the base commit
head = git("rev-parse", "--short", "HEAD", cwd=master_src).stdout.strip()
check(f"master checkout is {BASE_COMMIT}", head.startswith(BASE_COMMIT), head)
dirty = git("status", "--porcelain", cwd=master_src).stdout.strip()
check("master checkout is CLEAN (git status --porcelain empty): an edited server.py would not be master", dirty == "", dirty[:200])
blobs = {}
for line in git("ls-tree", BASE_COMMIT, "proxy/").stdout.splitlines():
    meta, path = line.split("\t"); blobs[Path(path).name] = meta.split()[2]
mism = [f for f in sorted(blobs) if f.endswith(".py")
        and git("hash-object", str(master_src / "proxy" / f)).stdout.strip() != blobs[f]]
check(f"every proxy/*.py in the master checkout hashes to its blob at {BASE_COMMIT} ({len([f for f in blobs if f.endswith('.py')])} files)",
      blobs and not mism, mism)

# ---- ONE tree path, two passes --------------------------------------------------------------
TREE = work / "tree"
def install(src, fixtures=False):
    """fixtures=True: also the repo's tests/fixtures/tags (the tags module builds its ring rule
    from them; without them it fails to start, and a pass with a block would measure that)."""
    if TREE.exists(): shutil.rmtree(TREE)
    for d in ("proxy", "hooks", "core"):
        shutil.copytree(src / d, TREE / d)
    if fixtures:
        shutil.copytree(FIXDIR, TREE / "tests" / "fixtures" / "tags")

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

def start(side, block=None, must=True):
    """A proxy from TREE. `block` -> FERRY_TAGS_JSON (None: no block at all). must=False:
    -> None instead of exiting when the process never answers (a control that expects that)."""
    data = work / f"data-{side}"; home = work / f"home-{side}"; data.mkdir(); home.mkdir()
    port = free_port()
    (home / "preferences.json").write_text(json.dumps({"instanceId": "t1", "ferry": {"port": port, "trigger": 800000, "target": 600000}}))
    env = dict(os.environ); env.update(home_env(home))
    env.update(FERRY_DATA=str(data), ROLLING_CONTEXT_CURATION="ferry", ROLLING_CONTEXT_PORT=str(port),
               ROLLING_CONTEXT_TRIGGER="800000", ROLLING_CONTEXT_TARGET="600000",
               ROLLING_CONTEXT_UPSTREAM=f"http://127.0.0.1:{UP}", ROLLING_CONTEXT_LOG=str(data / "proxy.log"))
    env.pop("FERRY_TAGS_JSON", None)
    # This suite measures the TAGS layer against a base tree. Its fixtures send claude-* models to a
    # loopback (non-Anthropic) stub, which the core model-leak guard (tests/test_model_leak.py) rows
    # and alarms on; both sides declare the opt-out so the compared event sequences stay the tags layer's.
    env["FERRY_ALLOW_CLAUDE_MODELS"] = "1"
    if block is not None:
        env["FERRY_TAGS_JSON"] = json.dumps(block)
    p = subprocess.Popen([sys.executable, str(TREE / "proxy" / "server.py")], env=env, cwd=str(TREE),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    PROCS.append(p)
    for _ in range(60):
        try: urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1); return p, port, data
        except Exception:
            if p.poll() is not None: break
            time.sleep(0.25)
    if not must:
        return None
    stop_all(); print(f"COULD-NOT-LOOK: proxy {side} never answered /health"); sys.exit(3)

def events(data):
    p = data / "metrics.csv"
    if not p.exists(): return []
    with open(p, encoding="utf-8") as f: return [r["event"] for r in csv.DictReader(f)]

def wait_for(data, event, n, timeout=60):
    """Until the metrics file holds n rows of `event` (the proxy's curation runs in a
    background thread after the response; the next request must find it stored)."""
    end = time.time() + timeout
    while time.time() < end:
        if events(data).count(event) >= n: return True
        time.sleep(0.1)
    return False

def settled(data, n):
    """Request n has written all its rows (a gate row comes after its own request row), so that the next one's cannot come
    between them: under load two rows of different requests changed places, 1 run in 12."""
    wait_for(data, "request", n, timeout=15)
    was, end = None, time.time() + 15
    while was != (was := events(data)) and time.time() < end:
        time.sleep(0.3)

def send(port, side, payload):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json", "X-T1-Side": side, "x-api-key": "t1",
                                          "X-Claude-Code-Session-Id": "sess-t1"}, method="POST")
    urllib.request.urlopen(req, timeout=60).read()

TOOLS = [{"name": "Bash", "description": "run", "input_schema": {"type": "object", "properties": {}}}]
def replay(side, src, block=None, between=None, only=None):
    """Per fixture, a FRESH proxy from `src` installed at TREE, three requests: the full
    history (curates), full + 2 new turns (the curated prefix injected), a 1-message
    delta. -> (curations seen, {fixture: data dir})."""
    curated, dirs = 0, {}
    for name, hist in FIX.items():
        if only and name not in only: continue
        install(src, fixtures=block is not None)
        p, port, data = start(f"{side}-{name}", block); dirs[name] = data
        payload = {"model": "claude-opus-5-5", "max_tokens": 16, "stream": True, "tools": TOOLS,
                   "system": [{"type": "text", "text": "sys"}], "messages": hist}
        send(port, side, payload)
        if wait_for(data, "plan", 1):
            curated += 1; time.sleep(0.5)
        if between: between(data)
        send(port, side, {**payload, "messages": hist + slab(1, 9000)})
        settled(data, 2)
        send(port, side, {**payload, "messages": hist[-1:]})
        settled(data, 3)                             # the row lands AFTER the client has the last byte
        p.terminate(); p.wait(timeout=10)
    return curated, dirs

# The two marks as one segment of the note: at its end, or before metrics.py's own
# "; interleaved" suffix (metrics.py:464 joins `note + "; " + "interleaved"`, so on a
# row master wrote as "interleaved" the branch writes "cache_read=, raw_chars=8; interleaved").
# A landing's own marks (landing=, late=, late_from=; the thrash detector's, not the tags layer's) stand before them.
MARKS_RE = re.compile(r"(^|, )(?:landing=\w+, late=\d+, late_from=[\w()-]+, )?cache_read=\d*, raw_chars=\d+(?=$|;)")
def strip_marks(note):
    return re.sub(r"^; ", "", MARKS_RE.sub("", note, count=1))
def rows(d):
    with open(d / "metrics.csv", encoding="utf-8") as f: return [r for r in csv.DictReader(f) if r["event"] == "request"]
def files(d):
    return sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.name != "proxy.log")

try:
    cm, DM = replay("master", master_src)
    cb, DB = replay("branch", REPO)
    db = DB["slab_1200"]

    m, b = BODIES.get("master", []), BODIES.get("branch", [])
    n_each = 3 * len(FIX)
    check(f"same number of bodies reached the upstream ({len(m)} vs {len(b)}, expected {n_each} each)", len(m) == len(b) == n_each)
    check(f"both proxies CURATED every fixture (curation rows: master {cm}, branch {cb}, of {len(FIX)})", cm == cb == len(FIX), (cm, cb))
    inj_m = [n for (_, n) in m[1::3]]; inj_b = [n for (_, n) in b[1::3]]
    carried = [n for n, h in zip(inj_m, FIX.values()) if n < len(h) + 2]
    # (tool_dense's promoted prefix is NOT injected on the next request, on master as on
    # the branch -- a master behaviour this suite records, not a branch difference)
    check(f"the second request's wire message counts are identical on both sides ({inj_m} vs {inj_b}; raw {[len(h) + 2 for h in FIX.values()]}) "
          f"and {len(carried)} of {len(FIX)} carried the curated prefix (>= 1 required: the curating regime was exercised)",
          inj_m == inj_b and len(carried) >= 1, (inj_m, inj_b))
    same = sum(1 for x, y in zip(m, b) if x[0] == y[0])
    check(f"forwarded bodies byte-identical: {same}/{len(m)} (raw, curated-and-injected, delta: every regime)", len(m) > 0 and same == len(m),
          [i for i, (x, y) in enumerate(zip(m, b)) if x[0] != y[0]])
    check("no tags.json* under any of the branch's FERRY_DATA dirs after replay", not any(list(d.glob("tags.json*")) for d in DB.values()))
    fm = {n: files(DM[n]) for n in FIX}; fb = {n: files(DB[n]) for n in FIX}
    # T1 is about TAGS being inert. A file only this branch writes is a failure when it is the tags
    # layer's (its name says so); any other new file belongs to some other feature on the branch
    # (e.g. Forge's stacks.log, 2026-12-17) and is REPORTED, not failed: a check that fails on every
    # unrelated core change gets ignored, which is worse than a narrower one that is believed.
    TAGSY = re.compile(r"tag|ledger|spool|overlay", re.I)
    diff = {n: sorted(set(fb[n]) ^ set(fm[n])) for n in FIX if fm[n] != fb[n]}
    tagsy = {n: [f for f in fs if TAGSY.search(f)] for n, fs in diff.items()}
    tagsy = {n: fs for n, fs in tagsy.items() if fs}
    check(f"no file under FERRY_DATA that only the branch writes belongs to the tags layer, every fixture ({sum(map(len, fb.values()))} entries)",
          not tagsy, tagsy)
    other = {n: [f for f in fs if not TAGSY.search(f)] for n, fs in diff.items()}
    other = {n: fs for n, fs in other.items() if fs}
    if other:
        print(f"  NOTE  files only the branch writes, not the tags layer's (not a T1 failure): {other}")
    check("CONTROL: the tags-file pattern catches the tags layer's names and lets an unrelated file through",
          all(TAGSY.search(f) for f in ("tags.json", "tags.json.tmp", "tags.ops.jsonl", "overlay.log"))
          and not any(TAGSY.search(f) for f in ("stacks.log", "metrics.csv", "proxy-state.json", "archive")))
    check("the metrics EVENT sequence is identical per fixture (proxy_start, request, curation, archive_write, plan, request, ...)",
          all(events(DM[n]) == events(DB[n]) for n in FIX), {n: (events(DM[n]), events(DB[n])) for n in FIX if events(DM[n]) != events(DB[n])})

    # metrics rows differ only in ts_iso/seq, and the note only by EXACTLY the two
    # stage-0 marks (card T1): strip ", cache_read=<n>, raw_chars=<n>" from the end
    # of the branch note and the remainder must equal master's note, row for row.
    # (Before: the whole note column was allowed to differ, so any other change to
    # the request-row note passed -- stage-0 review finding 6.)
    rm = [r for n in FIX for r in rows(DM[n])]; rb = [r for n in FIX for r in rows(DB[n])]
    diffs, note_bad, no_marks = set(), [], []
    for a, c in zip(rm, rb):
        for k in a:
            if k == "note":
                if not MARKS_RE.search(c["note"]): no_marks.append(c["note"])
                # master carries the stage-0 marks itself once stage 0 merged (892d7d7): strip both sides
                elif strip_marks(c["note"]) != strip_marks(a["note"]): note_bad.append((a["note"], c["note"]))
            elif a[k] != c.get(k, a[k]): diffs.add(k)
    check(f"request rows differ only in ts_iso/seq outside the note ({len(rm)} rows; differing: {sorted(diffs)})",
          len(rm) == len(rb) > 0 and diffs <= {"ts_iso", "seq"})
    check("every branch request row's note carries the segment 'cache_read=<n>, raw_chars=<n>' (the stage-0 marks)", not no_marks, no_marks[:3])
    check("every branch request row's note, marks stripped, EQUALS master's note (nothing else in the row changed)",
          not note_bad, note_bad[:2])

    # ---- control: a PLANTED proxy-side change must break both identities ------------------------
    BODIES.clear()
    plant = work / "plant"
    for d in ("proxy", "hooks", "core"):
        shutil.copytree(REPO / d, plant / d)
    sp = plant / "proxy" / "server.py"; src = sp.read_text(encoding="utf-8")
    body_site = "\n        body = json.dumps(payload).encode()\n"
    marks_site = '            f"raw_chars={raw_chars}"]'
    check("control setup: the forward-body site and the marks site each exist exactly once in server.py",
          src.count(body_site) == 1 and src.count(marks_site) == 1, (src.count(body_site), src.count(marks_site)))
    src = src.replace(body_site, "\n        body = json.dumps(payload).encode() + b' '  # PLANTED: one byte the client never sent\n")
    src = src.replace(marks_site, '            f"raw_chars={raw_chars}", "foo=1"]  # PLANTED: a third mark')
    sp.write_text(src, encoding="utf-8")
    payload = {"model": "claude-opus-5-5", "max_tokens": 16, "stream": True, "tools": TOOLS,
               "system": [{"type": "text", "text": "sys"}], "messages": FIX["slab_1200"][-1:]}
    install(master_src); pm, PM, d2m = start("master-control"); send(PM, "master", payload); wait_for(d2m, "request", 1, 15); pm.terminate(); pm.wait(timeout=10)
    install(plant);      pp, PP, d2p = start("plant-control");  send(PP, "plant", payload);  wait_for(d2p, "request", 1, 15); pp.terminate(); pp.wait(timeout=10)
    bm, bp = BODIES.get("master", []), BODIES.get("plant", [])
    check("CONTROL: the same client payload through the planted proxy reaches the upstream with a different sha256 "
          "(the body identity check FAILS against a one-byte proxy-side change)",
          len(bm) == len(bp) == 1 and bm[0][0] != bp[0][0], (bm, bp))
    rmc, rpc = rows(d2m), rows(d2p)
    check("CONTROL: the planted third mark makes the note check FAIL (marks segment not found, or remainder != master's)",
          len(rmc) == len(rpc) == 1 and (not MARKS_RE.search(rpc[0]["note"]) or strip_marks(rpc[0]["note"]) != strip_marks(rmc[0]["note"])),
          (rmc and rmc[0]["note"], rpc and rpc[0]["note"]))

    # ---- T1's other two "off" forms (card T1, 2026-12-19 UNBUILT clauses) ------------------------
    # (i) a block with `enabled: false` and (ii) proxy/ferry_tags.py ABSENT (a tree copy with the
    # file removed: server.py's guarded import) and NO block and no store: a Ferry that never had
    # tags. (Until 2026-12-28 the block was `enabled: true` here. Reversed on purpose: with tags
    # declared, or a store there, a missing module means that nobody knows what is private, and no
    # words go into the index: tests/test_tags_closed.py.) Both replayed through the same three regimes and
    # compared body for body with MASTER's bodies from the first pass (`m`).
    KS = str(work / "fleet" / "tags-kill-switch")             # never exists: not the off path measured
    OFF_BLOCK = {"enabled": False, "kill_switch": KS}
    ON_BLOCK = {"enabled": True, "kill_switch": KS}
    TAGS_FILES = ("tags.json", "tags.view.json", "tags.ops.jsonl", "tags.receipts.jsonl")
    def tags_files(d):
        """Every tags-layer file by its REAL name (ferry_tags.SPOOL_NAME / RECEIPTS_NAME / the sidecar)."""
        return sorted(str(q.relative_to(d)) for q in d.rglob("*")
                      if any(q.name == n or q.name.startswith(n + ".") for n in TAGS_FILES))
    noplant = work / "plant-nomodule"
    for d in ("proxy", "hooks", "core"):
        shutil.copytree(REPO / d, noplant / d, ignore=shutil.ignore_patterns("__pycache__"))
    (noplant / "proxy" / "ferry_tags.py").unlink()
    check("module-absent setup: the tree copy has no proxy/ferry_tags.py, the repo still has it",
          not (noplant / "proxy" / "ferry_tags.py").exists() and (REPO / "proxy" / "ferry_tags.py").exists())
    _, DOFF = replay("off", REPO, block=OFF_BLOCK)
    _, DABS = replay("absent", noplant)
    bo, ba = BODIES.get("off", []), BODIES.get("absent", [])
    so = sum(1 for x, y in zip(m, bo) if x[0] == y[0]); sa = sum(1 for x, y in zip(m, ba) if x[0] == y[0])
    check(f"enabled:false: forwarded bodies byte-identical to master's: {so}/{len(m)} (raw, curated-and-injected, delta)",
          len(bo) == len(m) == n_each and so == len(m), [i for i, (x, y) in enumerate(zip(m, bo)) if x[0] != y[0]])
    check(f"proxy/ferry_tags.py absent (no block, no store): forwarded bodies byte-identical to master's: {sa}/{len(m)}",
          len(ba) == len(m) == n_each and sa == len(m), [i for i, (x, y) in enumerate(zip(m, ba)) if x[0] != y[0]])
    for lab, DD in (("enabled:false", DOFF), ("module absent", DABS)):
        check(f"{lab}: the metrics EVENT sequence is identical to master's per fixture",
              all(events(DM[n]) == events(DD[n]) for n in FIX),
              {n: (events(DM[n]), events(DD[n])) for n in FIX if events(DM[n]) != events(DD[n])})
        newf = {n: sorted(set(files(DD[n])) - set(fm[n])) for n in FIX}
        newf = {n: [f for f in fs if TAGSY.search(f)] for n, fs in newf.items()}
        check(f"{lab}: no tags-layer file that master does not write, every fixture", not any(newf.values()), newf)
    found = {f"{lab}/{n}": tags_files(d) for lab, DD in (("branch", DB), ("off", DOFF), ("absent", DABS)) for n, d in DD.items()}
    check("no tags.json*, tags.ops.jsonl* or tags.receipts.jsonl* under any FERRY_DATA dir (no block, enabled:false, module absent)",
          not any(found.values()), {k: v for k, v in found.items() if v})

    # CONTROLS (each must fail the claim it guards)
    # C1 the same replay with tags ON and the module present changes the wire. (ring_session's ring
    # text predates the captured api form, so the built-in ring rule does NOT match it -- measured:
    # the full-history body is master's -- and the change has to come from an op.) An op is issued
    # through the real CLI between the curating request and the next (`add priority --grep`: a
    # priority group re-inserted after the ack), so the spool and the receipts exist under their
    # real names and tags_files() must SEE them, and the injected body changes.
    seen_spool = []
    def issue_op(data):
        r = subprocess.run([sys.executable, str(REPO / "proxy" / "ferry_tag.py"), "--data", str(data),
                            "add", "priority", "--grep", "turn 3:"], capture_output=True, text=True)
        seen_spool.append((r.returncode, tags_files(data)))
    _, DON = replay("on", REPO, block=ON_BLOCK, between=issue_op, only=("ring_session",))
    bon = BODIES.get("on", []); m_ring = m[3:6]
    check("control setup: the tags-ON proxy constructed the module (proxy_start note tags=on, no tags-module alarm)",
          any("tags=on" in (r.get("note") or "") for r in csv.DictReader(open(DON["ring_session"] / "metrics.csv", encoding="utf-8"))
              if r["event"] == "proxy_start"))
    check("CONTROL (must fail the claim): enabled:true with the module present and one op: a ring_session body "
          "reaches the upstream with a different sha256 than master's (the replay comparison sees a live tags layer)",
          len(bon) == 3 and any(x[0] != y[0] for x, y in zip(bon, m_ring)), (bon, m_ring))
    check("CONTROL (must fail the claim): the CLI's op makes tags.ops.jsonl appear and tags_files() finds it by name",
          bool(seen_spool) and seen_spool[0][0] == 0 and "tags.ops.jsonl" in seen_spool[0][1], seen_spool)
    check("CONTROL (must fail the claim): after the next full request the proxy wrote tags.receipts.jsonl and tags.json, "
          "and tags_files() finds both",
          {"tags.json", "tags.receipts.jsonl"} <= set(tags_files(DON["ring_session"])), tags_files(DON["ring_session"]))
    # enabled:false with an op QUEUED (the CLI wrote the spool between the curating request and the
    # next): the wire is still master's and the proxy writes nothing (the spool is the CLI's, untouched).
    spool_before = []
    def issue_op_keep(data):
        issue_op(data); spool_before.append((data / "tags.ops.jsonl").read_bytes())
    _, DOFFOP = replay("offop", REPO, block=OFF_BLOCK, between=issue_op_keep, only=("ring_session",))
    bop = BODIES.get("offop", [])
    check("enabled:false with an op queued: all 3 ring_session bodies byte-identical to master's",
          len(bop) == 3 and all(x[0] == y[0] for x, y in zip(bop, m_ring)), (bop, m_ring))
    dop = DOFFOP["ring_session"]
    check("enabled:false with an op queued: the proxy wrote no tags.json / tags.receipts.jsonl; the spool is "
          "byte-for-byte the CLI's (never consumed)",
          tags_files(dop) == ["tags.ops.jsonl"] and spool_before and (dop / "tags.ops.jsonl").read_bytes() == spool_before[0],
          tags_files(dop))
    # C2 enabled:false is a GATE: a tree copy whose server.py ignores `enabled` (the gate planted
    # open) with the SAME enabled:false block changes ring_session's wire.
    gate = '        and _tags.get("enabled") is True):\n'
    gplant = work / "plant-gate"
    for d in ("proxy", "hooks", "core"):
        shutil.copytree(REPO / d, gplant / d, ignore=shutil.ignore_patterns("__pycache__"))
    gs = (gplant / "proxy" / "server.py").read_text(encoding="utf-8")
    check("control setup: the `enabled is True` construction gate occurs exactly once in server.py", gs.count(gate) == 1, gs.count(gate))
    (gplant / "proxy" / "server.py").write_text(gs.replace(gate, "        ):  # PLANTED: the enabled gate ignored\n"), encoding="utf-8")
    _, DG = replay("gate", gplant, block=OFF_BLOCK, between=issue_op, only=("ring_session",))
    bg = BODIES.get("gate", [])
    check("CONTROL (must fail the claim): with the enabled gate planted open, the enabled:false block plus the same op "
          "changes a ring_session body (the enabled:false identity rests on the gate)",
          len(bg) == 3 and any(x[0] != y[0] for x, y in zip(bg, m_ring)), (bg, m_ring))
    # C3 the module-absent identity rests on the guarded import: a tree copy WITHOUT ferry_tags.py whose
    # `except` re-raises never answers /health (a dead port, never a forwarded body).
    iplant = work / "plant-import"
    shutil.copytree(noplant, iplant)
    isrc = (iplant / "proxy" / "server.py").read_text(encoding="utf-8")
    guard = "    import ferry_tags\nexcept Exception as _e:"
    check("control setup: the guarded `import ferry_tags` occurs exactly once in server.py", isrc.count(guard) == 1, isrc.count(guard))
    (iplant / "proxy" / "server.py").write_text(
        isrc.replace(guard, "    import ferry_tags\nexcept ImportError:\n    raise  # PLANTED: unguarded import\nexcept Exception as _e:"), encoding="utf-8")
    install(iplant, fixtures=True)
    dead = start("import-control", ON_BLOCK, must=False)
    if dead is not None:
        dead[0].terminate(); dead[0].wait(timeout=10)
    check("CONTROL (must fail the claim): module absent + the import guard planted away -> the proxy never answers /health",
          dead is None)
finally:
    teardown()
check("teardown: every proxy this suite started has exited", all(p.poll() is not None for p in PROCS), [p.poll() for p in PROCS])
wt = git("worktree", "list", "--porcelain").stdout
# Compare in ONE path form on both sides. git prints forward slashes on Windows
# (C:/Users/...) while str(Path) there is backslashed, so a raw substring test
# could never match and this check passed even with a leaked worktree. Resolve
# (8.3 short names), as_posix, and casefold on Windows (drive-letter case varies).
def _pnorm(p):
    s = Path(p).resolve().as_posix()
    return s.casefold() if os.name == "nt" else s
wt_paths = [_pnorm(l.split(" ", 1)[1]) for l in wt.splitlines() if l.startswith("worktree ")]
def _registered_under(p):
    root = _pnorm(p).rstrip("/")
    return any(w == root or w.startswith(root + "/") for w in wt_paths)
check("teardown: no worktree under this run's temp root stays registered in the repo (finding 4)",
      not _registered_under(work) and (not MADE_WORKTREE or not _registered_under(master_src)),
      [l for l in wt.splitlines() if "t1-" in l])
check("teardown: the temp root is gone (kept only when a check failed)",
      not work.exists() or any(not ok for _, ok in results), work)
fails = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(fails)} passed, {len(fails)} failed")
sys.exit(1 if fails else 0)
