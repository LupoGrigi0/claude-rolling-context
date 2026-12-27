#!/usr/bin/env python3
"""The landing rule (test_fair_landing.py) together with what no curation can evict: the instruction
files Ferry carries in front of its prefix (RUNBOOK 4b) and the pages the tags layer pins.

  LATE   the carry copies the message it puts the files in; a late message is still recognised as late,
         and the files are never taken for one
         control: read from the body as it went out, a copied late message is not recognised
  COMBO  a real proxy: carry on, a pinned page, one large turn during each of three curations. No
         strike; `late` is that turn; the files and the pin are on every landing and count in it
  FRAME  the same with files that alone nearly fill the target: that mind does NOT converge. Three
         strikes and the lockout, with a late turn each time: the frame is not forgiven
  F13    a 400 on a history with files: the emergency curation is judged on its own retry, files on it
  SLOT   one alarm slot: curation-not-landing beside carry, carry-agent, tags-op-undone, model-leak, thrash
  CANARY both warnings, exit 0, the OK line last; a lockout is still exit 1

Run: python3 tests/test_fair_landing_frame.py      (stdlib only)
"""
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import _tags_proxy as tp  # noqa: E402
from _tags_s3 import Mind, Checker, work, user, asst, honest  # noqa: E402
from _carry import Project, Transcript, block, said  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-landing-frame-")).resolve()
os.environ.setdefault("ROLLING_CONTEXT_HOME", str(root / "rch"))
os.environ.setdefault("ROLLING_CONTEXT_LOG", str(root / "debug.log"))
PROCS = []
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))   # interrupted: the `finally` below stops the proxies
TARG = 75000
CEIL = int(TARG * 1.25)
EXTRA = 18000                           # tokens nobody can evict and no character shows
rec = tp.Recorder(tokens_for_body=lambda ms: honest(ms) + EXTRA)
BLOCK = {"enabled": True, "kill_switch": str(root / "no-switch"), "capacity_margin_tokens": 1000}


def load():
    spec = importlib.util.spec_from_file_location("srv_frame", REPO / "proxy" / "server.py")
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    return srv


def late_unit(srv):
    print("LATE which messages are late, on a body the carry has copied a message of")
    old = [user(f"m{i} " + "x" * 400) for i in range(10)]
    late = [asst("ok"), user("late " + "y" * 4000)]
    plan = [{"role": "user", "content": "[prefix]"}, asst("ack")] + old[6:] + late
    files = "F" * 8000
    # The files at the head, and (behind a pinned older text) in a kept message: both are copies.
    sent = [dict(plan[0], content=[{"type": "text", "text": files}, {"type": "text", "text": "[prefix]"}])] + plan[1:-1] \
        + [dict(plan[-1], content=[{"type": "text", "text": plan[-1]["content"]}])]
    chars = srv.compressor._count_chars
    want = 2000 * chars(late) / chars(sent)
    got = srv._late_tokens(2000, old + late, 10, {"messages": sent}, plan)
    check(f"the late turn is taken off whole ({got} of 2,000), the {len(files):,} chars of files are not", abs(got - want) <= 1, (got, want))
    blind = srv._late_tokens(2000, old + late, 10, {"messages": sent}, sent)
    check("CONTROL: read from the body as it went out, the copied turn is not found", blind < 0.1 * want, blind)
    more = srv._late_tokens(2000, old + late, 10, {"messages": plan}, plan)
    check("the files count in the size: without them the same turn is a larger share", more > 1.5 * got, (more, got))


def log_of(name):
    p = root / name / "debug.log"
    return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""


