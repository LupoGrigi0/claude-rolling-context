"""K1 -- The Pinned tab's totals are the sum of the rows, and the hold draws them on the declared scale.

SYNTHETIC: a stand-in Ferry serves /tags/view (five pins, two kept longer). API: the quota passes through, with
the target and the trigger from /health. Page (headless Chrome, phone 384x694 and desktop 1440x900): the
"Always" total equals the sum of the rows; the hold's scale is max(pin budget, pinned + priority), so the held
blocks (which add up to pinned + priority) fill at least 40% of the column; no off-scale markers, and the target
and trigger are ONE quiet line under it ("Ferry curates at 800k tokens, down to 600k tokens."); the
headline names the ONE shared pin budget; the pins-wall warning fires only when it can (budgets >= target) and
the pins reach the target; the composer writes `python3 <clone>/proxy/ferry_tag.py unpin ... && ... yeet ...` for
Yeet now on a pinned row. COULD-NOT-RUN without Chrome.
CONTROL K1: the band's total keeps only the largest row (a summing bug).
"""
import re
import unittest

import fixture as F
import keptfix as K


def wall(x):
    t = x["transcript"]
    ks = K.keys_by_seq(t, K.load_pagekey(K.REPO).page_keys)
    L = K.lines(t)
    return {"view": K.view([K.pin(ks[L["user0"]], 3, 400000, role="user"), K.pin(ks[L["text3"]], 16, 250000)],
                           quota={"pin_budget": 700000, "priority_budget": 100000})}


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
        want = sum(p["tokens_est"] for p in v["pins"])
        q = api["tags_view"]["quota"]
        print("K1 API: view %s via %s, pinned_est %s (rows sum %d), target %s, trigger %s" % (api["view"], api["via"], q["pinned_est"], want, q["target"], q["trigger"]))
        self.assertEqual(api["view"], "ok")
        self.assertEqual(q["pinned_est"], want)
        self.assertEqual((q["target"], q["trigger"]), (F.TARGET, F.TRIGGER))
        self.assertEqual(len(api["tags_view"]["pins"]), len(v["pins"]))

    def test_page_total_and_hold(self):
        v, _, _ = self.res["standard"]
        d = self.dom("standard")
        P = sum(p["tokens_est"] for p in v["pins"])
        R = sum(p["tokens_est"] for p in v["priority"])
        PB = v["quota"]["pin_budget"]
        want_max = max(PB, P + R)                     # the column IS the larger of the pin budget and what is held
        bad = []
        for vn, m in d.items():
            tot = m["totals"].get("pin", "")
            if "≈%dk tokens (est.)" % round(P / 1000) not in tot:
                bad.append("%s: Always total %r, want ≈%dk tokens (est.)" % (vn, tot, round(P / 1000)))
            h = m["hold"] or {}
            if abs((h.get("scaleMax") or 0) - want_max) > 1:
                bad.append("%s: hold scale %s, want %s" % (vn, h.get("scaleMax"), want_max))
            s = sum(b["tokens"] for b in h.get("blocks") or ())
            if abs(s - (P + R)) > 1:
                bad.append("%s: blocks add to %s, want %s" % (vn, s, P + R))
            if h.get("offscale"):
                bad.append("%s: off-scale markers drawn: %r" % (vn, h.get("offscale")))
            if (m.get("curates") or "") != "Ferry curates at 800k tokens, down to 600k tokens.":
                bad.append("%s: target/trigger line %r" % (vn, m.get("curates")))
            fill = sum(b["h"] for b in h.get("blocks") or ())
            if m["heroH"] and fill < 0.4 * m["heroH"]:
                bad.append("%s: the held blocks fill %d of the column's %d px (want >= 40%%)" % (vn, fill, m["heroH"]))
            if "pin budget" not in (h.get("marks") or []):
                bad.append("%s: pin budget line missing (%s)" % (vn, h.get("marks")))
            if not re.search(r"One budget: every pin, public or private, counts against the same pin budget", m["panel"]):
                bad.append("%s: the one shared budget is not stated" % vn)
            if "data-wall" in m["html"]:
                bad.append("%s: wall warning at %d of %d" % (vn, P + R, F.TARGET))
            if "pins-wall witness: cannot fire at current budgets" not in m["panel"]:
                bad.append("%s: the witness does not say it cannot fire" % vn)
            if m["scrollW"] > m["W"]:
                bad.append("%s: sideways scroll %d > %d" % (vn, m["scrollW"], m["W"]))
            if m["nSmall"]:
                bad.append("%s: %d targets under 44 px %s" % (vn, m["nSmall"], m["small"]))
            bad += ["%s: %s" % (vn, e) for e in m["errors"]]
        c = (d["desktop"].get("actions") or {}).get("public", {}).get("yeet-now") or {}
        if not re.match(r"^python3 /\S+/proxy/ferry_tag\.py unpin --ord \d+(-\d+)?( --proposed-by [a-z0-9._-]+)? --via chat && python3 /\S+/proxy/ferry_tag\.py yeet --ord \d+(-\d+)?( --proposed-by [a-z0-9._-]+)? --via chat$", c.get("cmd") or ""):
            bad.append("composer command %r" % c.get("cmd"))
        print("K1 page: %d problems over %d views (Always ≈%dk, scale %.0f, blocks = pinned + priority)" % (len(bad), len(d), round(P / 1000), want_max))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])

    def test_page_wall(self):
        d = self.dom("wall")
        flags = {vn: "data-wall" in m["html"] for vn, m in d.items()}
        print("K1 wall: pins 650,000 against target %d with budgets 800,000: warning shown %s" % (F.TARGET, flags))
        self.assertTrue(all(flags.values()))


if __name__ == "__main__":
    unittest.main()
