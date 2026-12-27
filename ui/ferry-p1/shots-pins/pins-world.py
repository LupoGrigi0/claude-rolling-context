"""Pinned + Filters + Events shots on SYNTHETIC worlds: python3 shots-pins/pins-world.py [outdir]
Builds each world (tests/keptfix), runs pins-shoot.mjs on it (one Chrome at a time: the proof pass's own lock),
and tears the world down (server and stand-in Ferry stopped by pid)."""
import fcntl
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tests"))
import fixture as F  # noqa: E402
import keptfix as K  # noqa: E402
import marksfix as M  # noqa: E402
from test_PF10_reads_like_a_person import aged  # noqa: E402
from test_PF13_warnings import UNDONE  # noqa: E402

out = sys.argv[1] if len(sys.argv) > 1 else HERE
os.makedirs(out, exist_ok=True)
rc = 0
WORLDS = [("pinned", "kept", K.standard, K.SHOW), ("pinned-withhold", "kept", K.standard, K.WITHHOLD),
          ("filters", "filters", K.standard, K.SHOW),
          # records as the real `ls --json` prints them; the warnings; Events with private turns, and all withheld
          ("pinned-real", "kept", lambda x: {"view": None, "health": K.health()}, K.SHOW),
          ("pinned-undone", "kept", lambda x: {"view": None, "health": dict(K.health(), alarm=UNDONE)}, K.SHOW),
          ("pinned-off", "kept", lambda x: {"view": None, "health": K.health(dict(K.RULES_TAGS, state="off:kill-switch"))}, K.SHOW),
          ("events", "events", M.make(), K.SHOW),
          ("events-withheld", "events", M.make(tags=dict(K.RULES_TAGS, state="off:kill-switch")), K.SHOW)]
only = set(sys.argv[2:])
for label, tab, make, prefs in WORLDS:
    if only and label not in only:
        continue
    with F.Tmp() as d, K.World(d, make, prefs=prefs, metrics_extra=K.filter_metrics,
                               repo=K.fake_clone(d, aged(60)) if label.startswith("pinned-") and label != "pinned-withhold" else K.REPO) as w:
        with open(os.path.join(tempfile.gettempdir(), "obs-cdp-%d.lock" % os.getuid()), "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            r = subprocess.run(F.node_cmd() + [os.path.join(HERE, "pins-shoot.mjs"), str(w.s.port), out, label, tab], timeout=600)
        rc = rc or r.returncode
sys.exit(rc)
