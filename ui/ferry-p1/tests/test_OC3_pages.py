"""OC3 -- The pages say it: one number on every tab, three buttons and five cards, no band for a helper's curation.

SYNTHETIC (tests/ownfix.py `many`: 86 rows = 18 landed + 10 never landed + 58 of helpers'), headless Chrome, phone + desktop:
  (a) Tide: at most 3 curation buttons and one picker with the 15 earlier ones (picking one moves the chart); 5 cards and
      "Show all 18", which shows 18; no open waiting band and no "not felt it yet"; "Last curation" is the mind's own; the ten
      attempts in one line; on a phone the chart starts on the first screen and the page is under 9 screens;
      the curations are numbered 1 to 18; Ferry's own cycle number (85) stands under the details only;
  (b) Yeeted says 18 times, the helpers' lines in one row without words or a pointer; Tide, Yeeted, Events and the Ferry tab name the same split
      (18, 10, 58);
  (c) no canary of a helper's in any of them; no sideways scroll, no target under 44 px, no console error.
One planned just now, no request since: "1 just now, not felt yet" on every tab, no number, its one band open.
Only helpers: Yeeted and Now say nobody could tell, and Tide draws no curation.
COULD-NOT-RUN without Chrome. CONTROL OC3: a button and a card for every curation again. OC3-split: the split is not printed.
"""
import unittest

import fixture as F
import ownfix as O


def look(make):
    with F.Tmp() as d:
        m = make(d)
        s = m.serve()
        try:
            return m, F.cdp("curations", s.port)["results"]
        except unittest.SkipTest as e:
            return m, str(e)
        finally:
            s.stop()


class OC3Pages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m, cls.dom = look(O.many)
        cls.now = look(O.just_now)[1] if not isinstance(cls.dom, str) else cls.dom
        cls.none = look(O.only_helpers)[1] if not isinstance(cls.dom, str) else cls.dom

    def views(self, dom):
        if isinstance(dom, str):
            raise unittest.SkipTest(dom)
        return dom.items()

    def test_tide(self):
        for vn, m in self.views(self.dom):
            t = m["tide"]
            print("OC3 %s Tide: %d buttons (%d of curations), picker %d, cards %d then %d, open bands %d, bands %.0f%% of the chart, chart at %s px, page %s px"
                  % (vn, t["buttons"], len(t["curButtons"]), t["earlier"], t["cards"], m["tideAll"]["cards"], t["open"], 100 * t["bandShare"], t["chartTop"], t["pageH"]))
            self.assertEqual((len(t["curButtons"]), t["earlier"]), (3, 16))
            self.assertEqual((t["cards"], t["all"], m["tideAll"]["cards"]), (5, "Show all 18", 18))
            self.assertEqual(t["open"], 0)
            self.assertNotIn("not felt it yet", t["text"])
            self.assertIn("Last curation (#18)", t["relief"])
            self.assertEqual(t["curButtons"], ["Curation #16", "Curation #17", "Curation #18"])
            self.assertEqual([x.split()[1] for x in t["titles"]], ["#18", "#17", "#16", "#15", "#14"])
            self.assertEqual([x.split()[0] for x in t["options"][1:]], ["#%d" % k for k in range(15, 0, -1)])
            # Ferry's own number: under the details, and nowhere else on any tab
            cyc = self.m.last_own["cycle"]
            self.assertIn("Ferry's cycle%d (its own count" % cyc, t["details"])
            for k in ("tide", "yeeted", "events", "voice"):
                self.assertNotRegex(m[k]["text"], r"(#|[Cc]uration |cycle )%d\b" % cyc, "%s %s" % (vn, k))
            self.assertIn("Ferry #18:", m["marks"])
            self.assertIn("10 attempts that never took effect", t["never"])
            self.assertTrue(m["picked"]["value"] and m["picked"]["pressed"] == 0, m["picked"])
            self.assertLess(t["pageH"], 9 * t["vh"])
            if vn == "phone":
                self.assertLess(t["chartTop"], t["vh"])

    def test_one_number_on_every_tab(self):
        for vn, m in self.views(self.dom):
            sp = {k: " ".join((m[k]["split"] or "").split()) for k in ("tide", "yeeted", "events")}
            print("OC3 %s split: %s; Yeeted: %s times" % (vn, sp["tide"], m["yeeted"]["times"]))
            self.assertEqual((m["yeeted"]["times"], m["yeeted"]["notes"]), ("18", "420"))      # the notes it keeps, not the messages of the last chain
            for k, x in list(sp.items()) + [("ferry", " ".join(m["ferry"]["text"].split()))]:
                self.assertRegex(x, r"18 of \S+ own · 10 attempts that never took effect · 58 were helpers'", "%s %s" % (vn, k))
            self.assertLessEqual(m["events"]["ranges"], 3 + 16)
            self.assertIn("Ferry curation #18", m["events"]["text"])
            self.assertIn("Ferry curation #18", m["voice"]["text"])
            self.assertEqual(len(m["yeeted"]["apart"]), 2, m["yeeted"]["apart"])      # helpers, and the one reminder nobody can place
            self.assertRegex(m["yeeted"]["apart"][0], r"^helpers: 1,693 lines from helpers, ≈33\.2k tokens$")
            self.assertNotIn(" 0 of", m["yeeted"]["text"].split("were matched")[0][-24:])

    def test_clean(self):
        for vn, m in self.views(self.dom):
            bad = [k for k in ("tide", "yeeted", "events", "ferry", "now") if any(c in m[k]["text"] for c in O.SECRET)]
            self.assertEqual(bad, [], vn)
            for k in ("tide", "yeeted", "events", "ferry"):
                self.assertLessEqual(m[k]["scrollW"], m[k]["W"], "%s %s: %s" % (vn, k, m[k]["wide"]))
                self.assertEqual(m[k]["small"], [], "%s %s" % (vn, k))
            self.assertEqual(m["errors"], [])

    def test_just_now(self):
        for vn, m in self.views(self.now):
            for k in ("tide", "yeeted", "events"):
                self.assertIn("1 of Kestrel's own · 1 just now, not felt yet · 1 was a helper's", " ".join((m[k]["split"] or "").split()), "%s %s" % (vn, k))
            t = m["tide"]
            print("OC3 %s just now: %r; buttons %s; open bands %d" % (vn, t["relief"][:70], t["curButtons"], t["open"]))
            self.assertIn("not felt it yet", t["relief"])
            self.assertEqual(t["curButtons"], ["Curation #1", "Curation (not felt yet)"])
            self.assertEqual((t["open"], m["yeeted"]["times"]), (1, "1"))
            self.assertEqual(m["errors"], [])

    def test_only_helpers(self):
        for vn, m in self.views(self.none):
            print("OC3 %s only helpers: Yeeted %r" % (vn, m["yeeted"]["unknown"]))
            self.assertIn("Could not tell which of Ferry's curations is", m["yeeted"]["unknown"] or "")
            self.assertIn("Could not tell which of Ferry's curations is", m["now"]["unknown"] or "")
            self.assertEqual((m["tide"]["cards"], len(m["tide"]["curButtons"]), m["tide"]["open"]), (0, 0, 0))
            self.assertIn("2 were helpers'", " ".join(m["tide"]["split"].split()))


if __name__ == "__main__":
    unittest.main()
