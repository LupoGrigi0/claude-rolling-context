#!/usr/bin/env python3
"""A busy machine, or one bad rule, does not take a mind's tags away (2026-12-27).

Every rule regex is timed at start (hooks/ferry_config.py). It was timed by the clock: on a busy machine a good one took
226 ms, the whole tags layer was off until the next restart, and the alarm was gone after the first good turn.

  BUSY   on ONE core with many others at work: good regexes (0 and 70 ms) are accepted, every time; a catastrophic one is refused as ever, after 2 s
         of CPU time; a slow one is refused for what it costs. Given no time at all, it says so,
         and a block with many regexes holds the start no longer than one
         control: the tree before, from history, refuses good ones
  RULE   a real proxy: a bad rule beside a good one is left out alone: pins ride, a private mark applies, the good rule stands;
         alarm `tags-rule`, /health bad_rules, ferry-canary. A bad rule over a built-in kind, or a bad budget, is an error of the
         block as before; install refuses any bad rule as before
         control: the tree before: all of it off
  OFF    what "tags off" means for private pages, so that the RUNBOOK stays true: one that was private stays private in a
         curation; one marked meanwhile does not (a known gap, printed as a finding)
  HOOK   a proxy that answers /health after 5 s is reused, not given up. control: the tree before gives it up after 3 s

Run: python3 tests/test_tags_busy_start.py      (stdlib only, POSIX)
"""
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
from _tags_s3 import Checker, Mind, asst, honest, user, work  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-busy-")).resolve()
PROCS, BURN = [], []
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))    # interrupted: the `finally` below stops everything
EXTRA = [0]
rec = tp.Recorder(tokens_for_body=lambda ms: honest(ms) + EXTRA[0])

GOOD_RX = r"^stat -c %Y [A-Za-z0-9_./-]+$"
EVIL_RX = r"^(a+)+b"
COSTS = r"a{0,%d}b"                                       # 100,000 starts, up to so many steps each: its cost is ours to choose
BLOCK = {"enabled": True, "kill_switch": str(root / "no-switch"), "capacity_margin_tokens": 500, "pin_budget_tokens": 4000}


def minimal(name, regex):
    return {"name": name, "policy": "minimal", "match": {"text_prefix": [f"[{name}"]}, "prompt": f"[{name}] what is new?",
            "loop_tools": [{"tool": "Bash", "command_regex": regex}]}


GOOD, BAD = minimal("good", GOOD_RX), minimal("bad", EVIL_RX)
ASK = r"""
import importlib.util, json, resource, sys, time
s = importlib.util.spec_from_file_location("fc", sys.argv[1] + "/hooks/ferry_config.py"); fc = importlib.util.module_from_spec(s); s.loader.exec_module(fc)
if len(sys.argv) > 3:
    fc.TAGS_REGEX_WALL_S = float(sys.argv[3])
c = resource.getrusage(resource.RUSAGE_CHILDREN); t = time.monotonic()
e = fc._regex_error("f", sys.argv[2])
d = resource.getrusage(resource.RUSAGE_CHILDREN)
print(json.dumps({"why": e and e[1], "wall": time.monotonic() - t, "cpu": d.ru_utime + d.ru_stime - c.ru_utime - c.ru_stime}))
"""


MANY = r"""
import importlib.util, json, sys, time
s = importlib.util.spec_from_file_location("fc", sys.argv[1] + "/hooks/ferry_config.py"); fc = importlib.util.module_from_spec(s); s.loader.exec_module(fc)
t = time.monotonic(); left, bad, err = fc.tags_usable(sys.argv[2], 30000, 16000)
print(json.dumps({"wall": time.monotonic() - t, "bad": len(bad), "err": err}))
"""


def ask(tree, regex, wall=None):
    """-> how that tree judges this regex, in a new process (which inherits the starved core)."""
    r = subprocess.run([sys.executable, "-c", ASK, str(tree), regex, *([str(wall)] if wall else [])], capture_output=True, text=True, timeout=120)
    try:
        return json.loads(r.stdout.splitlines()[-1])
    except (ValueError, IndexError):
        return {"why": "ERROR " + r.stderr[-300:], "wall": 0, "cpu": 0}


