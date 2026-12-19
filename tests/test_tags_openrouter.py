#!/usr/bin/env python3
"""T24: minimal and overlaid bodies on an OpenRouter-shaped upstream (design v1 §3.8, §7).

A REAL proxy against a stub that answers the way OpenRouter does: `message_start.usage` with
every count an explicit JSON null, the real `input_tokens` only in `message_delta.usage`, and
`cache_read_input_tokens: null` (server.py's converter path). The model is a non-Claude one
(z-ai/glm-4.6), so `_strip_for_non_anthropic` (server.py H2 -> strip) removes the billing-header
system block and EVERY cache_control marker; the client's payload carries both, as Claude Code's
does. The evidence is the stub's record of what it received.

  * a minimal heartbeat body passes through the strip intact: the stub's messages are exactly
    the selection (GUIDE + TODO + the event) with cache_control removed, nothing else; no
    cache_control anywhere in the body; the billing header gone, the rest of system kept;
  * an overlaid body (an older doorbell ring removed) passes through intact the same way;
  * a 1-2 message request is untouched: the stub's bytes are the client's bytes (sha256);
  * the null cache field records BLANK, not 0, on the minimal row (`cache_read=`);
  * tokens_in of the minimal heartbeat (the stub's message_delta count, recorded as
    context_tokens) is <= 0.10 of the SAME heartbeat on full context (pre-registered, card T24),
    the full-context figure measured on the same proxy with the kill switch on.
CONTROLS (must fail the claim): the tree before stage 4 (from history, git log -S): the same
heartbeat costs ~1.0 of full; a plant without the strip's cache_control scrub leaves cache_control
in the body (the check can see one); a plant writing 0 for an unreported cache_read writes
`cache_read=0`.

Ports: stub on 0, proxies on free ports. Temp root removed unless a check failed. Hark, 2026-12-19.
"""
import hashlib
import json
import re
import shutil
import sys
import tempfile
import urllib.error
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
from _tags_s3 import Mind, Checker, work  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-openrouter-"))
PROCS = []
KS = root / "fleet" / "tags-kill-switch"
KA = fx.KEEPALIVE["prompt"]
MODEL = "z-ai/glm-4.6"
RATIO = 0.10                       # pre-registered (card T24): tokens_in minimal / full
HB = {"name": "heartbeat",
      "match": {"role": "user", "text_prefix": ["[keepalive check]"], "only_content": True, "reply_tools": "any"},
      "policy": "minimal", "context": ["for:heartbeat"],
      "loop_tools": [{"tool": "Bash", "command_regex": "^" + re.escape(fx.KEEPALIVE["reply_command"]) + "$",
                      "command_exact": [fx.KEEPALIVE["reply_command"]]}]}
BLOCK = {"enabled": True, "kill_switch": str(KS), "capacity_margin_tokens": 1000,
         "rules": [{"name": "keepalive-check", "prompt": KA}, HB]}
BILLING = {"type": "text", "text": "x-anthropic-billing-header: cc_version=2.1.285; cc_entrypoint=cli"}
CC = {"type": "ephemeral"}


def teardown():
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


def or_events(parsed, path):
    """OpenRouter's shape: nulls in message_start, the count in message_delta (chars/4 of the
    whole body it received), cache_read null."""
    toks = len(json.dumps(parsed)) // 4
    return [{"type": "message_start", "message": {"id": "gen-1", "type": "message", "role": "assistant", "model": MODEL,
             "content": [], "usage": {"input_tokens": None, "output_tokens": None,
                                      "cache_creation_input_tokens": None, "cache_read_input_tokens": None}}},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"},
             "usage": {"input_tokens": toks, "output_tokens": 2, "cache_read_input_tokens": None}},
            {"type": "message_stop"}]


def u(text, cc=False):
    b = {"type": "text", "text": text}
    if cc:
        b["cache_control"] = dict(CC)
    return {"role": "user", "content": [b]}


def a(text):
    return {"role": "assistant", "content": [{"type": "text", "text": text}]}


def strip_cc(obj):
    if isinstance(obj, dict):
        return {k: strip_cc(v) for k, v in obj.items() if k != "cache_control"}
    if isinstance(obj, list):
        return [strip_cc(v) for v in obj]
    return obj


GUIDE = [u("PILOTS-GUIDE: a keepalive is one stat and one short line.", cc=True), a("Understood the guide.")]
TODO = [u("TODO-LIST for heartbeats: nothing pending."), a("Noted the todo list.")]


def pl_of(hist, system=True):
    p = {"model": MODEL, "max_tokens": 16, "stream": True, "tools": fx.TOOLS_MAIN, "messages": hist}
    if system:
        p["system"] = [dict(BILLING), {"type": "text", "text": "You are a mind.", "cache_control": dict(CC)}]
    return p


