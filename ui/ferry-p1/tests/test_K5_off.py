"""K5 -- Tags off: a calm "Tags are off for this mind", how they are enabled, and no numbers drawn.

SYNTHETIC: three stand-in Ferries. (a) /tags/view state "off" (enabled false) with zeros in its quota: the
page says tags are off, names ferry.tags.enabled, and draws no number at all (no fake zeros); (b) an older
Ferry whose /health tags block is off: the same calm state; (c) /tags/view state "unreadable": could not
look, no quota drawn. COULD-NOT-RUN without Chrome.
CONTROL K5: the tab ignores the off state and draws the quota (zeros) anyway.
"""
import re
import unittest

import fixture as F
import keptfix as K


def off_view(x):
    v = K.view([], quota={"pinned_est": 0, "priority_est": 0}, state="off", enabled=False)
    return {"view": v, "health": None}


def off_health(x):
    return {"view": None, "health": K.health({"state": "off:disabled", "enabled": False, "pinned_est": 0})}


def unreadable(x):
    return {"view": K.view([], state="unreadable"), "health": None}


class K5Off(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = {}
        for name, make in (("off", off_view), ("off-health", off_health), ("unreadable", unreadable)):
            with F.Tmp() as d, K.World(d, make) as w:
                cls.res[name] = w.dom()["results"]

    def test_page(self):
        bad = []
        for sc in ("off", "off-health"):
            for vn, m in self.res[sc].items():
                p = m["panel"]
                if m["state"] != "off" or "Tags are off for this mind" not in p:
                    bad.append("%s %s: state %s" % (sc, vn, m["state"]))
                if "ferry.tags.enabled" not in p:
                    bad.append("%s %s: does not say how tags are enabled" % (sc, vn))
                if m["quota"] is not None or re.search(r"\d", p):
                    bad.append("%s %s: numbers drawn (state %s): %r" % (sc, vn, m["state"], p[-200:]))
                bad += ["%s %s: %s" % (sc, vn, e) for e in m["errors"]]
        for vn, m in self.res["unreadable"].items():
            if m["state"] != "unreadable" or "Could not look" not in m["panel"] or m["quota"] is not None:
                bad.append("unreadable %s: state %s" % (vn, m["state"]))
        print("K5: %d problems over %d views (off, off via /health, unreadable)" % (len(bad), sum(len(v) for v in self.res.values())))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
