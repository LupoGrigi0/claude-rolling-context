#!/usr/bin/env python3
"""Ferry tags, stage 0: /health gains a "tags" object; an invalid block never kills a proxy.

Design v1 §9 (config: the ferry block, ONE resolver, FERRY_TAGS_JSON), §8 (alarm
`tags config invalid: <field>`), §11 stage 0 (the /health scaffold); card T29
(scaffold only) and T31's proxy half: "a tags misconfiguration never leaves a
dead port". The stage changes NO forwarded byte -- this file never sends a
/v1/messages request; it reads config transport, /health, status.json and
metrics.csv, which is where the stage-0 scaffold lives.

Four states, each a real `python3 proxy/server.py` process (a dead port is a
property of a PROCESS, not of an imported module):
    no block            -> tags.state absent     (switch_path = documented default)
    enabled: false      -> off
    enabled: true       -> scaffold, with the configured switch_path
    invalid block       -> config-error, /health 200, alarm row, process alive
Controls (the repo convention: each must FAIL if the feature were absent or
wrong): a planted server.py that exits on an invalid block leaves NO listener
(the feature's "/health 200" assertion fails); a planted ferry_config.py
without the tags FIELDS entry puts no FERRY_TAGS_JSON in `env` output.
"""
import atexit
import csv
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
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


root = Path(tempfile.mkdtemp(prefix="ferry-tags-health-"))

def _keep_or_remove_root():
    """The temp root goes at exit; it is KEPT, path printed, only when a check failed
    (stage-0 review finding 10: every run left its mkdtemp root behind)."""
    if globals().get("failed", 1):      # a crash before the counters exist keeps the dir too
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


atexit.register(_keep_or_remove_root)

home = root / "home"
(home / ".claude").mkdir(parents=True)
BASE_ENV = {k: v for k, v in os.environ.items()
            if not k.startswith(("ROLLING_CONTEXT_", "FERRY_", "ANTHROPIC_")) and k != "CLAUDE_CONFIG_DIR"}
BASE_ENV.update(home_env(home), CLAUDE_CONFIG_DIR=str(home / ".claude"))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def wait_port(port, proc, timeout=20):
    """True once the port answers; False if it never does or the process dies."""
    end = time.time() + timeout
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", port), 0.3).close()
            return True
        except OSError:
            if proc.poll() is not None:
                return False
            time.sleep(0.15)
    return False


def get_health(port):
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", "/health")
        r = c.getresponse()
        body = json.loads(r.read())
        c.close()
        return r.status, body
    except Exception as e:
        return None, {"_error": repr(e)}


# --- 1. the transport: hooks/ferry_config.py env ---------------------------------
def conf_env(block, hooks_dir=REPO / "hooks"):
    """Write ~/preferences.json with `block` as the ferry.tags value (absent when
    None) and return ferry_config.py env's exports as a dict."""
    ferry = {"port": 15799}
    if block is not None:
        ferry["tags"] = block
    (home / "preferences.json").write_text(json.dumps({"ferry": ferry}))
    r = subprocess.run([sys.executable, str(hooks_dir / "ferry_config.py"), "env"],
                       env=BASE_ENV, capture_output=True, text=True)
    out = {}
    for line in r.stdout.splitlines():
        if line.startswith("export ") and "=" in line:
            k, _, v = line[len("export "):].partition("=")
            out[k] = v.strip().strip("'\"") if not v.startswith("'") else _unq(v)
    return out


def _unq(v):
    import shlex
    return shlex.split(v)[0] if v else ""


e = conf_env(None)
check("env: no tags block -> FERRY_TAGS_JSON exported empty, FERRY_CONFIG_ERROR empty",
      e.get("FERRY_TAGS_JSON") == "" and e.get("FERRY_CONFIG_ERROR") == "", e)
# An absolute path on THIS OS: "/tmp/..." is (correctly) not absolute on Windows,
# so a literal POSIX path made this "valid" block invalid there.
blk = {"enabled": False, "kill_switch": os.path.join(tempfile.gettempdir(), "ferry-tags-off"),
       "raw_size_alarm_chars": 1500000}
e = conf_env(blk)
check("env: the sub-block crosses as ONE JSON string that parses back equal",
      json.loads(e.get("FERRY_TAGS_JSON") or "null") == blk, e.get("FERRY_TAGS_JSON"))
e = conf_env("yes")
check("env: a tags block that is not an object still crosses (as JSON) and is NOT a config error "
      "-- the hook starts the proxy, the proxy alarms",
      e.get("FERRY_TAGS_JSON") == '"yes"' and e.get("FERRY_CONFIG_ERROR") == "", e)

