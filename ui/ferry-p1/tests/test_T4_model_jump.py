"""T4 -- A main-chain JUMP next to a model change is labelled "tokenizer may count differently".

Fixture (synthetic): model A at 500k, 505k; model B's first reading is 572k (+13%, a new tokenizer counting the
same history); later a second change back to A with a +1k step (no jump). /witness labels the first change only;
Tide shows the label. A label only: no size is claimed for it.
CONTROL T4: jumps next to model changes not detected.
"""
import unittest

import fixture as F
import tidefix as X

A, B = X.MODEL_A, X.MODEL_B
READINGS = [(0, 500000, A), (60, 505000, A), (120, 572000, B), (180, 575000, B), (240, 576000, A),
            (300, 577000, A)]


class T4ModelJump(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with F.Tmp() as d:
            cls.x = X.build(d, READINGS, [])
            cls.w, cls.e, cls.dom, _ = X.serve(d, cls.x)

    def test_label(self):
        mc = self.w["model_changes"]
        print("T4 model changes: %s" % [(m["to"], m["label"]) for m in mc])
        self.assertEqual(len(mc), 2)
        self.assertEqual(mc[0]["label"], "model changed — tokenizer may count differently")
        self.assertEqual(mc[0]["jump"]["to"], 572000)
        self.assertIsNone(mc[1]["label"])
        self.assertIn("tokenizer may count differently", self.dom["tide"]["panelAll"])


if __name__ == "__main__":
    unittest.main()
