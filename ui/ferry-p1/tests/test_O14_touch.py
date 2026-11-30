"""O14 -- In a chart, a two-finger pinch zooms the CHART, not the page; outside charts the page scrolls.

Headless Chrome, phone 384x694 with touch emulation, CDP Input.dispatchTouchEvent. For each chart (Tide,
Events, Yeeted strip, Voice, Ferry strip): a two-finger pinch-out inside it must change the chart (a hash of its
drawn geometry and labels) AND leave the page alone (visualViewport.scale == 1, scroll unchanged). Outside
the charts (Now, the page's own text) a one-finger upward drag must scroll the page. COULD-NOT-RUN without Chrome.
CONTROL O14: every touch event swallowed at the window (charts cannot zoom).
"""
import unittest

import fixture as F


class O14Touch(unittest.TestCase):
    def test_touch(self):
        with F.Tmp() as d:
            x = F.build(d)
            s = F.Server(x["data"], x["transcript"], profile=x["profile"], args=["--mind", "Crossing-2d23"])
            try:
                r = F.cdp("touch", s.port)["results"]
            finally:
                s.stop()
        bad = []
        charts = [k for k in r if k != "outside"]
        for tab in charts:
            v = r[tab]
            if not v["chart"]:
                bad.append("%s: no chart found" % tab)
                continue
            if not v["chartChanged"]:
                bad.append("%s: pinch did not change the chart" % tab)
            if v["vvScale"] != 1:
                bad.append("%s: the page zoomed (scale %s)" % (tab, v["vvScale"]))
            if v["pageDy"] or v["pageDx"]:
                bad.append("%s: the page moved (%s, %s)" % (tab, v["pageDx"], v["pageDy"]))
            bad += ["%s: %s" % (tab, e) for e in v["errors"]]
        o = r["outside"]
        if o["pageDy"] <= 0:
            bad.append("outside charts: a one-finger drag did not scroll the page (dy %s, doc height %s)" % (o["pageDy"], o["docH"]))
        print("O14: %d failed of %d checks (%d charts x 3 + 1 outside)" % (len(bad), 3 * len(charts) + 1, len(charts)))
        for b in bad:
            print("  " + b)
        self.assertEqual(len(charts), 5)
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
