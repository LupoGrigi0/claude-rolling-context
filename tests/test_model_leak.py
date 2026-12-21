#!/usr/bin/env python3
"""The model-leak guard (Crossing's spec; Hark 2026-12-21).

On a NON-Anthropic upstream Claude Code's background calls use the `haiku` alias, and any
unpinned alias (haiku/sonnet/opus/subagent) sends a real claude-* model THROUGH the provider
at Anthropic prices. The guard (proxy/server.py _check_model_leak) is an instrument: a metrics
row per leaking request, ONE alarm of kind model-leak naming model and stream, cleared after
MODEL_LEAK_CLEAN_N clean requests; it NEVER blocks or modifies the request. Opt-out:
ferry.allow_claude_models true. On an Anthropic upstream it never fires. Core, not tags.

Every proxy here is a REAL process (tests/_tags_proxy.py) in front of a stub upstream that
records the bytes it received. The Anthropic upstream is faked with a sitecustomize that maps
the name api.anthropic.com to 127.0.0.1 inside the proxy process only.

Run: python3 tests/test_model_leak.py
"""
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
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
        print(f"  FAIL {desc}" + (f"  ({ctx})" if ctx else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-modelleak-"))
procs = []
TOOLS = [{"name": n, "description": n, "input_schema": {"type": "object", "properties": {}}}
         for n in ("Bash", "Read", "Edit")]


def side(model):        # title generation / post-turn call: no tools, not streaming
    return {"model": model, "max_tokens": 5, "stream": False,
            "messages": [{"role": "user", "content": "title this"}]}


def main_loop(model):   # the main loop: the tool set, streaming
    return {"model": model, "max_tokens": 5, "stream": True, "tools": TOOLS,
            "messages": [{"role": "user", "content": "hello"}]}


def leak_rows(data):
    return [r for r in tp.rows_of(data) if (r.get("note") or "").startswith("model-leak request:")]


def alarm(px):
    return tp.health(px.port).get("alarm")


def status(px):
    p = px.data / "status.json"
    return json.load(open(p)) if p.exists() else None


def canary(px):
    r = subprocess.run([sys.executable, str(REPO / "tools" / "ferry-canary"), "--port", str(px.port),
                        "--data", str(px.data)], capture_output=True, text=True, timeout=60)
    return r.returncode, (r.stdout + r.stderr).strip()


# An Anthropic upstream, faked: the name api.anthropic.com resolves to the loopback stub.
shim = root / "shim"
shim.mkdir()
(shim / "sitecustomize.py").write_text(
    "import socket\n_g = socket.getaddrinfo\n"
    "def getaddrinfo(host, *a, **k):\n"
    "    return _g('127.0.0.1' if host == 'api.anthropic.com' else host, *a, **k)\n"
    "socket.getaddrinfo = getaddrinfo\n")


_start = tp.start_proxy
tp.start_proxy = lambda *a, **k: _start(*a, allow_claude_models=False, **k)


def sent_hash(pl):
    return hashlib.sha256(json.dumps(pl).encode()).hexdigest()


N = 20
try:
    for tags in (None, {"enabled": True}):
        label = "tags off" if tags is None else "tags on"
        rec = tp.Recorder()
        nm = "leak-" + label.replace(" ", "")
        px = tp.start_proxy(root, nm, tags, rec.port, procs)
        data = px.data

        # (1) one claude-haiku side call
        pl = side("claude-haiku-4-5")
        tp.send(px.port, pl)
        tp.wait_until(lambda: leak_rows(data))
        a = alarm(px) or {}
        check(f"[{label}] (1) a claude-haiku-4-5 side call -> alarm kind model-leak naming model and stream=side",
              a.get("kind") == "model-leak" and a.get("model") == "claude-haiku-4-5"
              and a.get("stream") == "side", a)
        st = status(px)
        check(f"[{label}] (1) ...status.json ok:false kind model-leak", st and st.get("ok") is False
              and st.get("kind") == "model-leak", st)
        rows = leak_rows(data)
        check(f"[{label}] (1) ...one metrics row naming the model and the stream",
              len(rows) == 1 and "model=claude-haiku-4-5" in rows[0]["note"]
              and "stream=side" in rows[0]["note"], [r["note"] for r in rows])
        check(f"[{label}] (1) ...the request reached the stub byte-identical (NEVER modified)",
              len(rec.got) == 1 and rec.got[0]["sha"] == sent_hash(pl), (len(rec.got),))
        rc, out = canary(px)
        check(f"[{label}] (1) ...ferry-canary does NOT fail on it: exit 0, a model-leak WARNING line",
              rc == 0 and "model-leak" in out and out.splitlines()[-1].startswith("ferry-canary: OK"), (rc, out))

        # (2) more leaks, on every stream: still one alarm, one row each
        def n_alarm_rows():
            return len([r for r in tp.rows_of(data) if r["event"] == "alarm"
                        and (r.get("note") or "").startswith("model-leak;")])
        tp.send(px.port, side("anthropic/claude-3.5-haiku"))
        tp.send(px.port, main_loop("claude-sonnet-4-5"))
        tp.send(px.port, side("claude-opus-4-1"), extra_headers={"x-claude-code-agent-id": "agentabcdef123456"})
        tp.wait_until(lambda: len(leak_rows(data)) >= 4)
        rows = leak_rows(data)
        streams = [next(p for p in r["note"].split("; ") if p.startswith("stream=")) for r in rows]
        check(f"[{label}] (2) four leaks -> four rows, one per request, streams side/side/main/agent",
              len(rows) == 4 and streams[:3] == ["stream=side", "stream=side", "stream=main"]
              and streams[3] == "stream=agent", streams)
        check(f"[{label}] (2) ...still ONE alarm (one raise, the first), unchanged", n_alarm_rows() == 1
              and (alarm(px) or {}).get("model") == "claude-haiku-4-5", n_alarm_rows())
        check(f"[{label}] (2) ...and the alarm survived the 200s of the leaking requests (persistent)",
              (alarm(px) or {}).get("kind") == "model-leak")

        # (3) N clean requests clear it (N-1 do not)
        src = (REPO / "proxy" / "server.py").read_text(encoding="utf-8")
        check(f"[{label}] (3) the clean-run length is the module constant MODEL_LEAK_CLEAN_N = {N}",
              f"MODEL_LEAK_CLEAN_N = {N}\n" in src)
        for i in range(N - 1):
            tp.send(px.port, side("deepseek/deepseek-chat"))
        check(f"[{label}] (3) {N - 1} clean requests: the alarm is still up",
              (alarm(px) or {}).get("kind") == "model-leak", alarm(px))
        tp.send(px.port, side("deepseek/deepseek-chat"))
        check(f"[{label}] (3) the {N}th clean request clears it (/health null, status ok:true)",
              alarm(px) is None and (status(px) or {}).get("ok") is True, (alarm(px), status(px)))
        # a new leak re-raises, and the clean count starts over
        tp.send(px.port, side("claude-haiku-4-5"))
        for i in range(N - 1):
            tp.send(px.port, side("z-ai/glm-4.6"))
        tp.wait_until(lambda: len(leak_rows(data)) >= 5)
        check(f"[{label}] (3) a new leak re-raises; {N - 1} clean after it do not clear it",
              (alarm(px) or {}).get("kind") == "model-leak")

        # (6) a non-claude model on this upstream -> nothing (fresh proxy)
        rec6 = tp.Recorder()
        px6 = tp.start_proxy(root, nm + "-clean", tags, rec6.port, procs)
        for m in ("deepseek/deepseek-chat", "z-ai/glm-4.6", "x-ai/grok-4"):
            tp.send(px6.port, side(m))
        tp.wait_until(lambda: len(tp.rows_of(px6.data)) >= 3)
        check(f"[{label}] (6) non-claude models on a non-Anthropic upstream -> no alarm, no rows",
              alarm(px6) is None and not leak_rows(px6.data), alarm(px6))

        # (4) allow_claude_models: true -> silent
        rec4 = tp.Recorder()
        px4 = tp.start_proxy(root, nm + "-allow", tags, rec4.port, procs,
                             extra_env={"FERRY_ALLOW_CLAUDE_MODELS": "1"})
        pl4 = side("claude-haiku-4-5")
        for _ in range(3):
            tp.send(px4.port, pl4)
        tp.wait_until(lambda: len(tp.rows_of(px4.data)) >= 3)
        check(f"[{label}] (4) allow_claude_models true -> no alarm and no model-leak rows",
              alarm(px4) is None and not leak_rows(px4.data), alarm(px4))
        check(f"[{label}] (4) ...and the requests still reached the stub unchanged",
              len(rec4.got) == 3 and all(g["sha"] == sent_hash(pl4) for g in rec4.got))

        # (5) an Anthropic upstream: never
        rec5 = tp.Recorder()
        px5 = tp.start_proxy(root, nm + "-anth", tags, rec5.port, procs,
                             extra_env={"ROLLING_CONTEXT_UPSTREAM": f"http://api.anthropic.com:{rec5.port}",
                                        "PYTHONPATH": str(shim)})
        tp.send(px5.port, side("claude-haiku-4-5"))
        tp.send(px5.port, main_loop("claude-sonnet-4-5"))
        tp.wait_until(lambda: len(tp.rows_of(px5.data)) >= 2)
        check(f"[{label}] (5) Anthropic upstream (proof: the stub got the traffic via api.anthropic.com): "
              f"claude models never alarm, never rows",
              len(rec5.got) == 2 and alarm(px5) is None and not leak_rows(px5.data),
              (len(rec5.got), alarm(px5)))

    # the declared key crosses the resolver: true -> FERRY_ALLOW_CLAUDE_MODELS=1, absent/false -> ""
    hh = root / "cfg"
    (hh / ".claude").mkdir(parents=True)
    cenv = {k: v for k, v in os.environ.items()
            if not k.startswith(("ROLLING_CONTEXT_", "FERRY_", "ANTHROPIC_")) and k != "CLAUDE_CONFIG_DIR"}
    cenv.update(home_env(hh), CLAUDE_CONFIG_DIR=str(hh / ".claude"))

    def cfg(block):
        (hh / "preferences.json").write_text(json.dumps({"ferry": {"port": 15798, **block}}))
        r = subprocess.run([sys.executable, str(REPO / "hooks" / "ferry_config.py"), "env"],
                           env=cenv, capture_output=True, text=True)
        o = {}
        for line in r.stdout.splitlines():
            if line.startswith("export "):
                k, _, v = line[7:].partition("=")
                o[k] = shlex.split(v)[0] if v else ""
        return o
    _t = cfg({"allow_claude_models": True})
    check("preferences ferry.allow_claude_models true -> FERRY_ALLOW_CLAUDE_MODELS=1, no config error",
          _t.get("FERRY_ALLOW_CLAUDE_MODELS") == "1" and not _t.get("FERRY_CONFIG_ERROR"), _t)
    check("...false and absent -> empty (the guard is on)",
          cfg({"allow_claude_models": False}).get("FERRY_ALLOW_CLAUDE_MODELS") == ""
          and cfg({}).get("FERRY_ALLOW_CLAUDE_MODELS") == "")

    # CONTROL, from history: the tree just before the guard raises nothing for the same request.
    ctl, why = tp.history_tree_before(root, "ctl-tree", "_check_model_leak", "proxy/server.py")
    if ctl is None:
        check("CONTROL: history tree available", False, why)
    else:
        recc = tp.Recorder()
        pxc = tp.start_proxy(root, "ctl", None, recc.port, procs, tree=ctl)
        tp.send(pxc.port, side("claude-haiku-4-5"))
        tp.wait_until(lambda: len(tp.rows_of(pxc.data)) >= 1)
        check(f"CONTROL (the tree before the guard, {why[:10]}): the same claude-haiku side call raises "
              f"no alarm and writes no model-leak row; the request still goes through",
              alarm(pxc) is None and not leak_rows(pxc.data) and len(recc.got) == 1, alarm(pxc))
finally:
    tp.stop_all(procs)
    if failed:
        print(f"(kept {root} for inspection)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
