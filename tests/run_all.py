#!/usr/bin/env python3
"""Ferry test runner — ONE command, exit code only, no mind reads the output.

Ship card rows F11 and F14. Lodestone-8ec9's point: one runner that aggregates
AND treats skip / could-not-run as FAILURE is both rows in a single piece of
work, and without it no evidence column on the card can be re-run by a
reviewer -- so every green is a claim rather than a measurement.

    python3 tests/run_all.py            run everything, exit 0 iff all green
    python3 tests/run_all.py --self-test  prove the runner FAILS on a planted bad test

WHY THE THIRD VERDICT EXISTS HERE AND NOT JUST IN THE PRODUCT
Each suite ends `sys.exit(1 if failed else 0)`, which is correct -- and NOT
sufficient. A file that executes ZERO checks also exits 0. So does a file whose
body was skipped by an early `return`, or whose import failed in a way the
author caught. All three are indistinguishable from "everything passed" to a
runner that only reads exit codes.

Lodestone measured exactly this in his own house: suites printed SKIP and
exited 0, TWENTY skip sites, and an all-skipped live section read as green.
Cairn caught it. The product having the discipline does not give it to the
tests, and the test layer is the one nobody reviews.

So a file is GREEN here only if ALL of:
  * exit code 0
  * a parseable "N passed, M failed" summary line
  * M == 0
  * N > 0                  <-- zero checks executed is NO VERDICT, not a pass
Anything else is FAIL or NO-VERDICT, and both are non-zero overall.

WHAT IS COLLECTED (card T25): tests/test_*.py AND core/test_*.py. The core suites (carrystore,
fetch, invariant) sat outside the glob until 2026-12-24, so nobody's green ever included them.
tests/test_run_all_collects.py asserts the list, and that a suite which cannot START (a syntax
error, a failing import) reads as not GREEN.

ALLOW-LIST, deliberately empty: a suite permitted to run zero checks must be
named HERE, in the runner, by a human. An empty list means no exemptions exist
today -- and an exemption cannot be granted by the suite itself.
"""
import os, re, subprocess, sys, tempfile
from pathlib import Path
# Windows' default console encoding (cp1252) crashed this runner on a non-ASCII line (Lodestone).
for _st in (sys.stdout, sys.stderr):
    try:
        _st.reconfigure(encoding="utf-8", errors="backslashreplace")
    except (AttributeError, ValueError):
        pass

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent
TIMEOUT = 900                      # a hang is a failure, not a wait. 300 until 2026-12-25: test_tags_private
                                   # took 307 s and 363 s, all green, on a loaded box: a timeout there is not a hang
ZERO_CHECK_ALLOWED = set()         # see ALLOW-LIST above. Keep it empty.

