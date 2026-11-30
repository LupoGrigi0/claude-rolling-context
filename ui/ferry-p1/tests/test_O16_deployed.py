"""O16 -- Deployed equals the repo.

The running server's version (/api/v1/meta server_version) must be HEAD's SERVER_VERSION (its code
cannot be hashed over HTTP, so a server not restarted after a pull is caught by its version). Every file
the server will serve (index.html, the top-level *.js/*.css, tabs/*) must be tracked by git, and the bytes a running server serves for
it must have the same sha256 as that file at HEAD (`git show HEAD:<path>`). Checked against a server we start from this checkout; with OBS_DEPLOYED_URL=http://host:port
also against that deployed server (GET only). An uncommitted edit to a served file is a FAIL, by design: what
runs must be what was reviewed. COULD-NOT-RUN without git.
CONTROL O16: the served common.js differs from the committed one by one byte.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import unittest
import urllib.request

import fixture as F

GIT = shutil.which("git")


def servable():
    out = ["index.html"]
    out += sorted(f for f in os.listdir(F.UI) if os.path.isfile(os.path.join(F.UI, f)) and f.endswith((".js", ".css")))
    out += sorted("tabs/" + f for f in os.listdir(os.path.join(F.UI, "tabs")) if os.path.isfile(os.path.join(F.UI, "tabs", f)))
    return out


def head_bytes(rel):
    top = subprocess.run([GIT, "-C", F.UI, "rev-parse", "--show-toplevel"], capture_output=True, text=True).stdout.strip()
    path = os.path.relpath(os.path.join(F.UI, rel), top)
    r = subprocess.run([GIT, "-C", top, "show", "HEAD:" + path], capture_output=True)
    return r.stdout if r.returncode == 0 else None


def head_server_version():
    src = (head_bytes("server.py") or b"").decode("utf-8", "replace")
    m = re.search(r'^SERVER_VERSION = "([^"]+)"', src, re.M)
    return m.group(1) if m else None


def compare(fetch, label):
    bad, n = [], 0
    # the running server's code cannot be hashed over HTTP; its declared version can be checked
    meta = fetch("/api/v1/meta")
    try:
        ver = json.loads(meta).get("server_version") if meta else None
    except ValueError:
        ver = None
    if ver != head_server_version():
        bad.append("server_version %s, HEAD's server.py says %s (restart the server?)" % (ver, head_server_version()))
    for rel in servable():
        want = head_bytes(rel)
        if want is None:
            bad.append("%s: served but not in HEAD" % rel)
            continue
        got = fetch("/" + rel if rel != "index.html" else "/")
        n += 1
        if got is None or hashlib.sha256(got).hexdigest() != hashlib.sha256(want).hexdigest():
            bad.append("%s: served sha256 differs from HEAD" % rel)
    print("O16 %s: %d problems: %d served files compared with HEAD, plus the server version" % (label, len(bad), n))
    return bad, n


class O16Deployed(unittest.TestCase):
    def setUp(self):
        if not GIT or subprocess.run([GIT, "-C", F.UI, "rev-parse", "HEAD"], capture_output=True).returncode:
            raise unittest.SkipTest("COULD-NOT-RUN: no git checkout")

    def test_own_server(self):
        s = F.Server(None, None)
        try:
            def fetch(p):
                code, body = s.get(p)
                return body if code == 200 else None
            bad, n = compare(fetch, "own server")
        finally:
            s.stop()
        self.assertGreater(n, 10)
        self.assertEqual(bad, [])

    def test_deployed(self):
        url = os.environ.get("OBS_DEPLOYED_URL")
        if not url or F.control():
            return
        def fetch(p):
            try:
                with urllib.request.urlopen(url.rstrip("/") + p, timeout=10) as r:
                    return r.read()
            except Exception:
                return None
        bad, n = compare(fetch, "deployed " + url)
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
