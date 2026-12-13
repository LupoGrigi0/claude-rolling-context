#!/usr/bin/env python3
"""Requests bound for a NON-Anthropic upstream lose Anthropic-only parts.

Lupo / Forge, 2026-12-10: OpenRouter converted Claude Code's request for GLM and
handed the billing-header system block to the model as text, and passed
cache_control through to a model with no Anthropic cache (the leading suspect
for GLM losing its history after turn 1). Claude models served via OpenRouter
keep cache_control; requests to Anthropic itself are untouched.
"""
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "proxy"))
passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({ctx})" if ctx else ""))


work = tempfile.mkdtemp(prefix="ferry-nonanth-")
os.makedirs(os.path.join(work, ".claude"))
os.environ.update(HOME=work, ROLLING_CONTEXT_PORT="15799", ROLLING_CONTEXT_LOG=os.devnull)
spec = importlib.util.spec_from_file_location("ferry_srv_na", REPO / "proxy" / "server.py")
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)
strip = srv._strip_for_non_anthropic


def cc_payload(model):
    return {"model": model,
            "system": [{"type": "text", "text": "x-anthropic-billing-header: cc_version=2.1.285; cc_entrypoint=cli"},
                       {"type": "text", "text": "You are a helpful mind.", "cache_control": {"type": "ephemeral"}}],
            "tools": [{"name": "Bash", "input_schema": {}, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": [{"type": "text", "text": "hi",
                                                       "cache_control": {"type": "ephemeral"}}]}]}


def count_cc(obj):
    if isinstance(obj, dict):
        return (1 if "cache_control" in obj else 0) + sum(count_cc(v) for v in obj.values())
    if isinstance(obj, list):
        return sum(count_cc(v) for v in obj)
    return 0


p = cc_payload("z-ai/glm-5.3-flash")
what = strip(p, p["model"])
check("GLM: the billing-header system block is removed",
      not any("billing-header" in b.get("text", "") for b in p["system"]), p["system"])
check("...the real system prompt is kept", any(b.get("text") == "You are a helpful mind." for b in p["system"]))
check("...every cache_control is removed (system, tools, messages)", count_cc(p) == 0, count_cc(p))
check("...and it says what it removed, without content", "billing" in what and "cache_control" in what
      and "helpful" not in what, what)

p = cc_payload("anthropic/claude-opus-5.5")
strip(p, p["model"])
check("Claude via OpenRouter: billing header removed, cache_control KEPT (3)",
      count_cc(p) == 3 and not any("billing-header" in b.get("text", "") for b in p["system"]), count_cc(p))

p = cc_payload("z-ai/glm-5.3-flash")
p["system"] = "a plain string system prompt"
check("a plain-string system prompt is left alone", strip(p, p["model"]) and p["system"] == "a plain string system prompt")

check("control: Anthropic's own upstream is never transformed (is_anthropic gate)",
      srv.endpoints.is_anthropic("https://api.anthropic.com")
      and not srv.endpoints.is_anthropic("https://openrouter.ai/api"))

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
