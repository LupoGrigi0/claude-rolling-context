#!/usr/bin/env python3
"""A client never gets a 502 for a good answer (server.py: `_alarm` is read once; `_answered`).

There is one alarm slot for all requests. Two requests answered at the same moment while an alarm stood both cleared it; the second
found it gone between two reads, and its client got a 502 instead of the answer that had already come (master, 2026-12-27; seen as a
false `carry` alarm in test_carry_overlap).

  MOMENTS  the real handler, traced step by step (bytecode): another request clears the alarm, or raises a new one, at EVERY single step of
           _clear_alarm, and of the lines of _handle_messages that look at the alarm. Always the good answer; an alarm raised meanwhile
           stays, and status.json says the same as the slot. control: the tree before, from history: at some steps a 502
  BEHIND   a fault in the bookkeeping behind a good answer: the answer is whole, nothing comes after it, the connection is closed, a row and
           an error line say what happened, the next request is served. control: a 502 behind the answer
  STREAM   the provider breaks off in the middle of a stream: the client sees that it was cut off, and no 502 inside it

Run: python3 tests/test_alarm_once.py      (stdlib only)
"""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))


def world(tree, work):
    """In a process of its own, on one tree. -> one JSON object on the last line."""
    sys.argv = ["_landing_sim.py", tree, work, "alarm"]
    import _landing_sim as W
    srv = W.srv
    s = W.Stream(W.fresh(1), "main")
    for _ in range(3):
        s.grow()
    body = json.dumps({"model": "claude-opus-5-5", "stream": True, "max_tokens": 10, "system": [{"type": "text", "text": s.system}],
                       "tools": W.TOOLS, "messages": s.hist}).encode()
    status_file = os.path.join(W.WORK, "data", "status.json")

    def raw(n=1):
        """n requests on ONE connection. -> every byte that comes back."""
        head = (f"POST /v1/messages?beta=true HTTP/1.1\r\nHost: x\r\ncontent-type: application/json\r\nx-api-key: k\r\nX-Claude-Code-Session-Id: main\r\n"
                f"content-length: {len(body)}\r\n").encode()
        c, out = socket.create_connection(("127.0.0.1", W.proxy.server_port), timeout=20), b""
        try:
            for k in range(n):
                c.sendall(head + (b"connection: close\r\n" if k == n - 1 else b"") + b"\r\n" + body)
                while k < n - 1 and b"message_stop" not in out:
                    out += c.recv(65536)
            while True:
                x = c.recv(65536)
                if not x:
                    break
                out += x
        except OSError as e:
            out += f"<{type(e).__name__}>".encode()
        c.close()
        W.settle()
        return out

    def good(out):
        return out.startswith(b"HTTP/1.1 200") and b"message_stop" in out and b" 502 " not in out

    # ---- MOMENTS
    lines = Path(tree, "proxy", "server.py").read_text(encoding="utf-8").splitlines()
    state = {"n": 0, "at": -1, "do": None}

    def step(frame, event, _arg):
        frame.f_trace_opcodes = True
        if event == "opcode" and (frame.f_code.co_name == "_clear_alarm" or "_alarm" in lines[(frame.f_lineno or 1) - 1]):
            if state["n"] == state["at"]:
                state["do"]()
            state["n"] += 1
        return step

    def tracer(frame, _event, _arg):
        return step if frame.f_code.co_name in ("_clear_alarm", "_handle_messages") and frame.f_code.co_filename.endswith("server.py") else None

    def gone():
        srv._alarm = None

    others = []

    def another():                                        # in a thread of its own: it may have to wait for the step to end
        t = threading.Thread(target=srv._raise_alarm, args=("a new one",), kwargs={"kind": "curation-failing"})
        others.append(t)
        t.start()
        t.join(0.05)

    out = {}
    for name, do in (("cleared", gone), ("raised", another)):
        res = out[name] = {"steps": 0, "bad": [], "lost": [], "status": [], "hidden": []}
        state["do"], at = do, 0
        while True:
            srv._alarm = {"alarm": "it stands", "kind": "tags-test"}
            state.update(n=0, at=at)
            n = len(W.LOG)
            threading.settrace(tracer)
            try:
                got = raw()
            finally:
                threading.settrace(None)
            while others:
                others.pop().join(10)
            if state["n"] <= at:                          # there is no such step any more
                break
            if not good(got):
                res["bad"].append([at, got[:20].decode("latin-1"), [x[-300:] for x in W.LOG[n:] if "rror" in x][:1]])
            res["hidden"] += [[at, x[-300:]] for x in W.LOG[n:] if "after the answer was begun" in x]
            now = srv._alarm
            if do is another:
                if (now or {}).get("alarm") != "a new one":
                    res["lost"].append(at)
                with open(status_file, encoding="utf-8") as f:
                    if json.load(f).get("alarm") != "a new one":
                        res["status"].append(at)
            at += 1
        res["steps"] = at

    # ---- BEHIND
    srv._alarm = None
    real = srv._metrics.row
    rows = []

    def row(event, *a, **k):
        if event == "request" and not rows:
            rows.append("planted")
            raise RuntimeError("planted fault in the bookkeeping")
        rows.append((event, k.get("note")))
        return real(event, *a, **k)
    srv._metrics.row = row
    n = len(W.LOG)
    got = raw(2)
    srv._metrics.row = real
    out["behind"] = {"answers": got.count(b"HTTP/1.1 200"), "502": got.count(b" 502 "), "whole": got.count(b"event: message_stop"),
                     "rows": [x for x in rows if x[0] == "error"], "said": sum("after the answer was begun" in x for x in W.LOG[n:]), "next": good(raw())}

    # ---- STREAM
    was = W.Stub.do_POST

    def cut(self):
        self.rfile.read(int(self.headers["content-length"]))
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("transfer-encoding", "chunked")
        self.end_headers()
        event = b'event: ping\ndata: {"type": "ping"}\n\n' * 500      # (more than the proxy reads at once: some of it is relayed)
        self.wfile.write(b"%x\r\n" % len(event) + event + b"\r\n")     # and no last chunk
        self.wfile.flush()
        self.close_connection = True
    W.Stub.do_POST = cut
    got = raw()
    W.Stub.do_POST = was
    head, _, rest = got.partition(b"\r\n\r\n")
    out["stream"] = {"begun": head.startswith(b"HTTP/1.1 200"), "502": got.count(b" 502 "), "body": rest.count(b"event: ping"), "ended": b"message_stop" in rest, "next": good(raw())}
    print(json.dumps(out))


