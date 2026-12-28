"""PF14 -- Pins not switched on, a Ferry from before pins, a Ferry that doesn't answer: three states, three texts.

SYNTHETIC stand-in Ferries, both tabs (Pinned, Filters), phone + desktop, the invented mind Kestrel (they/them/their):
  (a) /health tags.state "absent" (this Ferry KNOWS tags, the mind's preferences have no tags block: most minds), with this
      checkout's own ferry_tag.py: "Kestrel hasn't switched pins (filters) on yet.", what it takes, the steward's steps folded
      away; nothing says old, newer, upgrade or predates; no banner about privacy where nothing is listed; no number drawn;
  (b) the same with an OLDER ferry_tag.py (no `ls --json`): the same page, and one plain line about that command line;
  (c) /health answers without any "tags": view no-tags-feature, "This Ferry is from before pins (filters)", and only there;
  (d) /health does not answer: could not look, as ever.
Privacy: in (a) and (b) Ferry's marks are "off", as for tags off and not declared; with marks from before in the store they are
still withheld (PF9 and PF12 hold the rest).
COULD-NOT-RUN without Chrome (the API half runs). CONTROL PF14: "absent" reads "This Ferry predates tags" again.
PF14-old: a Ferry without tags is "could not look" again.
"""
import json
import os
import re
import unittest

import fixture as F
import keptfix as K

ABSENT = {"state": "absent", "enabled": False, "switch_path": "/home/mind-a/ferry-data/tags-kill-switch", "raw_size_alarm_chars": None,
          "reason": None, "bad_rules": [], "switch_dir_exists": True}
OLD = re.compile(r"predates|newer Ferry|upgrade|from before", re.I)


def world(tags):
    def make(x):
        h = K.health(tags)
        if tags is None:
            h.pop("tags")
        return {"view": None, "health": h}
    return make


class PF14NotOnYet(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api, cls.dom, cls.why = {}, {}, None
        for name, tags, clone in (("absent", ABSENT, None), ("older cli", ABSENT, "fake"), ("no tags", None, None), ("no tags, older cli", None, "fake"), ("down", ABSENT, "fake")):
            with F.Tmp() as d:
                kw = {"repo": K.fake_clone(d, None)} if clone else {}
                make = (lambda x: {"view": None, "health": None}) if name == "down" else world(tags)
                with K.World(d, make, prefs=None if name == "absent" else K.SHOW, **kw) as w:
                    cls.api[name] = (w.api()[0], json.loads(w.s.get("/api/v1/filters")[1]), json.loads(w.s.get("/api/v1/events")[1]))
                    try:
                        cls.dom[name] = {t: w.dom(t)["results"] for t in ("kept", "filters")}
                    except unittest.SkipTest as e:
                        cls.why = str(e)

    def test_api(self):
        got = {n: (a["view"], (a.get("tags_view") or a.get("health_tags") or {}).get("state"), f["view"], f["state"]) for n, (a, f, _e) in self.api.items()}
        print("PF14 API (pinned view, state; filters view, state): %s" % got)
        self.assertEqual(got["absent"], ("ok", "absent", "ok", "absent"))
        self.assertEqual(got["older cli"], ("unavailable", "absent", "ok", "absent"))
        for n in ("no tags", "no tags, older cli"):
            self.assertEqual(got[n], ("no-tags-feature", None, "no-tags-feature", None), n)
        self.assertEqual((got["down"][0], got["down"][2]), ("could-not-look", "could-not-look"))
        for n in ("absent", "older cli"):
            self.assertIsNone(OLD.search(json.dumps(self.api[n][0])), n)
            self.assertNotIn("/home/mind-a", json.dumps(self.api[n][:2]))

    def test_privacy_is_as_before(self):
        for n in ("absent", "older cli"):
            m = self.api[n][2]["ferry_marks"]
            self.assertEqual(m["state"], "off", n)
        # marks made before the block was taken out of the preferences are still marks
        with F.Tmp() as d:
            import marksfix as M

            def make(x):
                M.make()(x)
                return dict(world(ABSENT)(x))
            with K.World(d, make) as w:
                texts = M.scan_api(w)
                fm = json.loads(w.s.get("/api/v1/events")[1])["ferry_marks"]
        found = M.hits(texts, M.CANARIES)
        print("PF14 marks from before, no tags block now: %s, %d canaries served of %d" % (fm["state"], len(found), len(M.CANARIES)))
        self.assertEqual((fm["state"], found), ("ok", []))

    def pages(self, name):
        if self.why:
            raise unittest.SkipTest(self.why)
        return [(t, vn, m, " ".join(m["panel"].split())) for t, r in self.dom[name].items() for vn, m in r.items()]

    def test_not_switched_on(self):
        for name in ("absent", "older cli"):
            for t, vn, m, p in self.pages(name):
                what = "pins" if t == "kept" else "filters"
                at = "%s %s %s: %r" % (name, t, vn, p[:200])
                self.assertIn("Kestrel hasn't switched %s on yet." % what, p, at)
                self.assertIn("Ferry can do it; it takes a few lines in Kestrel's settings.", p, at)
                self.assertIn("their", p, at)
                self.assertIsNone(OLD.search(m["html"]), at)
                self.assertIn("For the steward: how to switch %s on" % what, p, at)
                self.assertNotIn("preferences.json", p, at)                    # folded: in the markup, not on the page
                self.assertIn("preferences.json", m["html"], at)
                self.assertNotIn("privacy setting", p, at)
                self.assertFalse(re.search(r"\d", p.replace("Kestrel", "")), at)
                self.assertEqual("older one that cannot list them" in p, name == "older cli" and t == "kept", at)
                self.assertEqual((m["nSmall"], m["errors"]), (0, []), at)
                self.assertLessEqual(m["scrollW"], m["W"], at)
            print("PF14 %s: %r" % (name, self.pages(name)[0][3][:230]))

    def test_from_before(self):
        for name in ("no tags", "no tags, older cli"):
            for t, vn, m, p in self.pages(name):
                self.assertIn("This Ferry is from before %s." % ("pins" if t == "kept" else "filters"), p)
                self.assertIn("until it is upgraded", p)
                self.assertNotIn("switched", p)
                self.assertEqual(m["errors"], [])

    def test_down(self):
        for t, vn, m, p in self.pages("down"):
            self.assertIn("Could not look.", p)
            self.assertNotRegex(p, r"from before|hasn't switched")


if __name__ == "__main__":
    unittest.main()