# the validator itself (ONE resolver: hooks/ferry_config.py, design §9 / Crossing §14.3)
sys.path.insert(0, str(REPO / "hooks"))
import ferry_config as fc  # noqa: E402
bad = {
    '{"enabled": tru': "tags",
    '"yes"': "tags",
    '{"enabled": "yes"}': "tags.enabled",
    '{"raw_size_alarm_chars": 0}': "tags.raw_size_alarm_chars",
    '{"raw_size_alarm_chars": "2000000"}': "tags.raw_size_alarm_chars",
    '{"raw_size_alarm_chars": true}': "tags.raw_size_alarm_chars",
    '{"kill_switch": "relative/flag"}': "tags.kill_switch",
    '{"kill_switch": ""}': "tags.kill_switch",
}
got = {raw: (fc.tags_error(raw) or (None,))[0] for raw in bad}
check("tags_error names the offending field for each of 8 bad blocks", got == bad, got)
check("tags_error accepts a valid block, an empty block and no block",
      fc.tags_error("") is None and fc.tags_error("{}") is None
      and fc.tags_error(json.dumps(blk)) is None)
_dd = os.path.join(tempfile.gettempdir(), "ferry-health-dd")
check("the default kill-switch path is absolute and INSIDE the data dir (per mind, nothing machine-wide)",
      os.path.isabs(fc.default_kill_switch(_dd))
      and fc.default_kill_switch(_dd) == os.path.join(_dd, "tags-kill-switch")
      and not fc.default_kill_switch(_dd).startswith(("/etc", "/var", "C:\\ProgramData")), fc.default_kill_switch(_dd))
os.environ["FERRY_DATA"] = _dd
_late = fc.default_kill_switch()
os.environ.pop("FERRY_DATA")
check("default_kill_switch() with no argument follows FERRY_DATA at CALL time (set after import)",
      _late == os.path.join(_dd, "tags-kill-switch"), _late)


# --- 2. the proxy: four states, each a real process -------------------------------
procs = []


def start_proxy(name, tags_json, proxy_dir=REPO / "proxy"):
    """-> (port, Popen, data_dir). tags_json None = FERRY_TAGS_JSON unset."""
    data = root / name / "ferry-data"
    data.mkdir(parents=True)
    port = free_port()
    env = dict(BASE_ENV, FERRY_DATA=str(data), ROLLING_CONTEXT_CURATION="ferry",
               ROLLING_CONTEXT_PORT=str(port), ROLLING_CONTEXT_UPSTREAM="http://127.0.0.1:9",
               ROLLING_CONTEXT_TRIGGER="800000", ROLLING_CONTEXT_TARGET="600000",
               ROLLING_CONTEXT_LOG=str(root / name / "debug.log"),
               ROLLING_CONTEXT_HOME=str(root / name / "rch"))
    if tags_json is not None:
        env["FERRY_TAGS_JSON"] = tags_json
    log = open(root / name / "proxy.log", "w")
    p = subprocess.Popen([sys.executable, "server.py"], cwd=str(proxy_dir), env=env,
                         stdout=log, stderr=subprocess.STDOUT)
    procs.append(p)
    return port, p, data


def rows(data):
    p = data / "metrics.csv"
    return list(csv.DictReader(open(p, encoding="utf-8"))) if p.exists() else []


def status(data):
    p = data / "status.json"
    return json.load(open(p)) if p.exists() else None


