"""O15 -- It is a separate process: killing it changes nothing for Ferry.

Stub (always): a stand-in Ferry (tests/_stub_ferry.py: /health + a request that appends a metrics row, as
Ferry does). Start the UI against it, read through it (meta, series), SIGTERM the UI: the stub is still
alive, its /health is identical, and the next request still writes its row, same shape.
Live (extra evidence, only when this mind's Ferry answers; never under a control): start our OWN UI server on
this mind's Ferry port and ~/ferry-data, read, SIGTERM it; Ferry's /health answers with the same status,
mode and set-points, and metrics.csv did not shrink. Ferry itself is never stopped, restarted or written to.
CONTROL O15: the UI server stops the (stub) Ferry on SIGTERM.
"""
import csv
import json
import os
import subprocess
import sys
import time
import unittest
import urllib.request

import fixture as F
from server import EXPECTED_COLUMNS

STABLE = ("status", "enabled", "curation_mode", "trigger_tokens", "target_tokens")


def get(url, data=None):
    req = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())


def rows(p):
    with open(p, newline="") as f:
        return list(csv.reader(f))


class O15Separate(unittest.TestCase):
    def test_stub(self):
        with F.Tmp() as d:
            data = os.path.join(d, "ferry-data")
            os.makedirs(data)
            with open(os.path.join(data, "metrics.csv"), "w", newline="") as f:
                csv.writer(f).writerow(EXPECTED_COLUMNS)
            stub = subprocess.Popen([sys.executable, os.path.join(F.HERE, "_stub_ferry.py"), data],
                                    stdout=subprocess.PIPE, text=True)
            try:
                url = stub.stdout.readline().strip()
                port = int(url.rsplit(":", 1)[1])
                get(url + "/v1/messages", b"{}")
                s = F.Server(data, None, args=["--ferry-port", str(port)], env_extra={"OBS_STUB_FERRY": url})
                try:
                    meta = s.json("/api/v1/meta")[1]
                    series = s.json("/api/v1/series")[1]
                    self.assertEqual(meta["sources"]["health"]["state"], "ok")
                    self.assertEqual(series["counts"]["requests"], 1)
                    h0 = get(url + "/health")
                    n0 = len(rows(os.path.join(data, "metrics.csv")))
                finally:
                    s.stop()           # SIGTERM, wait
                time.sleep(1.5)        # "changes nothing" includes the moment after, not only the instant
                alive = stub.poll() is None
                h1 = get(url + "/health") if alive else None
                if alive:
                    get(url + "/v1/messages", b"{}")
                r1 = rows(os.path.join(data, "metrics.csv"))
                print("O15 stub: Ferry alive after the UI stopped: %s; /health same: %s; next request row written: %s"
                      % (alive, h1 == h0, len(r1) == n0 + 1))
                self.assertTrue(alive, "stopping the UI stopped Ferry")
                self.assertEqual(h1, h0)
                self.assertEqual(len(r1), n0 + 1)
                self.assertEqual(len(r1[-1]), len(r1[-2]))
            finally:
                if stub.poll() is None:
                    stub.terminate()
                    stub.wait(5)
                stub.stdout.close()

    def test_live(self):
        if F.control():
            raise unittest.SkipTest("never run a control against the live Ferry")
        port = os.environ.get("OBS_LIVE_FERRY_PORT")
        if not port:
            try:
                with open(os.path.expanduser("~/preferences.json")) as f:
                    port = (json.load(f).get("ferry") or {}).get("port")
            except (OSError, ValueError):
                port = None
        data = os.environ.get("OBS_LIVE_DATA") or os.path.expanduser("~/ferry-data")
        try:
            h0 = get("http://127.0.0.1:%s/health" % int(port)) if port else None
        except Exception:
            h0 = None
        if not h0 or not os.path.isfile(os.path.join(data, "metrics.csv")):
            print("O15 live: no live Ferry answering here; the stub half is the evidence")
            return
        size0 = os.path.getsize(os.path.join(data, "metrics.csv"))
        s = F.Server(data, None, args=["--ferry-port", str(int(port))])
        try:
            self.assertEqual(s.json("/api/v1/meta")[1]["sources"]["health"]["state"], "ok")
            s.json("/api/v1/series")
        finally:
            s.stop()
        h1 = get("http://127.0.0.1:%s/health" % int(port))
        size1 = os.path.getsize(os.path.join(data, "metrics.csv"))
        same = {k: h0.get(k) == h1.get(k) for k in STABLE}
        print("O15 live: Ferry /health after our UI stopped: %d of %d stable fields unchanged; metrics.csv %s"
              % (sum(same.values()), len(same), "did not shrink" if size1 >= size0 else "SHRANK"))
        self.assertTrue(all(same.values()), same)
        self.assertGreaterEqual(size1, size0)


if __name__ == "__main__":
    unittest.main()
