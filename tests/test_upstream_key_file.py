#!/usr/bin/env python3
"""ferry.upstream_key_file: the proxy holds a mind's OWN upstream key (OpenRouter).

Lupo's requirement (via Cairn, 2026-12-09), the gate for moving OpenRouter minds
to v2: each mind's key lives in a file under ~/.secrets; Ferry reads it and sends
it upstream itself, so the key never reaches the mind's context, settings.json
or env. Named-but-unusable must REFUSE, never fall through to no key / the
caller's key.
"""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _isolate import home_env  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({ctx})" if ctx else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-ukf-"))
home = root / "home"
(home / ".secrets").mkdir(parents=True)
(home / ".claude").mkdir()
env = {k: v for k, v in os.environ.items()
       if not k.startswith(("ROLLING_CONTEXT_", "FERRY_", "ANTHROPIC_")) and k != "CLAUDE_CONFIG_DIR"}
env.update(home_env(home), CLAUDE_CONFIG_DIR=str(home / ".claude"))


def prefs(block):
    (home / "preferences.json").write_text(json.dumps({"ferry": {"port": 15799, **block}}))


def conf_env():
    r = subprocess.run([sys.executable, str(REPO / "hooks" / "ferry_config.py"), "env"],
                       env=env, capture_output=True, text=True)
    out = {}
    for line in r.stdout.splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            out[k.replace("export ", "").strip()] = v.strip().strip("'\"")
    return out


key = home / ".secrets" / "openrouter-key.txt"
key.write_text("sk-or-test-KEY-123\n")
key.chmod(0o600)

# --- key file FORMAT (Forge, 2026-12-10: Den's files are `Forge=sk-or-v1-...`) ---
import importlib.util as _u  # noqa: E402
sys.path.insert(0, str(REPO / "proxy"))
_sp = _u.spec_from_file_location("ferry_srv_kf", REPO / "proxy" / "server.py")
os.environ.setdefault("ROLLING_CONTEXT_LOG", os.devnull)
_old_home = os.environ.get("HOME"); os.environ["HOME"] = str(home)
_srv = _u.module_from_spec(_sp); _sp.loader.exec_module(_srv)
os.environ["HOME"] = _old_home or ""
kf = _srv._key_from_file_text
check("NAME=key file -> only the key is sent", kf("Forge=sk-or-v1-abcdef0123\n") == "sk-or-v1-abcdef0123")
check("bare key -> unchanged", kf("sk-or-v1-abcdef0123\n") == "sk-or-v1-abcdef0123")
check("base64-padded bare key (ends '==') -> unchanged", kf("QUJDREVGR0hJSktM==") == "QUJDREVGR0hJSktM==")

# --- config ---------------------------------------------------------------
prefs({"upstream": "https://openrouter.ai/api", "upstream_key_file": "~/.secrets/openrouter-key.txt"})
e = conf_env()
check("a good key file: env carries its ABSOLUTE path, no error",
      e.get("FERRY_UPSTREAM_KEY_FILE") == os.path.normpath(str(key)) and not e.get("FERRY_CONFIG_ERROR"), e)
check("...and the key VALUE appears nowhere in the config output",
      "sk-or-test-KEY-123" not in json.dumps(e))

for label, val, setup in (("empty", "~/.secrets/empty.txt", lambda: (home / ".secrets" / "empty.txt").write_text("\n")),
                          ("missing", "~/.secrets/nope.txt", lambda: None),
                          ("relative", ".secrets/openrouter-key.txt", lambda: None)):
    setup()
    prefs({"upstream": "https://openrouter.ai/api", "upstream_key_file": val})
    e = conf_env()
    check(f"{label} key file -> a config error (refuse, never fall through)",
          bool(e.get("FERRY_CONFIG_ERROR")), e.get("FERRY_CONFIG_ERROR"))

prefs({"upstream": "https://openrouter.ai/api"})
check("control: no key file named -> no error, no env var",
      not conf_env().get("FERRY_UPSTREAM_KEY_FILE") and not conf_env().get("FERRY_CONFIG_ERROR"))

