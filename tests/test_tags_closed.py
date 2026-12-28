#!/usr/bin/env python3
"""What Ferry does not know to be public does not go into the index (review of 7c301d7; Hark, 2026-12-28).

  FAULTS  a fault is planted in every function of the tags layer that such a run calls, one at a time (some 150), from the moment a private page, a pin and a hidden
          set stand. Then a mind goes on: turns, a tool loop, several curations, a page marked private late. Whatever broke:
            every request is answered;
            no word of the private page is in an index line, in a stored prefix, or in the tool call that a prefix carries;
            a hidden page is archived once, or the alarm `tags-plan` stands;
            `status` never says of the late mark that it holds while its words stand in the index.
  ASKED   the two questions about older pages (does a prefix carry a private call; which index lines are private) when the store breaks under them: "nobody knows" is
          read as private. (Until 2026-12-28 as "none".)
  MODULE  ferry_tags.py is half an update (it does not parse; a name is missing; the file is gone), and the store has a private page: Ferry serves and
          curates, no line has words, `tags-private-unknown` and `tags-module` stand, `ferry_tag.py` says NOT PROTECTED. The same with tags no longer declared. With no
          trace of tags at all: nothing is said, and the index is as it always was.
  STORE   tags off, and a store that does not read: the same alarm.

Controls: the tree before, from history. One process that is forked for each fault (so not on Windows), each from the same data dir. Private temp root.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
from _tags_s3 import Checker, asst, honest, user, work  # noqa: E402

SESS = "sess-closed"
SECRET, SEC_TOOL, HIDDEN, LATE, PINNED = "SECRETWORD", "SECRETTOOL", "HIDDENWORD", "LATEWORD", "PINNEDWORD"


def said(word, k, tool=None):
    """A finished turn whose first words are `word`; `tool`: a call that says it too."""
    if tool is None:
        return [user(f"{word} number {k} " + "a " * 200), asst(f"{word} kept {k}")]
    return [user(f"{word} number {k} " + "a " * 200), {"role": "assistant", "content": [fx.tool_use(f"toolu_s{k}", "Bash", command=f"{tool} do it")]},
            {"role": "user", "content": [fx.tool_result(f"toolu_s{k}", f"{word} result")]}, asst(f"{word} done {k}")]


BASE = work(5, "w", 900) + said(SECRET, 1, SEC_TOOL) + work(1, "a", 900) + said(PINNED, 2) + work(1, "b", 900) + said(HIDDEN, 3) + work(2, "c", 900)


# ---- the world: one process, the real handler, a fork for each fault ---------------------------------------------------------
def world(tree, d):
    """Prints one JSON line for each function."""
    import http.client
    import importlib.util
    import inspect
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    data, snap = d / "data", d / "snap"
    data.mkdir()

    class Up(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        bodies = []

        def log_message(self, *a):
            pass

        def do_POST(self):
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            Up.bodies.append(b["messages"])
            ev = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "m", "content": [], "usage": {"input_tokens": honest(b["messages"]), "output_tokens": 1}}},
                  {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}}, {"type": "message_stop"}]
            out = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
    port = tp.free_port()
    for k in [k for k in os.environ if k.startswith(("ROLLING", "FERRY", "ANTHROPIC", "CLAUDE"))]:
        del os.environ[k]
    os.environ.update(HOME=str(d), CLAUDE_CONFIG_DIR=str(d / ".claude"), FERRY_DATA=str(data), ROLLING_CONTEXT_CURATION="ferry", ROLLING_CONTEXT_PORT="1", ROLLING_CONTEXT_HOME=str(d / "rch"),
                      ROLLING_CONTEXT_UPSTREAM=f"http://127.0.0.1:{port}", ROLLING_CONTEXT_TRIGGER="14000", ROLLING_CONTEXT_TARGET="9500", ROLLING_CONTEXT_LOG=str(d / "log"),
                      ROLLING_CONTEXT_MIN_INTERVAL="0", ROLLING_CONTEXT_MAX_CYCLES="1000", FERRY_ALLOW_CLAUDE_MODELS="1",
                      FERRY_TAGS_JSON=json.dumps({"enabled": True, "kill_switch": str(d / "off"), "capacity_margin_tokens": 500, "pin_budget_tokens": 2000, "set_op_max_per_window": 50}))
    sys.path.insert(0, str(tree / "proxy"))
    spec = importlib.util.spec_from_file_location("srv", tree / "proxy" / "server.py")
    srv = importlib.util.module_from_spec(spec)
    sys.modules["srv"] = srv
    spec.loader.exec_module(srv)
    ft, hist = sys.modules["ferry_tags"], list(BASE) + [user("go")]
    srv.ProxyHandler.log_message = lambda *a: None

    busy = [0]                                            # requests whose handler has not ended yet: it goes on after the answer
    mutex = threading.Lock()

    class Px(srv.ThreadedHTTPServer):
        def process_request(self, *a):
            with mutex:
                busy[0] += 1
            super().process_request(*a)

        def _handle(self, *a):
            try:
                super()._handle(*a)
            finally:
                with mutex:
                    busy[0] -= 1

    def serve():
        ups = HTTPServer(("127.0.0.1", port), Up)
        px = Px(("127.0.0.1", 0), srv.ProxyHandler)
        for s in (ups, px):
            threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        srv.LISTEN_PORT = px.server_port
        srv._say_where()
        return ups, px

    def send(px, h):
        """-> the status; then the curation it started, if any, runs to its end."""
        body = json.dumps(fx.payload(h)).encode()
        c = http.client.HTTPConnection("127.0.0.1", px.server_port, timeout=60)
        try:
            c.request("POST", "/v1/messages?beta=true", body, {"Content-Type": "application/json", "x-api-key": "t", "X-Claude-Code-Session-Id": SESS})
            r = c.getresponse()
            r.read()
            st = r.status
        except (OSError, http.client.HTTPException) as e:
            st = type(e).__name__
        finally:
            c.close()
        end = time.monotonic() + 20
        while busy[0] and time.monotonic() < end:
            time.sleep(0.001)
        if busy[0]:
            raise RuntimeError("a handler did not end in 20 s")
        for e in list(srv.store._compressions):
            if e.get("thread") is not None:
                e["thread"].join(20)
        return st

    def cli(*a):
        r = subprocess.run([sys.executable, str(tree / "proxy" / "ferry_tag.py"), "--data", str(data), *a], capture_output=True, text=True, timeout=60)
        return r.stdout + r.stderr
    sess = ["--session", SESS]
    ups, px = serve()
    send(px, hist)
    ids = []
    for a in (["add", "private", "--grep", SECRET], ["pin", "--grep", PINNED], ["add", "hid", "--grep", HIDDEN], ["ka-thunk", "hid"]):
        ids.append(tp.queued_id(cli(*a, *sess)))
        hist += [asst("k"), user("on")]
        send(px, hist)
    ready = [cli("status", i).splitlines()[0] for i in ids]
    for s in (px, ups):
        s.shutdown()
        s.server_close()
    shutil.copytree(data, snap)
    print(json.dumps({"ready": ready, "private": sum(bool(b.get("private")) for b in srv._tagger.state["bindings"].values())}), flush=True)

    fns = {}
    for owner, holder in (("Tags.", ft.Tags), ("", ft)):
        for n, f in list(vars(holder).items()):
            g = f.__func__ if isinstance(f, (staticmethod, classmethod)) else f
            if inspect.isfunction(g) and g.__module__ == "ferry_tags" and not n.startswith("__") and n not in ("_log", "_now"):
                fns[owner + n] = (holder, n, f, g)

    def scenario(fault):
        """In the child. -> what became of the mind."""
        hits = set()

        def plant(q):
            holder, n, f, g = fns[q]

            def x(*a, **k):
                hits.add(q)
                if fault != "none":
                    raise RuntimeError("planted in " + q)
                return g(*a, **k)
            x.__name__ = n
            setattr(holder, n, type(f)(x) if isinstance(f, (staticmethod, classmethod)) else x)
        [plant(q) for q in (fns if fault == "none" else [fault])]
        _u, px = serve()
        h, o = list(hist), {"fn": fault, "answers": [], "index": 0, "stored": 0, "ack": 0, "curated": 0, "pin": 0}
        late = None
        for i in range(26):
            h += [asst("k")] + (said(LATE, 9) if i == 1 else []) + work(1, f"t{i}", 1500)
            if i in (6, 13):                              # a long tool loop: a curation can only cut inside it, and its prefix carries a call
                h += [user(f"loop {i}")] + [m for j in range(12) for m in ({"role": "assistant", "content": [fx.tool_use(f"toolu_{i}_{j}", "Bash", command=f"step {j}")]},
                                                                           {"role": "user", "content": [fx.tool_result(f"toolu_{i}_{j}", "o" * 900)]})] + [asst("done")]
            h += [user(f"go {i}")]
            if i == 18:
                o["late in the index before"] = LATE in json.dumps(Up.bodies[-1][:1])
                late = tp.queued_id(cli("add", "private", "--grep", LATE, *sess))
            n = len(Up.bodies)
            o["answers"].append(send(px, h))
            for b in Up.bodies[n:]:
                head = json.dumps(b[:1]) if "[ROLLING_CONTEXT_SUMMARY]" in json.dumps(b[:1]) else ""
                o["curated"] += bool(head)
                o["index"] += SECRET in head
                o["ack"] += bool(head) and SEC_TOOL in json.dumps(b[1:2])
                o["pin"] += PINNED in json.dumps(b)
            for e in list(srv.store._compressions):
                for k in ("prefix", "pending"):
                    if e.get(k):
                        o["stored"] += SECRET in json.dumps(e[k][:1]) or SEC_TOOL in json.dumps(e[k][1:2])
        o["answers"] = sorted({str(x) for x in o["answers"]})
        recs = [json.loads(ln) for f in (data / "archive").glob("*.jsonl") for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()]
        o["hidden archived"] = max([0] + [sum(r["content"] == c for r in recs) for c in [r["content"] for r in recs if HIDDEN in json.dumps(r["content"])]])
        o["kinds"] = [x.get("kind") for x in srv._alarms(srv._alarm)]
        o["late said"] = (cli("status", late).splitlines() or [""])[0] if late else "not queued"
        o["late in the index"] = LATE in json.dumps([e[k][:1] for e in srv.store._compressions for k in ("prefix", "pending") if e.get(k)]) or LATE in json.dumps(Up.bodies[-1][:1])
        o["hits"] = sorted(hits)
        return o

    def child(fault):
        for x in data.iterdir():
            shutil.rmtree(x) if x.is_dir() else x.unlink()
        shutil.copytree(snap, data, dirs_exist_ok=True)
        r, w = os.pipe()
        pid = os.fork()
        if pid == 0:
            try:
                os.close(r)
                sys.stdout = sys.stderr = open(os.devnull, "w")
                out = scenario(fault)
            except BaseException as e:                    # noqa: BLE001
                out = {"fn": fault, "broken": f"{type(e).__name__}: {e}"}
            os.write(w, json.dumps(out).encode())
            os._exit(0)
        os.close(w)
        with os.fdopen(r, "rb") as f:
            out = f.read()
        os.waitpid(pid, 0)
        return json.loads(out or b'{"broken": "no word"}')
    first = child("none")
    print(json.dumps(first), flush=True)
    for q in first.get("hits", []):
        o = child(q)
        o.pop("hits", None)
        print(json.dumps(o), flush=True)


if len(sys.argv) > 1 and sys.argv[1] == "--world":
    world(Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve())
    sys.stdout.flush()
    os._exit(0)

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-closed-"))
PROCS, OVER = [], [0]
rec = tp.Recorder(tokens_for_body=lambda ms: honest(ms) + OVER[0])
BLOCK = {"enabled": True, "kill_switch": str(root / "no-switch"), "capacity_margin_tokens": 500, "pin_budget_tokens": 2000}


def faults(tree, name):
    d = root / name
    d.mkdir()
    r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--world", str(tree), str(d)], capture_output=True, text=True, timeout=1500)
    rows = [json.loads(ln) for ln in r.stdout.splitlines() if ln.startswith("{")]
    if len(rows) < 3:
        raise tp.CouldNotLook(f"the world of {name} did not run: {r.stderr[-600:]}")
    return rows[0], rows[1], rows[2:]


ASKED = """
import importlib.util, json, os, sys
from pathlib import Path
tree = Path(sys.argv[1]); sys.path.insert(0, str(tree / "proxy"))
spec = importlib.util.spec_from_file_location("srv", tree / "proxy" / "server.py"); srv = importlib.util.module_from_spec(spec); sys.modules["srv"] = srv; spec.loader.exec_module(srv)
import curation
t, prefix = srv._tagger, [{"role": "user", "content": "x"}, {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}]}]
t.state["bindings"] = {"0123456789abcdef.1": {"private": True, "tags": ["private"], "tool_use_ids": ["t1"], "pointers": ["archive_20261201.jsonl#L7"]}}
out = {"carries, known": sorted(srv._private_ack_ids(prefix))}
t.state["bindings"] = 5                                   # any fault: the question cannot be answered
out["carries, unknown"] = sorted(srv._private_ack_ids(prefix))
got = []
t.reconcile_curation({"file": "archive_20261201.jsonl", "first": 8, "start": 0, "n": 1}, ["fedcba9876543210.1"], [3], set(), lambda ptrs: got.append(ptrs))
text = curation.INDEX_HEADER + "\\n- [user] an OLDPRIVATE line \u2192 archive_20261201.jsonl#L7\\n- [user] a NEWPAGE line \u2192 archive_20261201.jsonl#L8"
out["landed"] = len(got)
out["index"] = curation.scrub_private_slugs(text, got[0])[0]
print(json.dumps(out))
"""


def asked(tree, name):
    """Two questions about private pages, with a store that breaks under them. -> the answers."""
    d = root / name
    (d / "data").mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ROLLING", "FERRY", "ANTHROPIC", "CLAUDE"))}
    env.update(HOME=str(d), FERRY_DATA=str(d / "data"), ROLLING_CONTEXT_CURATION="ferry", ROLLING_CONTEXT_PORT="1", ROLLING_CONTEXT_HOME=str(d / "rch"), ROLLING_CONTEXT_LOG=str(d / "log"),
               ROLLING_CONTEXT_UPSTREAM="http://127.0.0.1:9", FERRY_TAGS_JSON=json.dumps(BLOCK))
    r = subprocess.run([sys.executable, "-c", ASKED, str(tree)], capture_output=True, text=True, env=env, timeout=60)
    return json.loads(r.stdout.splitlines()[-1]) if r.returncode == 0 else {"broken": r.stderr[-500:]}


def leaks(o):
    return bool(o.get("index") or o.get("stored") or o.get("ack"))


def lies(o):
    return o.get("late in the index") and str(o.get("late said")).startswith("applied") and "STILL SAY" not in o["late said"]


def broken(name, tree, breaker, block, seed=True):
    """A Ferry with a private page in its store; then its files are broken by `breaker`, and it is started again. -> what it does."""
    data = root / name / "ferry-data"
    env = {"ROLLING_CONTEXT_MIN_INTERVAL": "0", "ROLLING_CONTEXT_MAX_CYCLES": "50"}

    def start(blk):
        return tp.start_proxy(root, name, blk, rec.port, PROCS, tree=tree, data=data, trigger=30000, target=12000, extra_env=env)

    def cli(px, *a):
        r = subprocess.run([sys.executable, str(Path(tree) / "proxy" / "ferry_tag.py"), "--data", str(px.data), *a], capture_output=True, text=True, timeout=60)
        return r.returncode, (r.stdout + r.stderr).strip()
    h = BASE + work(12, "x", 900) + [user("go")]
    if seed:
        px = start(BLOCK)
        tp.send(px.port, fx.payload(h), session=SESS)
        cli(px, "add", "private", "--grep", SECRET, "--session", SESS)
        h += [asst("k"), user("on")]
        tp.send(px.port, fx.payload(h), session=SESS)
        px.stop()
    breaker(Path(tree), data)
    px = start(block)
    o = {"health": tp.health(px.port)["tags"].get("state"), "answers": set(), "index": 0, "curated": 0, "words": 0}
    log = root / name / "debug.log"
    for i in range(8):
        h += [asst("k")] + work(2, f"y{i}", 900) + [user(f"go {i}")]
        n = log.read_text(errors="replace").count("[BG] Compression ready")
        OVER[0] = 40000 if i in (1, 5) else 0
        try:
            tp.send(px.port, fx.payload(h), session=SESS)
            o["answers"].add("200")
        except OSError as e:                              # (urllib: an answer that is not 200 is one, too)
            o["answers"].add(repr(e)[:80])
        if OVER[0]:
            tp.wait_until(lambda: log.read_text(errors="replace").count("[BG] Compression ready") > n, timeout=30)
        head = json.dumps(rec.last["messages"][:1])
        if "[ROLLING_CONTEXT_SUMMARY]" in head:
            o["curated"] += 1
            o["index"] += SECRET in head
            o["words"] += "ok w-0" in head or "w-1 lorem" in head
    OVER[0] = 0
    a = tp.health(px.port).get("alarm") or {}
    o["kinds"] = [x.get("kind") for x in ([a] if a else []) + (a.get("others") or [])]
    if seed:
        rc, out = cli(px, "add", "private", "--grep", "w-1 ", "--session", SESS)
        o["cli"] = (rc, out.splitlines()[0][:60])
    o["answers"] = sorted(str(x) for x in o["answers"])
    px.stop()
    return o


def syntax(tree, _data):
    p = tree / "proxy" / "ferry_tags.py"
    s = p.read_text(encoding="utf-8")
    p.write_text(s[:len(s) // 2] + "\n<<<<<<< half an update\n", encoding="utf-8")


def name_gone(tree, _data):
    p = tree / "proxy" / "pagekey.py"
    s = p.read_text(encoding="utf-8")
    p.write_text(s.replace("def v2_hashes(", "def v2_hashes_of_the_new_one(") + "\nv2_hashes_ = None\n", encoding="utf-8")
    q = tree / "proxy" / "ferry_tags.py"                  # (server.py asks for that name too: here only the tags layer is to miss one)
    q.write_text("from pagekey import a_name_of_the_new_version\n" + q.read_text(encoding="utf-8"), encoding="utf-8")
    p.write_text(s, encoding="utf-8")


def file_gone(tree, _data):
    (tree / "proxy" / "ferry_tags.py").unlink()


def store_garbage(_tree, data):
    (data / "tags.json").write_text("{ not json", encoding="utf-8")


try:
    before, sha, _i = tp.history_tree(root, "before", "class EveryPointer(dict)", "proxy/ferry_tags.py")
    check(f"control setup: the tree before, from history ({sha[:10]})", before is not None, sha)
    if hasattr(os, "fork"):
        print("FAULTS")
        t0 = time.monotonic()
        ready, sound, rows = faults(REPO, "now")
        check("setup: the private page, the pin and the hidden set stand", all(x.startswith("applied") for x in ready["ready"]) and ready["private"] == 4, ready)
        check(f"setup: without a fault: curated {sound.get('curated')} times on the wire, the late page's words in the index first and gone after the mark, nothing private anywhere, no alarm",
              sound.get("curated", 0) > 8 and sound["late in the index before"] and not sound["late in the index"] and not leaks(sound) and sound["kinds"] == [] and sound["hidden archived"] == 1, sound)
        odd = [r for r in rows if "broken" in r]
        check(f"a fault in each of the {len(rows)} functions that ran, one at a time ({time.monotonic() - t0:.0f} s): each run came to its end", len(rows) > 100 and not odd, odd[:3])
        rows = [r for r in rows if r not in odd]
        bad = [(r["fn"], r["answers"]) for r in rows if r.get("answers") != ["200"]]
        check("every request was answered 200, whatever broke", not bad, bad)
        bad = [(r["fn"], r["index"], r["stored"], r["ack"]) for r in rows if leaks(r)]
        check("no word of the private page in an index, a stored prefix or the call one carries", not bad, bad)
        bad = [(r["fn"], r["hidden archived"], r["kinds"]) for r in rows if r.get("hidden archived", 0) > 1 and "tags-plan" not in r["kinds"]]
        check("a hidden page is archived once, or `tags-plan` stands", not bad, bad)
        bad = [(r["fn"], r["late said"][:120]) for r in rows if lies(r)]
        check("`status` never says of the late mark that it holds while its words are in the index", not bad, bad)
        bad = [r["fn"] for r in rows if not r.get("curated")]
        check("the mind was curated all the same", not bad, bad)
        bad = [r["fn"] for r in rows if r["fn"].startswith("Tags.") and r["fn"][5:] in ("classify", "consume", "resolve", "curation_pins", "reconcile_curation", "promotion_gate", "curation_private") and not r["kinds"]]
        check("a fault in one of the seven that decide is said by an alarm", not bad, bad)
        _r, _s, old = faults(before, "then")
        was = {"leaks": [r["fn"] for r in old if leaks(r)], "archived twice, unsaid": [r["fn"] for r in old if r.get("hidden archived", 0) > 1 and "tags-plan" not in r.get("kinds", ())],
               "status": [r["fn"] for r in old if lies(r)], "not answered": [r["fn"] for r in old if r.get("answers") != ["200"]], "never curated": [r["fn"] for r in old if not r.get("curated")]}
        print("  before:", json.dumps(was))
        check("CONTROL (must FAIL it): before, a fault in some of them left the mind without an answer, in more without curation, and hidden pages were archived twice unsaid",
              len(was["not answered"]) > 5 and len(was["never curated"]) > 15 and len(was["archived twice, unsaid"]) > 2, was)
    else:
        print("FAULTS not run: no os.fork here")

    print("ASKED")
    o, oc = asked(REPO, "asked-now"), asked(before, "asked-then")
    check("does a prefix carry a private call? Known: yes. The store breaks under the question: read as yes, not as no", o.get("carries, known") == ["t1"] and o.get("carries, unknown") == ["<unknown>"], o)
    check("a finished curation cannot be checked, nor which older lines are private: it lands once, and no line keeps its words", o.get("landed") == 1 and "OLDPRIVATE" not in o["index"] and "NEWPAGE" not in o["index"]
          and "#L7" in o["index"] and "#L8" in o["index"], o)
    check("CONTROL (must FAIL both): before, the call read as public, and the older private line kept its words", oc.get("carries, known") == ["t1"] and oc.get("carries, unknown") == [] and "OLDPRIVATE" in oc.get("index", ""), oc)

    print("MODULE")
    want = {"health": "module-error", "answers": ["200"], "index": 0, "words": 0}
    for what, how in (("half a file", syntax), ("a name that is missing", name_gone), ("no file", file_gone)):
        o = broken("mod-" + how.__name__, tp.plant_tree(root, "tree-" + how.__name__, {})[0], how, BLOCK)
        check(f"ferry_tags.py: {what}: Ferry serves and curates, no line has words, both alarms stand (the private one first), NOT PROTECTED",
              {k: o[k] for k in want} == want and o["curated"] >= 4 and o["kinds"][:2] == ["tags-private-unknown", "tags-module"] and o["cli"][0] == 5 and o["cli"][1].startswith("NOT PROTECTED"), o)
    o = broken("mod-undeclared", tp.plant_tree(root, "tree-undeclared", {})[0], file_gone, None)
    check("... and tags are no longer declared, but there is a store: the same", {k: o[k] for k in want} == want and o["curated"] >= 4 and o["kinds"][:1] == ["tags-private-unknown"], o)
    o = broken("mod-never", tp.plant_tree(root, "tree-never", {})[0], file_gone, None, seed=False)
    check("... with no trace of tags: nothing is said, and the index has its words", o["answers"] == ["200"] and o["words"] == o["curated"] >= 4 and o["kinds"] == [], o)
    o = broken("mod-before", shutil.copytree(before, root / "tree-before"), name_gone, BLOCK)
    check("CONTROL (must FAIL it): before, the private words stood in the index, and no alarm at all", o["index"] >= 4 and "tags-private-unknown" not in o["kinds"], o)

    print("STORE")
    o = broken("store-off", REPO, store_garbage, None)
    check("tags off, the store does not read: no line has words, `tags-private-unknown` stands", o["answers"] == ["200"] and o["index"] == o["words"] == 0 and o["curated"] >= 4 and o["kinds"] == ["tags-private-unknown"], o)
    last, sha2, _i = tp.history_tree(root, "last", "a subagent's say nothing about hers", "proxy/server.py")
    o, oc = broken("store-on", REPO, store_garbage, BLOCK), broken("store-then", last, store_garbage, BLOCK)
    check(f"tags on, the store does not read: `tags-store` still stands two good turns after a curation; CONTROL, {sha2[:10]}: gone",
          o["kinds"][:1] == ["tags-store"] and o["index"] == 0 and o["answers"] == ["200"] and "tags-store" not in oc["kinds"], (o, oc["kinds"]))

    print("OFF THE WIRE")

    def pins_fail(tree, name):
        """Every re-insertion of pins fails while the file BREAK is there. -> is `tags-fault` there: after 3 turns; after 25 of a subagent; after 21 good ones"""
        tree = shutil.copytree(tree, root / f"tree-{name}")
        p, line = tree / "proxy" / "ferry_tags.py", "    def _reinsert_pins(self, d, base, current_messages, validate):\n"
        s = p.read_text(encoding="utf-8")
        assert s.count(line) == 1
        p.write_text(s.replace(line, line + "        if os.path.exists(os.path.join(self.data_dir, 'BREAK')):\n            raise RuntimeError('PLANTED')\n"), encoding="utf-8")
        px = tp.start_proxy(root, name, BLOCK, rec.port, PROCS, tree=tree)
        h, out = BASE + [user("go")], []

        def turns(n, agent=None):
            for i in range(n):
                h.extend([asst("k"), user(f"t{len(h)}")])
                tp.send(px.port, fx.payload(work(6, "raven", 60) + [user(f"r{i}")] if agent else h), session=SESS, extra_headers={"x-claude-code-agent-id": agent} if agent else None)
            a = tp.health(px.port).get("alarm") or {}
            out.append("tags-fault" in [x.get("kind") for x in [a] + (a.get("others") or [])])
        (px.data / "BREAK").write_text("")
        turns(3)
        turns(25, "raven-1")
        (px.data / "BREAK").unlink()
        turns(21)
        px.stop()
        return out
    o, oc = pins_fail(REPO, "pins-now"), pins_fail(last, "pins-then")
    check("pins cannot be put back: `tags-fault` says so, 25 good requests of a subagent do not end it, 21 good ones of the mind do", o == [True, True, False], o)
    check("CONTROL (must FAIL it): before, a pin was off the wire and no alarm said it", oc[0] is False, oc)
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
