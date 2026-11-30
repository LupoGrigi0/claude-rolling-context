"""v0.4.1 auth tests (stdlib unittest). Run from anywhere:

    python3 -m unittest discover -s ui/ferry-p1/tests -v

Each test starts its own server.py on 127.0.0.1, ephemeral port, with a temp HOME, a temp ferry-data
directory and a small SYNTHETIC transcript (no real transcript content). Against the v0.4.0 server
every test fails: it has no --token-file and serves /api/* to anyone.
"""
import http.client
import json
import os
import re
import select
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(os.path.dirname(HERE), "server.py")
CANARY_TEXT = "synthetic-fixture-canary-text-7f3a"


def _fixture(path):
    """Three synthetic records: a human prompt, an assistant reply with usage, a second prompt."""
    recs = [
        {"type": "user", "uuid": "u1", "parentUuid": None, "sessionId": "s", "isSidechain": False,
         "timestamp": "2026-11-29T00:00:00.000Z",
         "message": {"role": "user", "content": "hello " + CANARY_TEXT}},
        {"type": "assistant", "uuid": "a1", "parentUuid": "u1", "sessionId": "s", "isSidechain": False,
         "timestamp": "2026-11-29T00:00:05.000Z", "requestId": "req_1",
         "message": {"role": "assistant", "model": "claude-test", "id": "msg_1",
                     "content": [{"type": "text", "text": "reply " + CANARY_TEXT}],
                     "usage": {"input_tokens": 10, "cache_creation_input_tokens": 100,
                               "cache_read_input_tokens": 1000, "output_tokens": 5}}},
        {"type": "user", "uuid": "u2", "parentUuid": "a1", "sessionId": "s", "isSidechain": False,
         "timestamp": "2026-11-29T00:00:10.000Z",
         "message": {"role": "user", "content": "again " + CANARY_TEXT}},
    ]
    with open(path, "w") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")


