"""O2 -- Time-to-relief is computed from data, never hardcoded.

A fixture with a known curation (metrics row) and a known first main-chain reading under target: the served
time_to_relief_s (/events, which Events shows, and /witness, which Tide shows) equals relief time minus
curation time. Shift the fixture's relief later by 300 s: the number moves by exactly 300 s.
CONTROL O2: time-to-relief hardcoded to 180 s.
"""
import unittest

import fixture as F


def relief(shift):
    with F.Tmp() as d:
        x = F.build(d, relief_shift=shift)
        s = F.Server(x["data"], x["transcript"])
        try:
            _, e = s.json("/api/v1/events")
            _, w = s.json("/api/v1/witness?range=all")
        finally:
            s.stop()
        return x, e["curations"], w["curations_relief"]


class O2Relief(unittest.TestCase):
    def test_relief_follows_the_data(self):
        got = {}
        for shift in (0.0, 300.0):
            x, ev, wi = relief(shift)
            self.assertEqual(len(ev), 1)
            self.assertEqual(len(wi), 1)
            print("O2 shift %+.0f s: expected %.1f s; /events %s; /witness %s"
                  % (shift, x["expected_relief_s"], ev[0]["time_to_relief_s"], wi[0]["time_to_relief_s"]))
            self.assertEqual(ev[0]["time_to_relief_s"], x["expected_relief_s"])
            self.assertEqual(wi[0]["time_to_relief_s"], x["expected_relief_s"])
            self.assertEqual(ev[0]["relief"]["ctx"], x["relief_ctx"])
            got[shift] = ev[0]["time_to_relief_s"]
        self.assertEqual(round(got[300.0] - got[0.0], 1), 300.0, "moving the data must move the number")


if __name__ == "__main__":
    unittest.main()
