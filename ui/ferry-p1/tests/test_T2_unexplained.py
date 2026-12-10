"""T2 -- A shrink no curation explains is "unexplained", and nothing anywhere says "not Ferry".

Fixture (synthetic): the main chain shrinks by half; metrics.csv has Ferry's proxy_start but NO curation row.
/witness and /events both call it "unexplained" (label "unexplained drop"), and the string "not Ferry" (any
case) is in no served page, script or JSON, nor in any tab's rendered text. Without metrics.csv the same drop
is "cause unknown (could not look)": we could not look for curation rows.
CONTROL T2: the unexplained label goes back to "drop, not Ferry".
"""
import json
import os
import unittest

import fixture as F
import tidefix as X

A = X.MODEL_A
READINGS = [(0, 400000, A), (60, 420000, A), (120, 440000, A), (180, 200000, A), (240, 210000, A)]


def scan(eps, dom):
    hits = [p for p, (_, body) in eps.items() if b"not ferry" in body.lower()]
    hits += ["dom:" + t for t, r in dom.items() if "not ferry" in (r["panel"] + r["panelAll"] + r["top"]).lower()]
    return hits


class T2Unexplained(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with F.Tmp() as d:
            x = X.build(d, READINGS, [])
            cls.w, cls.e, cls.dom, cls.eps = X.serve(d, x, endpoints=True)
        with F.Tmp() as d:
            x = X.build(d, READINGS, [], metrics=False)
            cls.w0, cls.e0, cls.dom0, cls.eps0 = X.serve(d, x, endpoints=True)

    def test_unexplained_everywhere(self):
        sh = self.w["shrinks"]
        print("T2 witness: %s" % [(s["kind"], s["label"]) for s in sh])
        self.assertEqual([(s["kind"], s["label"]) for s in sh], [("unexplained", "unexplained drop")])
        X.assert_agree(self, self.w, self.e)
        self.assertIn("unexplained drop", self.dom["tide"]["panelAll"])

    def test_could_not_look(self):
        sh = self.w0["shrinks"]
        print("T2 no metrics.csv: %s" % [(s["kind"], s["label"]) for s in sh])
        self.assertEqual([(s["kind"], s["label"]) for s in sh], [("unknown", "cause unknown (could not look)")])
        X.assert_agree(self, self.w0, self.e0)
        self.assertIn("cause unknown (could not look)", self.dom0["tide"]["panelAll"])

    def test_not_ferry_nowhere(self):
        hits = scan(self.eps, self.dom) + scan(self.eps0, self.dom0)
        n = len(self.eps) + len(self.dom) + len(self.eps0) + len(self.dom0)
        print("T2 'not Ferry' found in %d of %d served responses + tab texts: %s" % (len(hits), n, hits[:6]))
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