try:
    # absent
    port, p, data = start_proxy("absent", None)
    up = wait_port(port, p)
    code, h = get_health(port)
    t = h.get("tags") or {}
    check("no block: /health 200 with a tags object", up and code == 200 and isinstance(h.get("tags"), dict), h)
    check("no block: tags.state == absent", t.get("state") == "absent", t)
    check("no block: switch_path is the documented default (what this proxy WOULD check)",
          t.get("switch_path") == str(data / "tags-kill-switch"), t)
    check("no block: raw_size_alarm_chars is None (OFF until T41 measures the limit)",
          t.get("raw_size_alarm_chars") is None, t)
    check("no block: no alarm", h.get("alarm") is None, h.get("alarm"))
    ps = [r for r in rows(data) if r["event"] == "proxy_start"]
    check("no block: the proxy_start row's note carries tags=absent (design §9)",
          ps and "tags=absent" in ps[-1]["note"], ps and ps[-1]["note"])

    # off
    port, p, data = start_proxy("off", json.dumps({"enabled": False}))
    up = wait_port(port, p)
    code, h = get_health(port)
    t = h.get("tags") or {}
    check("enabled:false: /health 200, tags.state == off, no alarm",
          up and code == 200 and t.get("state") == "off" and h.get("alarm") is None, (code, t, h.get("alarm")))
    check("enabled:false: tags.enabled is false", t.get("enabled") is False, t)

    # scaffold
    sw = str(root / "fleet" / "tags-kill-switch")
    port, p, data = start_proxy("scaffold", json.dumps(
        {"enabled": True, "kill_switch": sw, "raw_size_alarm_chars": 1500000}))
    up = wait_port(port, p)
    code, h = get_health(port)
    t = h.get("tags") or {}
    # Stage 0 read "scaffold" here (block present, no module yet); stage 1 ships
    # proxy/ferry_tags.py, so a valid, enabled block constructs it and the live
    # state is "on" (the module's health merged into the scaffold's view).
    check("enabled:true: /health 200, tags.state == on (the stage-1 module constructed; stage 0 read scaffold)",
          up and code == 200 and t.get("state") == "on", (code, t))
    check("enabled:true: switch_path is the CONFIGURED kill_switch (this mind's own, reported)",
          t.get("switch_path") == sw, t)
    check("enabled:true: raw_size_alarm_chars is the configured 1,500,000",
          t.get("raw_size_alarm_chars") == 1500000, t)
    check("enabled:true: no alarm (a valid block is not a fault)", h.get("alarm") is None, h.get("alarm"))
    check("enabled:true: nothing but master's files under $FERRY_DATA (no tags.json*, no spool, no receipts)",
          not [f for f in os.listdir(data) if f.startswith("tags.")], os.listdir(data))
    ps = [r for r in rows(data) if r["event"] == "proxy_start"]
    check("enabled:true: proxy_start note carries tags=on (stage 1; stage 0 wrote tags=scaffold)",
          ps and "tags=on" in ps[-1]["note"], ps and ps[-1]["note"])

    # invalid JSON
    port, p, data = start_proxy("badjson", '{"enabled": tru')
    up = wait_port(port, p)
    code, h = get_health(port)
    t = h.get("tags") or {}
    check("invalid JSON: the proxy is UP -- /health 200 (never a dead port, T31)",
          up and code == 200 and p.poll() is None, (up, code, p.poll()))
    check("invalid JSON: tags.state == config-error with a reason naming the block",
          t.get("state") == "config-error" and "tags" in (t.get("reason") or ""), t)
    check("invalid JSON: tags.enabled is false (tags OFF on error)", t.get("enabled") is False, t)
    check("invalid JSON: switch_path still says which file an operator would touch",
          t.get("switch_path") == str(data / "tags-kill-switch"), t)
    al = h.get("alarm") or {}
    check("invalid JSON: /health.alarm 'tags config invalid: tags'",
          al.get("alarm") == "tags config invalid: tags", al)
    st = status(data)
    check("invalid JSON: status.json ok:false with the same alarm",
          st and st.get("ok") is False and str(st.get("alarm", "")).startswith("tags config invalid"), st)
    arows = [r for r in rows(data) if r["event"] == "alarm"]
    check("invalid JSON: an 'alarm' row in metrics.csv naming the alarm",
          arows and "tags config invalid: tags" in arows[-1]["note"], arows and arows[-1]["note"])
    check("invalid JSON: the alarm row names the operator step (design §8: fix the block, restart)",
          arows and "restart" in arows[-1]["note"], arows and arows[-1]["note"])
    ps = [r for r in rows(data) if r["event"] == "proxy_start"]
    check("invalid JSON: proxy_start note carries tags=config-error",
          ps and "tags=config-error" in ps[-1]["note"], ps and ps[-1]["note"])

    # invalid FIELD (valid JSON): the alarm names the field
    port, p, data = start_proxy("badfield", json.dumps({"enabled": True, "raw_size_alarm_chars": -5}))
    up = wait_port(port, p)
    code, h = get_health(port)
    t = h.get("tags") or {}
    al = h.get("alarm") or {}
    check("bad field: /health 200, state config-error, alarm names the field",
          up and code == 200 and t.get("state") == "config-error"
          and al.get("alarm") == "tags config invalid: tags.raw_size_alarm_chars", (code, t, al))
    check("bad field: enabled:true in an INVALID block does not make it scaffold (tags off on error)",
          t.get("enabled") is False, t)
    check("bad field: the limit reported is the default (None, OFF), not the rejected -5",
          t.get("raw_size_alarm_chars") is None, t)

    # --- 3. controls ---------------------------------------------------------------
    # (a) a planted server.py that EXITS on an invalid block: the "/health 200"
    # assertion above must FAIL against it, or that assertion proves nothing.
    plant = root / "plant_exit"
    for d in ("proxy", "hooks", "core"):
        shutil.copytree(REPO / d, plant / d)
    src_path = plant / "proxy" / "server.py"
    src = src_path.read_text(encoding="utf-8")
    needle = '_raise_alarm(f"tags config invalid: {_tags_err[0]}"'
    check("control setup: the alarm call to plant over exists exactly once in server.py",
          src.count(needle) == 1, src.count(needle))
    i = src.index(needle)
    j = src.index("\n", src.index('step="fix the ferry block', i))   # the call spans two lines
    planted = src[:i] + "sys.exit(3)  # PLANTED: refuse to start" + src[j:]
    src_path.write_text(planted, encoding="utf-8")
    port, p, data = start_proxy("plant_exit_run", '{"enabled": tru', proxy_dir=plant / "proxy")
    up = wait_port(port, p, timeout=15)
    code, h = get_health(port)
    try:
        rc = p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        rc = None
    check("control: a planted exit-on-invalid-block leaves NO listener and a non-zero exit "
          "(the feature's '/health 200' check would FAIL -- so it measures something)",
          not up and code is None and rc not in (None, 0), (up, code, rc))

    # --- 4. the validator itself unusable (stage-0 review finding 3) --------------
    # hooks/ferry_config.py with a syntax error beside this proxy. With NO block
    # there is nothing to validate: state absent, the default switch path, NO
    # alarm (before the fix: config-error + "tags config invalid" for the life of
    # the process over a block that did not exist). With a block present the
    # validator's absence IS a config error, and the proxy still stays up.
    plant3 = root / "plant_broken_validator"
    for d in ("proxy", "hooks", "core"):
        shutil.copytree(REPO / d, plant3 / d)
    (plant3 / "hooks" / "ferry_config.py").write_text("def tags_view(raw:\n    pass\n", encoding="utf-8")
    port, p, data = start_proxy("broken_validator_no_block", None, proxy_dir=plant3 / "proxy")
    up = wait_port(port, p)
    code, h = get_health(port)
    t = h.get("tags") or {}
    check("broken validator, NO block: /health 200, tags.state absent (nothing to validate)",
          up and code == 200 and t.get("state") == "absent", (up, code, t))
    # (the proxy's own mirror of the default path, used only on this path, is
    # measured here against the data dir: it cannot drift unseen)
    check("broken validator, NO block: switch_path is the documented default (the proxy's mirror == <data dir>/tags-kill-switch), reason None",
          t.get("switch_path") == str(data / "tags-kill-switch") and t.get("reason") is None, t)
    check("broken validator, NO block: NO alarm, no alarm row, status.json not ok:false",
          h.get("alarm") is None and not [r for r in rows(data) if r["event"] == "alarm"]
          and (status(data) or {}).get("ok") is not False, (h.get("alarm"), status(data)))
    port, p, data = start_proxy("broken_validator_with_block", '{"enabled": false}', proxy_dir=plant3 / "proxy")
    up = wait_port(port, p)
    code, h = get_health(port)
    t = h.get("tags") or {}
    check("broken validator, block PRESENT: still up (200), state config-error, alarm 'tags config invalid: tags'",
          up and code == 200 and t.get("state") == "config-error"
          and (h.get("alarm") or {}).get("alarm") == "tags config invalid: tags", (up, code, t, h.get("alarm")))
    check("broken validator, block PRESENT: the reason names the validator; switch_path still the default",
          "could not validate" in (t.get("reason") or "") and t.get("switch_path") == str(data / "tags-kill-switch"), t)

    # (b) a planted ferry_config.py WITHOUT the tags FIELDS entry: `env` exports no
    # FERRY_TAGS_JSON, so the transport check above would FAIL.
    plant2 = root / "plant_fields"
    shutil.copytree(REPO / "hooks", plant2 / "hooks")
    shutil.copytree(REPO / "proxy", plant2 / "proxy")       # ferry_config imports ../proxy/endpoints
    fc_path = plant2 / "hooks" / "ferry_config.py"
    fsrc = fc_path.read_text(encoding="utf-8")
    line = '    "tags": "FERRY_TAGS_JSON",\n'
    check("control setup: the FIELDS entry to plant out exists exactly once", fsrc.count(line) == 1)
    fc_path.write_text(fsrc.replace(line, ""), encoding="utf-8")
    e = conf_env(blk, hooks_dir=plant2 / "hooks")
    check("control: without the FIELDS entry, env exports no FERRY_TAGS_JSON "
          "(the transport check would FAIL)", "FERRY_TAGS_JSON" not in e and e.get("ROLLING_CONTEXT_PORT") == "15799", e)
finally:
    for p in procs:
        if p.poll() is None:
            p.terminate()
    for p in procs:
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
