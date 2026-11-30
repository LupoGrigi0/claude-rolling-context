"""O13 -- Phone 384x694 and desktop 1440x900: 0 horizontal page scroll, 0 targets under 44 px, 0 console errors.

Headless Chrome on the synthetic fixture, every tab at both sizes. A target = any visible top-bar link or
button, and any visible button, link, summary, select, input or [role=button] in the open tab; each must be at
least 44 x 44 px (its box, padding included). Assertions only, no human judging. COULD-NOT-RUN without Chrome.
CONTROL O13: a 3000 px wide element injected into the page.
"""
import unittest

import fixture as F


class O13Layout(unittest.TestCase):
    def test_layout(self):
        with F.Tmp() as d:
            x = F.build(d)
            s = F.Server(x["data"], x["transcript"], profile=x["profile"], args=["--mind", "Crossing-2d23"])
            try:
                r = F.cdp("layout", s.port)["results"]
            finally:
                s.stop()
        bad = []
        for k, m in r.items():
            if m["scrollW"] > m["W"]:
                bad.append("%s: page scrolls sideways (%d > %d) %s" % (k, m["scrollW"], m["W"], m["wide"]))
            if m["nSmall"]:
                bad.append("%s: %d targets under 44 px: %s" % (k, m["nSmall"], m["small"]))
            bad += ["%s: %s" % (k, e) for e in m["errors"]]
        targets = sum(m["targets"] for m in r.values())
        print("O13: %d failed of %d checks (%d views x 3); %d targets measured"
              % (len(bad), 3 * len(r), len(r), targets))
        for b in bad:
            print("  " + b)
        self.assertEqual(len(r), 12)
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
