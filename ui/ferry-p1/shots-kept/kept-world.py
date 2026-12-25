"""Kept tab shots on SYNTHETIC worlds: python3 shots-kept/kept-world.py [outdir]
Builds each tests/keptfix world (standard, wall, older Ferry, tags off), runs kept-shoot.mjs on it, tears it down."""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tests"))
import fixture as F  # noqa: E402
import keptfix as K  # noqa: E402
from test_K1_quota import wall  # noqa: E402
from test_K3_fallback import TAGS  # noqa: E402
from test_K5_off import off_view  # noqa: E402

out = sys.argv[1] if len(sys.argv) > 1 else HERE
os.makedirs(out, exist_ok=True)
rc = 0
for label, make in (("kept", K.standard), ("kept-wall", wall),
                    ("kept-older-ferry", lambda x: {"view": None, "health": K.health(TAGS)}), ("kept-off", off_view)):
    with F.Tmp() as d, K.World(d, make) as w:
        r = subprocess.run(F.node_cmd() + [os.path.join(HERE, "kept-shoot.mjs"), str(w.s.port), out, label])
        rc = rc or r.returncode
sys.exit(rc)
