"""K4 (D2-12) -- A discard is never called "yeeted", and every discard row says each ring is still answered by
the whole mind.

SYNTHETIC: two discard rules (keepalive-check, doorbell) and one minimal rule in Ferry's /health. Page (Filters,
phone and desktop): one "Dropped at the door" row per discard rule, each carrying the whole-mind line, N of N; the
word "yeet" nowhere in those rows; no "saved" and no "saving" anywhere on the tab (the headline may say "instead of the full window": a size,
not a saving; whether it paid off is stated as not measured).
COULD-NOT-RUN without Chrome.
CONTROL K4: the discard rows say "yeeted at the door" instead of the whole-mind line.
"""
import re
import unittest

import fixture as F
import keptfix as K


class K4Wording(unittest.TestCase):
    def test_page(self):
        with F.Tmp() as d, K.World(d, K.standard, metrics_extra=K.filter_metrics) as w:
            n = sum(1 for r in K.RULES_TAGS["rule_detail"].values() if r["policy"] == "discard")
            dom = w.dom("filters")["results"]
        bad = []
        for vn, m in dom.items():
            if len(m["door"]) != n:
                bad.append("%s: %d door rows, want %d" % (vn, len(m["door"]), n))
            if m["wholeMind"] != n:
                bad.append("%s: whole-mind line on %d of %d discard rows" % (vn, m["wholeMind"], n))
            for r in m["door"]:
                if re.search(r"yeet", r, re.I):
                    bad.append("%s: 'yeet' in a discard row: %r" % (vn, r[:120]))
            # "instead of the full window" is allowed since 2026-12-26 (a size, said plainly); a saving is not
            if re.search(r"\bsaved\b|\bsavings?\b", m["panel"], re.I):
                bad.append("%s: a saving claimed ('saved' / 'saving') on Filters" % vn)
            bad += ["%s: %s" % (vn, e) for e in m["errors"]]
        print("K4: %d problems over %d views; whole-mind line on %s of %d discard rows" % (len(bad), len(dom), [m["wholeMind"] for m in dom.values()], n))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
