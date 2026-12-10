"""T1 -- A curation made 10 min before the shrink is Ferry's, on every surface.

Fixture (synthetic): the main chain climbs past high water, Ferry curates, the mind keeps calling for 10 more
minutes (the curated prefix lands only on the next full-history request), then the chain shrinks under low
water. /witness classifies that shrink "ferry" with the curation's ts; Tide (curations_relief + the page) says
it was felt there; Events draws the same drop as Ferry's, for the same curation.
CONTROL T1: the classifier only looks for a curation between the two readings (no look-back): the drop is
"unexplained" -- the 2026-12-09 bug.
"""
import unittest

import fixture as F
import tidefix as X

A = X.MODEL_A
READINGS = [(0, 700000, A), (120, 760000, A), (240, 810000, A),            # curation at 300
            (360, 830000, A), (480, 845000, A), (600, 860000, A), (720, 870000, A), (840, 880000, A),
            (900, 520000, A),                                                # the shrink, 600 s after
            (960, 530000, A)]


class T1CurationBefore(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with F.Tmp() as d:
            cls.x = X.build(d, READINGS, [(300, 1)])
            cls.w, cls.e, cls.dom, _ = X.serve(d, cls.x)

    def test_witness_says_ferry(self):
        sh = self.w["shrinks"]
        print("T1 witness shrinks: %s" % [(s["kind"], s["curation_ts"]) for s in sh])
        self.assertEqual(len(sh), 1)
        self.assertEqual(sh[0]["kind"], "ferry")
        self.assertEqual(sh[0]["label"], "Ferry")
        self.assertEqual(sh[0]["curation_ts"], self.x["cur_t"][0])
        self.assertEqual(sh[0]["cycle"], 1)
        self.assertEqual(round(sh[0]["t"] - sh[0]["curation_ts"]), 600)

    def test_tide_felt_it_there(self):
        c = self.w["curations_relief"][0]
        self.assertIsNotNone(c["relief"])
        self.assertEqual(c["relief"]["t"], self.x["t"][8])
        self.assertEqual(c["time_to_relief_s"], 600.0)
        self.assertEqual(c["landed_vs_target"], 520000 - 600000)
        tide = self.dom["tide"]
        txt = tide["panel"] + "\n" + tide["panelAll"]
        print("T1 Tide: 'felt it at' %s, 'not felt it yet' %s, 'unexplained drop' %s, '80k under target' %s"
              % ("felt it at" in txt, "not felt it yet" in txt, "unexplained drop" in txt, "80k under target" in txt))
        self.assertIn("felt it at", txt)
        self.assertIn("80k under target", txt)
        self.assertNotIn("not felt it yet", txt)
        self.assertNotIn("unexplained drop", txt)
        self.assertEqual(tide["errors"], [])

    def test_events_agree(self):
        X.assert_agree(self, self.w, self.e)
        ev = X.synthetic_drops(self.e)[round(self.x["t"][8], 3)]
        self.assertEqual((ev["type"], ev["cycle"]), ("ferry-index", 1))
        self.assertEqual(self.e["curations"][0]["relief"]["t"], self.x["t"][8])


if __name__ == "__main__":
    unittest.main()
