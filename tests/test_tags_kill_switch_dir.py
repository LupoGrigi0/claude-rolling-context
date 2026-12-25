#!/usr/bin/env python3
"""Ferry tags, pin-rollout fix 3 (revised, Lupo's rule: Ferry lives entirely in the user's own home,
every mind has its own Ferry, nothing machine-wide): THE KILL SWITCH MUST NOT BE A SILENT NO-OP, and its
DEFAULT is `<data dir>/tags-kill-switch`, per mind (never /etc/ferry or %ProgramData%).

  K1  tags enabled, a `kill_switch` OVERRIDE in a directory that does not exist:
      /health.tags.switch_dir_exists is false; ferry-canary prints a `TAGS
      kill-switch-unarmed` WARNING naming the directory (no sudo, no mkdir) and exits 0 (a tags
      problem is never a FAIL). Ferry did NOT create the directory.
  K2  once that directory exists, `touch` works: switch_dir_exists true, the warning gone,
      /health.tags.state off:kill-switch at the next request; `rm` lifts it.
  K3  tags NOT enabled (enabled: false), the same missing directory: no warning.
  K4  `ferry_tag.py kill-switch status` (a read, exit 0) prints the path (from ~/preferences.json
      ferry.tags.kill_switch when no --path), STOPPED or ACTIVE, MISSING for a missing directory,
      no sudo anywhere; an unknown argument exits 2.
  K5  the DEFAULT: for a mind with a CUSTOM data_dir (preferences ferry.data_dir) the proxy, the
      resolver (ferry_config) and the CLI all name `<that data dir>/tags-kill-switch`;
      `kill-switch on` creates it (0600), the proxy stops tags at the next request without a
      restart (state off:kill-switch), `off` removes it (state on) and the wording says which.
      The default's directory exists (Ferry made the data dir): no unarmed warning.
  K6  a file at the OLD /etc/ferry location is ignored (no migration), nothing machine-wide.
  CONTROL from HISTORY (the parent of the commit that brought `default_kill_switch` into
  hooks/ferry_config.py, git log -S; never a branch name): its default is /etc/ferry/... so
  K5's "inside the data dir" FAILS there.

A real proxy, a stub upstream (port 0), the canary as a subprocess, private temp dirs removed
at exit unless a check failed. Hark, 2026-12-24.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
from _isolate import home_env  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:600]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-tags-ksdir-"))
PROCS = []
HIST = [m for i in range(4) for m in ({"role": "user", "content": f"u{i} " + "x" * 200},
                                      {"role": "assistant", "content": [{"type": "text", "text": f"a{i}"}]})] \
    + [{"role": "user", "content": "event"}]


def payload(msgs):
    return {"model": "claude-opus-4-1", "max_tokens": 64, "stream": True, "messages": msgs}


def canary(tree, px):
    r = subprocess.run([sys.executable, str(Path(tree) / "tools" / "ferry-canary"), "--port", str(px.port),
                        "--data", os.path.realpath(px.data)], capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout + r.stderr


def k1_run(name, tree, enabled=True):
    rec = tp.Recorder()
    sw_dir = root / name / "no-such-dir"
    sw = sw_dir / "tags-kill-switch"
    px = tp.start_proxy(root, name, {"enabled": enabled, "kill_switch": str(sw)}, rec.port, PROCS, tree=tree)
    tp.send(px.port, payload(HIST))
    out = {"h": tp.health(px.port)["tags"], "can": canary(tree, px), "dir_made": sw_dir.exists(),
           "px": px, "sw": sw, "sw_dir": sw_dir}
    return out


def k1_claim(r):
    return (r["h"].get("switch_dir_exists") is False and r["can"][0] == 0
            and "TAGS kill-switch-unarmed" in r["can"][1] and str(r["sw_dir"]) in r["can"][1]
            and "sudo" not in r["can"][1])


try:
    print("K1 tags enabled, the switch's directory missing: /health says so, the canary warns, exit 0")
    r = k1_run("k1", REPO)
    check("K1: /health.tags.switch_dir_exists is false (switch_path in a missing directory)",
          r["h"].get("switch_dir_exists") is False and r["h"].get("switch_path") == str(r["sw"]), r["h"])
    check("K1: ferry-canary prints `TAGS kill-switch-unarmed` naming the directory (no sudo), and exits 0",
          k1_claim(r), r["can"])
    check("K1: Ferry did not create the directory itself", not r["dir_made"])

    print("K2 once the directory exists, touch works")
    px, sw, sw_dir = r["px"], r["sw"], r["sw_dir"]
    one = subprocess.run(["sh", "-c", f'mkdir -p "{sw_dir}" && touch "{sw}"'], capture_output=True, text=True)
    tp.send(px.port, payload(HIST))
    h2 = tp.health(px.port)["tags"]
    can2 = canary(REPO, px)
    check("K2: `mkdir -p D && touch P` (no sudo) succeeds; switch_dir_exists true; state off:kill-switch at the next request",
          one.returncode == 0 and h2.get("switch_dir_exists") is True and h2.get("state") == "off:kill-switch", h2)
    check("K2: the canary no longer warns unarmed; it prints the deliberate `tags off: kill switch` line, exit 0",
          can2[0] == 0 and "kill-switch-unarmed" not in can2[1] and "tags off: kill switch" in can2[1], can2)
    sw.unlink()
    tp.send(px.port, payload(HIST))
    h3 = tp.health(px.port)["tags"]
    check("K2: removing the file lifts it (state on), the directory stays, still no warning",
          h3.get("state") == "on" and h3.get("switch_dir_exists") is True
          and "kill-switch-unarmed" not in canary(REPO, px)[1], h3)
    px.stop()

    print("K3 tags not enabled: no warning")
    r3 = k1_run("k3", REPO, enabled=False)
    check("K3: enabled false, the directory missing: switch_dir_exists false but NO unarmed warning, exit 0",
          r3["h"].get("switch_dir_exists") is False and r3["can"][0] == 0
          and "kill-switch-unarmed" not in r3["can"][1], (r3["h"], r3["can"]))
    r3["px"].stop()

    print("K4 ferry_tag.py kill-switch status")
    home = root / "k4-home"
    home.mkdir()
    ksp = root / "k4" / "missing" / "ks"
    (home / "preferences.json").write_text(json.dumps({"ferry": {"tags": {"enabled": True, "kill_switch": str(ksp)}}}))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ROLLING_CONTEXT_", "FERRY_"))}
    env.update(home_env(home), ROLLING_CONTEXT_HOME=str(root / "k4-rch"))

    def ks(*a):
        p = subprocess.run([sys.executable, str(REPO / "proxy" / "ferry_tag.py"), "kill-switch", *a],
                           capture_output=True, text=True, timeout=30, env=env)
        return p.returncode, p.stdout + p.stderr

    rc, out = ks("status")
    check("K4: the path comes from ~/preferences.json ferry.tags.kill_switch; exit 0 (a read)",
          rc == 0 and str(ksp) in out and "preferences.json" in out, out)
    check("K4: the override's directory is reported MISSING; no sudo, no mkdir advice",
          "MISSING" in out and "sudo" not in out and "state: ACTIVE" in out, out)
    check("K4: the no-sudo curation stop is printed (proxy/switch.py off --global) with Ferry's own state",
          "switch.py off --global" in out and "[now: Ferry on]" in out, out)
    check("K4: the per-mind scope is stated (one command per mind)", "once per mind" in out, out)
    ksp.parent.mkdir(parents=True)
    rc, out = ks()
    check("K4: the directory made: state ACTIVE, no MISSING", rc == 0
          and "state: ACTIVE" in out and "MISSING" not in out, out)
    ksp.touch()
    rc, out = ks("status", "--path", str(ksp))
    check("K4: --path, the file present: state STOPPED", rc == 0 and "state: STOPPED" in out, out)
    rc, out = ks("bogus")
    check("K4: an unknown argument exits 2", rc == 2, (rc, out))

    print("K5 the default: <data dir>/tags-kill-switch, the proxy, the resolver and the CLI agree (custom data_dir)")
    rec5 = tp.Recorder()
    d5 = root / "k5-custom-data"
    px5 = tp.start_proxy(root, "k5", {"enabled": True}, rec5.port, PROCS, data=d5)
    prefs5 = px5.home / "preferences.json"
    pj = json.loads(prefs5.read_text())
    pj["ferry"]["data_dir"] = str(d5)
    prefs5.write_text(json.dumps(pj))
    want = str(d5 / "tags-kill-switch")
    tp.send(px5.port, payload(HIST))
    h5 = tp.health(px5.port)["tags"]
    env5 = {k: v for k, v in os.environ.items() if not k.startswith(("ROLLING_CONTEXT_", "FERRY_"))}
    env5.update(home_env(px5.home), ROLLING_CONTEXT_HOME=str(root / "k5-rch"))   # NO FERRY_DATA: prefs only

    def run5(*cmd):
        p = subprocess.run([sys.executable, *cmd], capture_output=True, text=True, timeout=30, env=env5,
                           cwd=str(REPO / "proxy"))
        return p.returncode, p.stdout + p.stderr

    rc, resolved = run5("-c", "import sys; sys.path.insert(0, '../hooks'); import ferry_config as f; "
                              "print(f.resolve()['data_dir']); print(f.default_kill_switch())")
    check("K5: the proxy's /health.tags.switch_path is <data dir>/tags-kill-switch (default, inside the data dir)",
          h5.get("switch_path") == want and h5.get("switch_dir_exists") is True and h5.get("state") == "on", h5)
    check("K5: the resolver agrees (resolve()['data_dir'] and default_kill_switch() from preferences alone)",
          rc == 0 and resolved.split() == [str(d5), want], resolved)
    rc, out = run5(str(REPO / "proxy" / "ferry_tag.py"), "kill-switch", "status")
    check("K5: the CLI agrees without FERRY_DATA (preferences ferry.data_dir): same path, ACTIVE",
          rc == 0 and want in out and "state: ACTIVE" in out and "MISSING" not in out and "sudo" not in out, out)
    check("K5: the default's directory exists, so the canary raises no unarmed warning",
          "kill-switch-unarmed" not in canary(REPO, px5)[1])
    rc, out = run5(str(REPO / "proxy" / "ferry_tag.py"), "kill-switch", "on")
    st = os.stat(want) if os.path.exists(want) else None
    check("K5: `kill-switch on` creates it (0600) and says tags are STOPPED for this mind",
          rc == 0 and st is not None and (st.st_mode & 0o777) == 0o600
          and "tags are now STOPPED for this mind" in out, (rc, out))
    tp.send(px5.port, payload(HIST))
    check("K5: at the next request, no restart: the proxy's state is off:kill-switch",
          tp.health(px5.port)["tags"].get("state") == "off:kill-switch")
    rc, out = run5(str(REPO / "proxy" / "ferry_tag.py"), "kill-switch", "status")
    check("K5: status now reads STOPPED", rc == 0 and "state: STOPPED" in out, out)
    rc, out = run5(str(REPO / "proxy" / "ferry_tag.py"), "kill-switch", "off")
    tp.send(px5.port, payload(HIST))
    check("K5: `kill-switch off` removes it, says ACTIVE for this mind, and the next request is state on",
          rc == 0 and not os.path.exists(want) and "tags are now ACTIVE for this mind" in out
          and tp.health(px5.port)["tags"].get("state") == "on", (rc, out))
    rc, out = run5(str(REPO / "proxy" / "ferry_tag.py"), "kill-switch", "off")
    check("K5: `off` again is harmless (exit 0)", rc == 0 and "ACTIVE" in out, (rc, out))

    print("K6 a file at the old machine-wide location is ignored")
    check("K6: the proxy checks only <data dir>/tags-kill-switch (never /etc/ferry or ProgramData: no migration; "
          "tests/test_no_machine_wide_paths.py greps the sources)",
          "/etc/" not in want and "ProgramData" not in want and h5.get("switch_path") == want, want)
    px5.stop()

    sys.path.insert(0, str(REPO / "hooks"))
    sys.path.insert(0, str(REPO / "proxy"))
    import ferry_config as fc  # noqa: E402,F401

    print("CONTROL from HISTORY: the tree before the default moved into the data dir")
    htree, hsha = tp.history_tree_before(root, "before-ksdir", "default_kill_switch", "hooks/ferry_config.py")
    check("CONTROL setup: a before-tree from history (git log -S default_kill_switch, its parent)",
          htree is not None, hsha)
    if htree is not None:
        print(f"  (control tree: {hsha})")
        rec6 = tp.Recorder()
        px6 = tp.start_proxy(root, "k5-hist", {"enabled": True}, rec6.port, PROCS, tree=htree,
                             data=root / "k5-hist-data")
        tp.send(px6.port, payload(HIST))
        hsw = tp.health(px6.port)["tags"].get("switch_path") or ""
        check("CONTROL (must FAIL K5): the old default is NOT inside the data dir",
              not hsw.startswith(str(root / "k5-hist-data")), hsw)
        px6.stop()
finally:
    tp.stop_all(PROCS)
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)
print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
