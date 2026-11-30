"""O3 -- The main chain excludes subagent and side calls.

Fixture: Ferry rows with the F3 `stream` column -- the mind's main loop, an `agent:a1:main` agent loop
interleaved with it, and Forge's case: an INJECTED `side` call (the post-turn full-history call) between
the curation and the mind's own next turn. The transcript carries the agent's loop as sidechain records with
their own requestIds and usage.
  /series : main points are stream == "main" only; the side call is "injected into a non-main call", not
            the curated request nor the next main reading; agent rows are off the chain.
  /witness, /events : the sidechain's readings never reach the main chain; the transcript agrees with Ferry.
(The old-rule comparison is in test_main_chain.py, run by run_all as a suite.)
CONTROL O3: Ferry's stream column ignored -> the side call is taken as the curated request.
"""
import unittest

import fixture as F


class O3MainChain(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = F.Tmp()
        d = cls.tmp.__enter__()
        cls.x = F.build(d)
        s = F.Server(cls.x["data"], cls.x["transcript"])
        try:
            cls.series = s.json("/api/v1/series")[1]
            cls.witness = s.json("/api/v1/witness?range=all")[1]
            cls.events = s.json("/api/v1/events")[1]
        finally:
            s.stop()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.__exit__()

    def test_series_main_is_stream_main_only(self):
        s = self.series
        print("O3 series: main %d, non-main by stream %s" % (len(s["main"]), s["counts"]["non_main_by_stream_column"]))
        self.assertEqual(s["counts"]["non_main_by_stream_column"], {"side": 1, "agent:a1:main": 3})
        self.assertTrue(s["main"] and all(p[6] == "main" for p in s["main"]))
        self.assertFalse(any(30000 <= (p[1] or 0) <= 30002 for p in s["main"]), "an agent row is on the chain")

    def test_forge_side_call_is_not_relief(self):
        c = self.series["curations"][0]
        relief_row_t = self.x["relief_t"] - 1          # Ferry logs the request 1 s before the reply
        side_t = self.x["t_cur"] + 20                  # the injected side call (tests/fixture.py)
        print("O3 curation: curated request at +%.0f s (%s), %d injected non-main (%s)"
              % (c["curated_request"]["t"] - c["t"], c["curated_request_basis"], c["injected_non_main"],
                 (c["first_injected_non_main"] or {}).get("stream")))
        self.assertEqual(c["curated_request"]["t"], relief_row_t)
        # next main = the mind's own first main-loop call after the curation (turn 7), never the side call
        self.assertEqual(c["next_main"]["t"], F.turn_t(F.CUR_TURN) + 1)
        self.assertNotEqual(c["next_main"]["t"], side_t)
        self.assertNotEqual(c["curated_request"]["t"], side_t)
        self.assertEqual(c["curated_request_basis"], "stream column: main")
        self.assertEqual(c["injected_non_main"], 1)
        self.assertEqual(c["first_injected_non_main"]["stream"], "side")
        self.assertEqual(c["witness"]["curated_request"]["verdict"], "witnessed")
        self.assertEqual(c["witness_disagreements"], [])

    def test_sidechain_never_on_the_main_chain(self):
        w, e = self.witness, self.events
        print("O3 transcript: %d witness points, %d sidechain records excluded, %d readings on /events"
              % (len(w["points"]), w["counts"]["sidechain_excluded"], e["counts"]["readings"]))
        self.assertEqual(w["counts"]["sidechain_excluded"], 3)
        self.assertFalse(any(p[1] is not None and 30000 <= p[1] <= 30002 for p in w["points"]))
        self.assertEqual(e["counts"]["readings"], 2 * F.N_TURNS)
        self.assertFalse(any(30000 <= (ev.get("reading") or 0) <= 30002 for ev in e["events"]))


if __name__ == "__main__":
    unittest.main()
