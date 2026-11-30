"""Spec 43 D.2 -- the server imports and serves on a Python with no `pwd` and no `os.getuid` (Windows).

Lodestone's first Windows run (a Windows box, 2026-11-30) died at `import pwd`; his fix feba090 (guarded import,
getpass fallback, uid checks only where os.getuid exists) is carried on this branch. Here Windows is SIMULATED
on POSIX in a child process: sys.modules["pwd"] = None (so `import pwd` raises ImportError) and os.getuid
deleted, BEFORE server.py is imported. Then:
  1. it imports; the default --mind falls back to getpass; the other-users count is None ("could not count",
     never 0); the token-dir check passes on mode bits (the profile ACL is the boundary there);
  2. it serves the synthetic fixture: /api/v1/meta and /api/v1/events answer 200, and the stderr note says
     it could not count the other users rather than staying silent.
CONTROL D2 (run_all extra): server.py with a bare `import pwd` -> the import fails, both tests fail.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import urllib.request

import controls
import fixture as F

CHILD = r'''
import importlib.util, json, os, sys
sys.modules["pwd"] = None                      # `import pwd` -> ImportError, as on Windows
if hasattr(os, "getuid"):
    del os.getuid                              # Windows has no os.getuid
src, mode = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location("server", src)
m = importlib.util.module_from_spec(spec)
sys.modules["server"] = m
spec.loader.exec_module(m)
if mode == "probe":
    import getpass
    st = os.stat(os.path.dirname(src))
    print(json.dumps({"pwd_is_none": m.pwd is None, "default_mind": m.default_mind(), "getpass": getpass.getuser(),
                      "other_users": m.other_login_users(), "posix_ok": m._posix_private_ok(st)}))
else:
    m.main(sys.argv[3:])
'''


class D2Windows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = controls.server_source()

    def test_imports_without_pwd_or_getuid(self):
        r = subprocess.run([sys.executable, "-c", CHILD, self.src, "probe"], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, "import failed: " + r.stderr.strip()[-300:])
        o = json.loads(r.stdout.strip().splitlines()[-1])
        print("D2 probe (no pwd, no getuid): imported; mind %s; other users %r; token-dir check %s"
              % ("= getpass" if o["default_mind"] == o["getpass"] else "!= getpass", o["other_users"], o["posix_ok"]))
        self.assertTrue(o["pwd_is_none"])
        self.assertEqual(o["default_mind"], o["getpass"])
        self.assertIsNone(o["other_users"], "could not count must be None, never 0")
        self.assertTrue(o["posix_ok"])

    def test_serves_without_pwd_or_getuid(self):
        with tempfile.TemporaryDirectory(prefix="obs-d2-") as d:
            x = F.build(d)
            env = {k: v for k, v in os.environ.items() if not k.startswith("FERRY_UI_")}
            env["HOME"] = d
            p = subprocess.Popen([sys.executable, "-c", CHILD, self.src, "serve", "--bind", "127.0.0.1", "--port", "0",
                                  "--profile", "", "--data-dir", x["data"], "--transcript", x["transcript"]],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
            try:
                line = p.stdout.readline()
                m = re.search(r":(\d+)/", line or "")
                if not m:
                    p.kill()
                    self.fail("server did not start: " + p.stderr.read().strip()[-300:])
                port = int(m.group(1))
                codes = {}
                for path in ("/api/v1/meta", "/api/v1/events", "/"):
                    try:
                        codes[path] = urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path), timeout=30).status
                    except Exception as e:  # noqa: BLE001
                        codes[path] = repr(e)[:80]
            finally:
                p.terminate()
                try:
                    p.wait(15)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(5)
                err = p.stderr.read()
                p.stdout.close()
                p.stderr.close()
        bad = {k: v for k, v in codes.items() if v != 200}
        note = "no account list to count" in err
        print("D2 serve (no pwd, no getuid): %d of %d endpoints 200; stderr note says could-not-count: %s"
              % (len(codes) - len(bad), len(codes), note))
        self.assertEqual(bad, {})
        self.assertTrue(note, "the access note must say it could not count, not stay silent")


if __name__ == "__main__":
    unittest.main()
