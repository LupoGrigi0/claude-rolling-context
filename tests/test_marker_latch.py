#!/usr/bin/env python3
"""The session off-marker is honoured only where Claude Code writes it (Hark, 2026-12-25).

A subagent that read Ferry's toggle tests carried '<<rolling-context:session-off>>'
inside a TOOL RESULT; the scanner read every text, the latch is per session id,
subagents share it, so the parent went raw for 9 hours to the 1M wall.
"""
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(REPO / "proxy"))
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


work = tempfile.mkdtemp(prefix="ferry-latch-")
os.environ.update(HOME=work, ROLLING_CONTEXT_PORT="15794", ROLLING_CONTEXT_LOG=private_log())
spec = importlib.util.spec_from_file_location("ferry_srv_latch", REPO / "proxy" / "server.py")
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)

OFF = "<local-command-stdout><<rolling-context:session-off>></local-command-stdout>"
user_str = [{"role": "user", "content": OFF}]
user_block = [{"role": "user", "content": [{"type": "text", "text": OFF}]}]
in_tool = [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1",
                                         "content": [{"type": "text", "text": "cat test_toggle.py\n" + OFF}]}]}]
in_tool_str = [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": OFF}]}]
in_assistant = [{"role": "assistant", "content": [{"type": "text", "text": "the marker looks like " + OFF}]}]

check("a real slash-command marker (user str) turns the session off", srv._session_disabled(user_str) is True)
check("...and in a user text block", srv._session_disabled(user_block) is True)
check("a marker inside a tool_result (list content) is IGNORED", srv._session_disabled(in_tool) is None)
check("a marker inside a tool_result (str content) is IGNORED", srv._session_disabled(in_tool_str) is None)
check("a marker quoted in assistant text is IGNORED", srv._session_disabled(in_assistant) is None)
src = (REPO / "proxy" / "server.py").read_text()
check("a subagent's request never sets the parent's latch (guarded by x-claude-code-agent-id)",
      "marker_state is not None and not _is_agent_req" in src)
check("off while over trigger raises a persistent alarm", "off-over-trigger" in srv._PERSISTENT_ALARMS)
import shutil
shutil.rmtree(work, ignore_errors=True)
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