def mind(name, file_tokens, trigger, block_=None):
    """A mind with the carry on, a CLAUDE.md of that size, and a transcript that records it. -> (Mind, first message, session)."""
    m = Mind(root, name, block_, rec, PROCS, trigger=trigger, target=TARG,
             env={"FERRY_CARRY_INSTRUCTIONS": "1", "FERRY_TEST_HOOKS": "1", "FERRY_TEST_SLOW_CURATION": "4"})
    proj = Project(root / name / "proj")
    text = proj.write("CLAUDE.md", "BEACON-FILE\n" + "i" * (file_tokens * 4))
    t = Transcript(m.px.home / ".claude", cwd=str(proj.dir)).start()
    t.record(text)
    return m, said(block(text), words="FIRSTWORDS"), t.sid


def turn(m, sid):
    """One request, and its row. -> (the body the stub received, the row's landing marks)."""
    n = len(m.rows("request"))
    wire = m.send(sid)
    tp.wait_until(lambda: len(m.rows("request")) > n)
    return wire, dict(x.split("=") for x in tp.marks(m.rows("request")[-1]) if x.startswith(("landing=", "late=")))


def cycles(m, sid, late, grow, n=3):
    """n curations with one turn of `late` tokens during each. -> [(landing wire, marks)]."""
    out = []
    for c in range(1, n + 1):
        turn(m, sid)                                      # over the trigger: curation c starts
        m.hist += [asst("ok"), user(f"LATE{c} " + "word " * (late * 4 // 5))]
        turn(m, sid)
        tp.wait_until(lambda: log_of(m.name).count("[BG] Compression ready") >= c
                      or "CURATION DISABLED" in log_of(m.name), timeout=60)
        m.hist += [asst("r"), user(f"landed {c}")]
        out.append(turn(m, sid))
        m.hist += [asst("ok")] + work(grow, f"n{c}", chars=4400) + [user("go")]
    return out


def has(wire, needle):
    return json.dumps(wire).count(needle)


def strikes(name):
    return [ln.split("] ", 1)[-1].strip()[:200] for ln in log_of(name).splitlines() if "-- strike " in ln]


def combo():
    print("COMBO the carry on, a pin, a large turn during every curation")
    m, first, sid = mind("combo", 10000, 130000, BLOCK)
    m.hist = [first, asst("ok first"), user("PINNED " + "p" * 8000), asst("ok pinned"), user("go")]
    turn(m, sid)
    oid = m.queue("pin", "--grep", "PINNED")[0]
    m.hist += [asst("ok go"), user("go on")]
    turn(m, sid)
    m.hist += [asst("ok")] + work(240, "old", chars=4400) + [user("go")]
    out = cycles(m, sid, 22000, 48)
    health = tp.health(m.px.port)
    held = sum(any(x in (g["note"] or "") for x in ("already running", "has not landed yet")) for g in m.rows("gate"))
    pin = m.status(oid)[1].get("outcome")
    m.stop()
    seen = [(honest(w) + EXTRA, k) for w, k in out]
    check("setup: the pin applied, a turn was held by each running curation, every landing reads over the ceiling",
          pin == "applied" and held >= 3 and all(t > CEIL for t, _k in seen), (pin, held, seen))
    check("the files and the pinned page are on every landing, once",
          all(has(w, "BEACON-FILE") == 1 and has(w[2:], "PINNED ") == 1 for w, _k in out), [(has(w, "BEACON-FILE"), has(w[2:], "PINNED ")) for w, _k in out])
    check(f"no strike, no lockout; each landing is judged {[k for _t, k in seen]}",
          not strikes("combo") and health["curation_locked_out"] is False
          and all(0 < int(k.get("landing", 0)) <= CEIL for _t, k in seen), (strikes("combo"), seen))
    check("`late` is the late turn and nothing else", all(22000 <= int(k.get("late", 0)) <= 22000 * 1.4 for _t, k in seen), seen)
    check("... so the files, the pin, system and tools are in the landing",
          all(abs(int(k["landing"]) + int(k["late"]) - t) <= 1 for t, k in seen if k), seen)
    check("no alarm about landings", "curation-not-landing" not in json.dumps(health["alarm"]), health["alarm"])


def frame():
    print("FRAME files that alone nearly fill the target: a real thrash")
    m, first, sid = mind("frame", 66000, 150000)
    m.hist = [first, asst("ok first")] + work(200, "old", chars=4400) + [user("go")]
    out = cycles(m, sid, 4000, 70)
    locked = tp.health(m.px.port)["curation_locked_out"]
    m.stop()
    log = log_of("frame")
    check("three strikes and the lockout, late turns or not", len(strikes("frame")) == 3 and locked is True
          and all("curation landed at" in x for x in strikes("frame")), (strikes("frame"), [(honest(w) + EXTRA, k) for w, k in out]))
    check("... and the log says what the floor is made of", "and the instruction files Ferry carries on every request" in log
          and all(has(w, "BEACON-FILE") == 1 for w, _k in out))


def f13():
    print("F13 the emergency curation, with files at the head")
    m, first, sid = mind("f13", 10000, 130000)
    m.hist = [first, asst("ok first")] + work(60, "old", chars=4400) + [user("go")]
    rec.statuses.append((400, b'{"type":"error","error":{"type":"invalid_request_error","message":"prompt is too long"}}'))
    n = len(rec.got)
    wire, k = turn(m, sid)
    m.stop()
    check(f"judged on its own retry, nothing late, the files on it once {k}", len(rec.got) == n + 2 and len(wire) < len(m.hist)
          and has(wire, "BEACON-FILE") == 1 and k.get("late") == "0" and int(k.get("landing", 0)) == honest(wire) + EXTRA
          and not strikes("f13"), (len(rec.got) - n, k, honest(wire) + EXTRA))


def slot(srv):
    print("SLOT who gives way to whom")
    NL = "curation-not-landing"

    def fresh(standing=True):
        srv._standing = srv._alarm = None
        srv._carry_broken.clear()
        srv._carry_why.update(files=[], frame=[], agents=[])
        srv._convergence.update(locked_out=False, strikes=0, watch=None)
        if standing:
            srv._raise_not_landing(session="sess", messages=9, tokens=9, curation_1="one", curation_2="two")

    def now():
        return (srv._alarm or {}).get("kind"), (srv._alarm or {}).get("also")

    def carry(**why):
        srv._carry_why.update(dict(files=[], frame=[], agents=[]), **why)
        srv._carry_alarm()

    fresh()
    trail = [now()]
    for why in ({"files": ["session a: lost"]}, {"files": ["session a: lost"]}, {}):
        carry(**why)
        trail.append(now())
    check("`carry` takes the slot from it and shows it beside; gone, it is back", trail == [(NL, None), ("carry", NL), ("carry", NL), (NL, None)], trail)
    carry(files=["session a: lost"])
    srv._prefix_used(("sess", ""))
    check("... and a prefix ends only the one beside", now() == ("carry", None), now())
    fresh(standing=False)
    carry(files=["session a: lost"])
    srv._raise_not_landing(session="sess", messages=9, tokens=9, curation_1="one", curation_2="two")
    check("a standing `carry` keeps the slot when curations stop landing", now() == ("carry", NL), now())

    fresh()
    carry(agents=["agent b: lost"])
    a = now()
    srv._prefix_used(("sess", ""))
    carry(agents=["agent b: lost"])
    b = now()
    srv._raise_not_landing(session="sess", messages=9, tokens=9, curation_1="one", curation_2="two")
    carry(agents=["agent b: lost"])
    check("`carry-agent`, the lowest, waits for it, has the slot alone, and gives it up again",
          (a, b, now()) == ((NL, None), ("carry-agent", None), (NL, None)), (a, b, now()))

    fresh()
    srv._raise_alarm("tags: a page is NOT private", kind="tags-op-undone")
    a = now()
    carry(files=["session a: lost"])
    b = now()
    srv._clear_alarm()                                    # the next good turn ends it
    c = now()
    carry(files=["session a: lost"])
    check("`tags-op-undone` takes the slot, `carry` stands below it, and has the slot as soon as that ends",
          (a, b, c, now()) == (("tags-op-undone", NL), ("tags-op-undone", NL), ("carry", NL), ("carry", NL)), (a, b, c, now()))

    allow, anthropic = srv._ALLOW_CLAUDE_MODELS, srv.endpoints.is_anthropic
    srv._ALLOW_CLAUDE_MODELS, srv.endpoints.is_anthropic = False, lambda *_a: False
    try:
        trail = []
        for before in ({}, {"files": ["session a: lost"]}):
            fresh()
            carry(**before)
            srv._check_model_leak("claude-opus-5-5", "", 9, True, "sess")
            trail.append(now())
            carry(**before)
            trail.append(now())
    finally:
        srv._ALLOW_CLAUDE_MODELS, srv.endpoints.is_anthropic = allow, anthropic
    check("`model-leak` takes the slot from not-landing and from `carry`, keeps it, and not-landing stays beside",
          trail == [("model-leak", NL)] * 4, trail)

    fresh()
    srv._convergence.update(locked_out=True, floor_at_lockout=1)
    carry(files=["session a: lost"])
    srv._raise_alarm("NOT CONVERGING", kind="thrash")
    a = now()
    carry(files=["session a: lost"])
    check("`thrash` takes the slot, `carry` does not take it back", a == now() == ("thrash", NL), (a, now()))
    fresh(standing=False)


def canary():
    print("CANARY")
    data = str(root / "canary-data")
    os.makedirs(data)
    say = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body = json.dumps(say if self.path == "/health" else {}).encode()
            self.send_response(200 if self.path == "/health" else 401)
            self.send_header("X-Ferry-Canary", self.headers.get("X-Ferry-Canary") or "")
            self.send_header("X-Ferry-Data", os.path.realpath(data))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    detail = {"session": "sess", "messages": 412, "tokens": 173000, "curation_1": "CURATION-ONE", "curation_2": "CURATION-TWO"}
    carry = {"enabled": True, "not_carried": [], "frame": {"tokens": 9, "target": 10, "share": 0.9, "limit": 0.75}}

    say_locked = []

    def ask(alarm, locked=False):
        say.clear()
        say.update(locked_conversations=say_locked, curation_locked_out=locked, lockout_note="floor", curation_mode="ferry", alarm=alarm, carry=carry)
        r = subprocess.run([sys.executable, str(REPO / "tools" / "ferry-canary"), "--port", str(server.server_port), "--data", data],
                           capture_output=True, text=True, timeout=60)
        return r.returncode, (r.stdout + r.stderr).strip().splitlines()

    beside = {"kind": "carry", "alarm": "carry: look", "files": ["session a: LOSTFILE"], "also": "curation-not-landing", "also_detail": detail}
    for what, alarm, needles in (("not landing alone", dict(detail, kind="curation-not-landing"), ["CURATION-TWO"]),
                                 ("beside `carry`", beside, ["CURATION-TWO", "LOSTFILE"])):
        rc, out = ask(alarm)
        check(f"{what}: exit 0, every warning, the OK line last with the frame", rc == 0 and all(any(n in ln for ln in out[:-1]) for n in needles)
              and out[-1].startswith("ferry-canary: OK") and "(carry on;" in out[-1], (rc, out))
    rc, out = ask(beside, locked=True)
    check("a lockout is exit 1 whatever stands beside", rc == 1 and "thrash lockout" in "\n".join(out), (rc, out))
    say_locked.append({"session": "sess", "agent": "agent-1", "floor": 131000})
    rc, out = ask(None)
    check("a helper locked out alone: exit 0 and a warning that names it", rc == 0 and any("agent-1" in ln and "131000" in ln for ln in out[:-1])
          and out[-1].startswith("ferry-canary: OK"), (rc, out))
    server.shutdown()


try:
    srv = load()
    late_unit(srv)
    slot(srv)
    canary()
    combo()
    frame()
    f13()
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