def busy(before):
    print("BUSY")
    base, some = min(ask(REPO, GOOD_RX)["cpu"] for _ in range(3)), min(ask(REPO, COSTS % 400)["cpu"] for _ in range(3))
    step = max((some - base) / 400, 1e-7)                 # CPU seconds per step of the bound, on this machine
    honest_rx, slow_rx = COSTS % int(0.07 / step), COSTS % min(60000, int(0.8 / step))
    quiet = {name: ask(REPO, rx) for name, rx in (("good", GOOD_RX), ("honest", honest_rx), ("endless", EVIL_RX), ("slow", slow_rx))}
    check("on a quiet machine: a good one and one of ~70 ms pass, an endless one and one of ~800 ms do not", quiet["good"]["why"] is None
          and quiet["honest"]["why"] is None and "did not finish within 2 s" in str(quiet["endless"]["why"]) and "took " in str(quiet["slow"]["why"]), quiet)
    if not hasattr(os, "sched_setaffinity"):
        print("  (no way to pin to one core here: the starved part is not run)")
        return
    cores = os.sched_getaffinity(0)
    os.sched_setaffinity(0, {sorted(cores)[-1]})          # inherited by what is started from here on
    try:
        for _ in range(10):                               # as many as it takes: other people's load counts too
            BURN.extend(subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(5))
            time.sleep(1)
            if ask(REPO, honest_rx)["wall"] > 1.2:
                break
        rxs = [GOOD_RX, GOOD_RX, honest_rx, honest_rx, honest_rx]
        new, old = [ask(REPO, x) for x in rxs], [ask(before, x) for x in rxs] if before else []
        starved = min(x["wall"] / max(x["cpu"], 1e-6) for x in new)
        check(f"setup: the core is starved, the clock runs at least {starved:.0f} times as fast as the probe", starved > 8, new)
        no_time = [x for x in new if "no time" in str(x["why"]) and x["wall"] >= 5.9]
        check(f"good regexes are accepted, {sum(x['why'] is None for x in new)} of 5 ({max(x['wall'] for x in new):.1f} s by the clock); none is called "
              f"bad, {len(no_time)} got no time", all(x["why"] is None or x in no_time for x in new) and len(no_time) < 3, new)
        bad = [x["why"] for x in old if x["why"]]
        check(f"CONTROL (must FAIL it): before, it was refused {len(bad)} of 5 times: {(bad or ['-'])[0][:70]}", bad, old)
        none = ask(REPO, GOOD_RX, wall=0.05)
        check("given no time at all, it says so, and does not call the regex bad", "gave the probes no time" in str(none["why"]) and "may be fine" in none["why"], none)
        many = json.dumps(dict(BLOCK, rules=[minimal(f"r{k}", honest_rx + "c" * k) for k in range(12)]))
        r = subprocess.run([sys.executable, "-c", MANY, str(REPO), many], capture_output=True, text=True, timeout=200)
        got = json.loads(r.stdout or "{}")
        check(f"twelve regexes together hold the start no longer than one backstop ({got.get('wall', 0):.1f} s)", 0 < got.get("wall", 0) < 9, (got, r.stderr[-300:]))
    finally:
        for p in BURN:
            p.kill()
        for p in BURN:
            p.wait()
        BURN.clear()
        os.sched_setaffinity(0, cores)
    check(f"the endless one costs 2 s of CPU time and no more ({quiet['endless']['cpu']:.1f} s)", 1.5 < quiet["endless"]["cpu"] < 3.5, quiet["endless"])


def load(tree):
    spec = importlib.util.spec_from_file_location(f"fc_{Path(tree).name}", Path(tree) / "hooks" / "ferry_config.py")
    fc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fc)
    return fc