(home / ".secrets" / "named-empty.txt").write_text("Forge=\n")
prefs({"upstream": "https://openrouter.ai/api", "upstream_key_file": "~/.secrets/named-empty.txt"})
check("NAME= with no key -> config error (empty)", bool(conf_env().get("FERRY_CONFIG_ERROR")))

# --- the proxy --------------------------------------------------------------
seen = []


class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _a(self):
        seen.append((self.headers.get("Authorization"), self.headers.get("x-api-key")))
        n = int(self.headers.get("content-length") or 0)
        if n:
            self.rfile.read(n)
        body = b'{"data":[]}'
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _a

    def log_message(self, *a):
        pass


up = ThreadingHTTPServer(("127.0.0.1", 0), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()
pport = 0
import socket  # noqa: E402
for p in range(15700, 15800):
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", p)); pport = p; break
    except OSError:
        continue
    finally:
        s.close()

penv = dict(env, ROLLING_CONTEXT_PORT=str(pport), ROLLING_CONTEXT_UPSTREAM=f"http://127.0.0.1:{up.server_port}",
            ROLLING_CONTEXT_CURATION="ferry", FERRY_DATA=str(root / "data"),
            ROLLING_CONTEXT_LOG=str(root / "debug.log"))

# a named-but-empty key file: the proxy must REFUSE to start
(home / ".secrets" / "empty.txt").write_text("")
bad = subprocess.run([sys.executable, "server.py"], cwd=str(REPO / "proxy"),
                     env=dict(penv, FERRY_UPSTREAM_KEY_FILE=str(home / ".secrets" / "empty.txt")),
                     capture_output=True, text=True, timeout=30)
check("proxy with an EMPTY named key file refuses to start (exit != 0)", bad.returncode != 0, bad.returncode)

# a good key file: the proxy terminates credentials with THAT key
proc = subprocess.Popen([sys.executable, "server.py"], cwd=str(REPO / "proxy"),
                        env=dict(penv, FERRY_UPSTREAM_KEY_FILE=str(key)),
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    for _ in range(60):
        try:
            c = http.client.HTTPConnection("127.0.0.1", pport, timeout=2); c.request("GET", "/health")
            c.getresponse().read(); c.close(); break
        except OSError:
            time.sleep(0.25)
    c = http.client.HTTPConnection("127.0.0.1", pport, timeout=10)
    c.request("GET", "/v1/models", headers={"x-api-key": "the-MINDS-dummy", "Authorization": "Bearer the-MINDS-dummy"})
    c.getresponse().read(); c.close()
    auth, xkey = seen[-1] if seen else (None, None)
    check("upstream receives Ferry's key from the FILE, overriding the mind's dummy",
          auth == "Bearer sk-or-test-KEY-123" and xkey == "sk-or-test-KEY-123", (auth, xkey))
    # A rotating token's refresher can leave the file empty for a moment: Ferry
    # must NEVER fall back to the caller's credentials (2026-12-13).
    n_before = len(seen)
    key.write_text("")
    c = http.client.HTTPConnection("127.0.0.1", pport, timeout=10)
    c.request("GET", "/v1/models", headers={"x-api-key": "the-MINDS-dummy"})
    r = c.getresponse(); rb = r.read(); c.close()
    check("key file emptied at runtime: request refused with 502, upstream NOT contacted",
          r.status == 502 and len(seen) == n_before, (r.status, len(seen) - n_before))
    check("...the mind's dummy key never reached upstream",
          all(x != "the-MINDS-dummy" for pair in seen for x in pair if x))
    c = http.client.HTTPConnection("127.0.0.1", pport, timeout=10)
    c.request("GET", "/health"); h = json.loads(c.getresponse().read()); c.close()
    check("...and /health carries a key-file alarm", (h.get("alarm") or {}).get("kind") == "key-file", h.get("alarm"))
    key.write_text("sk-or-test-KEY-456\n")
    c = http.client.HTTPConnection("127.0.0.1", pport, timeout=10)
    c.request("GET", "/v1/models", headers={"x-api-key": "the-MINDS-dummy"})
    c.getresponse().read(); c.close()
    check("a refreshed key is picked up on the very next request (rotation works)",
          seen and seen[-1][1] == "sk-or-test-KEY-456", seen[-1] if seen else None)
finally:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
    up.shutdown()

# --- Forge's blocker: a key-file mind must never be "withdrawn" to a dead direct route
prefs({"upstream": "https://openrouter.ai/api", "upstream_key_file": "~/.secrets/openrouter-key.txt",
       "data_dir": str(root / "wd-data")})
S = home / ".claude" / "settings.json"
S.write_text(json.dumps({"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:15799",
                                 "ROLLING_CONTEXT_WROTE_BASE_URL": "http://127.0.0.1:15799"}}))
w = subprocess.run([sys.executable, str(REPO / "hooks" / "ferry_config.py"), "withdraw"],
                   env=env, capture_output=True, text=True)
sj = json.loads(S.read_text())["env"]
check("key-file mind: withdraw does NOT point it at OpenRouter with its dummy key",
      sj.get("ANTHROPIC_BASE_URL") == "http://127.0.0.1:15799", sj)
check("...and SAYS DEAF, not 'direct'", "DEAF" in w.stdout and "direct" not in w.stdout.split("CANNOT go direct")[0],
      w.stdout)
st = root / "wd-data" / "status.json"
check("...and raises the alarm in status.json", st.exists() and "DEAF" in json.loads(st.read_text())["alarm"],
      st.read_text() if st.exists() else "absent")
prefs({"upstream": "https://openrouter.ai/api"})
S.write_text(json.dumps({"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:15799",
                                 "ROLLING_CONTEXT_WROTE_BASE_URL": "http://127.0.0.1:15799"}}))