def nrows(m):
    return sum(1 for r in tp.rows_of(m.data) if r["event"] in ("request", "error", "probe"))


def send(m, pl, session="sess-or"):
    before, n0 = len(m.rec.got), nrows(m)
    tp.send(m.px.port, pl, session=session)
    tp.wait_until(lambda: nrows(m) > n0, timeout=20)
    return [g for g in m.rec.got[before:] if "count_tokens" not in g["path"]]


def last_row(m):
    rs = [r for r in tp.rows_of(m.data) if r["event"] == "request"]
    return rs[-1] if rs else {}


def setup(m, big=0):
    m.hist = work(3, "w", 600) + (work(big, "big", 1100) if big else []) + GUIDE + work(2, "x", 600) + TODO \
        + fx.ring_group("r1") + fx.ring_group("r2") + [u("tag the heartbeat pages")]
    send(m, pl_of(m.hist))
    ops = [m.queue("add", "for:heartbeat", "--grep", "PILOTS-GUIDE")[0],
           m.queue("add", "for:heartbeat", "--grep", "TODO-LIST")[0]]
    m.hist += [a("queued"), u("carry on")]
    got = send(m, pl_of(m.hist))
    m.hist += [a("carrying on")]
    return [m.status(o)[0] for o in ops], got


try:
    rec = tp.Recorder(events_for=or_events)
    try:
        m = Mind(root, "or", BLOCK, rec, PROCS)
    except tp.CouldNotLook as e:
        print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
    st, got = setup(m)
    check("setup: two add for:heartbeat ops applied (status 0)", st == [0, 0], st)
    # ---- the overlaid body (the setup's consuming request: ring r1 removed, r2 the resident one) ----
    sent = m.hist[:-1]
    want = [x for x in sent if x not in fx.ring_group("r1")]
    sb = got[-1]
    check("T24: an OVERLAID body (the older ring removed) passes the strip intact: the stub's messages are "
          "exactly the client's minus that ring, cache_control removed, nothing else",
          sb["n"] == len(sent) - 2 and sb["messages"] == strip_cc(want), (sb["n"], len(sent)))
    check("T24: the overlaid body carries no cache_control anywhere and no billing header (non-Claude model)",
          b"cache_control" not in sb["raw"] and b"x-anthropic-billing-header" not in sb["raw"], sb["raw"][:120])
    # ---- the minimal heartbeat ----
    m.hist += [u(KA, cc=True)]
    pl = pl_of(m.hist)
    got = send(m, pl)
    sb = got[-1]
    want = GUIDE + TODO + [u(KA, cc=True)]
    check("T24: the minimal heartbeat body passes the strip intact: exactly GUIDE + TODO + the event "
          "(5 messages), cache_control removed, nothing composed", sb["n"] == 5 and sb["messages"] == strip_cc(want),
          (sb["n"], [str(x)[:50] for x in sb["messages"]]))
    check("T24: no cache_control anywhere in the minimal body (system, tools, messages)",
          b"cache_control" not in sb["raw"], sb["raw"][:200])
    check("T24: the billing-header system block is gone and the rest of system is kept (cache_control removed)",
          sb["payload"].get("system") == [{"type": "text", "text": "You are a mind."}], sb["payload"].get("system"))
    exp = dict(json.loads(json.dumps(pl)))
    exp["system"] = [{"type": "text", "text": "You are a mind."}]
    exp["messages"] = want
    check("T24: byte for byte: the stub's sha256 == sha256 of the client's payload with the selection as "
          "messages, after the strip (nothing Ferry composed survives or is added)",
          sb["sha"] == hashlib.sha256(json.dumps(strip_cc(exp)).encode()).hexdigest(), sb["sha"][:16])
    r = last_row(m)
    check("T24: the minimal row records cache_read= BLANK (null from the upstream), not 0, and its tokens from "
          "message_delta", "cache_read=" in tp.marks(r) and r.get("stream") == "main:minimal:heartbeat"
          and int(r.get("context_tokens") or 0) == len(json.dumps(sb["payload"])) // 4,
          (r.get("note"), r.get("context_tokens"), len(json.dumps(sb["payload"])) // 4))
    # ---- 1-2 message request untouched ----
    short = {"model": MODEL, "max_tokens": 16, "stream": True, "tools": fx.TOOLS_MAIN, "messages": [u(KA)]}
    got = send(m, short, session="sess-or-short")
    check("T24: a 1-message request is untouched: the stub's bytes ARE the client's (sha256), no rule acted",
          got[-1]["sha"] == hashlib.sha256(json.dumps(short).encode()).hexdigest() and got[-1]["n"] == 1,
          got[-1]["n"])
    two = dict(short, messages=[
        {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_or_1", "name": "Bash",
                                           "input": {"command": fx.KEEPALIVE["reply_command"]}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_or_1", "content": "age_s=3"}]}])
    got = send(m, two, session="sess-or-short2")
    check("T24: a 2-message request is untouched (sha256)",
          got[-1]["sha"] == hashlib.sha256(json.dumps(two).encode()).hexdigest() and got[-1]["n"] == 2, got[-1]["n"])
    m.stop()

    # ---- the tokens_in ratio on a large history ----
    def ratio_run(name, tree=REPO):
        mm = Mind(root, name, BLOCK, rec, PROCS, tree=tree)
        setup(mm, big=300)
        mm.hist += [u(KA, cc=True)]
        KS.parent.mkdir(parents=True, exist_ok=True)
        KS.write_text("off\n")                        # the kill switch: the heartbeat on FULL context
        send(mm, pl_of(mm.hist))
        full = last_row(mm)
        KS.unlink()
        g = send(mm, pl_of(mm.hist))                  # the same request; the event is still new (off marks nothing)
        mini = last_row(mm)
        mm.stop()
        return int(full.get("context_tokens") or 0), int(mini.get("context_tokens") or 0), g[-1]["n"], full, mini

    f_tok, m_tok, n_min, full, mini = ratio_run("or-ratio")
    ratio = m_tok / f_tok if f_tok else None
    print(f"  T24 tokens_in: full-context heartbeat {f_tok:,}, minimal heartbeat {m_tok:,}, ratio {ratio:.4f} "
          f"(pre-registered <= {RATIO})")
    check("T24: with the kill switch on the heartbeat went out on FULL context (stream main); the same request "
          "after it lifted went out minimal (5 messages, main:minimal:heartbeat)",
          full.get("stream") == "main" and mini.get("stream") == "main:minimal:heartbeat" and n_min == 5,
          (full.get("stream"), mini.get("stream"), n_min))
    check(f"T24: tokens_in of the minimal heartbeat <= {RATIO} of the full-context heartbeat",
          ratio is not None and ratio <= RATIO, ratio)

    # ---- CONTROLS ----
    htree, hsha = tp.history_tree(root, "before-stage4", "def _minimal(self, d, current_messages, validate):",
                                  "proxy/ferry_tags.py")
    check("control setup: a before-stage-4 tree from history", htree is not None, hsha)
    if htree is not None:
        hf, hm, hn, _f, _m = ratio_run("or-ratio-history", htree)
        hr = hm / hf if hf else None
        check(f"CONTROL (must fail the claim): on {hsha[:10]} the same heartbeat costs {hr:.3f} of full context "
              f"(> {RATIO})", hr is not None and hr > RATIO and hn > 5, (hr, hn))
    SCRUB = '            if isinstance(b, dict) and b.pop("cache_control", None) is not None:\n'
    ctree, problems = tp.plant_tree(root, "plant-noscrub", {"proxy/server.py": [
        (SCRUB, '            if isinstance(b, dict) and b.get("cache_control", None) is not None and False:  # PLANTED\n')]})
    check("control setup: the strip's cache_control scrub occurs exactly once", not problems, problems)
    if not problems:
        mc = Mind(root, "or-noscrub", BLOCK, rec, PROCS, tree=ctree)
        setup(mc)
        mc.hist += [u(KA, cc=True)]
        g = send(mc, pl_of(mc.hist))
        check("CONTROL (must fail the claim): without the scrub the minimal body carries cache_control "
              "(the check can see one)", g[-1]["n"] == 5 and b"cache_control" in g[-1]["raw"], g[-1]["n"])
        mc.stop()
    ZERO = "    return [f\"cache_read={'' if cache_read is None else cache_read}\",\n"
    ztree, problems = tp.plant_tree(root, "plant-zero", {"proxy/server.py": [
        (ZERO, "    return [f\"cache_read={0 if cache_read is None else cache_read}\",  # PLANTED\n")]})
    check("control setup: the cache_read mark occurs exactly once", not problems, problems)
    if not problems:
        mz = Mind(root, "or-zero", BLOCK, rec, PROCS, tree=ztree)
        setup(mz)
        mz.hist += [u(KA, cc=True)]
        send(mz, pl_of(mz.hist))
        r = last_row(mz)
        check("CONTROL (must fail the claim): a writer that turns null into 0 writes cache_read=0 on the "
              "minimal row", "cache_read=0" in tp.marks(r) and r.get("stream") == "main:minimal:heartbeat",
              r.get("note"))
        mz.stop()
finally:
    teardown()

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
