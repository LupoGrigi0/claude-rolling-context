#!/usr/bin/env python3
"""Ferry lives entirely in the user's own home directory (Lupo's rule): every mind has its own Ferry and
nothing is machine-wide, on any OS. This greps what ships (proxy/, hooks/, bin/, tools/ferry-canary,
tools/ferry-watchdog, install.sh) for /etc/, /var/ and ProgramData paths so a machine-wide default
(the old /etc/ferry/tags-kill-switch) cannot come back. tools/testbed/ is out of scope; ferry-watchdog's
overridable /usr/local/bin/hacs is not matched by these patterns and is fine.
Hark, 2026-12-24.
"""
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:800]})" if ctx is not None else ""))


PATHS = ["proxy", "hooks", "bin", "tools/ferry-canary", "tools/ferry-watchdog", "install.sh"]


def grep(pattern, paths=PATHS):
    r = subprocess.run(["git", "-C", str(REPO), "grep", "-n", "-I", "-E", pattern, "--", *paths],
                       capture_output=True, text=True)
    return r.returncode, r.stdout


rc, out = grep(r"/etc/|/var/|ProgramData")
check("no /etc/, /var/ or ProgramData path in proxy/, hooks/, bin/, ferry-canary, ferry-watchdog, install.sh",
      rc == 1 and not out.strip(), out)
rc, out = grep(r"/etc/|/var/|ProgramData", ["tests/test_no_machine_wide_paths.py"])
check("the grep itself works (it finds the patterns in this file)", rc == 0 and out.strip())
rc, out = grep(r"sudo mkdir|sudo touch|sudo rm", PATHS + ["docs/RUNBOOK.md"])
check("no sudo kill-switch instruction in the sources or the RUNBOOK", rc == 1 and not out.strip(), out)
print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
