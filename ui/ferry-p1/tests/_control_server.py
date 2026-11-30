"""server.py with the deliberate breakage named by OBS_CONTROL applied first (see controls.py).
Used ONLY by the proof pass's controls; never a way to run the Observatory."""
import os
import signal
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import server  # noqa: E402
import controls  # noqa: E402

# SIGTERM -> SystemExit, so atexit cleanup (a control's temp copy of the page) runs; a control may override it
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
controls.apply(os.environ.get("OBS_CONTROL"), server)
server.main(sys.argv[1:])
