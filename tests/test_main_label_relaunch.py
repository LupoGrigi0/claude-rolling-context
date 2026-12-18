#!/usr/bin/env python3
"""F3 main/side after a relaunch with FEWER tools (Crossing, 2026-12-17).

The session id survives a resume, but the tool set can shrink (MCP servers
differ). An all-time max then labelled every main-loop request "side" forever.
The max is now windowed over recent streaming, tool-carrying requests.
"""
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "proxy"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _testlog import private_log  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({ctx})" if ctx else ""))


work = tempfile.mkdtemp(prefix="ferry-label-")
os.environ.update(HOME=work, ROLLING_CONTEXT_PORT="15798", ROLLING_CONTEXT_LOG=private_log())
spec = importlib.util.spec_from_file_location("ferry_srv_label", REPO / "proxy" / "server.py")
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)
cs = lambda n, st=True: srv.classify_stream("", n, st, "sess-1", "m")[0]

before = [cs(187) for _ in range(30)]
check("before the relaunch: the 187-tool streaming loop is main", before[-1] == "main")
check("...a 0-tool non-streaming side call is side", cs(0, False) == "side")
check("...a streaming call with FEWER tools, mid-session, is side", cs(40) == "side")
after = [cs(150) for _ in range(30)]
check("after a relaunch with 150 tools: the main loop is main again within the window (20)",
      after[-1] == "main" and "main" in after[:21], after.index("main") if "main" in after else None)
check("...and side calls are still side afterwards", cs(0, False) == "side")
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
