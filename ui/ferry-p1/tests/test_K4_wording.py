"""K4 -- What Ferry removed by rule reads "discarded: N× <kind> — <why>", never "yeet".

SYNTHETIC: two discarded kinds in Ferry's view. Page (phone, desktop): one row per kind in that wording, and
the word "yeet" nowhere in the Kept tab (a rule's discard is not the mind's or the human's yeet: it is
Ferry's, by a rule the mind set). COULD-NOT-RUN without Chrome.
CONTROL K4: the removed rows say "yeeted: N×" instead of "discarded: N×".
"""
import re
import unittest

import fixture as F
import keptfix as K


class K4Wording(unittest.TestCase):
    def test_page(self):
        with F.Tmp() as d, K.World(d, K.standard) as w:
            kinds = len(w.stubcfg["view"]["removed"])
            dom = w.dom()["results"]
        bad = []
        for vn, m in dom.items():
            rows = m["removed"]
            if len(rows) != kinds:
                bad.append("%s: %d removed rows, want %d" % (vn, len(rows), kinds))
            for r in rows:
                if not re.match(r"^discarded: \d[\d,]*× \S+ — \S", r):
                    bad.append("%s: row reads %r" % (vn, r.splitlines()[0]))
            if re.search(r"yeet", m["panel"], re.I) or re.search(r"yeet", m["removedSection"] or "", re.I):
                bad.append("%s: 'yeet' in the Kept tab" % vn)
            bad += ["%s: %s" % (vn, e) for e in m["errors"]]
        print("K4: %d problems over %d views, %d kinds each" % (len(bad), len(dom), kinds))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
