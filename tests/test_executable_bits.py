#!/usr/bin/env python3
"""Every script a runbook tells a mind to run directly must be executable in git.

WakeTest-8bc1, 2026-12-10: tools/ferry-deadman was committed mode 644. The
install template says `tools/ferry-deadman 900 &`, which fails with
"Permission denied" -- so a mind following the runbook literally installs with
NO dead-man switch armed, and may not notice.
"""
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
out = subprocess.run(["git", "-C", str(REPO), "ls-files", "-s", "bin", "tools", "hooks",
                      "install.sh", "uninstall.sh"], capture_output=True, text=True).stdout
bad, n = [], 0
for line in out.splitlines():
    mode, _, _, path = line.split(None, 3)
    try:
        first = (REPO / path).open("rb").readline()
    except OSError:
        continue
    if first.startswith(b"#!"):
        n += 1
        if mode != "100755":
            bad.append(f"{path} ({mode})")
if n == 0:
    print("  FAIL COULD NOT MEASURE: no scripts with a shebang found")
    print("\n0 passed, 1 failed")
    sys.exit(1)
ok = not bad
print(("  ok   " if ok else "  FAIL ") + f"all {n} shebang scripts are executable in git"
      + ("" if ok else f"  ({', '.join(bad)})"))
print(f"\n{int(ok)} passed, {int(not ok)} failed")
sys.exit(0 if ok else 1)