if len(sys.argv) > 1 and sys.argv[1] == "--world":
    world(*sys.argv[2:4])
    sys.stdout.flush()
    os._exit(0)

import _tags_proxy as tp  # noqa: E402
from _tags_s3 import Checker  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-alarm-once-")).resolve()
RUNS = []
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))    # interrupted: the `finally` below stops the worlds


def start(name, tree):
    (root / name).mkdir()
    p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--world", str(tree), str(root / name / "work")],
                         stdout=open(root / name / "out", "w"), stderr=open(root / name / "err", "w"), cwd=str(root / name))
    RUNS.append(p)
    return name, p


def result(run):
    name, p = run
    p.wait(timeout=500)
    lines = (root / name / "out").read_text(encoding="utf-8").strip().splitlines()
    if p.returncode or not lines:
        check(f"the world `{name}` ran", False, (root / name / "err").read_text(encoding="utf-8")[-900:])
        return None
    return json.loads(lines[-1])


try:
    before, sha = tp.history_tree_before(root, "before", "_alarm_swap = ", "proxy/server.py")
    check(f"the control tree is the parent of the change, from history ({str(sha)[:10]})", before is not None, sha)
    new, old = [result(x) for x in [start("new", REPO), start("old", before)]]
    if new and old:
        print("MOMENTS")
        c, x = new["cleared"], new["raised"]
        check(f"another request clears the alarm at any of {c['steps']} steps: always the good answer, and no fault behind it", c["steps"] > 40 and not c["bad"] and not c["hidden"], c)
        check(f"another request raises a new one at any of {x['steps']} steps: always the good answer, and no fault behind it", x["steps"] > 40 and not x["bad"] and not x["hidden"], x)
        check("... and the new one stays, in the slot and in status.json", not x["lost"] and not x["status"], x)
        o = old["cleared"]
        check(f"CONTROL (must FAIL it): before, a 502 at {len(o['bad'])} of {o['steps']} steps", o["bad"] and all(" 502" in b[1] for b in o["bad"]), o)
        print("BEHIND")
        b = new["behind"]
        check("a fault behind a good answer: that answer whole, nothing after it, the row and the line, the next request served", b["answers"] == 1 and b["502"] == 0
              and b["whole"] == 1 and len(b["rows"]) == 1 and "after the answer was begun" in b["rows"][0][1] and b["said"] == 1 and b["next"], b)
        check("CONTROL (must FAIL it): before, a 502 behind it, which the next request on that connection reads as its own", old["behind"]["502"] == 1, old["behind"])
        print("STREAM")
        x = new["stream"]
        check("a stream that breaks off: what came is relayed, then the connection ends, without the event that ends an answer; no 502 in it", x["begun"]
              and x["body"] > 100 and not x["ended"] and x["502"] == 0 and x["next"], x)
        check("CONTROL (must FAIL it): before, a 502 with its headers in the middle of the stream", old["stream"]["502"] == 1, old["stream"])
finally:
    for p in RUNS:
        if p.poll() is None:
            p.kill()
    if check.failed or not check.passed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed or not check.passed else 0)
