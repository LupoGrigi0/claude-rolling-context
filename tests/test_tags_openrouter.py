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
  * T24's table (review M4: no single pass bar): a realistic Claude Code FRAME (system + tools,
    ~25k and ~50k tokens) x HISTORY (~100k, 300k, 600k tokens); per cell the measured tokens_in
    (the stub's message_delta count, recorded as context_tokens) of the SAME heartbeat on FULL
    context (kill switch on) and on minimal, the measured ratio, and the model (F+E)/(F+H) with
    F, H, E stated (frame, full body's messages, minimal body's messages). The claim per cell:
    the minimal body is the 5-message selection and minimal < full. The table is printed.
CONTROLS (must fail the claim): the tree before stage 4 (from history, git log -S): the same
heartbeat ships the whole history at ~1.0 of full; a plant without the strip's cache_control scrub leaves cache_control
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
# T24's evidence (review M4): no single pass bar. A table over a realistic Claude Code FRAME
# (system + tools: ~25k and ~50k tokens) x HISTORY (~100k, 300k, 600k tokens of messages); per cell
# the measured tokens_in of the heartbeat on FULL context and on minimal, their ratio, and the
# model ratio (F + E) / (F + H) (F frame, E the minimal body's messages, H the full body's). The
# claim, per cell: minimal < full.
FRAMES = (25000, 50000)
HISTORIES = (100000, 300000, 600000)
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


def frame_text(tokens):
    """A system prompt that brings system + tools to about `tokens` (chars/4), Claude Code-shaped:
    prose instructions, after the billing header (which the strip removes)."""
    want = max(0, tokens * 4 - len(json.dumps(fx.TOOLS_MAIN)) - 200)
    unit = "You are a careful mind; read the pilots guide, answer the keepalive, keep the house in order. "
    return "You are a mind. " + (unit * (want // len(unit) + 1))[:want]


def pl_of(hist, system=True, frame=None):
    p = {"model": MODEL, "max_tokens": 16, "stream": True, "tools": fx.TOOLS_MAIN, "messages": hist}
    if system:
        p["system"] = [dict(BILLING), {"type": "text", "text": frame or "You are a mind.", "cache_control": dict(CC)}]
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


def setup(m, big=0, frame=None, big_chars=1100):
    m.hist = work(3, "w", 600) + (work(big, "big", big_chars) if big else []) + GUIDE + work(2, "x", 600) + TODO \
        + fx.ring_group("r1") + fx.ring_group("r2") + [u("tag the heartbeat pages")]
    send(m, pl_of(m.hist, frame=frame))
    ops = [m.queue("add", "for:heartbeat", "--grep", "PILOTS-GUIDE")[0],
           m.queue("add", "for:heartbeat", "--grep", "TODO-LIST")[0]]
    m.hist += [a("queued"), u("carry on")]
    got = send(m, pl_of(m.hist, frame=frame))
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

    # ---- T24 (review M4): the table, frame x history ----
    def tok(obj):
        return len(json.dumps(obj)) // 4

    def ratio_run(name, frame_tokens, hist_tokens, tree=REPO):
        """One cell. -> dict: F, H, E (measured on the stub's bodies, chars/4 like its count), the
        measured tokens_in full / minimal and both ratios."""
        mm = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=4000000, target=3000000)
        frame = frame_text(frame_tokens)
        groups = max(1, hist_tokens // 1030)              # work(n, ..., 4000): ~1,030 tokens a group
        setup(mm, big=groups, frame=frame, big_chars=4000)
        mm.hist += [u(KA, cc=True)]
        KS.parent.mkdir(parents=True, exist_ok=True)
        KS.write_text("off\n")                        # the kill switch: the heartbeat on FULL context
        gf = send(mm, pl_of(mm.hist, frame=frame))
        full = last_row(mm)
        KS.unlink()
        gm = send(mm, pl_of(mm.hist, frame=frame))     # the same request; the event is still new
        mini = last_row(mm)
        mm.stop()
        pf, pm = gf[-1]["payload"], gm[-1]["payload"]
        F = tok(pf.get("system")) + tok(pf.get("tools"))
        H, E = tok(pf["messages"]), tok(pm["messages"])
        ft, mt = int(full.get("context_tokens") or 0), int(mini.get("context_tokens") or 0)
        return {"F": F, "H": H, "E": E, "full": ft, "min": mt, "n_min": gm[-1]["n"], "n_full": gf[-1]["n"],
                "measured": (mt / ft) if ft else None, "model": (F + E) / (F + H) if (F + H) else None,
                "streams": (full.get("stream"), mini.get("stream"))}

    cells = {}
    for F in FRAMES:
        for H in HISTORIES:
            cells[(F, H)] = ratio_run(f"or-t24-{F // 1000}k-{H // 1000}k", F, H)
    print("  T24 table (tokens = chars/4 of what the stub received; F frame = system + tools after the strip,")
    print("       H = the FULL body's messages, E = the minimal body's messages; ratio = measured minimal/full;")
    print("       model = (F+E)/(F+H))")
    print(f"  {'frame~':>7} {'hist~':>7} | {'F':>7} {'H':>8} {'E':>5} | {'full':>8} {'minimal':>8} | "
          f"{'ratio':>7} {'model':>7}")
    for (F, H), c in cells.items():
        print(f"  {F:>7,} {H:>7,} | {c['F']:>7,} {c['H']:>8,} {c['E']:>5,} | {c['full']:>8,} {c['min']:>8,} | "
              f"{c['measured']:>7.4f} {c['model']:>7.4f}")
    check("T24: every cell: with the kill switch on the heartbeat went out on FULL context (stream main); the "
          "same request after it lifted went out minimal (5 messages, main:minimal:heartbeat)",
          all(c["streams"] == ("main", "main:minimal:heartbeat") and c["n_min"] == 5 for c in cells.values()),
          {k: (c["streams"], c["n_min"]) for k, c in cells.items()})
    check("T24: every cell: the minimal body is the 5-message selection AND its tokens_in < full tokens_in (no single "
          "ratio bar; the table above is the evidence)", all(c["n_min"] == 5 and c["min"] < c["full"] for c in cells.values()),
          {k: (c["min"], c["full"]) for k, c in cells.items()})
    # The fraction registered before the build (test plan, section 0: 0.10) holds where a mind is worked with: at a history of 600k, the target
    # of the fleet. Below that it is arithmetic: the frame alone is a larger share. So every cell is held to the frame, too.
    big = {k: round(c["measured"], 4) for k, c in cells.items() if k[1] == 600000}
    check(f"T24: at a history of 600k the minimal heartbeat costs less than 0.10 of the full one, with either frame: {sorted(big.values())}",
          len(big) == len(FRAMES) and all(v < 0.10 for v in big.values()), big)
    check("T24: every cell: nothing but the frame and the selection is paid for (the measured ratio is the model's (F+E)/(F+H), within 2%)",
          all(abs(c["measured"] - c["model"]) <= 0.02 * c["model"] for c in cells.values()), {k: (c["measured"], c["model"]) for k, c in cells.items()})
    check("T24: the frames and histories are the sizes the table names (F within 15% of 25k / 50k, H within 15% "
          "of 100k / 300k / 600k)", all(abs(c["F"] - F) <= 0.15 * F and abs(c["H"] - H) <= 0.15 * H
                                         for (F, H), c in cells.items()),
          {k: (c["F"], c["H"]) for k, c in cells.items()})

    # ---- CONTROLS ----
    htree, hsha = tp.history_tree_before(root, "before-stage4", "def _minimal(self, d, current_messages, validate):",
                                  "proxy/ferry_tags.py")
    check("control setup: a before-stage-4 tree from history", htree is not None, hsha)
    if htree is not None:
        hc = ratio_run("or-t24-history", FRAMES[0], HISTORIES[0], htree)
        print(f"  T24 control {hsha[:10]} (25k frame, 100k history): full {hc['full']:,} minimal {hc['min']:,} "
              f"ratio {hc['measured']:.4f}")
        check(f"CONTROL (must fail the claim): on {hsha[:10]} the cell's claim (the 5-message selection, cheaper than "
              f"full) fails: the heartbeat ships {hc['n_min']} messages at {hc['measured']:.3f} of full (only the "
              f"older ring overlaid)", not (hc["n_min"] == 5 and hc["min"] < hc["full"]) and hc["measured"] > 0.95, hc)
        check("CONTROL (must fail the 0.10 and the 2%): on the same tree", not hc["measured"] < 0.10 and abs(hc["measured"] - hc["model"]) <= 0.02 * hc["model"]
              and hc["E"] > 0.9 * hc["H"], hc)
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
