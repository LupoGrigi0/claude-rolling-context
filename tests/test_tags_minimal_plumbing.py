#!/usr/bin/env python3
r"""Ferry tags STAGE 4 `minimal`, the adversarial review's plumbing findings (2026-12-19).

Each section is one finding, tested on a REAL proxy against the recording stub, with a CONTROL
taken from HISTORY (the parent of the fix's commit, found with git log -S on a needle the fix
introduced; HEAD while uncommitted), which must FAIL the claim.

  S1  a non-Claude model behind a non-Anthropic upstream: the RAW retry after a minimal 400 and
      the T11(a) raw fallback after an overlaid 400 carry NO cache_control (the strip runs again
      on what ships after the swap).

Ports: the stub on 0, proxies on free ports. Private temp root, removed unless a check failed.
Prints "N passed, M failed". Hark, 2026-12-19.
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_min as T  # noqa: E402
from _tags_min import tp, fx, Mind, Checker, honest, u, a, KA, work  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-min-plumbing-"))
PROCS = []
KS = root / "fleet" / "tags-kill-switch"
rec = tp.Recorder(tokens_for_body=honest)
PLAIN_400 = b'{"type":"error","error":{"type":"invalid_request_error","message":"thinking signature invalid"}}'
GLM = "z-ai/glm-4.6"
CC = {"type": "ephemeral"}


def teardown():
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


# =============================================================================================
# S1: the strip runs again after the swap to raw, in both retries
# =============================================================================================
def or_events(parsed, path):
    toks = len(json.dumps(parsed)) // 4
    return [{"type": "message_start", "message": {"id": "g", "type": "message", "role": "assistant", "model": GLM,
             "content": [], "usage": {"input_tokens": None, "output_tokens": None}}},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"input_tokens": toks, "output_tokens": 2}},
            {"type": "message_stop"}]


def acc(t):
    return {"role": "assistant", "content": [{"type": "text", "text": t, "cache_control": dict(CC)}]}


def pl_glm(h):
    return {"model": GLM, "max_tokens": 16, "stream": True, "tools": fx.TOOLS_MAIN, "messages": h,
            "system": [{"type": "text", "text": "You are a mind.", "cache_control": dict(CC)}]}


def s1_run(name, tree=REPO):
    r = tp.Recorder(events_for=or_events)
    m = Mind(root, name, T.block(KS), r, PROCS, tree=tree)
    m.hist = work(4, "w", 600) + T.GUIDE + work(2, "x", 600) + [u("tag")]
    T.send(m, pl=pl_glm(m.hist))
    m.queue("add", "for:heartbeat", "--grep", "PILOTS-GUIDE")
    m.hist += [a("q"), u("carry")]
    T.send(m, pl=pl_glm(m.hist))
    m.hist += [acc("ok, carrying on (Claude Code's second marker sits on this page)")]
    m.hist += [u(KA)]
    r.statuses[:] = [(400, PLAIN_400)]
    b = len(r.got)
    T.send(m, pl=pl_glm(m.hist))
    got_min = [g for g in r.got[b:] if "count_tokens" not in g["path"]]
    r.statuses.clear()
    m.hist += [a("fresh"), u("work")]
    T.send(m, pl=pl_glm(m.hist))
    m.hist += [a("ok")]
    # T11(a): an overlaid body (an older ring removed; its reply carries a marker) 400s, curation
    # cannot shrink this history, the raw fallback ships.
    ring = fx.ring_group("q1")
    ring[1] = acc("Noted (q1).")
    m.hist += ring + fx.ring_group("q2") + [u("go")]
    r.statuses[:] = [(400, PLAIN_400)]
    b = len(r.got)
    T.send(m, pl=pl_glm(m.hist))
    got_ov = [g for g in r.got[b:] if "count_tokens" not in g["path"]]
    r.statuses.clear()
    m.stop()
    r.server.shutdown()
    return got_min, got_ov, len(m.hist)


def s1():
    print("S1: the non-Anthropic strip runs again on both raw retries")
    got_min, got_ov, n = s1_run("s1")
    check("S1 setup: minimal 400 -> the stub saw the minimal body (3) then the raw retry (whole history)",
          len(got_min) == 2 and got_min[0]["n"] == 3 and got_min[1]["n"] > 3, [g["n"] for g in got_min])
    check("S1: the raw retry after the minimal 400 carries NO cache_control (non-Claude model)",
          len(got_min) == 2 and b"cache_control" not in got_min[1]["raw"],
          got_min and got_min[-1]["raw"].count(b"cache_control"))
    check("S1 setup: T11(a): the overlaid body (ring removed) then exactly one raw retry",
          len(got_ov) == 2 and got_ov[1]["n"] == got_ov[0]["n"] + 2, [g["n"] for g in got_ov])
    check("S1: the T11(a) raw fallback carries NO cache_control", len(got_ov) == 2 and b"cache_control" not in got_ov[1]["raw"],
          got_ov and got_ov[-1]["raw"].count(b"cache_control"))
    htree, hsha = T.before(root, "before-s1", "(raw retry)\")", "proxy/server.py")
    check("S1 control setup: the tree before the fix, from history", htree is not None, hsha)
    if htree is not None:
        hm, ho, _ = s1_run("s1-history", htree)
        check(f"CONTROL (must fail the claim): on {hsha[:10]} both raw retries carry cache_control to the non-Claude model",
              len(hm) == 2 and b"cache_control" in hm[1]["raw"] and len(ho) == 2 and b"cache_control" in ho[1]["raw"],
              ([g["raw"].count(b"cache_control") for g in hm], [g["raw"].count(b"cache_control") for g in ho]))


try:
    try:
        s1()
    except tp.CouldNotLook as e:
        print(f"COULD-NOT-LOOK: {e}")
        teardown()
        sys.exit(3)
finally:
    teardown()

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
