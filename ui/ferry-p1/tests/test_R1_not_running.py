"""R1 -- refused + this mind does NOT route through the port -> grey "Not running", never red "Down".

The reported case (2026-12-21): Ferry not installed, the Observatory pointed at an empty port. Two shapes:
ANTHROPIC_BASE_URL not set in the mind's settings, and set to a different loopback port.
CONTROL R1: ferryStatus back to the old rule (any /health state other than "ok" is red "Down").
"""
import re
import unittest

import fixture as F
import reach


class R1NotRunning(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        other = F.free_port()
        cls.other = other
        cls.r = {"unset": reach.run({"env": {"SOME_OTHER": "1"}}),
                 "other-port": reach.run({"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:%d" % other}})}

    def check(self, r, what):
        print("R1 %s: %s" % (what, reach.light(r)))
        h, st = r["meta"]["sources"]["health"], r["status"]
        self.assertEqual(h["state"], "unreachable")
        self.assertEqual(h["port"], r["port"])
        self.assertIs(h["route"]["routes_through_this_port"], False)
        self.assertEqual(st["level"], "unknown")
        self.assertEqual(st["title"], "Not running")
        self.assertNotRegex(st["sentence"], re.compile(r"\bdown\b|not answering", re.I))
        self.assertIn("port %d" % r["port"], st["sentence"])
        self.assertIn("don't go through it", st["sentence"])

    def test_unset(self):
        r = self.r["unset"]
        self.check(r, "not set")
        self.assertIn("ANTHROPIC_BASE_URL is not set", r["status"]["sentence"])
        self.assertIn("not set", r["route_line"])

    def test_other_port(self):
        r = self.r["other-port"]
        self.check(r, "other port")
        self.assertIn("ANTHROPIC_BASE_URL is 127.0.0.1:%d" % self.other, r["status"]["sentence"])
        self.assertIn("not through this port", r["route_line"])


if __name__ == "__main__":
    unittest.main()