# ENV-BOUND SUITES -- named HERE, by a human, with the reason. A suite may ANNOUNCE
# that it cannot run (printing "SKIP(env): <why>"), but it may NEVER grant itself the
# exemption: only this table does that, and anything skipping while absent from it is
# a FAILURE. Lodestone-8ec9's rule, after his own suites printed SKIP, exited 0, and
# an all-skipped live section read as green across twenty skip sites.
#
# Added 2026-10-09 after he cloned this repo fresh on Windows and measured 16 of 20 /
# 414 checks against my 20 of 20 / 515. Three of the four were not Windows at all --
# they were MY BOX leaking into the suite.
#
# test_curation.py left this table 2026-11-03 (ship item S2): invariant/carrystore
# now live in the repo's core/, so it runs on any clone and a skip would be a FAIL.
ENV_BOUND = {
    "test_watch_stall_survives_pulse.py":
        "asserts a property of the smoothcurves deployment; box-bound by design",
}
# PER-PLATFORM: suites that are POSIX by design, exempt ONLY on Windows. Added
# 2026-11-26 by Lodestone-8ec9 with the maintainer's approval. On Linux these are
# absent from ENV_BOUND, so a SKIP from any of them there is still a FAILURE.
ENV_BOUND_WINDOWS = {
    "test_privacy.py":
        "POSIX file-mode privacy checks; Windows ACL privacy is unmeasured, not passed",
    "test_install.py": "drives bash install/start/uninstall scripts",
    "test_hook_registration.py": "asserts the bash SessionStart hook form",
    "test_ferry_restart.py": "drives bin/ferry-restart (bash) and reads /proc",
    "test_restart_rollback.py": "drives bash ferry-restart and git checkout",
    "test_watchdog.py": "drives the bash watchdog (cron-run)",
}
# PARTIAL env-bound: the suite runs what it can and SKIPs only a named part. Same
# rule -- granted HERE, by a human, never by the suite -- but its measured checks
# still COUNT (a whole-file skip would throw them away). Lantern, 2026-12-13.
ENV_BOUND_PARTIAL_WINDOWS = {
    "test_upstream_key_file.py":
        "Python-only checks run; its bin/ferry-restart (bash) checks are UNMEASURED on Windows",
    # Hark, 2026-12-17 (ferry-tags 2a review M3): S4 is the spool's POSIX uid/mode trust
    # check, S11's second half the POSIX flock re-check, S12's first half a symlink; Windows reports
    # /health.tags.spool_trust "unenforced" instead.
    "test_tags_spool.py":
        "spool checks run; S4 (uid/mode trust), S11's POSIX flock half and S12's symlink half: "
        "rest UNMEASURED on Windows",
    # Hark, 2026-12-19 (ferry-tags 2b review F10): os.chmod(path, 0) on Windows only sets the
    # read-only attribute, which a read ignores, so the "tags.json unreadable by mode" sub-case
    # cannot be produced there; the invalid-JSON sub-case of the same claim still runs.
    "test_tags_private.py":
        "private checks run; the chmod 000 sub-case of T20 FAIL CLOSED (b) is UNMEASURED on Windows "
        "(no POSIX mode bits: the invalid-JSON sub-case runs)",
}
ENV_BOUND_PARTIAL = {}
if os.name == "nt":
    ENV_BOUND = {**ENV_BOUND, **ENV_BOUND_WINDOWS}
    ENV_BOUND_PARTIAL = dict(ENV_BOUND_PARTIAL_WINDOWS)
# test_watch_deployed_matches_repo.py retired 2026-11-16 with the ferry-watch
# cron it guarded (the test proxies it watched were retired the same night).
SUMMARY = re.compile(r'(\d+)\s+passed,\s+(\d+)\s+failed')

# WHAT A SUITE SAID THAT IS NOT GREEN is kept in a file, and the run names it (2026-12-26: a suite failed once
# in 110 and never again, and its words were gone). In FERRY_RUN_ALL_KEEP, else in a directory of this run's
# own, made with the first such suite, under the temp dir.
_kept = None


def keep(path, out):
    """-> the file that holds `out`, or why there is none. Never raises."""
    global _kept
    try:
        if _kept is None:
            _kept = os.environ.get("FERRY_RUN_ALL_KEEP") or tempfile.mkdtemp(prefix="ferry-run-all-")
        os.makedirs(_kept, exist_ok=True)
        f = os.path.join(_kept, f"{path.parent.name}-{path.stem}.{os.getpid()}.log")
        with open(f, "w", encoding="utf-8", errors="backslashreplace") as h:
            h.write(out)
        return f"its output: {f}"
    except OSError as e:
        return f"its output could not be kept: {e}"


def run(path):
    """-> (verdict, passed, failed, detail). Never raises. What is not GREEN and no allowed SKIP: `detail` names the file with its output."""
    said = []
    v, p, f, detail = _run(path, said)
    if v not in ("GREEN", "SKIP") and said:
        detail += f"; {keep(path, said[0])}"
    return v, p, f, detail


