"""Run ONE test module with unittest and print a JSON summary as the last stdout line (used by run_all.py).
    python3 tests/_row.py test_O04_private"""
import io
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

name = sys.argv[1]
suite = unittest.defaultTestLoader.loadTestsFromName(name)
buf = io.StringIO()
res = unittest.TextTestRunner(stream=buf, verbosity=2).run(suite)
sys.stderr.write(buf.getvalue())
print(json.dumps({
    "module": name, "run": res.testsRun,
    "failures": [(str(t), tb.strip().splitlines()[-1][:400]) for t, tb in res.failures],
    "errors": [(str(t), tb.strip().splitlines()[-1][:400]) for t, tb in res.errors],
    "skipped": [(str(t), r[:300]) for t, r in res.skipped],
}))