def index(wire):
    c = wire[0]["content"]
    return c if isinstance(c, str) else "".join(b.get("text", "") for b in c)


def story(name, tree):
    """A mind with a private page and a pin; then a start with one bad rule beside a good one."""
    m, o = Mind(root, name, dict(BLOCK, rules=[GOOD]), rec, PROCS, tree=tree, trigger=30000, target=16000), {}
    m.hist = work(3, "lead", chars=600) + [user("SECRETA told no one"), asst("SECRETA kept"), user("PINPAGE keep me"), asst("PINPAGE ok"),
                                           user("SECRETB later"), asst("SECRETB ok")] + work(24, "tail", chars=900) + [user("go")]
    m.send()
    ops = [m.queue("add", "private", "--grep", "SECRETA")[0], m.queue("pin", "--grep", "PINPAGE")[0]]
    m.hist += [asst("k"), user("1")]
    m.send()
    o["setup"] = [m.status(x)[0] for x in ops]
    m.block = dict(BLOCK, rules=[BAD, GOOD])
    m.restart()
    h = tp.health(m.px.port)
    o["state"], o["bad"], o["rules"], o["alarm"] = h["tags"]["state"], h["tags"].get("bad_rules"), h["tags"].get("minimal_rules"), h.get("alarm") or {}
    c = subprocess.run([sys.executable, str(REPO / "tools" / "ferry-canary"), "--port", str(m.px.port), "--data", os.path.realpath(m.data)],
                       capture_output=True, text=True, timeout=90)
    o["canary"] = c.returncode, c.stdout + c.stderr
    late = m.queue("add", "private", "--grep", "SECRETB")[0]
    m.hist += [asst("k"), user("2")]
    m.send()
    o["late"] = m.status(late)[0]
    log = root / name / "debug.log"
    n = log.read_text(errors="replace").count("[BG] Compression ready")
    EXTRA[0] = 30000
    m.hist += [asst("k"), user("3")]
    m.send()
    EXTRA[0] = 0
    o["curated"] = tp.wait_until(lambda: log.read_text(errors="replace").count("[BG] Compression ready") > n, timeout=30)
    m.hist += [asst("k"), user("4")]
    w = m.send()
    o["A"], o["B"], o["private lines"], o["pin"] = "SECRETA" in index(w), "SECRETB" in index(w), index(w).count("- [private, "), "PINPAGE" in json.dumps(w[1:])
    o["said later"] = tp.health(m.px.port)["tags"].get("bad_rules")
    m.stop()
    return o


