"""K6 -- Ferry's page keys join to transcript lines with the mind's own Ferry clone, current key then legacy.

SYNTHETIC. (a) A versioned pagekey.py (VERSION, page_keys + page_keys_legacy) in a fixture clone: a pin under
the current key and one under the legacy key both join to the right transcript line, a key in neither is
"not found in this session's transcript"; the page offers "Open line N on Events" for the joined two.
(b) This checkout's pagekey.py (PAGE_KEY_VERSION, page_keys_v2, legacy_page_keys): versioned, every older key
looked up after the current one; every joinable pin lands on the line this test computed itself (a second witness: the test's key list and the server's are built separately).
(c) No Ferry clone found: every row's line is could-not-look; never a guess. COULD-NOT-RUN without Chrome
(the API half runs).
CONTROL K6: the legacy function is not looked for (pins recorded under the legacy key stop joining).
"""
import os
import unittest

import fixture as F
import keptfix as K


def versioned_repo(d):
    repo = os.path.join(d, "ferry-clone")
    os.makedirs(os.path.join(repo, "proxy"))
    with open(os.path.join(repo, "proxy", "pagekey.py"), "w") as f:
        f.write(K.LEGACY_PAGEKEY)
    return repo


class K6Join(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with F.Tmp() as d:
            repo = versioned_repo(d)
            mod = K.load_pagekey(repo)

            def make(x):
                t = x["transcript"]
                L = K.lines(t)
                cur, leg = K.keys_by_seq(t, mod.page_keys), K.keys_by_seq(t, mod.page_keys_legacy)
                cls.L = L
                return {"view": K.view([K.pin(cur[L["user0"]], 3, 4000, role="user"), K.pin(leg[L["text3"]], 16, 3000),
                                        K.pin("2222222222222222.1", 50, 1000)]), "health": None}
            with K.World(d, make, repo=repo) as w:
                cls.a, _ = w.api()
                try:
                    cls.dom = w.dom()["results"]
                except unittest.SkipTest as e:
                    cls.dom = str(e)
        with F.Tmp() as d, K.World(d, K.standard) as w:
            cls.b, _ = w.api()
            cls.b_want = {p["ord"]: p["key"] for p in w.stubcfg["view"]["pins"] if not p["private"]}
            t = w.x["transcript"]
            ks = K.keys_by_seq(t, K.load_pagekey(K.REPO).page_keys)
            cls.b_lines = {k: s for s, k in ks.items()}
        with F.Tmp() as d, K.World(d, K.standard, repo=None) as w:
            cls.c, _ = w.api()

    def test_versioned(self):
        pins = {p["ord"]: p for p in self.a["tags_view"]["pins"]}
        print("K6 versioned: module %s; ord 3 -> %s line %s; ord 16 -> %s line %s; ord 50 -> %s"
              % (self.a["join"]["module"], pins[3]["join"], pins[3]["seq"], pins[16]["join"], pins[16]["seq"], pins[50]["join_state"]))
        self.assertEqual(self.a["join"]["module"]["versioning"], "versioned")
        self.assertEqual((pins[3]["join"], pins[3]["seq"]), ("current", self.L["user0"]))
        self.assertEqual((pins[16]["join"], pins[16]["seq"]), ("legacy", self.L["text3"]))
        self.assertEqual((pins[50]["join"], pins[50]["join_state"], pins[50]["seq"]), ("none", "not-found", None))

    def test_versioned_page(self):
        if isinstance(self.dom, str):
            raise unittest.SkipTest(self.dom)
        bad = []
        for vn, m in self.dom.items():
            for ln in (self.L["user0"], self.L["text3"]):
                if "Open line %d on Events" % ln not in m["goev"]:
                    bad.append("%s: no 'Open line %d on Events' (%s)" % (vn, ln, m["goev"]))
            if m["notFound"] != 1 or "not found in this session's transcript" not in m["html"]:
                bad.append("%s: the unjoined key does not say 'not found in this session's transcript'" % vn)
            bad += ["%s: %s" % (vn, e) for e in m["errors"]]
        print("K6 page: %d problems over %d views" % (len(bad), len(self.dom)))
        self.assertEqual(bad, [])

    def test_real_module(self):
        rows = [p for p in self.b["tags_view"]["pins"] if not p["private"]]
        bad = []
        for p in rows:
            want = self.b_lines.get(self.b_want[p["ord"]])
            got = p["seq"] if p["join_state"] == "joined" else None
            if got != want:
                bad.append("ord %s: server line %s, test line %s" % (p["ord"], got, want))
            if p["join_state"] == "joined" and p["join"] != "current":
                bad.append("ord %s: join %s" % (p["ord"], p["join"]))
        print("K6 real pagekey.py: %d of %d pins agree with the test's own key list; module %s, version %s"
              % (len(rows) - len(bad), len(rows), self.b["join"]["module"].get("versioning"), self.b["join"]["module"].get("version")))
        self.assertEqual(bad, [])
        self.assertEqual(self.b["join"]["module"]["versioning"], "versioned")

    def test_no_clone(self):
        rows = [p for p in self.c["tags_view"]["pins"] if not p["private"]]
        states = sorted({p["join_state"] for p in rows})
        print("K6 no clone: join %s (%s); row states %s" % (self.c["join"]["state"], self.c["join"]["reason"], states))
        self.assertEqual(self.c["join"]["state"], "could-not-look")
        self.assertEqual(states, ["could-not-look"])
        self.assertTrue(all(p["seq"] is None and p["preview"] is None for p in rows))


if __name__ == "__main__":
    unittest.main()
