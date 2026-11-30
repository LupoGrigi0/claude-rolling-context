"""O12 -- Names, glyph and pronouns come from config; no hardcoded "Zara", "Lupo", "her" or "the human" in tabs.

1. grep: tabs/*.js, common.js, index.html (comments stripped) -> 0 hits of she/her/hers/herself, "the human",
   Zara, Lupo. (Same scanner as test_identity.py, whose control plants a string and finds it.)
2. Another mind's profile: run as Crossing-2d23 with its own profile (glyph, colour, pronouns they/them/their)
   and a collaborator "Sam"; in headless Chrome every tab's visible text and the top bar name Crossing, and
   no tab shows Zara, Lupo, she/her/hers/herself or "the human"; /meta serves the profile's glyph and
   pronouns. COULD-NOT-RUN without Chrome (the grep and /meta halves still run).
3. Colour (verifier defect 3): the page draws the mind in a variant of ITS OWN profile hue, in both themes --
   identityColors().source is "profile", the dark and light --fam-mind the CSS resolves keep the profile's hue
   (within 4 degrees) and sit at least OKLab-ish distance from Zara's sky blue (hue at least 30 degrees away).
CONTROL O12: identity ignores --mind/--profile and says Zara.
CONTROL O12-colour (run_all extra): the fixed lift without the lightness walk -> Crossing's violet falls back.
"""
import colorsys
import os
import re
import unittest

import fixture as F
import test_identity as TI

PEOPLE = re.compile(r"\b(she|her|hers|herself)\b|\bthe human\b|zara|lupo", re.I)
ALT = {"glyph": "◇", "color": "#7b3fa0", "pronouns": {"subject": "they", "object": "them", "possessive": "their"}}


class O12Names(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = F.Tmp()
        d = cls.tmp.__enter__()
        x = F.build(d, profile=ALT)
        s = F.Server(x["data"], x["transcript"], profile=x["profile"],
                     args=["--mind", "Crossing-2d23", "--human", "Sam"])
        try:
            cls.meta = s.json("/api/v1/meta")[1]
            try:
                r = F.cdp("text", s.port)
                cls.dom, cls.colour = r["results"], r.get("colour")
            except unittest.SkipTest as e:
                cls.dom = cls.colour = str(e)
        finally:
            s.stop()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.__exit__()

    def test_grep_copy(self):
        hits = []
        for f in TI.copy_files():
            hits += ["%s:%d %r" % (os.path.basename(f), i, w)
                     for i, w in TI.scan(open(f, encoding="utf-8").read(), html=f.endswith(".html"))]
        print("O12 grep: %d hits in %d files" % (len(hits), len(TI.copy_files())))
        self.assertEqual(hits, [])

    def test_meta_from_config(self):
        i = self.meta["identity"]
        print("O12 /meta: mind %s, label %s, glyph from %s, pronouns %s, collaborator %s"
              % (i["mind"], i["mind_label"], i["glyph_source"], i["pronouns_source"], i["human"]))
        self.assertEqual(i["mind"], "Crossing-2d23")
        self.assertEqual(i["mind_label"], "Crossing")
        self.assertEqual(i["glyph"], "◇")
        self.assertEqual(i["pronouns"]["subject"], "they")
        self.assertEqual(i["human"], "Sam")

    def test_alt_profile_render(self):
        if isinstance(self.dom, str):
            raise unittest.SkipTest(self.dom)
        bad = []
        for tab, v in self.dom.items():
            text = v["panel"] + "\n" + v["top"]
            if "Crossing" not in text:
                bad.append("%s: the mind's name is not shown" % tab)
            for m in PEOPLE.finditer(text + "\n" + v["title"]):
                bad.append("%s: %r" % (tab, m.group(0)))
            bad += ["%s: %s" % (tab, e) for e in v["errors"]]
        print("O12 page as Crossing: %d problems over %d tabs" % (len(bad), len(self.dom)))
        self.assertEqual(bad, [])


    def test_colour_from_profile_hue(self):
        if isinstance(self.colour, str):
            raise unittest.SkipTest(self.colour)
        c = self.colour or {}
        st = c.get("state") or {}

        def hue(h):
            h = h.strip().lstrip("#")
            r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
            return colorsys.rgb_to_hls(r, g, b)[0] * 360

        def dist(a, b):
            d = abs(a - b) % 360
            return min(d, 360 - d)
        want, zara = hue(ALT["color"]), hue("#3d95ff")
        got = {m: c.get("css" + m.capitalize(), "") for m in ("dark", "light")}
        print("O12 colour: source %s; profile hue %.0f; dark %s (hue %s), light %s (hue %s); fallback %s"
              % (st.get("source"), want, got["dark"], "%.0f" % hue(got["dark"]) if got["dark"] else "-",
                 got["light"], "%.0f" % hue(got["light"]) if got["light"] else "-", st.get("fallback")))
        self.assertEqual(st.get("source"), "profile", "fallback: %s" % st.get("fallback"))
        for m in ("dark", "light"):
            self.assertRegex(got[m], r"^#[0-9a-fA-F]{6}$")
            self.assertEqual(got[m].lower(), str(st.get(m)).lower(), "%s: the CSS does not use the derived colour" % m)
            self.assertLessEqual(dist(hue(got[m]), want), 4, "%s: not the profile's hue" % m)
            self.assertGreaterEqual(dist(hue(got[m]), zara), 30, "%s: drawn in Zara's blue" % m)


if __name__ == "__main__":
    unittest.main()
