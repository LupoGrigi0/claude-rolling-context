"""PF6 (D2-06) -- The page never acts: no route writes, and the only process server.py starts is the READ
`ferry_tag.py ls --json`.

Static, over the product's own source (no server, no browser):
  - server.py starts exactly ONE process (one `subprocess.run(`), in ferry_ls_json, and its argv ends with the
    literal `["ls", "--json"]`; no op verb (pin, unpin, add, rm, yeet, re-thunk, ka-thunk, set, reset,
    kill-switch) and no `ferry_config.py` appears in any argv; no os.system / Popen / exec*;
  - do_POST answers 405 and there is no do_PUT / do_DELETE;
  - the tabs (kept.js, filters.js, pins-core.js) make no POST/PUT/DELETE fetch.
CONTROL PF6: a server.py that also runs `ferry_tag.py pin` (a copy with one more subprocess call).
"""
import os
import re
import unittest

import fixture as F
import controls

OPS = ("pin", "unpin", "add", "rm", "yeet", "re-thunk", "ka-thunk", "set", "reset", "kill-switch")


class PF6NeverActs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        src = controls.pf6_server_source()
        with open(src, encoding="utf-8") as f:
            cls.s = f.read()

    def test_one_read_process(self):
        s = self.s
        runs = [m.start() for m in re.finditer(r"subprocess\.(run|Popen|call|check_output|check_call)\(", s)]
        other = re.findall(r"\bos\.(system|popen|exec\w*|spawn\w*)\(", s)
        fn = s[s.index("def ferry_ls_json"):s.index("def tags_source")]
        argvs = re.findall(r"argv = (\[.*\])", fn)
        ops = [o for o in OPS for a in argvs if re.search(r'"%s"' % re.escape(o), a)]
        print("PF6 server.py: %d process starts (%d inside ferry_ls_json), other exec calls %d, argv %s, op verbs in it %s, ferry_config.py %d"
              % (len(runs), sum(1 for i in runs if s.index("def ferry_ls_json") < i < s.index("def tags_source")), len(other), argvs, ops, s.count("ferry_config.py")))
        self.assertEqual(len(runs), 1)
        self.assertTrue(s.index("def ferry_ls_json") < runs[0] < s.index("def tags_source"))
        self.assertEqual(other, [])
        self.assertTrue(argvs and argvs[0].endswith('["ls", "--json"]'))
        self.assertEqual(ops, [])
        self.assertEqual(s.count("ferry_config.py"), 0)

    def test_routes_read_only(self):
        s = self.s
        print("PF6 routes: do_POST 405 %s, do_PUT %s, do_DELETE %s" % ('"read-only"}, 405)' in s, "def do_PUT" in s, "def do_DELETE" in s))
        self.assertIn('"read-only"}, 405)', s)
        self.assertNotIn("def do_PUT", s)
        self.assertNotIn("def do_DELETE", s)

    def test_tabs_never_write(self):
        bad = []
        for rel in ("tabs/kept.js", "tabs/filters.js", "tabs/pins-core.js"):
            with open(os.path.join(F.UI, rel), encoding="utf-8") as f:
                t = f.read()
            if re.search(r"method\s*:\s*['\"](POST|PUT|DELETE|PATCH)", t, re.I) or "XMLHttpRequest" in t or "sendBeacon" in t:
                bad.append(rel)
        print("PF6 tabs: a writing request in %d of 3 files %s" % (len(bad), bad))
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
