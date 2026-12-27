#!/usr/bin/env python3
"""tools/ferry-watchdog: the outside actor repairs and ALERTS; when healthy it is silent.

Temp HOME, stub upstream, Ferry port 15700-15799, a fake `hacs` that records
alerts instead of sending them. Stops only PIDs it saw.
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
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _isolate import home_env  # noqa: E402
from _tags_proxy import history_tree, TREE_DIRS  # noqa: E402

if not hasattr(os, "getuid"):
    print("SKIP(env): bash watchdog + cron")
    print("0 passed, 0 failed")
    raise SystemExit(0)

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({ctx})" if ctx else ""))


class Stub(BaseHTTPRequestHandler):
    slow = 0          # seconds to stall before answering (a SLOW upstream)

    def _a(self):
        if Stub.slow:
            time.sleep(Stub.slow)
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        self.send_response(401)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"type":"error"}')

    do_GET = do_POST = _a

    def log_message(self, *a):
        pass


def free_port():
    for p in range(15700, 15800):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", p))
            return p
        except OSError:
            continue
        finally:
            s.close()
    raise SystemExit("no free port")


from http.server import ThreadingHTTPServer as _THS
stub = _THS(("127.0.0.1", 0), Stub)
threading.Thread(target=stub.serve_forever, daemon=True).start()
port = free_port()
root = Path(tempfile.mkdtemp(prefix="ferry-wd-"))
home, cfg = root / "home", root / "cfg"
home.mkdir(); cfg.mkdir()
(home / "preferences.json").write_text(json.dumps(
    {"ferry": {"port": port, "upstream": f"http://127.0.0.1:{stub.server_port}"}}))
alerts = root / "alerts.txt"
fake = root / "hacs"
fake.write_text(f'#!/bin/sh\n[ "$1" = whoami ] && echo Test-0000 && exit 0\n'
                f'echo "TO=$2 SUBJ=$3" >> {alerts}\ncat >> {alerts}\n')
fake.chmod(0o755)
env = {k: v for k, v in os.environ.items()
       if not k.startswith(("ROLLING_CONTEXT_", "FERRY_", "ANTHROPIC_")) and k != "CLAUDE_CONFIG_DIR"}
env.update(home_env(home), CLAUDE_CONFIG_DIR=str(cfg), FERRY_HACS=str(fake), FERRY_SECOND_LOOK="1")
seen = set()


LOG = home / "ferry-data" / "watchdog.log"


def wd():
    # Not a TTY (as under cron): the watchdog writes its OWN log; read it.
    before = LOG.read_text() if LOG.exists() else ""
    r = subprocess.run(["bash", str(REPO / "tools" / "ferry-watchdog")], env=env,
                       capture_output=True, text=True, timeout=180)
    after = LOG.read_text() if LOG.exists() else ""
    return r.returncode, r.stdout + r.stderr + after[len(before):]


def holder():
    r = subprocess.run([sys.executable, str(REPO / "hooks" / "ferry_config.py"), "who-holds", str(port)],
                       env=env, capture_output=True, text=True)
    p = r.stdout.strip()
    if p.isdigit():
        seen.add(int(p))
        return int(p)
    return None


try:
    code, out = wd()                         # no proxy at all -> repair + alert
    check("dead Ferry -> watchdog repairs it (exit 0)", code == 0, out[-300:])
    check("...a proxy now holds the port", holder() is not None)
    a = alerts.read_text() if alerts.exists() else ""
    check("...and ALERTS the mind itself", "TO=Test-0000" in a and "RESTARTED" in a, a[:200])

    alerts.unlink(missing_ok=True)
    # Recreate the lock and log on a HEALTHY run (no restart), as under cron: a
    # restart's proxy startup sweep would tighten them and mask the bug.
    (home / "ferry-data" / "watchdog.lock").unlink(missing_ok=True)
    LOG.unlink(missing_ok=True)
    code, out = wd()                         # healthy -> silent
    check("control: healthy Ferry -> exit 0", code == 0, out[-200:])
    check("control: healthy Ferry -> NO alert", not alerts.exists())
    import stat as _st
    for f in ("watchdog.log", "watchdog.lock"):
        fp = home / "ferry-data" / f
        m = _st.S_IMODE(fp.stat().st_mode) if fp.exists() else None
        check(f"{f} is owner-only (Forge: born world-readable under cron)", m is not None and not (m & 0o077), oct(m or 0))

    # Forge's blocker: the UPSTREAM dies (network blip), Ferry is fine. The
    # watchdog must wait -- no restart, no rollback, no withdraw, no alert.
    # Forge, Den 2026-12-07: a SLOW upstream (no answer within the canary's
    # 30 s) must read as UPSTREAM-DOWN, not FAIL -- else a healthy proxy is
    # restarted, and if it lasts, rolled back and withdrawn.
    before = holder()
    Stub.slow = 45
    _cs = subprocess.run([sys.executable, str(REPO / "tools" / "ferry-canary")], env=env,
                         capture_output=True, text=True, timeout=120)
    check("SLOW upstream (no answer in 30 s): canary exit 4 UPSTREAM-DOWN, not FAIL",
          _cs.returncode == 4, (_cs.returncode, (_cs.stdout + _cs.stderr)[-200:]))
    code, out = wd()
    check("...watchdog WAITS, same pid, no alert", code == 0 and "waiting" in out
          and holder() == before and not alerts.exists(), (code, out[-200:]))
    # Forge's follow-up: a proxy whose forwarding is HUNG also reads
    # UPSTREAM-DOWN. Never a restart, but after 6 in a row, ONE alert.
    (home / "ferry-data" / "upstream-down-count").write_text("4\n")
    wd()                                      # 5th: no alert yet
    check("UPSTREAM-DOWN x5: still no alert", not alerts.exists())
    code, out = wd()                          # 6th: alert once, still no restart
    a = alerts.read_text() if alerts.exists() else ""
    check("UPSTREAM-DOWN x6: ONE alert 'proxy may be hung', still the same pid",
          "may be hung" in a and holder() == before, a[:160])
    alerts.unlink(missing_ok=True)
    wd()                                      # 7th: no repeat
    check("...not repeated on the 7th run", not alerts.exists())
    Stub.slow = 0

    # --- DISK (Forge, 2026-12-17): log free space every run; alert a human ONCE
    # per hour when low; never restart over it.
    alerts.unlink(missing_ok=True)
    pid_before = holder()
    fake = root / "fake-df.sh"
    fake.write_text("#!/bin/sh\necho 'Filesystem 1024-blocks Used Available Capacity Mounted'\n"
                    "echo 'fake 100000000 99000000 500000 99% /'\n")
    fake.chmod(0o755)
    env["FERRY_DISK_TEST_DF"] = str(fake)
    stamp = root / "disk-stamp"          # tmpfs in production; private here
    env["FERRY_DISK_STAMP"] = str(stamp)
    stamp.unlink(missing_ok=True)
    code, out = wd()
    a = alerts.read_text() if alerts.exists() else ""
    check("low disk: the run logs free space", "disk free=500000KB used=99%" in out, out[-300:])
    check("...ONE alert to a human, naming DISK LOW", "DISK LOW" in a, a[:200])
    check("...and it restarts nothing (same pid)", holder() == pid_before)
    alerts.unlink(missing_ok=True)
    wd()
    check("...not repeated within the hour", not alerts.exists())
    fake.write_text("#!/bin/sh\necho 'Filesystem 1024-blocks Used Available Capacity Mounted'\n"
                    "echo 'fake 100000000 40000000 60000000 40% /'\n")
    code, out = wd()
    check("healthy disk: logged, no alert, the rate-limit stamp cleared",
          "used=40%" in out and not alerts.exists()
          and not stamp.exists(), out[-200:])
    # Forge: a FULL disk cannot hold the stamp; with it on tmpfs, a data dir that
    # refuses new files still gets exactly ONE alert across two runs.
    fake.write_text("#!/bin/sh\necho 'Filesystem 1024-blocks Used Available Capacity Mounted'\n"
                    "echo 'fake 100000000 99999000 1000 100% /'\n")
    alerts.unlink(missing_ok=True)
    dd = home / "ferry-data"
    dd.chmod(0o500)
    try:
        wd(); wd()
    finally:
        dd.chmod(0o700)
    a = alerts.read_text() if alerts.exists() else ""
    check("data dir unwritable (full disk): exactly ONE alert across two runs",
          a.count("SUBJ=[ferry-watchdog] DISK LOW") == 1, a.count("SUBJ=[ferry-watchdog] DISK LOW"))
    check("...and it says the data dir is NOT writable", "NOT writable" in a, a[:300])
    stamp.unlink(missing_ok=True)
    alerts.unlink(missing_ok=True)       # later sections assert "no alert"
    env.pop("FERRY_DISK_TEST_DF")
    code, out = wd()
    check("real df: the run logs a free-space line (the history exists)", "disk free=" in out, out[-200:])
    # --- RAW-SIZE (card T43): the alarm is about Claude Code's transcript, which no restart
    # shrinks. A real breach on this very proxy (limit 1,000 chars), then the watchdog, twice.
    import urllib.request
    pj = home / "preferences.json"
    conf_ = json.loads(pj.read_text(encoding="utf-8"))
    conf_["ferry"]["tags"] = {"raw_size_alarm_chars": 1000}
    pj.write_text(json.dumps(conf_), encoding="utf-8")
    subprocess.run(["bash", str(REPO / "bin" / "ferry-restart")], env=env, capture_output=True, text=True, timeout=180)
    raw_pid = holder()
    alerts.unlink(missing_ok=True)
    body_ = json.dumps({"model": "claude-opus-5-5", "max_tokens": 8, "stream": True,
                        "tools": [{"name": f"t{i}", "description": "d", "input_schema": {"type": "object"}}
                                  for i in range(40)],
                        "messages": [{"role": "user", "content": "raw " + "x" * 5000}]}).encode()

    def raw_alarm():
        """One main-shaped request over the limit (the stub answers 401), then /health.alarm.kind."""
        try:
            urllib.request.urlopen(urllib.request.Request(
                f"http://127.0.0.1:{port}/v1/messages", data=body_, method="POST",
                headers={"Content-Type": "application/json", "x-api-key": "t",
                         "X-Claude-Code-Session-Id": "sess-raw"}), timeout=60).read()
        except Exception:
            pass
        h_ = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=10).read())
        return (h_.get("alarm") or {}).get("kind")

    k1 = raw_alarm()
    c1, o1 = wd()
    p1 = holder()
    k2 = raw_alarm()
    c2, o2 = wd()
    n_alerts = alerts.read_text().count("TO=") if alerts.exists() else 0
    check("T43 setup: the restarted proxy raises the raw-size alarm on a body over its limit, and still holds it at the "
          "second run", raw_pid is not None and k1 == "raw-size" and k2 == "raw-size", (raw_pid, k1, k2))
    check("T43: with /health.alarm.kind == raw-size the watchdog takes NO restart action, twice: exit 0, the same pid, no "
          "`restarting` line", (c1, c2) == (0, 0) and p1 == raw_pid and holder() == raw_pid
          and "restarting" not in o1 + o2, (c1, c2, raw_pid, holder(), (o1 + o2)[-300:]))
    a = alerts.read_text() if alerts.exists() else ""
    check("T43: the watchdog sends ONE human alert per rearm window (two runs, one alert): it names raw-size, the size and "
          "the limit, and says a restart cannot help", n_alerts == 1 and "raw-size" in a and "limit of 1000" in a
          and "cannot shrink" in a, (n_alerts, a[:400]))
    rstamp = home / "ferry-data" / "raw-size-alerted"
    check("T43: the window's stamp is in this mind's own data dir, owner-only", rstamp.exists()
          and not (_st.S_IMODE(rstamp.stat().st_mode) & 0o077), str(rstamp))
    alerts.unlink(missing_ok=True)
    rstamp.write_text(f"{int(time.time()) - 3601}\n", encoding="utf-8")        # the window has passed
    k3 = raw_alarm()
    c3, o3 = wd()
    c4, o4 = wd()
    n3 = alerts.read_text().count("TO=") if alerts.exists() else 0
    check("T43: once the window has passed and the alarm still holds: one more alert, not two; still no restart",
          k3 == "raw-size" and (c3, c4) == (0, 0) and n3 == 1 and holder() == raw_pid and "restarting" not in o3 + o4,
          (k3, c3, c4, n3, holder(), raw_pid))
    # --- S4 (review of 2571b52): a stamp must never silence an alert nobody got.
    down = root / "hacs-down"
    tries = root / "tries.txt"
    down.write_text(f'#!/bin/sh\n[ "$1" = whoami ] && echo Test-0000 && exit 0\necho "TO=$2 SUBJ=$3" >> {tries}\n'
                    'cat >/dev/null\nexit 1\n')
    down.chmod(0o755)
    low = root / "low-df.sh"
    low.write_text("#!/bin/sh\necho 'Filesystem 1024-blocks Used Available Capacity Mounted'\n"
                   "echo 'fake 100000000 99000000 500000 99% /'\n")
    low.chmod(0o755)

    def s4(tree, st_file, subj):
        """The alert `subj` with its stamp a day ahead; then with every send failing, now and ten minutes on."""
        def run(hacs="hacs"):
            for f in (alerts, tries):
                f.unlink(missing_ok=True)
            subprocess.run(["bash", str(tree / "tools" / "ferry-watchdog")], env=dict(env, FERRY_HACS=str(root / hacs)),
                           capture_output=True, text=True, timeout=180)
            return tuple(f.read_text().count(subj) if f.exists() else 0 for f in (alerts, tries))

        def stamp_at(off):
            st_file.write_text(f"{int(time.time()) + off}\n", encoding="utf-8")
        o_ = {"alarm": raw_alarm()}
        stamp_at(86400)
        o_["future"], o_["then"] = run()[0], run()[0]
        stamp_at(-7200)
        o_["failed"], o_["at_once"] = run("hacs-down")[1], run("hacs-down")[1]
        st_file.write_text(f"{int(st_file.read_text()) - 600}\n", encoding="utf-8")      # ten minutes later
        o_["later"], o_["done"] = run()[0], run()[0]
        return o_

    WANT = {"alarm": "raw-size", "future": 1, "then": 0, "failed": 1, "at_once": 0, "later": 1, "done": 0}
    env.update(FERRY_DISK_TEST_DF=str(low), FERRY_DISK_STAMP=str(stamp))
    old4, sha4, _i = history_tree(root, "before-s4", "stamp_due", "tools/ferry-watchdog", dirs=TREE_DIRS + ("tools", "docs"))
    check("S4 control setup: the tree before it, from history", old4 is not None, sha4)
    for what, st_file, subj in (("raw-size", rstamp, "SUBJ=[ferry-watchdog] raw-size"),
                                ("disk", stamp, "SUBJ=[ferry-watchdog] DISK LOW")):
        o_ = s4(REPO, st_file, subj)
        check(f"S4 {what}: a stamp in the future does not silence the alert (one, then quiet); when every send fails it is "
              "tried again ten minutes later, not at the next run and not after the whole window", o_ == WANT, o_)
        if old4 is not None:
            oc_ = s4(old4, st_file, subj)
            check(f"CONTROL (must FAIL S4 {what}): before, the future stamp silences it, and so does the failed send",
                  oc_["future"] == 0 and oc_["failed"] == 1 and oc_["later"] == 0, oc_)
    check("S4: nothing was restarted over any of it", holder() == raw_pid, (holder(), raw_pid))
    env.pop("FERRY_DISK_TEST_DF")
    stamp.unlink(missing_ok=True)
    alerts.unlink(missing_ok=True)
    htree, hsha, _i = history_tree(root, "before-t43", "raw-size-alerted", "tools/ferry-watchdog",
                                   dirs=TREE_DIRS + ("tools", "docs"))
    check("T43 control setup: the tree before it, from history", htree is not None, hsha)
    if htree is not None:
        rstamp.unlink(missing_ok=True)
        k5 = raw_alarm()
        subprocess.run(["bash", str(htree / "tools" / "ferry-watchdog")], env=env, capture_output=True, text=True, timeout=180)
        check(f"CONTROL (must FAIL T43): {hsha[:10]}'s watchdog, with no stamp and the alarm raised, tells nobody",
              k5 == "raw-size" and not alerts.exists() and holder() == raw_pid,
              (k5, alerts.read_text()[:200] if alerts.exists() else "", holder()))
        rstamp.write_text(f"{int(time.time())}\n", encoding="utf-8")            # no alert in the sections below
    # CONTROL (must fail the claim): a watchdog whose canary fails on ANY alarm restarts over it.
    ctl = root / "any-alarm"
    for d_ in ("proxy", "hooks", "core", "bin", "tools", "docs"):
        shutil.copytree(REPO / d_, ctl / d_, ignore=shutil.ignore_patterns("__pycache__"))
    fc = ctl / "tools" / "ferry-canary"
    src_ = fc.read_text(encoding="utf-8")
    fc.write_text("#!/usr/bin/env python3\nimport json, os, sys, urllib.request\n"
                  "h = json.loads(urllib.request.urlopen('http://127.0.0.1:' + os.environ['ROLLING_CONTEXT_PORT']"
                  " + '/health', timeout=10).read())\n"
                  "print('PLANTED canary: alarm', h.get('alarm'))\nsys.exit(1 if h.get('alarm') else 0)\n",
                  encoding="utf-8")
    before_ctl = LOG.read_text() if LOG.exists() else ""
    raw_alarm()
    subprocess.run(["bash", str(ctl / "tools" / "ferry-watchdog")], env=env, capture_output=True, text=True, timeout=240)
    ctl_out = LOG.read_text()[len(before_ctl):] if LOG.exists() else ""
    check("CONTROL (must fail T43): with a canary that exits 1 on ANY alarm the watchdog restarts the healthy proxy over "
          "raw-size", len(src_) > 1000 and "restarting because the canary said" in ctl_out and holder() != raw_pid,
          ctl_out[-300:])
    # back to this repo's proxy, no raw-size limit, no alert left behind
    conf_["ferry"].pop("tags")
    pj.write_text(json.dumps(conf_), encoding="utf-8")
    subprocess.run(["bash", str(REPO / "bin" / "ferry-restart")], env=env, capture_output=True, text=True, timeout=180)
    alerts.unlink(missing_ok=True)
    before = holder()
    check("T43 cleanup: this repo's proxy serves again for the sections below", before is not None)

    # --- TWO LOOKS (2026-12-27): a proxy that is slow, but answers, is left alone. It stands still for 35 s, longer than the
    # question about raw-size (10 s) and one look (15 s) wait together, as on a machine that gives it no time.
    def frozen(tree, seconds=35):
        """-> (the pid afterwards, what the watchdog wrote)."""
        pid = holder()
        was = LOG.read_text() if LOG.exists() else ""
        os.kill(pid, signal.SIGSTOP)
        t = threading.Timer(seconds, lambda: os.kill(pid, signal.SIGCONT))
        t.start()
        try:
            subprocess.run(["bash", str(tree / "tools" / "ferry-watchdog")], env=env, capture_output=True, text=True, timeout=300)
        finally:
            t.join()
        return pid, holder(), LOG.read_text()[len(was):]
    pid, now, out = frozen(REPO)
    check("a proxy that answers after 35 s: the first look fails, the second passes; the same pid serves, nobody is alerted",
          now == pid and "looking a second time" in out and "restarting" not in out and not alerts.exists(), (pid, now, out[-300:]))
    (home / "ferry-data" / "slow-count").write_text("1\n")
    frozen(REPO)
    quiet = not alerts.exists()
    pid, now, out = frozen(REPO)
    a = alerts.read_text() if alerts.exists() else ""
    frozen(REPO)
    a2 = alerts.read_text() if alerts.exists() else ""
    check("... slow three runs in a row: a human is told, once, that it was not restarted", quiet and a.count("Ferry is very slow") >= 1 and "NOT restarted" in a
          and a2 == a and now == pid, (quiet, a[:300], a2 == a))
    wd()
    check("... and quick again: the count starts anew", not (home / "ferry-data" / "slow-count").exists())
    alerts.unlink(missing_ok=True)
    htree, hsha, _i = history_tree(root, "before-two-looks", "FERRY_SECOND_LOOK", "tools/ferry-watchdog", dirs=TREE_DIRS + ("tools", "docs"))
    check("control setup: the watchdog before the second look, from history", htree is not None, hsha)
    if htree is not None:
        pid, now, out = frozen(htree)
        alerts.unlink(missing_ok=True)
        check(f"CONTROL (must FAIL it): {hsha[:10]}'s watchdog goes for that proxy", "restarting because the canary said" in out and now != pid, (pid, now, out[-300:]))
    # ferry-restart: a canary that fails once (the new proxy was slow) is no reason to roll back or to leave the mind without Ferry
    for name, tree in (("two", REPO), ("one", htree)):
        t2 = root / f"blink-{name}"
        for d_ in ("proxy", "hooks", "core", "bin", "tools", "docs"):
            shutil.copytree(tree / d_, t2 / d_, ignore=shutil.ignore_patterns("__pycache__"))
        os.rename(t2 / "tools" / "ferry-canary", t2 / "tools" / "ferry-canary-real")
        (t2 / "tools" / "ferry-canary").write_text(
            "import os, sys\nf = __file__ + '.once'\nif not os.path.exists(f):\n    open(f, 'w').close()\n    print('PLANTED: one bad look')\n    sys.exit(1)\n"
            "os.execv(sys.executable, [sys.executable, __file__ + '-real', *sys.argv[1:]])\n", encoding="utf-8")
        r_ = subprocess.run(["bash", str(t2 / "bin" / "ferry-restart")], env=env, capture_output=True, text=True, timeout=180)
        good = r_.returncode == 0 and "OK -- Ferry is serving" in r_.stdout and holder() is not None
        if name == "two":
            check("ferry-restart: one bad look at the new proxy, the second is good: it serves", good, (r_.returncode, (r_.stdout + r_.stderr)[-300:]))
        else:
            check("CONTROL (must FAIL it): before, one bad look and the mind was without it", not good, (r_.returncode, (r_.stdout + r_.stderr)[-300:]))
    subprocess.run(["bash", str(REPO / "bin" / "ferry-restart")], env=env, capture_output=True, text=True, timeout=180)
    alerts.unlink(missing_ok=True)
    before = holder()
    check("cleanup: this repo's proxy serves again for the sections below", before is not None)
    stub.shutdown(); stub.server_close()
    _c = subprocess.run([sys.executable, str(REPO / "tools" / "ferry-canary")], env=env,
                        capture_output=True, text=True, timeout=120)
    check("canary says UPSTREAM-DOWN with exit 4 (not a crash, not FAIL)",
          _c.returncode == 4 and "UPSTREAM-DOWN" in _c.stdout + _c.stderr,
          (_c.returncode, (_c.stdout + _c.stderr)[-200:]))
    code, out = wd()
    check("upstream down -> watchdog exits 0 and WAITS", code == 0 and "waiting" in out, out[-300:])
    check("...the SAME proxy pid still serves (no restart)", holder() == before, (before, holder()))
    check("...no alert for a blip that is not Ferry's", not alerts.exists())
    sj = json.loads((cfg / "settings.json").read_text()).get("env", {})
    check("...and Ferry is NOT withdrawn", sj.get("ANTHROPIC_BASE_URL") == f"http://127.0.0.1:{port}", sj)
finally:
    for pid in seen:
        try:
            if "server.py" in Path(f"/proc/{pid}/cmdline").read_text():
                os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    try:
        stub.shutdown()
    except Exception:
        pass

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
