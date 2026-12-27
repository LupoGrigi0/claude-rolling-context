"""K3 -- An older Ferry (no /tags/view, and today's `ferry_tag.py ls` has no --json): the /health "tags" numbers,
the "needs a newer Ferry" line, never zeros.

SYNTHETIC: the stand-in Ferry answers /tags/view with 404 and /health with a tags block; the clone is THIS
clone's `proxy/ferry_tag.py ls --json` is an older CLI's (a fake clone): it prints text. API: view
"unavailable", the reason line (both sources named), the summary numbers passed through. Page: the reason line and those numbers
(pinned 51,234; 3 pinned pages), and no number drawn as 0. Second scenario: Ferry not answering at all ->
view "could-not-look" and the page says so with no numbers. COULD-NOT-RUN without Chrome (the API half runs).
CONTROL K3: the fallback returns an empty "ok" view (zeros) instead of the /health summary.
"""
import re
import socket
import unittest

import fixture as F
import keptfix as K

TAGS = {"state": "on", "pinned_est": 51234, "pin_budget": 150000, "priority_est": 7700, "priority_budget": 100000,
        "target": F.TARGET, "set_by": "ferry.tags in preferences.json", "pins": 3, "private": 1,
        "sets": {"core-identity": {"members": 3}}, "kinds": {"keepalive": 12}, "switch_path": "/etc/ferry/x"}


class K3Fallback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with F.Tmp() as d, K.World(d, lambda x: {"view": None, "health": K.health(TAGS)}, repo=K.fake_clone(d, None)) as w:
            cls.api, cls.raw = w.api()
            try:
                cls.dom = w.dom()["results"]
            except unittest.SkipTest as e:
                cls.dom = str(e)
        # a port held bound and NOT listening: it refuses, and no other process on this machine can take it meanwhile
        dead = socket.socket()
        dead.bind(("127.0.0.1", 0))
        try:
            # an older CLI too (no ls --json to read the store without Ferry): nothing can be looked at
            with F.Tmp() as d, K.World(d, lambda x: {}, ferry=False, repo=K.fake_clone(d, None),
                                       extra_args=["--ferry-port", str(dead.getsockname()[1])]) as w:
                cls.down, _ = w.api()
                try:
                    cls.dom_down = w.dom()["results"]
                except unittest.SkipTest as e:
                    cls.dom_down = str(e)
        finally:
            dead.close()

    def test_api(self):
        a = self.api
        h = a.get("health_tags") or {}
        print("K3 API: view %s; reason %r; health_tags pinned_est %s pins %s; Ferry down -> %s (%s)"
              % (a["view"], a.get("reason"), h.get("pinned_est"), h.get("pins"), self.down["view"], self.down.get("reason")))
        self.assertEqual(a["view"], "unavailable")
        self.assertIn("needs a newer Ferry", a.get("reason") or "")
        self.assertIn("no `ls --json` yet", a.get("reason") or "")
        self.assertEqual(((a.get("source") or {}).get("ls") or {}).get("state"), "unsupported")
        self.assertEqual(h.get("pinned_est"), 51234)
        self.assertEqual(h.get("pins"), 3)
        self.assertNotIn("/etc/ferry", self.raw)            # no paths from /health reach the page
        self.assertEqual(self.down["view"], "could-not-look")

    def test_page(self):
        if isinstance(self.dom, str):
            raise unittest.SkipTest(self.dom)
        bad = []
        for vn, m in self.dom.items():
            if m["state"] != "unavailable":
                bad.append("%s: state %s" % (vn, m["state"]))
            if "needs a newer Ferry" not in m["panel"]:
                bad.append("%s: no 'needs a newer Ferry' line" % vn)
            if "≈51k tokens (est.)" not in m["panel"]:
                bad.append("%s: pinned 51,234 not shown as ≈51k tokens (est.)" % vn)
            if not re.search(r"Pinned groups\s*3\b", m["panel"]):
                bad.append("%s: pinned groups count not shown: %r" % (vn, m["panel"][-300:]))
            if re.search(r"≈0\b|\b0 tokens\b", m["panel"]):
                bad.append("%s: a zero is drawn" % vn)
            bad += ["%s: %s" % (vn, e) for e in m["errors"]]
        for vn, m in ({} if isinstance(self.dom_down, str) else self.dom_down).items():
            if m["state"] != "could-not-look" or "Could not look" not in m["panel"] or m["hold"]:
                bad.append("%s (Ferry down): state %s, hold %s: %r" % (vn, m["state"], bool(m["hold"]), m["panel"][-160:]))
        print("K3 page: %d problems over %d views (+ Ferry down)" % (len(bad), len(self.dom)))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
