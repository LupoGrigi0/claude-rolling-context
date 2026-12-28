"""OC2 -- "Curated N times" is one number from one function, and it counts what LANDED in this mind's window.

SYNTHETIC (tests/ownfix.py `many`, the shape of a real mind with many helpers), API only: 86 curation rows = 18 of its own that
landed + 10 of its own that were planned and never landed (attempts after a 400, then a /compact) + 58 of helpers'. 84 chains
stored; its active one is no. 83 (162 messages); its notes point to lines 289, 1041, 1093-1292 and 1519-1680 of a file it
shares with its helpers; its last message is plain text.
  (a) /witness (Tide), /events, /archive (Yeeted) and /series (the Ferry tab) carry the SAME counts: 18, 10, 58, 0 unclear;
  (b) /witness and /events draw only its own; the ten are never_landed, none is waiting; every landed one has its relief;
  (c) the last curation is its own;  (d) the chain, the lines and the cut, exactly;
  (e) a curation that has not reached it yet is waiting, and what it took is still in the window;
  (g) the five forms of `stream` on a curation row, each alone: `main` and `side` are its own, `agent:<id>:main` and
      `agent:<id>:side` a helper's, blank is unclear; a label Ferry does not write is unclear too;
  (f) a row nobody can place is unclear, not a guess; a `side` row whose words are this mind's is its own.
CONTROLS OC2: every curation row is this mind's (the old count). OC2-never: an attempt that never landed counts as landed.
OC2-substring: the label is searched for "main" instead of matched whole.
"""
import json
import unittest

import fixture as F
import ownfix as O


def table(s):
    w, e, a, r = (s.json("/api/v1/" + p)[1] for p in ("witness?range=all", "events", "archive", "series"))
    return w, e, a, r


class OC2Count(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with F.Tmp() as d:
            cls.m = O.many(d)
            s = cls.m.serve()
            try:
                cls.w, cls.e, cls.a, cls.r = table(s)
                cls.win = s.json("/api/v1/window")[1]
            finally:
                s.stop()

    def test_one_number(self):
        cs = [x["curation_counts"] for x in (self.w, self.e, self.a, self.r)]
        c = cs[0]
        print("OC2 counts: %s; the same on witness, events, archive, series: %s" % (json.dumps({k: c[k] for k in ("rows", "landed", "never_landed", "waiting", "helpers", "unclear")}), all(x == c for x in cs)))
        self.assertTrue(all(x == c for x in cs))
        self.assertEqual((c["rows"], c["landed"], c["never_landed"], c["helpers"], c["unclear"], c["waiting"]), (86, 18, 10, 58, 0, 0))

    def test_only_its_own_are_drawn(self):
        for x, name in ((self.w["curations_relief"], "witness"), (self.e["curations"], "events")):
            by = {}
            for c in x:
                by.setdefault(c["status"], []).append(c)
            print("OC2 %s: %s" % (name, {k: len(v) for k, v in by.items()}))
            self.assertEqual({k: len(v) for k, v in by.items()}, {"landed": 18, "never_landed": 10})
            self.assertTrue(all(c["relief"] for c in by["landed"]))
            self.assertTrue(all(c["relief"] is None for c in by["never_landed"]))
        self.assertEqual(sum(1 for s in self.w["shrinks"] if s["kind"] == "ferry"), 18)
        self.assertEqual(sum(1 for s in self.w["shrinks"] if s["kind"] == "compaction"), 1)
        last = self.w["curation_counts"]["last"]
        self.assertEqual((last["cycle"], last["status"]), (self.m.last_own["cycle"], "landed"))

    def test_the_chain_the_lines_and_the_cut(self):
        o, t = self.a["ownership"], self.a["transcript"]
        lines = [e["line"] for e in self.a["entries"] if e["file"] == O.FILE_B]
        print("OC2 active %s of %s, %s messages; %d notes in the shared file; cut %s, next %s" % (o["active"], o["chains"], o["active_turns"], len(lines), t["archive_cut_seq"], t["in_window"]["first_seq"]))
        self.assertEqual((o["active"], o["chains"], o["active_turns"]), (83, 84, 162))
        self.assertEqual(lines, [289, 1041] + list(range(1093, 1293)) + list(range(1519, 1681)))
        self.assertEqual((t["archive_cut_seq"], self.win["archive_cut_seq"]), (self.m.edge_seq, self.m.edge_seq))
        self.assertGreater(t["in_window"]["first_seq"], self.m.edge_seq)
        self.assertLessEqual(abs(self.win["totals"]["residual"]), 0.001 * self.win["latest_reading"]["ctx"])

    def test_waiting(self):
        with F.Tmp() as d:
            m = O._start(d)
            m.curate(12)
            m.turn()
            first = m.last_own
            m.ctx = 810000
            m.turn()
            m.injected = ""
            m.curate(8, land=False)              # curated, and no request since
            m.write()
            s = m.serve()
            try:
                w, e, a, r = table(s)
                win = s.json("/api/v1/window")[1]
            finally:
                s.stop()
        c = w["curation_counts"]
        print("OC2 waiting: %s; active chain %s; cut %s (the one that landed ends at %s)" % ({k: c[k] for k in ("landed", "waiting")}, a["ownership"]["active"], win["archive_cut_seq"], first["last_seq"]))
        self.assertEqual((c["landed"], c["waiting"], c["last"]["status"]), (1, 1, "waiting"))
        self.assertEqual((a["ownership"]["active"], win["archive_cut_seq"]), (1, first["last_seq"]))

    def test_the_forms_of_stream(self):
        with F.Tmp() as d:
            m = O.forms(d)
            s = m.serve()
            try:
                w, e, a, r = table(s)
            finally:
                s.stop()
        got = {m.cycles[c["cycle"]]: c["owner"] for c in r["curations"]}
        print("OC2 stream forms: %s" % got)
        self.assertEqual(got, dict(O.FORMS, mainline="unclear"))
        c = w["curation_counts"]
        self.assertEqual((c["own"], c["helpers"], c["unclear"]), (2, 2, 2))
        self.assertEqual(sorted(x["cycle"] for x in w["curations_relief"]), [k for k, v in m.cycles.items() if v in ("main", "side")])

    def test_unclear_is_said(self):
        with F.Tmp() as d:
            m = O._start(d)
            m.curate(m.edge)
            m.turn()
            m.rows.append({"t": m.t, "event": "curation", "cycle": 77, "context_tokens": 123456, "note": "turns=9"})     # no lines, no request, no drop
            m.t += 1
            m.rows.append({"t": m.t, "event": "request", "context_tokens": 640000, "stream": "side", "note": "injected"})
            m.ctx = 639500
            span = m.archive(O.FILE_A, m.wire[:4])
            m.row(640000, 4, O.FILE_A, span)                              # Ferry put its own loop under `side`; the words say whose
            O._after(m).write()
            s = m.serve()
            try:
                w, e, a, r = table(s)
            finally:
                s.stop()
        own = {c["cycle"]: (c["owner"], c["owner_by"]) for c in r["curations"]}
        print("OC2 owners: %s" % own)
        self.assertEqual(own[77][0], "unclear")
        self.assertEqual(own[max(k for k in own if k != 77)][0], "own")
        self.assertEqual(w["curation_counts"]["unclear"], 1)


if __name__ == "__main__":
    unittest.main()
