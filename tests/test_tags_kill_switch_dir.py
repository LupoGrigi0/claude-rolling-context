#!/usr/bin/env python3
"""Ferry tags, pin-rollout fix 3: THE KILL SWITCH MUST NOT BE A SILENT NO-OP (found before pins
rolled out: /health.tags.switch_path is /etc/ferry/tags-kill-switch; on a fresh box /etc/ferry
does not exist, so an operator's `touch` fails and the switch does nothing).

  K1  tags enabled, kill_switch in a directory that does not exist:
      /health.tags.switch_dir_exists is false; ferry-canary prints a `TAGS
      kill-switch-unarmed` WARNING naming the mkdir and exits 0 (a tags problem is never a
      FAIL: the canary's exit drives restarts). Ferry did NOT create the directory.
  K2  the documented one-liner (`mkdir -p <dir> && touch <path>`, sudo-less here: a temp
      dir) WORKS: switch_dir_exists true, the warning gone, /health.tags.state
      off:kill-switch at the next request; `rm` lifts it.
  K3  tags NOT enabled (enabled: false), the same missing directory: no warning.
  K4  `ferry_tag.py kill-switch status` (a read, exit 0) prints the path, ON/off, whether
      the directory exists (MISSING, with the one-liner `sudo mkdir -p D && sudo touch P`),
      the no-sudo first try (proxy/switch.py off --global), and reads the path from
      ~/preferences.json ferry.tags.kill_switch when no --path is given.
  CONTROL from HISTORY (the parent of the commit that brought `switch_dir_exists` into
  proxy/server.py, git log -S; never a branch name): its /health has no switch_dir_exists
  and its canary prints no warning on the same proxy setup -> K1 FAILS.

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
            and "TAGS kill-switch-unarmed" in r["can"][1] and f"mkdir -p {r['sw_dir']}" in r["can"][1])


try:
    print("K1 tags enabled, the switch's directory missing: /health says so, the canary warns, exit 0")
    r = k1_run("k1", REPO)
    check("K1: /health.tags.switch_dir_exists is false (switch_path in a missing directory)",
          r["h"].get("switch_dir_exists") is False and r["h"].get("switch_path") == str(r["sw"]), r["h"])
    check("K1: ferry-canary prints `TAGS kill-switch-unarmed` with the mkdir to run, and exits 0",
          k1_claim(r), r["can"])
    check("K1: Ferry did not create the directory itself", not r["dir_made"])

    print("K2 the documented one-liner works")
    px, sw, sw_dir = r["px"], r["sw"], r["sw_dir"]
    one = subprocess.run(["sh", "-c", f'mkdir -p "{sw_dir}" && touch "{sw}"'], capture_output=True, text=True)
    tp.send(px.port, payload(HIST))
    h2 = tp.health(px.port)["tags"]
    can2 = canary(REPO, px)
    check("K2: `mkdir -p D && touch P` succeeds; switch_dir_exists true; state off:kill-switch at the next request",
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
    check("K4: the directory is reported MISSING, with the one-liner that works",
          "MISSING" in out and f"sudo mkdir -p {ksp.parent} && sudo touch {ksp}" in out, out)
    check("K4: the no-sudo first try is printed (proxy/switch.py off --global) with Ferry's own state",
          "switch.py off --global" in out and "[now: Ferry on]" in out, out)
    ksp.parent.mkdir(parents=True)
    rc, out = ks()
    check("K4: the directory made: `exists`, state off (no file)", rc == 0 and "exists" in out
          and "off (no file)" in out and "MISSING" not in out, out)
    ksp.touch()
    rc, out = ks("status", "--path", str(ksp))
    check("K4: --path, the file present: state ON", rc == 0 and "state: ON" in out, out)
    rc, out = ks("bogus")
    check("K4: an unknown argument exits 2", rc == 2, (rc, out))
    sys.path.insert(0, str(REPO / "hooks"))
    sys.path.insert(0, str(REPO / "proxy"))
    import ferry_config as fc  # noqa: E402
    import ferry_tag as fcli  # noqa: E402
    check("K4: the CLI's default switch path mirrors hooks/ferry_config's (it cannot drift)",
          fcli.DEFAULT_KILL_SWITCH == fc.DEFAULT_KILL_SWITCH, (fcli.DEFAULT_KILL_SWITCH, fc.DEFAULT_KILL_SWITCH))

    print("CONTROL from HISTORY: the tree before switch_dir_exists")
    htree, hsha = tp.history_tree_before(root, "before-ksdir", "switch_dir_exists", "proxy/server.py")
    check("CONTROL setup: a before-tree from history (git log -S switch_dir_exists, its parent)",
          htree is not None, hsha)
    if htree is not None:
        print(f"  (control tree: {hsha})")
        rc_ = k1_run("k1-hist", htree)
        check("CONTROL (must FAIL K1): the old proxy reports no switch_dir_exists and the old canary is silent "
              "about the missing directory", not k1_claim(rc_) and "switch_dir_exists" not in rc_["h"],
              (rc_["h"], rc_["can"]))
        rc_["px"].stop()
finally:
    tp.stop_all(PROCS)
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)
print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
