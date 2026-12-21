"""R3 -- the mind's settings cannot be read -> grey "Could not look": never red, never green.

Three shapes: the file is absent, the path is a directory (unreadable as a file), the file is not JSON. Each with
nothing answering on the Ferry port. The route is null (could not tell), and the API never errors.
CONTROL R3: an unreadable settings file is read as "not routed" (null becomes false: a guess shown as a fact).
"""
import os
import unittest

import reach


class R3CouldNotLook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = {"absent": reach.run(None),
                 "directory": reach.run(lambda p, port: os.makedirs(p)),
                 "invalid": reach.run('{"env": {"ANTHROPIC_BASE_URL": ')}

    def test_could_not_look(self):
        want_state = {"absent": "absent", "directory": "unreadable", "invalid": "invalid"}
        for k, r in self.r.items():
            print("R3 %s: %s" % (k, reach.light(r)))
            h, st = r["meta"]["sources"]["health"], r["status"]
            self.assertEqual(h["route"]["state"], want_state[k], k)
            self.assertIsNone(h["route"]["routes_through_this_port"], k)
            self.assertIsNone(h["route"]["base_url"], k)
            self.assertNotIn(st["level"], ("down", "ok"), k)
            self.assertEqual(st["level"], "unknown", k)
            self.assertEqual(st["title"], "Could not look", k)
            self.assertEqual(st["sentence"], "Nothing answered on port %d; could not tell whether this mind "
                                             "routes through it." % r["port"], k)
            self.assertIn("could not read", r["route_line"], k)


if __name__ == "__main__":
    unittest.main()