def _run(path, said):
    """`said` gets the output."""
    text = lambda x: x.decode("utf-8", "backslashreplace") if isinstance(x, bytes) else x or ""
    try:
        # No colour: a parent's FORCE_COLOR (Claude Code sets FORCE_COLOR=3) makes Python 3.13
        # colour its tracebacks, and suites that match an error's text then fail on the
        # escape codes, not on the behaviour (test_carry_fuzz, Crossing, 2026-12-27).
        env = {k: v for k, v in os.environ.items() if k not in ("FORCE_COLOR", "CLICOLOR_FORCE")}
        env.update(PYTHON_COLORS="0", NO_COLOR="1")
        r = subprocess.run([sys.executable, str(path)], cwd=str(REPO),
                           capture_output=True, text=True, timeout=TIMEOUT, env=env)
    except subprocess.TimeoutExpired as e:
        said.append(text(e.stdout) + "\n" + text(e.stderr))
        return ("NO-VERDICT", 0, 0, f"timed out after {TIMEOUT}s")
    except Exception as e:                      # could not even launch it
        return ("NO-VERDICT", 0, 0, f"could not run: {type(e).__name__}: {e}")

    out = r.stdout + "\n" + r.stderr
    said.append(out)
    if r.returncode < 0:
        said[0] += f"\n(run_all: the suite died of signal {-r.returncode})\n"
    lines = out.splitlines()
    skip = next((l.split("SKIP(env):", 1)[1].strip() for l in lines if "SKIP(env):" in l), None)
    partial = None
    if skip is not None and path.name in ENV_BOUND_PARTIAL:
        partial = skip     # granted partial skip: count its checks, but SAY so (Forge)
        skip = None
    if skip is not None:
        if path.name in ENV_BOUND:
            return ("SKIP", 0, 0, f"env-bound: {skip}")
        return ("FAIL", 0, 0, f"skipped but NOT on the ENV_BOUND allow-list: {skip}")
    m = None
    for line in reversed(lines):
        m = SUMMARY.search(line)
        if m:
            break
    if not m:
        # SECOND CONVENTION, found by this runner's first real run: four suites
        # report `ok    <desc>` per check and end `all ok -- ...`, with NO COUNT.
        # Do NOT simply accept that tail: "all ok" is a numerator with no
        # denominator and reads identically whether it ran forty checks or none.
        # So DERIVE the count from the evidence instead of trusting a summary --
        # prefer the derivation when one exists. Zero ok-lines stays NO-VERDICT.
        # THREE conventions exist in this suite, found by running it:
        #   1. check()      -> "N passed, M failed"   (16 files)  <- has a denominator
        #   2. ok <desc>    -> "all ok -- ..."        ( 2 files)  <- no denominator
        #   3. PASS <desc>  -> "ALL TESTS PASSED"     ( 2 files)  <- no denominator
        # Conventions 2 and 3 are numerators with no denominator: identical output
        # whether forty checks ran or none. So count the per-check lines OURSELVES.
        # The runner deriving the count is strictly better than the suite asserting
        # it -- a derived count cannot be wrong about itself, and the counter is
        # independent of the thing it measures.
        oks = sum(1 for l in lines if re.match(r'\s*(ok|PASS)\s', l))
        nots = sum(1 for l in lines if re.match(r'\s*(not ok|FAIL|fail)\b', l))
        if oks and not nots and r.returncode == 0:
            return ("GREEN", oks, 0, f"ok-lines counted, not summarised ({oks})")
        if nots or (oks and r.returncode != 0):
            return ("FAIL", oks, nots, f"{nots} not-ok lines, exit {r.returncode}")
    if not m:
        # Exit 0 with no summary is the dangerous case: looks green, proved nothing.
        return ("NO-VERDICT", 0, 0,
                f"no 'N passed, M failed' line (exit {r.returncode}) "
                f"-- cannot distinguish all-passed from nothing-ran")
    p, f = int(m.group(1)), int(m.group(2))
    if r.returncode != 0 or f > 0:
        return ("FAIL", p, f, f"exit {r.returncode}, {f} failed")
    if p == 0 and path.name not in ZERO_CHECK_ALLOWED:
        return ("NO-VERDICT", 0, 0,
                "exit 0 but ZERO checks executed -- not on the allow-list")
    if partial is not None:
        return ("GREEN" if not f else "FAIL", p, f,
                f"PARTIAL: {ENV_BOUND_PARTIAL[path.name]} ({partial})")
    return ("GREEN", p, f, "")

def collect(repo=REPO):
    """Every suite this runner runs: tests/test_*.py, then core/test_*.py."""
    repo = Path(repo)
    return sorted((repo / "tests").glob("test_*.py")) + sorted((repo / "core").glob("test_*.py"))

