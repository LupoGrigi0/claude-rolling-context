"""PF8 -- Plain words: the Pinned and Filters tabs never show an internal ticket id.

SYNTHETIC (the K1/PF5 world), headless Chrome, phone 384x694 + desktop 1440x900: the rendered Pinned panel (text
and markup, plus the desktop action box after every action) and the rendered Filters panel (text and markup) hold
0 matches of /\\b(T\\d+[a-z]?|D2-\\d+|ask #\\d+|v2 #\\d+)\\b/ -- "T23b", "ask #2", "v2 #36", "D2-12" and the like belong
in the spec, not on the page. COULD-NOT-RUN without Chrome.
CONTROL PF8: the Filters caveat line carries "(T23b open)" again.
"""
import re
import unittest

import fixture as F
import keptfix as K

CODE = re.compile(r"\b(T\d+[a-z]?|D2-\d+|ask #\d+|v2 #\d+)\b")


class PF8PlainWords(unittest.TestCase):
    def test_page(self):
        with F.Tmp() as d, K.World(d, K.standard, metrics_extra=K.filter_metrics) as w:
            doms = {"pinned": w.dom("kept")["results"], "filters": w.dom("filters")["results"]}
        bad, n = [], 0
        for tab, dom in doms.items():
            for vn, m in dom.items():
                for part in ("panel", "html", "html2"):
                    s = m.get(part) or ""
                    n += 1
                    hits = sorted(set(x.group(0) for x in CODE.finditer(s)))
                    if hits:
                        bad.append("%s %s %s: %s" % (tab, vn, part, hits[:6]))
                bad += ["%s %s: %s" % (tab, vn, e) for e in m["errors"]]
        print("PF8: ticket ids on the page: %d of %d rendered texts carry one" % (len(bad), n))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
