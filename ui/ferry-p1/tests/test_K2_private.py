"""K2 -- A private pin shows no gist and no transcript preview, anywhere.

SYNTHETIC: Ferry's view carries a canary gist on a pin Ferry marks private (CANARY_KEPTGIST) and on a pin
Ferry calls public whose transcript line is a diary call, private by the mind's rules (CANARY_OBSGIST); the
joined transcript lines carry CANARY_PRIVATE. None of the three may reach /api/v1/tags, the page's markup
(phone, desktop) or the composed message. Positive half (so the absence means something): a public pin's
gist and a public pin's joined preview ARE shown. COULD-NOT-RUN without Chrome (the API half still runs).
CONTROL K2: the row-privacy check returns "public" for every row (Ferry's flag and the mind's rules ignored).
"""
import unittest

import fixture as F
import keptfix as K

CANARIES = (K.CANARY_KEPTGIST, K.CANARY_OBSGIST, F.CANARY_PRIVATE, F.CANARY_PRIVGIST)


class K2Private(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with F.Tmp() as d, K.World(d, K.standard) as w:
            cls.api, cls.raw = w.api()
            try:
                cls.dom = w.dom()["results"]
            except unittest.SkipTest as e:
                cls.dom = str(e)

    def test_api(self):
        leaks = [c for c in CANARIES if c in self.raw]
        pins = self.api["tags_view"]["pins"]
        priv = [p for p in pins if p["private"]]
        shown = [p for p in pins if p["preview_state"] == "shown"]
        print("K2 API: %d canaries served of %d; %d private rows (gist %s, preview %s); %d public previews shown"
              % (len(leaks), len(CANARIES), len(priv), [p["gist"] for p in priv], [p["preview"] for p in priv], len(shown)))
        self.assertEqual(leaks, [])
        self.assertEqual(len(priv), 2)
        self.assertTrue(all(p["gist"] is None and p["preview"] is None for p in priv))
        self.assertGreaterEqual(len(shown), 1)          # the positive half: the preview path does work

    def test_page(self):
        if isinstance(self.dom, str):
            raise unittest.SkipTest(self.dom)
        bad, seen = [], 0
        for vn, m in self.dom.items():
            blobs = [m["html"], m["panel"]]
            if m.get("compose"):
                blobs += [m["compose"]["html"], m["compose"]["msg"] or ""]
            for c in CANARIES:
                if any(c in b for b in blobs):
                    bad.append("%s: %s drawn" % (vn, c))
            if "[private, 9,100 tokens]" not in m["panel"] or "[private, 5,000 tokens]" not in m["panel"]:
                bad.append("%s: a private row does not read [private, N tokens]" % vn)
            if "the opening question about the river" in m["panel"] and "from the transcript" in m["panel"].lower():
                seen += 1
            else:
                bad.append("%s: the public gist or the public preview is not shown (the check would be empty)" % vn)
            bad += ["%s: %s" % (vn, e) for e in m["errors"]]
        print("K2 page: %d problems over %d views; public gist + preview shown in %d" % (len(bad), len(self.dom), seen))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
