#!/usr/bin/env python3
"""preferences "settings": Ferry writes its route and hook into ONE named settings
file instead of Claude Code's user settings.json.

Why: on .nexus each mind is its own unix user, so the user settings.json is that
mind's alone. On a single-user box (Windows) the user file is shared by
every Claude process of that user -- sentinel probes, doorbell ringers, a human's
own sessions -- and pointing it at one mind's proxy routes all of them through it,
and takes all of them dark if it dies. A project's .claude/settings.local.json
routes only the sessions launched in that directory.

Every "writes there" check has a "does NOT write here" twin, and every refusal
checks that nothing was written.

Isolation: Python's expanduser reads USERPROFILE on Windows, HOME elsewhere, so
both are pointed at the scratch home. (Setting HOME alone on Windows would read
the REAL ~/preferences.json.)

Author: Lodestone <lodestone@smoothcurves.nexus> / Collaborator: Lupo
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _isolate import home_env  # noqa: E402  HOME alone is not isolation on Windows

REPO = Path(__file__).resolve().parent.parent
CONF = REPO / "hooks" / "ferry_config.py"
passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({ctx})" if ctx else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-scope-"))
home, cfg, proj = root / "home", root / "cfg", root / "proj" / ".claude"
for d in (home, cfg, proj):
    d.mkdir(parents=True)
env = {k: v for k, v in os.environ.items()
       if k not in ("CLAUDE_CONFIG_DIR", "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
env.update(home_env(home))                 # HOME, and USERPROFILE on Windows
env.update(CLAUDE_CONFIG_DIR=str(cfg))
USER_S = cfg / "settings.json"
PROJ_S = proj / "settings.local.json"
PREFS = home / "preferences.json"
PORT = 15799


def conf(*args):
    r = subprocess.run([sys.executable, str(CONF), *args], env=env, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def prefs(**ferry):
    PREFS.write_text(json.dumps({"ferry": {"port": PORT, **ferry}}), encoding="utf-8")


def read(p):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def reset():
    for p in (USER_S, PROJ_S):
        if p.exists():
            p.unlink()


def ferry_hooks(s):
    return [h for g in ((s or {}).get("hooks", {}).get("SessionStart") or [])
            for h in g.get("hooks", []) if "start-proxy" in str(h.get("command", ""))]


# The isolation itself: a test that reads the real home proves nothing.
# Positive, not "nothing found": the real home may have no preferences either, so
# only a value that exists ONLY in the scratch home proves the resolver read it.
prefs()
code, out = conf("env")
check("isolation: the resolver reads the scratch preferences, not the real home",
      f"ROLLING_CONTEXT_PORT={PORT}" in out, out[:200])

print("=== default (no \"settings\"): unchanged behaviour, the user settings.json ===")
reset(); prefs()
code, out = conf("register-hook")
check("register-hook exits 0", code == 0, out)
check("hook written to the USER settings.json", len(ferry_hooks(read(USER_S))) == 1)
check("and no project file was created", not PROJ_S.exists())
code, out = conf("point")
check("point writes the base URL to the USER file",
      (read(USER_S) or {}).get("env", {}).get("ANTHROPIC_BASE_URL") == f"http://127.0.0.1:{PORT}", out)

print("=== \"settings\" = a project .claude/settings.local.json ===")
reset(); prefs(settings=str(PROJ_S))
code, out = conf("register-hook")
check("register-hook exits 0", code == 0, out)
check("hook written to the PROJECT file", len(ferry_hooks(read(PROJ_S))) == 1)
check("and the USER file was not created", not USER_S.exists())
code, out = conf("point")
check("point exits 0", code == 0, out)
check("base URL in the PROJECT file",
      (read(PROJ_S) or {}).get("env", {}).get("ANTHROPIC_BASE_URL") == f"http://127.0.0.1:{PORT}")
check("USER file still absent: other processes of this user stay direct", not USER_S.exists())

# Merges, never clobbers: what the project file already held survives.
reset()
PROJ_S.write_text(json.dumps({"worktree": {"bgIsolation": "none"}, "env": {"MINE": "1"}}), encoding="utf-8")
conf("register-hook"); conf("point")
s = read(PROJ_S) or {}
check("existing project keys kept (worktree.bgIsolation)", s.get("worktree") == {"bgIsolation": "none"})
check("existing env keys kept", s.get("env", {}).get("MINE") == "1")

print("=== uninstall paths act on the PROJECT file ===")
code, out = conf("withdraw")
# Since a81c1c5-era master, withdraw WRITES the direct URL instead of deleting the key:
# removing a key never reaches a running session (Lantern, 2026-11-26), setting one does.
DIRECT = "https://api.anthropic.com"
check("withdraw points the PROJECT file direct (set, not delete)",
      (read(PROJ_S) or {}).get("env", {}).get("ANTHROPIC_BASE_URL") == DIRECT, out)
check("and still no USER file", not USER_S.exists())
conf("point")
code, out = conf("unpoint")
check("unpoint leaves the project file direct too, never Ferry's port",
      (read(PROJ_S) or {}).get("env", {}).get("ANTHROPIC_BASE_URL") in (None, DIRECT), out)
code, out = conf("unregister-hook")
check("unregister-hook removes Ferry's hook from the project file", len(ferry_hooks(read(PROJ_S))) == 0, out)
check("and still leaves the project's own keys", (read(PROJ_S) or {}).get("worktree") == {"bgIsolation": "none"})

print("=== the guard reads the PROJECT file ===")
reset()
PROJ_S.write_text(json.dumps({"env": {"ANTHROPIC_BASE_URL": "https://openrouter.example/api"}}), encoding="utf-8")
code, out = conf("point")
check("a foreign route in the project file -> point REFUSES", code != 0, out)
check("and the foreign route is untouched",
      (read(PROJ_S) or {}).get("env", {}).get("ANTHROPIC_BASE_URL") == "https://openrouter.example/api")
check("and it names the project file", str(PROJ_S) in out, out)

print("=== the guard ALSO reads the USER file when \"settings\" is set (merged scopes) ===")
# Claude Code merges user + project + local settings into one session, and the key
# follows the URL: a helper or foreign route in the USER file reaches this mind even
# when the project file is clean. (Crossing-2d23's review.)
ROUTER = "https://openrouter.example/api"
user_cases = {
    "apiKeyHelper": {"apiKeyHelper": "echo sk-not-anthropic"},
    "foreign base URL": {"env": {"ANTHROPIC_BASE_URL": ROUTER}},
    "ANTHROPIC_AUTH_TOKEN": {"env": {"ANTHROPIC_AUTH_TOKEN": "tok-not-anthropic"}},
}
for label, user in user_cases.items():
    for cmd in ("point", "install"):
        reset(); prefs(settings=str(PROJ_S))
        USER_S.write_text(json.dumps(user), encoding="utf-8")
        PROJ_S.write_text(json.dumps({"env": {"MINE": "1"}}), encoding="utf-8")
        ub, pb = USER_S.read_bytes(), PROJ_S.read_bytes()
        code, out = conf(cmd)
        check(f"{label} in USER file, clean project file: {cmd} REFUSES", code != 0, out)
        check(f"  ... and names the USER file", str(USER_S) in out, out)
        check(f"  ... and writes nothing (user and project bytes unchanged)",
              USER_S.read_bytes() == ub and PROJ_S.read_bytes() == pb)
    reset(); prefs(settings=str(PROJ_S))
    USER_S.write_text(json.dumps(user), encoding="utf-8")
    code, out = conf("env")
    check(f"{label} in USER file: env reports FERRY_CONFIG_ERROR, so the hook starts nothing",
          "FERRY_CONFIG_ERROR=''" not in out and "FERRY_CONFIG_ERROR=" in out, out[-200:])
    # Control: upstream declared -> allowed.
    reset(); prefs(settings=str(PROJ_S), upstream=ROUTER)
    USER_S.write_text(json.dumps(user), encoding="utf-8")
    code, out = conf("point")
    check(f"{label} in USER file + ferry.upstream declared: point allowed", code == 0, out)
    check(f"  ... base URL written to the PROJECT file",
          (read(PROJ_S) or {}).get("env", {}).get("ANTHROPIC_BASE_URL") == f"http://127.0.0.1:{PORT}")
    check(f"  ... and the USER file is untouched", read(USER_S) == user, read(USER_S))
# Control: a clean user file -> allowed.
reset(); prefs(settings=str(PROJ_S))
clean = {"env": {"UNRELATED": "x"}, "theme": "dark"}
USER_S.write_text(json.dumps(clean), encoding="utf-8")
for cmd in ("install", "point"):
    code, out = conf(cmd)
    check(f"clean USER file: {cmd} allowed", code == 0, out)
check("clean USER file: untouched", read(USER_S) == clean, read(USER_S))
# Positive control for the probe: without "settings", the same helper in the user
# file was ALREADY refused -- so the refusals above are the guard, not a broken harness.
reset(); prefs()
USER_S.write_text(json.dumps(user_cases["apiKeyHelper"]), encoding="utf-8")
code, out = conf("point")
check("default scope: helper in the user file still refuses", code != 0, out)

print("=== install with \"settings\" MOVES Ferry's stale entries out of the USER file ===")
# A mind installed before "settings" existed: Ferry's route, marker and hook are in the
# USER file, beside entries that are not Ferry's.
OLD = "http://127.0.0.1:15701"
OTHER_HOOK = {"type": "command", "command": "echo another-hook"}
FERRY_HOOK = {"type": "command",
              "command": 'powershell -File "C:/x/claude-rolling-context/hooks/start-proxy.ps1"'}
stale = {"env": {"ANTHROPIC_BASE_URL": OLD, "ROLLING_CONTEXT_WROTE_BASE_URL": OLD, "UNRELATED": "keep-me"},
         "hooks": {"SessionStart": [{"hooks": [OTHER_HOOK]}, {"hooks": [FERRY_HOOK]}]},
         "theme": "dark"}
reset(); prefs(settings=str(PROJ_S))
USER_S.write_text(json.dumps(stale), encoding="utf-8")
code, out = conf("install")          # install.sh / install.ps1: install, then register-hook
check("install exits 0", code == 0, out)
check("install says what it moved", "moved Ferry out of the user settings" in out, out)
code2, out2 = conf("register-hook")
check("register-hook exits 0", code2 == 0, out2)
code3, out3 = conf("point")          # what the hook does at session start
check("point exits 0", code3 == 0, out3)
u = read(USER_S) or {}
ue = u.get("env", {})
check("USER file: base URL SET to the direct route, not deleted",
      ue.get("ANTHROPIC_BASE_URL") == DIRECT, ue)
check("USER file: no marker", "ROLLING_CONTEXT_WROTE_BASE_URL" not in ue, ue)
check("USER file: no Ferry SessionStart hook", len(ferry_hooks(u)) == 0, u.get("hooks"))
check("USER file: the unrelated hook intact",
      any(h == OTHER_HOOK for g in u.get("hooks", {}).get("SessionStart", []) for h in g.get("hooks", [])),
      u.get("hooks"))
check("USER file: the unrelated env key intact", ue.get("UNRELATED") == "keep-me", ue)
check("USER file: the unrelated top-level key intact", u.get("theme") == "dark")
p = read(PROJ_S) or {}
check("PROJECT file: Ferry's hook", len(ferry_hooks(p)) == 1, p)
check("PROJECT file: Ferry's base URL and marker",
      p.get("env", {}).get("ANTHROPIC_BASE_URL") == f"http://127.0.0.1:{PORT}"
      and p.get("env", {}).get("ROLLING_CONTEXT_WROTE_BASE_URL") == f"http://127.0.0.1:{PORT}", p)
ub = USER_S.read_bytes()
code, out = conf("install")
check("second install: nothing left to move, user file not rewritten",
      code == 0 and USER_S.read_bytes() == ub and "moved Ferry" not in out, out)

# Control: a user-file base URL that is NOT Ferry's (does not equal the marker) is
# never touched -- and the guard refuses it, since nothing declares where it goes.
notours = {"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:9999",
                   "ROLLING_CONTEXT_WROTE_BASE_URL": OLD},
           "hooks": {"SessionStart": [{"hooks": [FERRY_HOOK]}]}}
reset(); prefs(settings=str(PROJ_S))
USER_S.write_text(json.dumps(notours), encoding="utf-8")
ub = USER_S.read_bytes()
code, out = conf("install")
check("user base URL != marker, no upstream: install REFUSES", code != 0, out)
check("  ... names the USER file", str(USER_S) in out, out)
check("  ... and the user file is byte-identical", USER_S.read_bytes() == ub)
reset(); prefs(settings=str(PROJ_S), upstream="http://127.0.0.1:9999")
USER_S.write_text(json.dumps(notours), encoding="utf-8")
code, out = conf("install")
u = read(USER_S) or {}
check("user base URL != marker, upstream declared: install allowed", code == 0, out)
check("  ... and that base URL is left exactly as it was",
      u.get("env", {}).get("ANTHROPIC_BASE_URL") == "http://127.0.0.1:9999", u)
check("  ... while Ferry's own hook and marker still leave the user file",
      len(ferry_hooks(u)) == 0 and "ROLLING_CONTEXT_WROTE_BASE_URL" not in u.get("env", {}), u)

# Control: default scope (no "settings") -- install moves nothing out of the user
# file, which IS Ferry's file there.
reset(); prefs()
USER_S.write_text(json.dumps(stale), encoding="utf-8")
code, out = conf("install")
u = read(USER_S) or {}
check("default scope: install keeps Ferry's entries in the user file",
      code == 0 and u.get("env", {}).get("ANTHROPIC_BASE_URL") == OLD and len(ferry_hooks(u)) == 1, out)

print("=== bad \"settings\" values refuse and write NOTHING ===")
bad = {
    "relative path": "proj/.claude/settings.local.json",
    "not a .json file": str(proj / "settings.txt"),
    "not inside a .claude dir": str(root / "proj" / "settings.json"),
    "directory does not exist": str(root / "nowhere" / ".claude" / "settings.json"),
}
for label, val in bad.items():
    reset(); prefs(settings=val)
    code, out = conf("point")
    check(f"{label}: point refuses (exit {code})", code != 0, out)
    code, out = conf("env")
    check(f"{label}: env reports FERRY_CONFIG_ERROR, so the hook starts nothing",
          "FERRY_CONFIG_ERROR=''" not in out and "FERRY_CONFIG_ERROR=" in out, out[-200:])
    check(f"{label}: neither file written", not USER_S.exists() and not PROJ_S.exists())
check("no stray file next to the bad paths", not (root / "proj" / "settings.json").exists()
      and not (root / "nowhere").exists())

print()
print(f"  {passed} passed, {failed} failed")
sys.exit(0 if failed == 0 else 1)