class Server:
    def __init__(self, extra=()):
        self.tmp = tempfile.mkdtemp(prefix="obs-auth-test-")
        self.home = os.path.join(self.tmp, "home")
        self.data = os.path.join(self.home, "ferry-data")
        os.makedirs(self.data, mode=0o700)
        self.transcript = os.path.join(self.tmp, "t.jsonl")
        _fixture(self.transcript)
        self.token_file = os.path.join(self.home, "tokdir", "ui-token")
        env = dict(os.environ, HOME=self.home)
        for k in list(env):
            if k.startswith("FERRY_UI_"):
                del env[k]
        self.p = subprocess.Popen(
            [sys.executable, SERVER, "--bind", "127.0.0.1", "--port", "0", "--data-dir", self.data,
             "--transcript", self.transcript, "--require-token", "--token-file", self.token_file, "--profile", "",
             "--quiet", *extra],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, text=True)
        ready, _, _ = select.select([self.p.stdout], [], [], 15)
        if not ready:
            self.stop()
            raise RuntimeError("server printed no URL within 15 s")
        line = self.p.stdout.readline().strip()
        m = re.match(r"^http://127\.0\.0\.1:(\d+)/\?t=([A-Za-z0-9_-]+)$", line)
        if not m:
            err = self.p.stderr.read() if self.p.poll() is not None else ""
            self.stop()
            raise RuntimeError("unexpected first stdout line %r %s" % (line, err[-500:]))
        self.port, self.token = int(m.group(1)), m.group(2)

    def req(self, path, headers=None, method="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            c.request(method, path, headers=headers or {})
            r = c.getresponse()
            return r.status, dict((k.lower(), v) for k, v in r.getheaders()), r.read()
        finally:
            c.close()

    def stop(self):
        if self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(5)
            except subprocess.TimeoutExpired:
                self.p.kill()
        for s in (self.p.stdout, self.p.stderr):
            try:
                s.close()
            except Exception:
                pass
        shutil.rmtree(self.tmp, ignore_errors=True)


class AuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Server()

    @classmethod
    def tearDownClass(cls):
        cls.s.stop()

    def bearer(self):
        return {"Authorization": "Bearer " + self.s.token}

    def a_seq(self):
        st, _, body = self.s.req("/api/v1/events", self.bearer())
        self.assertEqual(st, 200)
        evs = json.loads(body).get("events") or []
        seqs = [e["seq"] for e in evs if not e.get("private") and not e.get("synthetic") and e.get("seq") is not None]
        self.assertTrue(seqs, "the synthetic fixture produced no events")
        return seqs[0]

    def test_event_without_token_is_401_without_content(self):
        st, _, body = self.s.req("/api/v1/event/1")
        self.assertEqual(st, 401)
        self.assertEqual(json.loads(body), {"error": "auth required"})
        self.assertNotIn(CANARY_TEXT.encode(), body)

    def test_every_api_endpoint_needs_the_token(self):
        for p in ("/api/v1/meta", "/api/v1/series", "/api/v1/witness", "/api/v1/events",
                  "/api/v1/window", "/api/v1/archive", "/api/v1/voice", "/api/v1/nope"):
            st, _, body = self.s.req(p)
            self.assertEqual(st, 401, p)
            self.assertEqual(json.loads(body), {"error": "auth required"}, p)
        st, _, _ = self.s.req("/api/v1/meta", method="POST")
        self.assertEqual(st, 401)

    def test_wrong_token_is_401(self):
        for h in ({"Authorization": "Bearer wrong-" + self.s.token},
                  {"X-Observatory-Token": self.s.token[:-1]},
                  {"Cookie": "obs_token_%d=%s" % (self.s.port, "x" * 43)}):
            st, _, body = self.s.req("/api/v1/event/%d" % self.a_seq(), h)
            self.assertEqual(st, 401, h.keys())
            self.assertNotIn(CANARY_TEXT.encode(), body)

    def test_header_token_is_200(self):
        seq = self.a_seq()
        st, _, body = self.s.req("/api/v1/event/%d" % seq, self.bearer())
        self.assertEqual(st, 200)
        self.assertIn(CANARY_TEXT.encode(), body)   # content IS served to the token holder
        st, _, _ = self.s.req("/api/v1/event/%d" % seq, {"X-Observatory-Token": self.s.token})
        self.assertEqual(st, 200)

    def test_query_token_sets_httponly_cookie_and_redirects(self):
        st, h, _ = self.s.req("/?t=" + self.s.token)
        self.assertEqual(st, 302)
        self.assertEqual(h.get("location"), "/")
        ck = h.get("set-cookie", "")
        self.assertIn("obs_token_%d=" % self.s.port, ck)
        self.assertIn("HttpOnly", ck)
        self.assertIn("SameSite=Strict", ck)
        cookie = ck.split(";", 1)[0]
        st, _, body = self.s.req("/api/v1/event/%d" % self.a_seq(), {"Cookie": "other=1; " + cookie})
        self.assertEqual(st, 200)
        # a wrong ?t= redirects too, but sets no cookie
        st, h, _ = self.s.req("/?t=nope")
        self.assertEqual(st, 302)
        self.assertNotIn("set-cookie", h)

    def test_token_file_modes(self):
        st = os.stat(self.s.token_file)
        self.assertEqual(stat.S_IMODE(st.st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(self.s.token_file)).st_mode), 0o700)
        with open(self.s.token_file) as f:
            self.assertEqual(f.read().strip(), self.s.token)

    def test_token_never_in_a_response(self):
        tok = self.s.token.encode()
        paths = ["/", "/index.html", "/common.js", "/tabs/now.js", "/healthz", "/api/v1/meta",
                 "/api/v1/series", "/api/v1/witness", "/api/v1/events", "/api/v1/window",
                 "/api/v1/archive", "/api/v1/voice", "/api/v1/event/%d" % self.a_seq(), "/api/v1/event/999999"]
        for p in paths:
            for hdr in ({}, self.bearer()):
                st, h, body = self.s.req(p, hdr)
                self.assertNotIn(tok, body, p)
                self.assertFalse(any(self.s.token in v for v in h.values()), p)
        st, _, body = self.s.req("/api/v1/meta", self.bearer())
        self.assertEqual(st, 200)
        self.assertNotIn(tok, body)

    def test_static_index_loads_without_token(self):
        st, h, body = self.s.req("/")
        self.assertEqual(st, 200)
        self.assertIn(b"Context Observatory", body)
        for p in ("/common.js", "/tabs/now.js", "/tabs/now.css"):
            st, _, _ = self.s.req(p)
            self.assertEqual(st, 200, p)
        st, _, body = self.s.req("/common.js")
        self.assertIn(b"Not authorised", body)   # the page has a 401 state, not a broken page

    def test_neutral_defaults(self):
        st, _, body = self.s.req("/api/v1/meta", self.bearer())
        m = json.loads(body)
        idn = m["identity"]
        self.assertIsNone(idn["human"])   # v0.5: unset = null; the page says "collaborator", never "the human"
        self.assertEqual(idn["web_mark"], "")
        self.assertEqual(idn["human_match"], "")
        self.assertEqual(m["sources"]["health"]["state"], "not_configured")   # no prefs, no flag: not 5626


class TokenFileTests(unittest.TestCase):
    def test_token_reused_across_restart_and_new_token_replaces_it(self):
        a = Server()
        try:
            tf, tok1 = a.token_file, a.token
            home = a.home
            a.p.terminate(); a.p.wait(5)
            env = dict(os.environ, HOME=home)

            def start(*extra):
                p = subprocess.Popen([sys.executable, SERVER, "--bind", "127.0.0.1", "--port", "0",
                                      "--data-dir", a.data, "--require-token", "--token-file", tf, "--profile", "",
                                      "--quiet", *extra], stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, env=env, text=True)
                line = p.stdout.readline().strip()
                p.terminate(); p.wait(5); p.stdout.close()
                return line.rsplit("?t=", 1)[1]
            self.assertEqual(start(), tok1)
            tok3 = start("--new-token")
            self.assertNotEqual(tok3, tok1)
            self.assertEqual(stat.S_IMODE(os.stat(tf).st_mode), 0o600)
            # a token file others can read is not reused
            os.chmod(tf, 0o644)
            self.assertNotEqual(start(), tok3)
            self.assertEqual(stat.S_IMODE(os.stat(tf).st_mode), 0o600)
        finally:
            a.stop()


if __name__ == "__main__":
    unittest.main()
