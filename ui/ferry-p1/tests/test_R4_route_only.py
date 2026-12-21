"""R4 -- the route field never carries anything but host:port; nothing else from the settings is ever served.

The fixture settings plant canaries everywhere a secret could sit: userinfo, path, query and fragment of
ANTHROPIC_BASE_URL, an API key and an auth token in env, and a top-level key. Every /api response (and every
other endpoint) is scanned: 0 canaries, and route.base_url is exactly host:port.
CONTROL R4: base_url reported as the raw ANTHROPIC_BASE_URL (path, query and userinfo included).
"""
import json
import re
import unittest

import fixture as F
import reach

CANARY = "r4canary"


def settings(path, port):
    with open(path, "w") as f:
        json.dump({"apiKeyHelper": "/bin/echo %s-helper" % CANARY,
                   "permissions": {"allow": ["Bash(%s-perm)" % CANARY]},
                   "env": {"ANTHROPIC_BASE_URL": "http://user-%s:pw-%s@127.0.0.1:%d/v1/%s-path?key=%s-q#%s-frag"
                                                 % (CANARY, CANARY, port, CANARY, CANARY, CANARY),
                           "ANTHROPIC_API_KEY": "sk-ant-api03-%s-key" % CANARY,
                           "ANTHROPIC_AUTH_TOKEN": "%s-token" % CANARY}}, f)


class R4RouteOnly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = reach.run(settings, scan=F.endpoints)

    def test_base_url_is_host_port(self):
        rt = self.r["meta"]["sources"]["health"]["route"]
        print("R4 route: %s" % json.dumps(rt))
        self.assertEqual(rt["base_url"], "127.0.0.1:%d" % self.r["port"])
        self.assertRegex(rt["base_url"], r"^[A-Za-z0-9.\-]+:\d+$|^\[[0-9a-fA-F:]+\]:\d+$")
        self.assertEqual(set(rt), {"source", "state", "configured", "base_url", "routes_through_this_port"})
        self.assertIs(rt["routes_through_this_port"], True)

    def test_no_canary_anywhere(self):
        hits = [p for p, (code, body) in self.r["scan"].items() if CANARY.encode() in body]
        print("R4 canary: %d of %d endpoint responses carry it" % (len(hits), len(self.r["scan"])))
        self.assertGreater(len(self.r["scan"]), 10)
        self.assertEqual(hits, [])
        self.assertNotIn(CANARY, json.dumps(self.r["status"]) + (self.r["route_line"] or ""))


if __name__ == "__main__":
    unittest.main()
