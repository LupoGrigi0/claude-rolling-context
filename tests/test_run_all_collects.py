#!/usr/bin/env python3
"""tests/run_all.py collects core/test_*.py, and a suite that cannot START is not GREEN (card T25).

  C  collect() is every tests/test_*.py and every core/test_*.py on disk (counted from the
     directory, never from a list written here); the three core suites are in it.
  R  the runner itself, run on a throwaway repo (its tests/ and core/ hold planted suites):
     a green core suite is run and counted; a core suite with a SYNTAX ERROR and one whose
     import fails each make the run exit non-zero and are named under NOT GREEN.
  CONTROL (must fail the claim), from HISTORY: run_all.py at the parent of the commit that
     brought `def collect(` in (git log -S, never HEAD or a branch name), run on the same throwaway
     repo, exits 0: it never looked in core/.
  K  the run names a file with the output of each suite that is not GREEN, one that hangs too; none for a green one.
  S  `run_all.py --self-test` exits 0: every planted no-verdict shape is refused.

Private temp root, removed at exit unless a check failed. Hark, 2026-12-24.
"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
RUNNER = REPO / "tests" / "run_all.py"
root = Path(tempfile.mkdtemp(prefix="ferry-runall-"))
passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:500]})" if ctx is not None else ""))


def run_on(name, runner_src, core, keep=None):
    """A throwaway repo: `runner_src` as tests/run_all.py, one green tests/ suite, `core` = {file: body}.
    -> (exit code, stdout)."""
    repo = root / name
    (repo / "tests").mkdir(parents=True)
    (repo / "core").mkdir()
    (repo / "tests" / "run_all.py").write_text(runner_src, encoding="utf-8")
    (repo / "tests" / "test_green.py").write_text("print('2 passed, 0 failed')\n", encoding="utf-8")
    for f, body in core.items():
        (repo / "core" / f).write_text(body, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "FERRY_RUN_ALL_KEEP"}
    env.update({"TMPDIR": str(root), "TEMP": str(root), "TMP": str(root)}, **({"FERRY_RUN_ALL_KEEP": str(keep)} if keep else {}))
    r = subprocess.run([sys.executable, str(repo / "tests" / "run_all.py")], capture_output=True, text=True, timeout=120, env=env)
    return r.returncode, r.stdout + r.stderr


def runner_before():
    """-> (source of run_all.py before core/ was collected, sha), from history."""
    def git(*a):
        return subprocess.run(["git", "-C", str(REPO), *a], capture_output=True, text=True, encoding="utf-8")
    intro = git("log", "--format=%H", "--reverse", "-S", "def collect(", "--", "tests/run_all.py").stdout.split()
    if not intro:
        return "", "no introducing commit"
    return git("show", f"{intro[0]}^:tests/run_all.py").stdout, intro[0][:10] + "^"


GREEN = "print('3 passed, 0 failed')\n"
BROKEN = "def broken(:\n    pass\nprint('9 passed, 0 failed')\n"
NO_IMPORT = "import no_such_module_t25\nprint('9 passed, 0 failed')\n"

try:
    spec = importlib.util.spec_from_file_location("run_all_under_test", RUNNER)
    ra = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ra)
    got = {str(p.relative_to(REPO)) for p in ra.collect()}
    disk = {str(p.relative_to(REPO)) for d in ("tests", "core") for p in (REPO / d).iterdir()
            if re.fullmatch(r"test_.*\.py", p.name)}
    n_core = sum(1 for p in disk if Path(p).parent.name == "core")
    check(f"collect() is every test_*.py of tests/ and core/ on disk ({len(disk)}, {n_core} of them core)",
          got == disk and n_core >= 3, sorted(got ^ disk))
    check("an allow-list exemption cannot be borrowed by a core/ suite: no core suite shares a tests/ suite's name",
          len({Path(p).name for p in disk}) == len(disk))

    src = RUNNER.read_text(encoding="utf-8")
    rc, out = run_on("green", src, {"test_ok.py": GREEN})
    check("a green core suite is RUN and COUNTED: exit 0, `SUITES: 2 green`, 5 checks executed",
          rc == 0 and "SUITES: 2 green" in out and "CHECKS: 0 failed of 5 executed" in out and "core/test_ok.py" in out, out)
    broken = {"test_ok.py": GREEN, "test_syntax.py": BROKEN, "test_import.py": NO_IMPORT}
    rc, out = run_on("broken", src, broken)
    named = re.findall(r"NOT GREEN: (\S+)", out)
    check("core suites that cannot START (a syntax error, a failing import) are NOT GREEN, by name, and the run exits "
          "non-zero", rc != 0 and sorted(named) == ["core/test_import.py", "core/test_syntax.py"]
          and "2 NOT green" in out, (rc, named))
    kept = {n: Path(f) for n, f in re.findall(r"NOT GREEN: (\S+) .*its output: (.+)", out)}
    check("K: each of them with a file that holds what it said, in a directory of this user's only", sorted(kept) == sorted(named) and "SyntaxError" in kept["core/test_syntax.py"].read_text(encoding="utf-8")
          and "no_such_module_t25" in kept["core/test_import.py"].read_text(encoding="utf-8") and (os.name == "nt" or kept["core/test_import.py"].parent.stat().st_mode & 0o077 == 0), kept)
    hangs = "import time\nprint('before it hung', flush=True)\ntime.sleep(60)\n"
    rc, out = run_on("hangs", src.replace("TIMEOUT = 900 ", "TIMEOUT = 2 ", 1), {"test_hangs.py": hangs}, keep=root / "kept")
    f = root / "kept"
    check("K: one that hangs too, in FERRY_RUN_ALL_KEEP; nothing is kept of a green one", rc != 0 and "timed out after 2s; its output: " in out and [
        "before it hung" in p.read_text(encoding="utf-8") for p in f.iterdir()] == [True], out)
    old, sha = runner_before()
    check(f"control setup: run_all.py from history ({sha}) has no collect()", bool(old) and "def collect(" not in old, sha)
    rc, out = run_on("before", old, broken)
    check("CONTROL (must fail the claim): on the same repo the runner before it exits 0, `SUITES: 1 green`: the broken "
          "core suites were never looked at", rc == 0 and "SUITES: 1 green" in out and "core" not in out, (rc, out))
    r = subprocess.run([sys.executable, str(RUNNER), "--self-test"], capture_output=True, text=True, timeout=120)
    check("run_all.py --self-test exits 0 (it refuses every planted no-verdict shape, the two cannot-start ones included)",
          r.returncode == 0 and "test_zz_syntax_error.py" in r.stdout and "SELF-TEST PASSED" in r.stdout, r.stdout[-300:])
finally:
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
