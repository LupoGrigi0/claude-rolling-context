"""A private, self-cleaning debug log for a test run.

Never a shared name in a shared place (Hark, 2026-12-13: one fixed
/tmp/.ferry-test-debug.log, mode 600, broke seven suites for every other
user). Removed at exit unless KEEP_TEST_LOGS is set (Forge: don't keep
test logs on reviewers' machines indefinitely).
"""
import atexit
import os
import shutil
import tempfile


def private_log():
    d = tempfile.mkdtemp(prefix="ferry-test-")
    if not os.environ.get("KEEP_TEST_LOGS"):
        atexit.register(shutil.rmtree, d, True)
    return os.path.join(d, "debug.log")
