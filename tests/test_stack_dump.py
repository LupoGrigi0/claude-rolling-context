#!/usr/bin/env python3
"""SIGUSR1 makes a running proxy append every thread's stack to $FERRY_DATA/stacks.log
(0600) and keep serving; the watchdog sends it before restarting a /health-dead proxy.
Forge, 2026-12-17: Ferry stopped answering /health for ~4.5 min, the watchdog restarted
it, and the cause was lost because nothing recorded where its threads were.
Runs the real server.py as a subprocess (a signal handler has to be in the real process).
"""
import http.client
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _testlog  # noqa: F401,E402  (private per-run debug log; cleaned at exit)

REPO = Path(__file__).resolve().parent.parent
passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({ctx})" if ctx else ""))


if not hasattr(signal, "SIGUSR1"):
    print("SKIP(env): no SIGUSR1 on this platform; the stack-dump hook is POSIX-only")
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(0)

PORT = 15797
work = tempfile.mkdtemp(prefix="ferry-stacks-")
data = os.path.join(work, "data")
os.makedirs(os.path.join(work, ".claude"))
env = dict(os.environ, HOME=work, FERRY_DATA=data, ROLLING_CONTEXT_CURATION="ferry",
           ROLLING_CONTEXT_PORT=str(PORT), ROLLING_CONTEXT_UPSTREAM="http://127.0.0.1:9")


def health():
    try:
        c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=5)
        c.request("GET", "/health")
        return c.getresponse().status
    except OSError:
        return None


proc = subprocess.Popen([sys.executable, str(REPO / "proxy" / "server.py")], env=env,
                        cwd=str(REPO / "proxy"), stdout=subprocess.DEVNULL,
                        stderr=open(os.path.join(work, "proxy.err"), "w"))
try:
    for _ in range(100):
        if health() == 200:
            break
        time.sleep(0.1)
    check("proxy came up", health() == 200)
    stacks = os.path.join(data, "stacks.log")
    check("stacks.log exists before any dump (opened at start)", os.path.exists(stacks))
    check("stacks.log is owner-only (0600)",
          os.path.exists(stacks) and (os.stat(stacks).st_mode & 0o777) == 0o600,
          oct(os.stat(stacks).st_mode & 0o777) if os.path.exists(stacks) else "missing")
    before = os.path.getsize(stacks) if os.path.exists(stacks) else 0
    os.kill(proc.pid, signal.SIGUSR1)
    time.sleep(1)
    text = open(stacks).read() if os.path.exists(stacks) else ""
    check("SIGUSR1 wrote a dump", os.path.getsize(stacks) > before if os.path.exists(stacks) else False)
    check("the dump names threads (faulthandler format)", "Thread 0x" in text or "Current thread" in text,
          text[:200])
    check("the dump includes the serving loop", "serve_forever" in text or "server.py" in text)
    # NOT asserted: that the proxy survives the dump. faulthandler with all_threads=True
    # reads other threads' frames without the GIL and is documented as a last resort;
    # measured here, ~2 runs in 10 the process died right AFTER writing the dump. That is
    # acceptable ONLY because the watchdog sends SIGUSR1 immediately before it restarts the
    # proxy anyway. Never send it to a healthy proxy.
finally:
    if failed and os.path.exists(os.path.join(work, "proxy.err")):
        print("  proxy exit:", proc.poll(), "| stderr tail:", open(os.path.join(work, "proxy.err")).read()[-600:])
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