subprocess.run([sys.executable, str(REPO / "hooks" / "ferry_config.py"), "withdraw"], env=env, capture_output=True)
check("control: a mind WITHOUT a key file still withdraws to its declared upstream",
      json.loads(S.read_text())["env"].get("ANTHROPIC_BASE_URL") == "https://openrouter.ai/api")

if os.name == "nt":
    # The rest drives bash scripts (withdraw via ferry_config is Python, but the
    # emptied-key path is bin/ferry-restart). On Windows a bare `bash` may be WSL's
    # launcher (Lantern, greywolf): those checks are env-bound there, not passed.
    print("SKIP(env): the remaining checks drive bin/ferry-restart (bash); UNMEASURED on Windows")
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)

# --- Forge's re-review: the most likely trigger is the key file EMPTIED after install.
# ferry-restart dies in its config check -- that path must also say DEAF (exit 5).
kd = home / ".secrets" / "drill.txt"
kd.write_text("")
prefs({"upstream": "https://openrouter.ai/api", "upstream_key_file": "~/.secrets/drill.txt",
       "data_dir": str(root / "wd2-data")})
S.write_text(json.dumps({"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:15799",
                                 "ROLLING_CONTEXT_WROTE_BASE_URL": "http://127.0.0.1:15799"}}))
r = subprocess.run(["bash", str(REPO / "bin" / "ferry-restart")], env=env, capture_output=True, text=True, timeout=60)
check("key file emptied after install: ferry-restart exits 5 DEAF (not 1 'withdrawn')",
      r.returncode == 5 and "DEAF" in r.stderr, (r.returncode, r.stderr[-200:]))
check("...with the config reason in the message", "EMPTY" in r.stderr, r.stderr[-200:])
check("...route still on Ferry, never OpenRouter + dummy",
      json.loads(S.read_text())["env"].get("ANTHROPIC_BASE_URL") == "http://127.0.0.1:15799")
st2 = root / "wd2-data" / "status.json"
check("...DEAF alarm in status.json", st2.exists() and "DEAF" in json.loads(st2.read_text())["alarm"])

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
