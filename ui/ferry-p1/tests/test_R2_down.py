"""R2 -- refused + this mind's requests DO go through the port -> red "Down".

ANTHROPIC_BASE_URL in the mind's settings is the Ferry port on loopback (127.0.0.1 and localhost), and nothing
answers there: this mind's own route is dead, so the page must say Down.
CONTROL R2: the route is never found to go through this port (routes_through_this_port forced false).
"""
import unittest

import reach


def settings(host):
    def mk(path, port):
        import json
        with open(path, "w") as f:
            json.dump({"env": {"ANTHROPIC_BASE_URL": "http://%s:%d" % (host, port)}}, f)
    return mk


class R2Down(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = {h: reach.run(settings(h)) for h in ("127.0.0.1", "localhost")}

    def test_down(self):
        for host, r in self.r.items():
            print("R2 %s: %s" % (host, reach.light(r)))
            h, st = r["meta"]["sources"]["health"], r["status"]
            self.assertEqual(h["state"], "unreachable")
            self.assertIs(h["route"]["routes_through_this_port"], True, host)
            self.assertEqual(h["route"]["base_url"], "%s:%d" % (host, r["port"]))
            self.assertEqual(st["level"], "down", host)
            self.assertEqual(st["sentence"],
                             "Ferry is not answering on port %d, and this mind's requests go through it." % r["port"])
            self.assertIn("through this port", r["route_line"])


if __name__ == "__main__":
    unittest.main()
