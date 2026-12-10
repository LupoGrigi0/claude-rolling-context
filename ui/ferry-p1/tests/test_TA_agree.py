"""TA -- One shrink, one answer: /witness kind == /events kind (and the same curation) for every shrink.

Fixture (synthetic): two curations before the first shrink (the later one is the one that lands), an
unexplained shrink after it, then a third curation and its shrink. Expected kinds: ferry (cycle 2),
unexplained, ferry (cycle 3). Cycle 1 is never felt.
CONTROL TA: Events derives its own attribution again (the pre-fix rule: any unused curation at or before the
drop), so the unexplained shrink is claimed by cycle 1 on Events only.
"""
import unittest

import fixture as F
import tidefix as X

A = X.MODEL_A
READINGS = [(0, 780000, A), (60, 800000, A), (180, 820000, A), (200, 500000, A),     # cur 1 @100, 2 @110
            (260, 520000, A), (320, 540000, A), (400, 300000, A),                    # unexplained
            (460, 320000, A), (600, 340000, A), (660, 200000, A), (720, 210000, A)]  # cur 3 @500


class TAAgree(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with F.Tmp() as d:
            cls.x = X.build(d, READINGS, [(100, 1), (110, 2), (500, 3)])
            cls.w, cls.e, _, _ = X.serve(d, cls.x, page=False)

    def test_kinds(self):
        got = [(s["kind"], s["cycle"]) for s in self.w["shrinks"]]
        print("TA witness: %s" % got)
        self.assertEqual(got, [("ferry", 2), ("unexplained", None), ("ferry", 3)])
        rel = {c["cycle"]: c["relief"] for c in self.w["curations_relief"]}
        self.assertIsNone(rel[1])

    def test_every_shrink_agrees(self):
        drops = X.synthetic_drops(self.e)
        print("TA events: %s" % [(e["kind"], e["cycle"]) for e in drops.values()])
        X.assert_agree(self, self.w, self.e)


if __name__ == "__main__":
    unittest.main()
