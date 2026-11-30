"""O1 -- Now's total equals the latest measured main-chain reading.

Fixture: /api/v1/window totals.sum_of_layers vs latest_reading.ctx within 0.1%, and latest_reading is the
fixture's last main-chain reading (also what /events and /meta's battery report).
Live: the same check on this mind's own ~/ferry-data + transcript (OBS_LIVE_DATA / OBS_LIVE_TRANSCRIPT, else
~/ferry-data and the newest ~/.claude/projects/*/*.jsonl), on a server of our own; numbers only are printed.
No live data -> COULD-NOT-RUN (never a pass). CONTROL O1: Now drops the frame layer from its sum.
"""
import glob
import os
import unittest

import fixture as F

TOL = 0.001


def check_window(tc, srv, expect_latest=None, label="fixture"):
    code, w = srv.json("/api/v1/window")
    tc.assertEqual(code, 200)
    lr = w.get("latest_reading")
    tc.assertIsNotNone(lr, "%s: no latest reading" % label)
    tot = w["totals"]["sum_of_layers"]
    diff = abs(tot - lr["ctx"]) / lr["ctx"]
    print("O1 %s: sum_of_layers %s vs latest reading %s: %.4f%% apart (tolerance %.1f%%)"
          % (label, tot, lr["ctx"], 100 * diff, 100 * TOL))
    tc.assertLessEqual(diff, TOL, "%s: Now's layers do not add up to the latest reading" % label)
    code, e = srv.json("/api/v1/events")
    tc.assertEqual(e["latest_reading"]["ctx"], lr["ctx"], "%s: /events and /window disagree" % label)
    code, m = srv.json("/api/v1/meta")
    tc.assertEqual(m["context"]["ctx"], lr["ctx"], "%s: the battery (/meta) disagrees" % label)
    if expect_latest is not None:
        tc.assertEqual(lr["ctx"], expect_latest)


def live_sources():
    data = os.environ.get("OBS_LIVE_DATA") or os.path.expanduser("~/ferry-data")
    tr = os.environ.get("OBS_LIVE_TRANSCRIPT")
    if not tr:
        c = glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl"))
        tr = max(c, key=os.path.getmtime) if c else None
    if not (tr and os.path.isfile(tr) and os.path.isfile(os.path.join(data, "metrics.csv"))):
        return None, None
    return data, tr


class O1Window(unittest.TestCase):
    def test_fixture(self):
        with F.Tmp() as d:
            x = F.build(d)
            s = F.Server(x["data"], x["transcript"])
            try:
                check_window(self, s, x["latest_ctx"])
            finally:
                s.stop()

    def test_live(self):
        data, tr = live_sources()
        if not data:
            raise unittest.SkipTest("COULD-NOT-RUN: no live ferry-data/metrics.csv + transcript on this machine "
                                    "(set OBS_LIVE_DATA and OBS_LIVE_TRANSCRIPT)")
        s = F.Server(data, tr)
        try:
            check_window(self, s, None, "live")
        finally:
            s.stop()


if __name__ == "__main__":
    unittest.main()
