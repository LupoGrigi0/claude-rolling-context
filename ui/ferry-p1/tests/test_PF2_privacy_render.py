"""PF2 (D2-02b, D2-21 render, D2-24, canary on a private pin) -- The rendered Pinned tab under withhold leaks
nothing, and presentation mode hides even the private count.

SYNTHETIC, headless Chrome, phone + desktop:
  (a) withhold, declared, safe_paths []: every sentinel (gists, keys, pointers, pinned times, a receipt's `by`,
      set names, the Ferry-private canary) is absent from the page's markup and text AND from every composed
      message and command (all five actions on a private row, Read this together); no "ord N" anywhere; every
      row is a private row; every private pin carries the provider line; the mind's own label reads
      "<Name> calls this: <label>"; the sets read "a set, N members, some private".
  (b) a corrupt preferences.json: the banner "... privacy setting couldn't be read, so everything is shown as
      private", and (a)'s sentinel check holds.
  (c) Explain on (presentation mode): no "[private", no private count, the footer note "Presentation mode: the
      private count is hidden."
COULD-NOT-RUN without Chrome.
CONTROL PF2: the declared mode is ignored (served as show).  PF2-present: presentation mode ignored.
"""
import re
import unittest

import fixture as F
import keptfix as K
from test_PF1_privacy_api import sentinels

CANARIES = (K.CANARY_KEPTGIST, K.CANARY_OBSGIST, F.CANARY_PRIVATE, F.CANARY_PRIVGIST)


class PF2PrivacyRender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = {}
        for name, prefs in (("withhold", K.WITHHOLD), ("corrupt", "{ not json")):
            with F.Tmp() as d, K.World(d, K.standard, prefs=prefs) as w:
                try:
                    cls.res[name] = (w.stubcfg["view"], w.dom("kept", "explain")["results"])
                except unittest.SkipTest as e:
                    cls.res[name] = (w.stubcfg["view"], str(e))

    def blobs(self, m):
        out = [m["html"], m["panel"], m.get("html2") or "", m.get("together") or "", m.get("undo") or ""]
        for a in (m.get("actions") or {}).values():
            for v in a.values():
                if isinstance(v, dict):
                    out += [v.get("msg") or "", v.get("cmd") or "", v.get("box") or ""]
        return out

    def check(self, name):
        view, dom = self.res[name]
        if isinstance(dom, str):
            raise unittest.SkipTest(dom)
        sn = sentinels(view) + list(CANARIES)
        bad = []
        n_rows = len(view["pins"]) + len(view["priority"])
        for vn, m in dom.items():
            bl = self.blobs(m)
            leaks = [s for s in sn if any(s in b for b in bl)]
            if leaks:
                bad.append("%s: %d of %d sentinels drawn: %s" % (vn, len(leaks), len(sn), leaks[:4]))
            if any(re.search(r"\bord \d", b) or "--ord" in b for b in bl):
                bad.append("%s: an ord is drawn" % vn)
            rows = m["states"]
            if len(rows) != n_rows or not all(r["priv"] for r in rows):
                bad.append("%s: %d rows, %d private, want %d of %d" % (vn, len(rows), sum(r["priv"] for r in rows), n_rows, n_rows))
            pins = [r for r in rows if r["rid"].startswith("priv:pin")]
            if sum(1 for r in pins if r["sent"] and "word for word on every full request" in r["sent"]) != len(pins):
                bad.append("%s: provider line on %d of %d private pins" % (vn, sum(1 for r in pins if r["sent"]), len(pins)))
            if not any(r["name"] == "Crossing calls this: letter draft" for r in rows):
                bad.append("%s: the mind's label not shown as '<Name> calls this: <label>'" % vn)
            if "a set, 3 members, some private" not in m["panel"] and "a set, 3 members, some private" not in m["html"]:
                bad.append("%s: sets not anonymous" % vn)
            pr = m.get("present")
            if pr:
                if "[private" in pr["html"] or re.search(r"\d+ things? only", pr["panel"]):
                    bad.append("%s presentation: a private count or size is shown" % vn)
                if "Presentation mode: the private count is hidden." not in pr["panel"]:
                    bad.append("%s presentation: the footer note is missing" % vn)
            bad += ["%s: %s" % (vn, e) for e in m["errors"]]
        print("PF2 %s: %d problems over %d views; %d sentinels checked in markup, text and every composed message"
              % (name, len(bad), len(dom), len(sn)))
        for b in bad:
            print("  " + b)
        return bad

    def test_withhold(self):
        self.assertEqual(self.check("withhold"), [])

    def test_corrupt(self):
        bad = self.check("corrupt")
        dom = self.res["corrupt"][1]
        for vn, m in dom.items():
            if "privacy setting couldn't be read, so everything is shown as private" not in m["panel"]:
                bad.append("%s: no fail-closed banner" % vn)
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
