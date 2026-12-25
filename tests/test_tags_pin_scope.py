#!/usr/bin/env python3
"""Ferry tags, pin-rollout fix 2: A REQUEST'S PIN BUDGET COUNTS ONLY THE PINS THAT RESOLVE IN
ITS HISTORY (found by the real-API pin test, T23(b) shape 2: pins from an old session counted
against a new session's budget, pinned_est 14,574 of 19,975, although their pages could not
be re-inserted there).

Design §6.4 / §3.6: a pinned group rides the wire because the overlay re-inserts the RAW
pages of THIS request after the ack; nothing is fetched from the archive (a re-thunked
set member is a RAW page too). So a pin whose pages are not in a request's history
costs that request nothing. Pins persist across sessions (a mind's identity pages are pinned
once and kept, re-bound by page key when a history resends them).

  P1  session A pins PIN_A (~1,500 est, cap 2,000). Session B's history does not carry
      PIN_A: /health.tags.pinned_est == 0 for B (live) and pinned_total == PIN_A's est;
      B pins PIN_B (~1,000 est): APPLIED (1,000 <= 2,000) although the total is 2,500.
      A's pin is still in the store. Back in A: pinned_est == PIN_A's est again.
  P2  (the same budget, still enforced) in A, a second pin that would take A's own
      resolving pins over the cap is REFUSED (status 3).
  `ferry_tag.py quota` prints both numbers.
  CONTROL from HISTORY (the parent of the commit that brought `_pinned_total` into
  proxy/ferry_tags.py, git log -S; never a branch name): B's pin is refused:budget.

A real proxy, a recording stub upstream (port 0), private temp dirs removed at exit unless a
check failed. Hark, 2026-12-24.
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

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:600]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-tags-pin-scope-"))
PROCS = []


def cli(tree, data, *args):
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
    r = subprocess.run([sys.executable, str(Path(tree) / "proxy" / "ferry_tag.py"), "--data", str(data), *args],
                       capture_output=True, text=True, timeout=30, env=env)
    return r.returncode, r.stdout + r.stderr


def queue(tree, data, *args):
    rc, out = cli(tree, data, *args)
    return rc, (out.split()[1].rstrip(":") if rc == 0 and out.startswith("queued ") else None)


def page_chars(m):
    return len(json.dumps(m.get("content", ""), ensure_ascii=False))


def est(group):
    return sum(page_chars(m) for m in group) // 4


def tool_group(nonce, body_chars, tid):
    return [{"role": "user", "content": f"{nonce} please read the guide " + "g" * body_chars},
            {"role": "assistant", "content": [{"type": "text", "text": "reading"},
                                              {"type": "tool_use", "id": tid, "name": "Read",
                                               "input": {"file_path": f"/srv/{nonce}.md"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid,
                                          "content": f"GUIDE {nonce} " + "c" * 40}]},
            {"role": "assistant", "content": [{"type": "text", "text": f"read {nonce}"}]}]


def plain(n, tag, chars=560):
    out = []
    for i in range(n):
        out.append({"role": "user", "content": f"{tag}{i} " + ("lorem ipsum " * (chars // 12))})
        out.append({"role": "assistant", "content": [{"type": "text", "text": f"ok {tag}{i}"}]})
    return out


def payload(msgs):
    return {"model": "claude-opus-4-1", "max_tokens": 64, "stream": True, "messages": msgs}


PIN_A = tool_group("PINA", 5900, "toolu_pina")             # ~1,500 est
PIN_B = tool_group("PINB", 3900, "toolu_pinb")             # ~1,000 est
PIN_A2 = tool_group("PINC", 3900, "toolu_pinc")            # ~1,000 est, in A only
HA = plain(3, "a") + PIN_A + PIN_A2 + plain(3, "aa") + [{"role": "user", "content": "event a"}]
HB = plain(3, "b") + PIN_B + plain(3, "bb") + [{"role": "user", "content": "event b"}]
SA, SB = "sess-scope-A", "sess-scope-B"
BLOCK = {"enabled": True, "pin_budget_tokens": 2000, "flush_seconds": 3600, "capacity_margin_tokens": 1000}


def run(name, tree):
    rec = tp.Recorder()
    px = tp.start_proxy(root, name, dict(BLOCK, kill_switch=str(root / name / "ks")), rec.port, PROCS, tree=tree)
    out = {}
    tp.send(px.port, payload(HA), session=SA)
    _rc, o1 = queue(tree, px.data, "pin", "--grep", "PINA")
    tp.send(px.port, payload(HA), session=SA)
    out["s1"] = cli(tree, px.data, "status", o1)
    out["h_a"] = tp.health(px.port)["tags"]
    tp.send(px.port, payload(HB), session=SB)                # B is the live session now
    out["h_b0"] = tp.health(px.port)["tags"]
    out["quota0"] = cli(tree, px.data, "quota")              # before any op in B
    _rc, o2 = queue(tree, px.data, "pin", "--grep", "PINB")
    tp.send(px.port, payload(HB), session=SB)
    out["s2"] = cli(tree, px.data, "status", o2)
    out["h_b"] = tp.health(px.port)["tags"]
    out["quota"] = cli(tree, px.data, "quota")
    tp.send(px.port, payload(HA), session=SA)                # back in A
    out["h_a2"] = tp.health(px.port)["tags"]
    _rc, o3 = queue(tree, px.data, "pin", "--grep", "PINC")  # A's own pins: 1,500 + 1,000 > 2,000
    tp.send(px.port, payload(HA), session=SA)
    out["s3"] = cli(tree, px.data, "status", o3)
    out["pins"] = json.loads((px.data / "tags.json").read_text(encoding="utf-8")).get("pins") or {}
    px.stop()
    return out


def claim(r):
    return r["s1"][0] == 0 and r["s2"][0] == 0 and r["h_b"].get("pinned_est") == est(PIN_B)


try:
    ea, eb = est(PIN_A), est(PIN_B)
    print(f"P1 a pin of session A ({ea} est) does not spend session B's cap (2,000); B pins {eb} est")
    r = run("p1", REPO)
    check("P1: A's pin applied (status 0); /health.tags.pinned_est == its est in A",
          r["s1"][0] == 0 and r["h_a"].get("pinned_est") == ea, (r["s1"], r["h_a"].get("pinned_est")))
    check("P1: in B (A's pages not in its history) pinned_est == 0, pinned_total == A's est, the pin kept",
          r["h_b0"].get("pinned_est") == 0 and r["h_b0"].get("pinned_total") == ea and r["h_b0"].get("pins") == 1,
          {k: r["h_b0"].get(k) for k in ("pinned_est", "pinned_total", "pins", "pins_live")})
    check("P1: `ferry_tag.py quota` in B BEFORE any op there already reads 0 live, A's est in the total",
          "pinned 0 / cap 2,000" in r["quota0"][1] and f"pinned_total {ea:,} across" in r["quota0"][1], r["quota0"])
    check(f"P1: B's pin ({eb} est) is APPLIED although the store's total would be {ea + eb} > 2,000",
          r["s2"][0] == 0 and '"outcome": "applied"' in r["s2"][1], r["s2"])
    check("P1: /health in B: pinned_est == B's pin only, pinned_total == both, pins_live 1 of 2",
          r["h_b"].get("pinned_est") == eb and r["h_b"].get("pinned_total") == ea + eb
          and r["h_b"].get("pins") == 2 and r["h_b"].get("pins_live") == 1,
          {k: r["h_b"].get(k) for k in ("pinned_est", "pinned_total", "pins", "pins_live")})
    check("P1: `ferry_tag.py quota` prints the live number and the total",
          r["quota"][0] == 0 and f"pinned {eb:,} / cap 2,000" in r["quota"][1]
          and f"pinned_total {ea + eb:,} across sessions" in r["quota"][1], r["quota"])
    check("P1: back in A, pinned_est == A's pin again (pins persist across sessions)",
          r["h_a2"].get("pinned_est") == ea and r["h_a2"].get("pinned_total") == ea + eb, r["h_a2"])
    check("P2: the cap still holds for a history's OWN pins: A's second pin (1,500 + 1,000 > 2,000) is "
          "refused:budget (status 3)", r["s3"][0] == 3 and "refused:budget" in r["s3"][1], r["s3"])
    check("P2: two pins in the store after the refusal (A's and B's)", len(r["pins"]) == 2, list(r["pins"]))

    print("CONTROL from HISTORY: the tree before per-request pin counting")
    htree, hsha = tp.history_tree_before(root, "before-scope", "_pinned_total", "proxy/ferry_tags.py")
    check("CONTROL setup: a before-tree from history (git log -S _pinned_total, its parent)",
          htree is not None, hsha)
    if htree is not None:
        print(f"  (control tree: {hsha})")
        rc_ = run("p1-hist", htree)
        check("CONTROL (must FAIL P1): A's stale pin spends B's cap: B's pin is refused:budget",
              not claim(rc_) and rc_["s2"][0] == 3 and "refused:budget" in rc_["s2"][1], (rc_["s2"], rc_["h_b"]))
finally:
    tp.stop_all(PROCS)
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)
print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