def rule(before):
    print("RULE")
    fc = load(REPO)
    j = json.dumps
    left, bad, err = fc.tags_usable(j(dict(BLOCK, rules=[BAD, GOOD])), 30000, 16000)
    check("the bad rule is left out and named, the good one and the rest stay", err is None and [b[:2] for b in bad] == [("bad", "tags.rules[bad].loop_tools[0].command_regex")]
          and json.loads(left) == dict(BLOCK, rules=[GOOD]), (left, bad, err))
    check("a rule named twice: the second is left out; one that is no object, or a keepalive-check without a prompt: too",
          [len(fc.tags_usable(j(dict(BLOCK, rules=[GOOD, x])))[1]) for x in (GOOD, 7, {"name": "keepalive-check"})] == [1, 1, 1])
    for what, blk in (("a bad rule over a built-in kind", dict(BLOCK, rules=[GOOD, {"name": "doorbell-ring", "found_markers": []}])),
                      ("an unknown built-in kind", dict(BLOCK, rules=[GOOD, {"name": "x", "kind": "builtin"}])),
                      ("a bad budget beside a bad rule", dict(BLOCK, rules=[BAD], pin_budget_tokens=16000)),
                      ("rules that are no list", dict(BLOCK, rules={}))):
        left, bad, err = fc.tags_usable(j(blk), 30000, 16000)
        check(f"{what}: an error of the whole block, as before", err is not None, (bad, err))
    check("a good block passes unchanged, byte for byte", fc.tags_usable(j(dict(BLOCK, rules=[GOOD]))) == (j(dict(BLOCK, rules=[GOOD])), [], None)
          and fc.tags_usable("") == ("", [], None))
    check("install still refuses a bad rule", "tags.rules[bad]" in fc.tags_install_error({"tags": j(dict(BLOCK, rules=[BAD, GOOD])), "trigger": 30000, "target": 16000}))
    o = story("now", REPO)
    check("a real proxy with one bad rule: tags on, the good rule stands, bad_rules and the alarm `tags-rule` name the other", o["setup"] == [0, 0]
          and o["state"] == "on" and len(o["bad"]) == 1 and o["bad"][0].startswith("bad: tags.rules[bad]") and o["alarm"].get("kind") == "tags-rule", o)
    check("... ferry-canary warns and does not fail", o["canary"][0] in (0, 4) and "TAGS rule-off" in o["canary"][1] and "FAIL" not in o["canary"][1], o["canary"])
    check("... a page made private then is private in the next curation, like the one before; the pin rides", o["late"] == 0 and o["curated"]
          and not o["A"] and not o["B"] and o["private lines"] == 4 and o["pin"], o)
    check("... /health says it for as long as it is so", o["said later"] == o["bad"], o["said later"])
    print("OFF")
    c = story("before", before) if before else {}
    check("CONTROL (must FAIL RULE): before, one bad rule and everything was off: no pin on the wire, the new private mark not taken",
          c.get("state") == "config-error" and c["late"] != 0 and not c["pin"], c)
    check("with tags off a page that WAS private stays private in a curation", c.get("curated") and not c["A"] and c["private lines"] == 2, c)
    check.finding("with tags off, a page marked private MEANWHILE is honoured (docs/RUNBOOK.md section 6)", not c.get("B"),
                  "its first words are in the index until tags are back and the next curation has run")


class Slow(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        time.sleep(5)
        out = json.dumps({"upstream_url": "https://api.anthropic.com"}).encode()
        try:
            self.send_response(200)
            self.send_header("X-Ferry-Data", str((root / "slow-data").resolve()))
            self.send_header("content-length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
        except OSError:
            pass                                          # the tree before has gone


def hook(before):
    print("HOOK")
    srv = HTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    for d in ("slow-data", "slow-home/.claude"):
        (root / d).mkdir(parents=True)
    (root / "slow-home" / "preferences.json").write_text(json.dumps({"ferry": {"port": srv.server_port, "data_dir": str(root / "slow-data"),
                                                                               "upstream": "https://api.anthropic.com"}}), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not re.match("FERRY|ROLLING|ANTHROPIC|CLAUDE", k)}
    env.update(HOME=str(root / "slow-home"), USERPROFILE=str(root / "slow-home"))

    def matches(tree):
        r = subprocess.run([sys.executable, str(Path(tree) / "hooks" / "ferry_config.py"), "proxy-matches", str(srv.server_port)], env=env,
                           capture_output=True, text=True, timeout=60)
        return r.returncode, (r.stdout + r.stderr).strip()[-200:]
    got = matches(REPO)
    check("the running proxy answers after 5 s: the hook reuses it", got[0] == 0, got)
    got = matches(before)
    check("CONTROL (must FAIL it): before, it was given up (`did not answer`), and the hook pointed the mind away from Ferry", got[0] != 0 and "did not answer" in got[1], got)
    srv.shutdown()


try:
    before, sha = tp.history_tree_before(root, "before", "def _time_regex(", "hooks/ferry_config.py")
    check(f"the control tree is the parent of the change, from history ({str(sha)[:10]})", before is not None, sha)
    busy(before)
    rule(before)
    hook(before)
except tp.CouldNotLook as e:
    print(f"COULD-NOT-LOOK: {e}")
    check("the proxies came up", False, e)
finally:
    for p in BURN:
        p.kill()
    tp.stop_all(PROCS)
    if check.failed or not check.passed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed or not check.passed else 0)
