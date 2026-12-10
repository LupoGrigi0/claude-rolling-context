"""T3 -- A curation that lands ABOVE low water is still felt, and says by how much.

Fixture (synthetic): Ferry curates; the next full-history request shrinks the main chain from 790k to 617k
(less than a quarter off: the shape rule alone would not even call it a shrink), 17k above the 600k target,
and the chain then grows. The old rule ("felt" = the first reading
below target) said "not felt yet" forever. Now: felt at the shrink; landed_vs_target = +17000; Tide's header
says "17k above target" and no longer "not felt it yet".
CONTROL T3: "felt it" back to the first main-chain reading below target.
"""
import unittest

import fixture as F
import tidefix as X

A = X.MODEL_A
READINGS = [(0, 740000, A), (60, 765000, A), (180, 780000, A), (240, 790000, A),   # curation at 100
            (300, 617000, A), (360, 640000, A), (420, 660000, A)]   # 790k -> 617k: 78%, under a quarter off


class T3AboveTarget(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with F.Tmp() as d:
            cls.x = X.build(d, READINGS, [(100, 1)])
            cls.w, cls.e, cls.dom, _ = X.serve(d, cls.x)

    def test_felt_above_target(self):
        c = self.w["curations_relief"][0]
        print("T3 relief %s, landed %s, landed_vs_target %s"
              % (c["relief"] and c["relief"]["ctx"], c.get("landed"), c.get("landed_vs_target")))
        self.assertIsNotNone(c["relief"])
        self.assertEqual(c["relief"]["t"], self.x["t"][4])
        self.assertEqual(c["landed"], 617000)
        self.assertEqual(c["landed_vs_target"], 17000)
        self.assertEqual(self.e["curations"][0]["landed_vs_target"], 17000)
        self.assertEqual(self.w["shrinks"][0]["landed_vs_target"], 17000)

    def test_tide_header(self):
        txt = self.dom["tide"]["panel"]
        print("T3 Tide: '17k above target' %s, 'not felt it yet' %s" % ("17k above target" in txt, "not felt it yet" in txt))
        self.assertIn("landed 617k, 17k above target", txt)
        self.assertNotIn("not felt it yet", txt)


if __name__ == "__main__":
    unittest.main()