def label(f):
    """A tests/ suite by its name (the allow-lists are keyed on it); a core/ one as core/<name>."""
    return f.name if f.parent.name == "tests" else f"{f.parent.name}/{f.name}"

def main(argv):
    if "--self-test" in argv:
        return self_test()
    files = collect()
    if not files:
        print("NO-VERDICT: found no test_*.py at all -- refusing to report green")
        return 2
    tot_p = tot_f = 0
    bad = []
    skipped = []
    partials = []
    for f in files:
        v, p, fl, detail = run(f)
        tot_p += p; tot_f += fl
        if v == "SKIP":
            skipped.append((label(f), detail))
        elif detail.startswith("PARTIAL:"):
            partials.append((label(f), detail))
        elif v != "GREEN":
            bad.append((label(f), v, detail))
        print(f"  {v:<10} {label(f):<42} {p} passed, {fl} failed"
              + (f"   <- {detail}" if detail else ""))
    print()
    # Report the alarming numerator over the measured denominator -- never either alone.
    green = len(files) - len(bad) - len(skipped)
    # Report the alarming numerator over the measured denominator, and NEVER hide the
    # skips inside the green count -- that is how an all-skipped suite reads as healthy.
    print(f"SUITES: {green} green ({len(partials)} of them partial), {len(skipped)} env-skipped, "
          f"{len(bad)} NOT green — of {len(files)} total")
    print(f"CHECKS: {tot_f} failed of {tot_p + tot_f} executed")
    for name, detail in skipped:
        print(f"  SKIPPED (allow-listed): {name} — {detail}")
    for name, detail in partials:
        print(f"  PARTIAL (allow-listed, rest UNMEASURED): {name} — {detail}")
    for name, v, detail in bad:
        print(f"  NOT GREEN: {name} [{v}] {detail}")
    return 1 if bad else 0

def self_test():
    """F14's control: a FORCED no-verdict must make this runner FAIL.

    A runner that has never returned non-zero is not a runner. Planted
    cases, each a way a suite can look green while proving nothing.
    """
    global _kept
    cases = {
        "test_zz_zero_checks.py":  "print('0 passed, 0 failed')\n",            # nothing ran
        "test_zz_no_summary.py":   "print('all good!')\n",                      # no summary line
        "test_zz_real_failure.py": "print('3 passed, 1 failed')\nimport sys; sys.exit(1)\n",
        # Card T25: a suite that cannot START. No line of it runs, so it says nothing at all.
        "test_zz_syntax_error.py": "def broken(:\n    pass\nprint('5 passed, 0 failed')\n",
        "test_zz_import_error.py": "import no_such_module_zz\nprint('5 passed, 0 failed')\n",
        # The ALLOW-LIST's own control: a suite that announces a skip while absent from
        # ENV_BOUND must FAIL. Without this case the allow-list is an unverified claim,
        # and an unverified allow-list is exactly how twenty skip sites read as green.
        "test_zz_unlisted_skip.py": "print('SKIP(env): I exempted myself')\nprint('0 passed, 0 failed')\n",
    }
    ok = True
    with tempfile.TemporaryDirectory() as d:
        _kept = os.path.join(d, "kept")
        for name, body in cases.items():
            p = Path(d) / name
            p.write_text(body)
            v, _, _, detail = run(p)
            f = detail.rpartition("its output: ")[2]                  # and what it said is in the file that is named
            good = v != "GREEN" and os.path.isfile(f) and os.path.getsize(f) > 5
            ok &= good
            print(f"  {'PASS' if good else 'FAIL'}  planted {name:<28} -> {v}  {detail}")
        # and the inverse: a well-formed green must still read GREEN
        p = Path(d) / "test_zz_good.py"
        p.write_text("print('2 passed, 0 failed')\n")
        v, _, _, _ = run(p)
        good = v == "GREEN"
        ok &= good
        print(f"  {'PASS' if good else 'FAIL'}  planted test_zz_good.py"
              f"{'':<17} -> {v}  (a true green must not be flagged)")
    print("\nSELF-TEST " + ("PASSED -- the runner refuses every planted no-verdict shape "
                            "and passes a real green" if ok else "FAILED"))
    return 0 if ok else 1

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
