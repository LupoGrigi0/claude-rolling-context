"""K1 -- The Kept tab's pinned total is the sum of the pins, and the quota bar shows it against Ferry's target.

SYNTHETIC: a stand-in Ferry serves /tags/view (five pins, two kept with priority). API: the quota passes
through. Page (headless Chrome, phone 384x694 and desktop 1440x900): the "Pinned" total equals the sum of the
rows; the quota bar's pinned width and the target line sit where the numbers put them on one scale; a pin set
that fills the target raises the wall warning; the composer writes a ferry_tag.py command; no sideways
scroll, no target under 44 px, no console error. COULD-NOT-RUN without Chrome.
CONTROL K1: the pinned list's total keeps only the largest row (a summing bug).
"""
import re
import unittest

import fixture as F
import keptfix as K


def wall(x):
    t = x["transcript"]
    ks = K.keys_by_seq(t, K.load_pagekey(K.REPO).page_keys)
    L = K.lines(t)
    return {"view": K.view([K.pin(ks[L["user0"]], 3, 400000, role="user"), K.pin(ks[L["text3"]], 16, 250000)]),
            "health": None}


class K1Quota(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = {}
        for name, make in (("standard", K.standard), ("wall", wall)):
            with F.Tmp() as d, K.World(d, make) as w:
                api, _ = w.api()
                try:
                    dom = w.dom()["results"]
                except unittest.SkipTest as e:
                    dom = str(e)
                cls.res[name] = (w.stubcfg["view"], api, dom)

    def dom(self, name):
        d = self.res[name][2]
        if isinstance(d, str):
            raise unittest.SkipTest(d)
        return d

    def test_api_quota(self):
        v, api, _ = self.res["standard"]
        want = sum(p["est_tokens"] for p in v["pins"])
        q = api["tags_view"]["quota"]
        print("K1 API: view %s, pinned_est %s (rows sum %d), target %s" % (api["view"], q["pinned_est"], want, q["target"]))
        self.assertEqual(api["view"], "ok")
        self.assertEqual(q["pinned_est"], want)
        self.assertEqual(q["target"], F.TARGET)
        self.assertEqual(len(api["tags_view"]["pins"]), len(v["pins"]))

    def test_page_total_and_bar(self):
        v, _, _ = self.res["standard"]
        d = self.dom("standard")
        want = sum(p["est_tokens"] for p in v["pins"])
        bad = []
        for vn, m in d.items():
            tot = m["totals"].get("pin", "")
            if "≈" + format(want, ",") not in tot:
                bad.append("%s: pinned total %r, want ≈%s" % (vn, tot, format(want, ",")))
            q = m["quota"] or {}
            if q.get("pinned") != str(want) or q.get("target") != str(F.TARGET):
                bad.append("%s: quota data %r" % (vn, q))
            mx = float(q.get("max") or 0)
            if not mx or abs((q.get("pinnedPct") or -1) - 100 * want / mx) > 0.01:
                bad.append("%s: pinned bar %s%%, want %.3f%%" % (vn, q.get("pinnedPct"), 100 * want / mx if mx else -1))
            if not mx or abs((q.get("targetPct") or -1) - 100 * F.TARGET / mx) > 0.01:
                bad.append("%s: target line %s%%, want %.3f%%" % (vn, q.get("targetPct"), 100 * F.TARGET / mx if mx else -1))
            if q.get("wall"):
                bad.append("%s: wall warning at %d of %d" % (vn, want, F.TARGET))
            if m["scrollW"] > m["W"]:
                bad.append("%s: sideways scroll %d > %d" % (vn, m["scrollW"], m["W"]))
            if m["nSmall"]:
                bad.append("%s: %d targets under 44 px %s" % (vn, m["nSmall"], m["small"]))
            bad += ["%s: %s" % (vn, e) for e in m["errors"]]
        c = d["desktop"].get("compose") or {}
        if not re.match(r"^ferry_tag\.py unpin --ord \d+( --proposed-by [a-z0-9._-]+)? --via chat$", c.get("cmd") or ""):
            bad.append("composer command %r" % c.get("cmd"))
        print("K1 page: %d problems over %d views (pinned total ≈%s, bar and target on one scale)" % (len(bad), len(d), format(want, ",")))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])

    def test_page_wall(self):
        d = self.dom("wall")
        flags = {vn: (m["quota"] or {}).get("wall") for vn, m in d.items()}
        print("K1 wall: pins 650,000 against target %d: warning shown %s" % (F.TARGET, flags))
        self.assertTrue(all(flags.values()))


if __name__ == "__main__":
    unittest.main()
