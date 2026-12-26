"""K2 -- A private pin shows no gist, preview, key, ord, pointer or time, anywhere (API, page, composed text).

SYNTHETIC: Ferry's view carries a canary gist on a pin Ferry marks private (CANARY_KEPTGIST, with its pointer
archive#L77) and on a pin Ferry calls public whose transcript line is a diary call, private by the mind's rules
(CANARY_OBSGIST); the joined transcript lines carry CANARY_PRIVATE; a receipt about a private pin carries
ZQXRCPTBY77 in its `by`. None may reach /api/v1/tags, the page's markup (phone, desktop) or any composed message.
Positive half (so the absence means something): a public pin's gist and a public pin's joined preview ARE shown,
and a private row DOES show its size, its state and where it is sent. COULD-NOT-RUN without Chrome (the API runs).
CONTROL K2: the row-privacy check returns "public" for every row (Ferry's flag and the mind's rules ignored).
"""
import re
import unittest

import fixture as F
import keptfix as K

CANARIES = (K.CANARY_KEPTGIST, K.CANARY_OBSGIST, F.CANARY_PRIVATE, F.CANARY_PRIVGIST, "ZQXRCPTBY77", "#L77")
FORBIDDEN = ("key", "ord", "pointer", "pinned_ts", "role", "gist", "tags", "seq", "preview", "state_ts", "state_since", "by")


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
        extra = [(i, k) for i, p in enumerate(priv) for k in FORBIDDEN if k in p]
        shown = [p for p in pins if not p["private"] and p["preview_state"] == "shown"]
        print("K2 API: %d canaries served of %d; %d private rows, forbidden fields on them: %d of %d; %d public previews shown"
              % (len(leaks), len(CANARIES), len(priv), len(extra), len(priv) * len(FORBIDDEN), len(shown)))
        self.assertEqual(leaks, [])
        self.assertEqual(len(priv), 2)
        self.assertEqual(extra, [])
        self.assertTrue(all(p["tokens_est"] and p["sent_to"] for p in priv))
        self.assertGreaterEqual(len(shown), 1)

    def test_page(self):
        if isinstance(self.dom, str):
            raise unittest.SkipTest(self.dom)
        bad, seen = [], 0
        for vn, m in self.dom.items():
            blobs = [m["html"], m["panel"], m.get("html2") or "", m.get("together") or "", m.get("undo") or ""]
            for a in (m.get("actions") or {}).values():
                for v in a.values():
                    if isinstance(v, dict):
                        blobs += [v.get("msg") or "", v.get("cmd") or ""]
            for c in CANARIES:
                if any(c in b for b in blobs):
                    bad.append("%s: %s drawn" % (vn, c))
            if "[private, 9,100 tokens]" not in m["html"] or "[private, 5,000 tokens]" not in m["html"]:
                bad.append("%s: a private row does not read [private, N tokens]" % vn)
            if "the opening question about the river" in m["panel"] and "from the transcript" in m["panel"].lower():
                seen += 1
            else:
                bad.append("%s: the public gist or the public preview is not shown (the check would be empty)" % vn)
            bad += ["%s: %s" % (vn, e) for e in m["errors"]]
        pa = (self.dom["desktop"].get("actions") or {}).get("private") or {}
        msg = (pa.get("yeet-now") or {}).get("msg") or ""
        if "you hold privately (≈9,100 tokens)" not in msg or re.search(r"\bord\b|--ord", msg):
            bad.append("private request: %r" % msg[:300])
        print("K2 page: %d problems over %d views; public gist + preview shown in %d" % (len(bad), len(self.dom), seen))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
