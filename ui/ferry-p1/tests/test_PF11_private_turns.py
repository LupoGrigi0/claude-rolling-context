"""PF11 (re-test on a real Ferry, 2026-12-27, M1) -- A private turn is private WHOLE, whatever shape its lines have on
disk, also when it is not pinned.

SYNTHETIC (marksfix.py), the transcript in Claude Code's on-disk shape. Three private turns that are not pinned:
  par   three tool calls in one message: a line per call, each result under its OWN call (one of them off the leaf
        chain), the first result between the calls;
  edit  an Edit whose input says `replace_all: false` (and `caller`) on disk and not on the wire;
  odd   every page went out in a form the disk does not show: found by its place in Ferry's own record.
In show, withhold and no-setting modes: 0 canaries in every /api response (every seq, on the chain or not) and in every
tab's document and the Events detail of each of their events; exactly those turns are withheld, no public one more.
A private page that cannot be located is SAID on the page (by place; not part of this conversation); with no record of
the conversation to judge by (`noview`), everything is withheld.
  The leaking half: the same worlds with nothing marked serve and draw all three canaries.
COULD-NOT-RUN without Chrome (the API half runs).
CONTROL PF11: a page makes only its own lines private, in the leaf chain's shapes, and a page not found is dropped in
silence: both leaks of the re-test are back.  PF11-par: only messages of one line are rebuilt (a).  PF11-edit: the
filled-in `replace_all: false` is not taken out (b).  PF11-silent: a page known only by its place is dropped.
PF11-archive: an archive line is not asked for its own page key (a page marked after it left the window).
"""
import unittest

import fixture as F
import keptfix as K
import marksfix as M
from test_PF9_ferry_marks import run

SHAPES = {"par": M.CANARY_PAR, "edit": M.CANARY_EDIT, "odd": M.CANARY_ODD}
ALL = lambda m: m["par"] + m["edit"] + m["odd"]


class PF11PrivateTurns(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w = {n: run(n, p, details=ALL) for n, p in (("show", K.SHOW), ("withhold", K.WITHHOLD), ("none", None))}
        cls.w.update({n + "-public": run(n, p, dom=n == "show", details=ALL, private=False)
                      for n, p in (("show", K.SHOW), ("withhold", K.WITHHOLD), ("none", None))})
        cls.w["noview"] = run("noview", K.SHOW, dom=False, view=False)

    def shape(self, shape):
        c = SHAPES[shape]
        bad = []
        for mode in ("show", "withhold", "none"):
            w, pub = self.w[mode], self.w[mode + "-public"]
            hits, ctl = M.hits(w["api"], (c,)), M.hits(pub["api"], (c,))
            evs = {e["seq"]: e for e in w["events"]["events"] if e.get("seq") is not None}
            mine = [evs[q] for q in w["marks"][shape] if q in evs]
            dom = w.get("dom")
            drawn = [v for v, m in dom.items() if c in m["found"]] if isinstance(dom, dict) else None
            print("PF11 %s, %s: served in %d of %d responses, drawn in %s views; its events private %d of %d (%d lines on disk); "
                  "nothing marked: served in %d" % (shape, mode, len(hits), len(w["api"]), "-" if drawn is None else "%d of %d" % (len(drawn), len(dom)),
                                                    sum(e["private"] for e in mine), len(mine), len(w["marks"][shape]), len(ctl)))
            if hits or drawn or not all(e["private"] for e in mine) or not mine:
                bad.append("%s: %s %s" % (mode, hits[:4], drawn))
            if not ctl:
                bad.append("%s: the unmarked world serves no canary: this could not have failed" % mode)
        self.assertEqual(bad, [])

    def test_a_parallel_calls(self):
        self.shape("par")

    def test_b_edit_filled_in(self):
        self.shape("edit")

    def test_c_known_by_place_only(self):
        self.shape("odd")

    def test_d_no_public_turn_more(self):
        for mode in ("show", "none"):
            w = self.w[mode]
            own = {e["seq"] for e in self.w[mode + "-public"]["events"]["events"] if e["private"]}
            more = [e["seq"] for e in w["events"]["events"] if e["private"] and e["seq"] not in own | set(w["marks"]["private"])]
            fm = w["events"]["ferry_marks"]
            print("PF11 %s: public events withheld beyond the private turns %d; ferry_marks %s" % (mode, len(more), fm))
            self.assertEqual(more, [])
            self.assertEqual((fm["state"], fm["lost"]), ("ok", 0))
            self.assertEqual(fm["by_place"], 2)            # the odd turn's two pages; the reminder in the Edit turn is not news
            self.assertEqual(fm["elsewhere"], 3)

    def test_h_archive_line_by_its_own_key(self):
        n = {m: len(M.hits(self.w[m]["api"], (M.CANARY_GIST, M.CANARY_LEFT))) for m in ("show", "withhold", "none")}
        ctl = len(M.hits(self.w["show-public"]["api"], (M.CANARY_LEFT,)))
        print("PF11 archive gists of private pages served: %s; nothing marked: %d" % (n, ctl))
        self.assertEqual(set(n.values()), {0})
        self.assertTrue(ctl)

    def test_e_said_on_the_page(self):
        dom = self.w["show"].get("dom")
        if not isinstance(dom, dict):
            raise unittest.SkipTest(dom or "no page under a control")
        for v in ("now", "events", "kept"):
            b = dom[v]["banners"]
            self.assertIn("could not be located exactly", b)
            self.assertIn("3 private pages could not be located in this conversation", b)
        print("PF11 page: %r" % dom["events"]["banners"][:260])

    def test_f_no_record_withholds_everything(self):
        w = self.w["noview"]
        evs = [e for e in w["events"]["events"] if e.get("seq") is not None]
        hits = M.hits(w["api"], M.CANARIES + (F.CANARY_PUBLIC,))
        fm = w["events"]["ferry_marks"]
        print("PF11 noview: private %d of %d; canaries (the public one too) served %d; %s: %r"
              % (sum(e["private"] for e in evs), len(evs), len(hits), fm["state"], fm["why"]))
        self.assertEqual(hits, [])
        self.assertTrue(evs and all(e["private"] for e in evs))
        self.assertIn("could not be located", fm["why"])

    def test_g_leaking_half_is_drawn(self):
        dom = self.w["show-public"].get("dom")
        if not isinstance(dom, dict):
            raise unittest.SkipTest(dom or "no page under a control")
        n = {s: sum(1 for m in dom.values() if c in m["found"]) for s, c in SHAPES.items()}
        print("PF11 nothing marked, page: canaries drawn in %s of %d views" % (n, len(dom)))
        self.assertTrue(all(n.values()))


if __name__ == "__main__":
    unittest.main()
