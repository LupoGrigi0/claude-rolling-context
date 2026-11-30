"""O10 -- Blank is not zero, and an estimate never looks measured.

Fixture with missing usage: one assistant call whose usage has NO input fields, and Ferry's request row for
it with a blank context_tokens.
API: /series counts it as a blank-context request and serves its point with ctx null (not 0); /witness counts
usage_without_input_fields and its point is null; no 0-token reading anywhere; every event carries a
provenance, and the estimates are exactly the events whose provenance starts with "estimate".
Page (headless Chrome, Events, desktop): every estimate event's size row and tooltip carry the estimate
style (the warn colour), no measured one does; the chart draws hatched/dashed candles (the estimate pattern
exists and is used). COULD-NOT-RUN without Chrome.
CONTROL O10: blank context_tokens read as 0.
"""
import unittest

import fixture as F


class O10BlankAndEstimate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = F.Tmp()
        d = cls.tmp.__enter__()
        cls.x = F.build(d, blank_usage=True)
        s = F.Server(cls.x["data"], cls.x["transcript"])
        try:
            cls.series = s.json("/api/v1/series")[1]
            cls.witness = s.json("/api/v1/witness?range=all")[1]
            cls.events = s.json("/api/v1/events")[1]
            try:
                cls.est = F.cdp("est", s.port)["results"]
            except unittest.SkipTest as e:
                cls.est = str(e)
        finally:
            s.stop()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.__exit__()

    def test_blank_is_not_zero_series(self):
        s = self.series
        nulls = [p for p in s["main"] if p[1] is None]
        zeros = [p for p in s["main"] + s["other_streams"] if p[1] == 0]
        print("O10 series: %d blank-context requests, %d null points, %d zero points"
              % (s["counts"]["blank_context_requests"], len(nulls), len(zeros)))
        self.assertEqual(s["counts"]["blank_context_requests"], 1)
        self.assertEqual(len(nulls), 1)
        self.assertEqual(zeros, [])

    def test_blank_is_not_zero_transcript(self):
        w, e = self.witness, self.events
        nulls = [p for p in w["points"] if p[1] is None]
        print("O10 witness: %d usage without input fields, %d null points, %d zero points; /events %d readings"
              % (w["counts"]["usage_without_input_fields"], len(nulls), sum(1 for p in w["points"] if p[1] == 0),
                 e["counts"]["readings"]))
        self.assertEqual(w["counts"]["usage_without_input_fields"], 1)
        self.assertEqual(len(nulls), 1)
        self.assertFalse(any(p[1] == 0 for p in w["points"]))
        self.assertEqual(e["counts"]["readings"], 2 * F.N_TURNS - 1, "the blank call is not a reading")
        self.assertFalse(any(ev.get("reading") == 0 for ev in e["events"]))

    def test_every_size_has_a_provenance(self):
        evs = self.events["events"]
        missing = [ev["i"] for ev in evs if ev.get("tokens") is not None and not ev.get("provenance")]
        est = [ev for ev in evs if str(ev.get("provenance") or "").startswith("estimate")]
        print("O10 provenance: %d of %d sized events without one; %d estimates" % (len(missing), len(evs), len(est)))
        self.assertEqual(missing, [])
        self.assertGreater(len(est), 0, "the fixture must contain estimates to check")

    def test_page_estimate_style(self):
        if isinstance(self.est, str):
            raise unittest.SkipTest(self.est)
        r = self.est
        print("O10 page: %d events, %d estimates; %d style mismatches; %d hatched + %d dashed candles; pattern %s; errors %d"
              % (r["events"], r["estEvents"], r["nTipBad"], r["hatchedCandles"], r["dashedDoji"],
                 r["haveHatchPattern"], len(r["errors"])))
        self.assertEqual(r["tipBad"], [])
        self.assertGreater(r["estEvents"], 0)
        self.assertTrue(r["haveHatchPattern"])
        self.assertGreater(r["hatchedCandles"] + r["dashedDoji"], 0)
        self.assertEqual(r["errors"], [])

    def test_page_each_candle_matches_its_event(self):
        """Verifier defect 5: the style is checked PER CANDLE, mapped to its event by data-i. A chart that dashed
        the wrong candles (or every candle) fails here even though some hatching exists."""
        if isinstance(self.est, str):
            raise unittest.SkipTest(self.est)
        r = self.est
        print("O10 per candle: %d of %d non-shrink candles drawn wrong (%d of them estimates); %d shrinks skipped; "
              "%d unmapped" % (r["nPerBad"], r["perChecked"], r["perEst"], r["perShrinkSkipped"], r["unmapped"]))
        self.assertEqual(r["perBad"], [])
        self.assertGreater(r["perEst"], 0, "some estimate candles must be drawn, or the check is vacuous")
        self.assertGreater(r["perChecked"] - r["perEst"], 0, "some measured candles must be drawn too")
        self.assertEqual(r["unmapped"], 0)


if __name__ == "__main__":
    unittest.main()
