#!/usr/bin/env python3
"""Ferry tags STAGE 4, `minimal`: a declared event answered on a small context (design v1 §3.8).

Card rows T9, T10, T11 (a)+(b), U3, T7(b), T8(b), T39 (fake-upstream half). The real-API
half of T23(b) (shapes 3-5 on Opus with thinking on) is NOT here: it comes after, by Forge.

Everything is a REAL proxy (python3 server.py) against a recording stub upstream, driven the
way a mind drives it: send the history, run proxy/ferry_tag.py from "the Bash tool", send the
next request. The evidence is what the stub RECEIVED (its body, counted and sha256'd), the
proxy's files (tags.json, tags.receipts.jsonl, metrics.csv) and /health; never what the proxy
says about itself.

The mind's config is the design's §9 heartbeat rule, verbatim: text_prefix "[keepalive check]"
(its fixed body is the per-mind keepalive-check prompt, Forge's real one from the fixture),
context for:heartbeat, loop_tools = ONE Bash command predicate (the stat/echo-age of
keepalive.last). The working set is tagged with `ferry_tag.py add for:heartbeat --grep ...`.

  T9    the event turn ships system + tools + its tagged pages only, in order, then the event:
        the stub's body is counted (5 messages) and its sha256 equals the sha256 of the client's
        own payload with `messages` replaced by that SELECTION (nothing composed, byte for byte);
        a private page tagged for:heartbeat is excluded, an untagged pinned group is excluded;
        the row is stream main:minimal:heartbeat; no landing, no trigger, no `<6` gate row;
        ws_oversize falls back to FULL with a tag row; a non-main owner is never minimal.
        A tagged group CURATION ALREADY SWEPT (behind the prefix, a pointer in the index) still rides
        the minimal body, byte-identical to its archive record: it is taken from the raw history the
        client resends, by page key. CONTROL: a plant that skips groups behind the prefix ships FULL.
        (Re-reading it from the ARCHIVE, for a history that no longer carries it, is not built: a
        printed FINDING; that request goes out FULL with a `ws: page unavailable` row. A second
        FINDING: after a /compact the ledger keeps the old history's occurrence counts, so the first
        identical keepalives read as already seen and go out FULL with no row.)
        CONTROLS: the tree BEFORE stage 4 (from history: the parent of the commit that introduced
        `_minimal`, via git log -S) sends the whole history; a plant that drops the private
        exclusion puts the private page on the minimal body.
  T10   the tool loop stays minimal while every tool_use is in loop_tools; `hacs read` (Bash, not
        the predicate) breaks out: FULL from that request on, receipt `minimal: broke out on
        Bash:command`, still FULL on a later in-loop stat in the same group; a ring riding in the
        tool_result message breaks out `on message-content`; the pages produced while minimal keep
        `produced-on:minimal:heartbeat` after the break-out; past minimal_max_tool_steps a tag row
        says so and the loop stays minimal; the first request after the stretch is an ordinary
        full-history request. CONTROL: a plant without the break-out keeps `hacs read` minimal.
  T11   (b) a 400 on the minimal body: exactly one retry with the RAW body (no overlay, no
        minimal), receipt `...; raw via F13`, alarm `tags: overlay dropped on retry`, the row is
        main-chain, nothing opened; a second 400 never brings a second minimal attempt. The
        break-out continuation's 400 is receipted `minimal: broke out on <tool>; raw via F13`.
        (a) a non-size 400 on an OVERLAID body that curation cannot shrink: one retry with the raw
        body + the alarm. CONTROLS: plants without each retry.
  U3    the main chain's (context_tokens, tokens_in) series is identical with and without the
        interleaved minimal heartbeats. CONTROL: a plant without the `|minimal` stream suffix.
        The key itself: metrics.py is instrumented (in a copy) to write each delta-chain key it is
        handed; a heartbeat's is `<the main rows' key>|minimal:heartbeat`, exactly.
  T7(b) a count_tokens probe of the heartbeat's history first: the turn after it is still minimal.
  T8(b) three byte-identical keepalives: three minimal requests (occurrence-counted ledger).
  Kill switch mid-stretch: the next request is FULL; after it lifts the loop does not re-enter
        minimal (`gap`).
  T39   heartbeat cache math on a fake longest-common-prefix cache WITH A TTL (Hark's model of a
        prefix cache, NOT the API's; review M5): four policies (carry / remove / minimal / both),
        each run once on the proxy, the stub's received bodies priced at TTL 5 min and 1 h as
        uncached + 1.25 x cache_creation + 0.1 x cache_read (the weights are printed); the CSV
        goes to tests/out/heartbeat_cache_math.csv; the costed table must print. The model's
        main-chain expiry: under (iii) an idle stretch (80 min of heartbeats) longer than the TTL
        makes the next main turn pay creation on all but the frame; under (i) the full-history
        heartbeats keep it live. Consecutive minimal events read their whole body (1 h). Which
        policy wins on the real API is NOT claimed: "real-API run required (Forge)". CONTROL: an
        early marker (a per-request nonce in the system text) collapses cache_read to the prefix
        before it, or the run is NO VERDICT.

Ports: the stubs on 0, proxies on free ports. Private temp root, removed at exit unless a check
failed. Prints "N passed, M failed". Hark, 2026-12-19.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
from _tags_s3 import Mind, Checker, honest, work  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-minimal-"))
PROCS = []
KS = root / "fleet" / "tags-kill-switch"
KA = fx.KEEPALIVE["prompt"]
KCMD = fx.KEEPALIVE["reply_command"]
# The in-loop command, verbatim (`command_exact`, stage-4 review M3), plus the same command as an
# anchored literal `command_regex` so a history tree from before M3 loads the same config.
STAT_RE = "^" + __import__("re").escape(KCMD) + "$"
HB = {"name": "heartbeat",
      "match": {"role": "user", "text_prefix": ["[keepalive check]"], "only_content": True, "reply_tools": "any"},
      "policy": "minimal", "context": ["for:heartbeat"],
      "loop_tools": [{"tool": "Bash", "command_regex": STAT_RE, "command_exact": [KCMD]}]}
KEEP = {"name": "keepalive-check", "prompt": KA}


def block(**extra):
    b = {"enabled": True, "kill_switch": str(KS), "capacity_margin_tokens": 1000, "set_op_max_per_window": 50,
         "minimal_max_tool_steps": 2, "rules": [KEEP, HB]}
    b.update(extra)
    return b


def teardown():
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


# ---- builders ---------------------------------------------------------------------------------
def u(text):
    return {"role": "user", "content": [{"type": "text", "text": text}]}


def a(text):
    return {"role": "assistant", "content": [{"type": "text", "text": text}]}


def use(tid, cmd=KCMD, **kw):
    return {"role": "assistant", "content": [{"type": "tool_use", "id": tid, "name": "Bash",
                                              "input": dict({"command": cmd, "description": "Check keepalive age"}, **kw)}]}


def result(tid, out="age_s=14", extra_text=None):
    c = [{"type": "tool_result", "tool_use_id": tid, "content": out}]
    if extra_text is not None:
        c.append({"type": "text", "text": extra_text})
    return {"role": "user", "content": c}


GUIDE = [u("PILOTS-GUIDE: a keepalive is answered with one stat of keepalive.last and one short line."),
         a("Understood the pilots guide.")]
TODO = [u("TODO-LIST for heartbeats: nothing pending."), a("Noted the heartbeat todo list.")]
SECRET = [u("SECRET-DIARY: the dungeon master's private notes for tonight."), a("Kept the diary private.")]
PINNED = [u("PINNED-NOTE: the players' names are Thorin and Mab."), a("Pinned the player names.")]


def base():
    return (work(3, "w", 600) + GUIDE + work(2, "x", 600) + TODO + SECRET + PINNED + work(2, "y", 600)
            + [u("please tag the heartbeat pages")])


def stub_body(rec):
    return rec.last["messages"]


def expected_sha(pl, wire):
    """The sha256 of exactly what server.py forwards when `messages` is `wire`: the client's own
    payload, json round-tripped (key order kept), with messages replaced (json.dumps defaults)."""
    p = json.loads(json.dumps(pl))
    p["messages"] = json.loads(json.dumps(wire))
    return hashlib.sha256(json.dumps(p).encode()).hexdigest()


def nrows(m):
    return sum(1 for r in tp.rows_of(m.data) if r["event"] in ("request", "error", "probe"))


def wait_row(m, n0, timeout=20):
    """The proxy writes its request row AFTER the relay: wait for it, never race it."""
    tp.wait_until(lambda: nrows(m) > n0, timeout=timeout)


def send(m, session="sess-min", path="/v1/messages?beta=true", headers=None, pl=None):
    pl = pl if pl is not None else fx.payload(m.hist)
    before = len(m.rec.got)
    n0 = nrows(m)
    try:
        body = tp.send(m.px.port, pl, path=path, session=session, extra_headers=headers)
    except urllib.error.HTTPError:
        wait_row(m, n0, timeout=2)       # a relayed 400 writes no request row
        raise
    wait_row(m, n0)
    got = [g for g in m.rec.got[before:] if "count_tokens" not in g["path"]]
    return pl, got, body


def is_full(g, hist, tail):
    """The stub's body is a FULL-history body: it starts where the client's history starts (a
    minimal body starts with the working set) and ends with the client's last `tail` pages
    verbatim (the open group). Older keepalive groups may have left it as a declared kind."""
    ms = g["messages"]
    return (len(ms) > 7 and ms[0] == json.loads(json.dumps(hist[0]))
            and ms[-tail:] == json.loads(json.dumps(hist[-tail:])))


def req_rows(m):
    return [r for r in m.rows("request")]


def min_rows(m):
    return [r for r in m.tag_rows("minimal")]


def receipts_min(m):
    return [r for r in (m.side().get("receipts") or []) if r.get("op") == "minimal"]


def labelled(m):
    return {k for k, b in (m.side().get("bindings") or {}).items()
            if "produced-on:minimal:heartbeat" in (b.get("tags") or [])}


def keys_of(msgs):
    import ferry_tags as ft
    from pagekey import hash_messages
    return ft.Tags.page_keys_of(hash_messages(msgs))


def history_tree(name):
    return tp.history_tree_before(root, name, "def _minimal(self, d, current_messages, validate):", "proxy/ferry_tags.py")


def setup_mind(m, session="sess-min"):
    """Send the base history, queue the working set (+ a private page tagged for:heartbeat and an
    untagged pin), send the consuming request. -> the op statuses."""
    m.hist = base()
    send(m, session)
    ops = [m.queue("add", "for:heartbeat", "--grep", "PILOTS-GUIDE")[0],
           m.queue("add", "for:heartbeat", "--grep", "TODO-LIST")[0],
           m.queue("add", "private", "--grep", "SECRET-DIARY")[0],
           m.queue("add", "for:heartbeat", "--grep", "SECRET-DIARY")[0],
           m.queue("pin", "--grep", "PINNED-NOTE")[0]]
    m.hist += [a("queued the tags"), u("carry on")]
    send(m, session)
    m.hist += [a("carrying on")]
    return [m.status(o)[0] for o in ops]


def hb_cycle(m, n, session="sess-min", steps=1, close=True):
    """One heartbeat: the event, `steps` in-loop stats, the closing reply, then a new work turn
    (sent: the first full-history request after the stretch). -> [(label, n_received)]."""
    out = []
    m.hist += [u(KA)]
    _pl, got, _ = send(m, session)
    out.append(("event", got[-1]["n"] if got else None))
    for s in range(steps):
        tid = f"toolu_hb{n}_{s}"
        m.hist += [use(tid), result(tid)]
        _pl, got, _ = send(m, session)
        out.append((f"step{s + 1}", got[-1]["n"] if got else None))
    if close:
        m.hist += [a("Keepalive is fresh; nothing to do."), u(f"work item {n}")]
        _pl, got, _ = send(m, session)
        out.append(("after", got[-1]["n"] if got else None))
        m.hist += [a(f"did work item {n}")]
    return out


try:
    rec = tp.Recorder(tokens_for_body=honest)
    # =========================================================================================
    print("T9: the event turn ships system + tools + its tagged pages only, then the event")
    # =========================================================================================
    try:
        m = Mind(root, "m", block(), rec, PROCS)
    except tp.CouldNotLook as e:
        print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
    st = setup_mind(m)
    check("setup: the five ops (2 x add for:heartbeat, add private, add for:heartbeat on the private page, pin) "
          "are applied (status 0 each)", st == [0, 0, 0, 0, 0], st)
    m.hist += [u(KA)]
    pl, got, body = send(m)
    want = GUIDE + TODO + [u(KA)]
    sb = got[-1]
    check("T9: ONE upstream POST; the stub received 5 messages = GUIDE (2) + TODO (2) + the event, in ord order",
          len(got) == 1 and sb["n"] == 5 and sb["messages"] == want, ([g["n"] for g in got], sb["n"]))
    check("T9: system and tools are UNCHANGED (the stub's equal the client's, byte for byte as JSON)",
          json.dumps(sb["payload"].get("system")) == json.dumps(pl["system"])
          and json.dumps(sb["payload"].get("tools")) == json.dumps(pl["tools"])
          and len(sb["payload"]["tools"]) == len(fx.TOOLS_MAIN), len(sb["payload"].get("tools") or []))
    check("T9: nothing composed: sha256 of the stub's body == sha256 of the client's payload with messages "
          "replaced by the selection (no framing pair, no marker, no assistant text Ferry wrote)",
          sb["sha"] == expected_sha(pl, want), (sb["sha"][:16], expected_sha(pl, want)[:16]))
    check("T9: the private page (tagged private AND for:heartbeat) is NOT on the minimal body; the untagged "
          "pinned group is not either", not any("SECRET-DIARY" in json.dumps(x) for x in sb["messages"])
          and not any("PINNED-NOTE" in json.dumps(x) for x in sb["messages"]), [str(x)[:60] for x in sb["messages"]])
    rr = req_rows(m)[-1]
    check("T9/U3: the request row is stream main:minimal:heartbeat and its note says minimal=heartbeat, "
          "minimal_body=5", rr.get("stream") == "main:minimal:heartbeat" and "minimal=heartbeat" in tp.marks(rr)
          and "minimal_body=5" in tp.marks(rr), (rr.get("stream"), rr.get("note")))
    mr = min_rows(m)[-1] if min_rows(m) else {}
    check("T9: one `tag` row op=minimal `applied minimal rule=heartbeat ... ws_groups=2 ... body=5 ... "
          "private_excluded=1` on the minimal stream",
          "applied minimal rule=heartbeat" in (mr.get("note") or "") and "ws_groups=2" in mr.get("note", "")
          and "body=5 of" in mr.get("note", "") and "private_excluded=1" in mr.get("note", "")
          and mr.get("stream") == "main:minimal:heartbeat", mr)
    rc = receipts_min(m)
    check("T9: the RECEIPT (not the wire) says the event was answered on minimal context",
          any(r.get("outcome") == "applied: answered on minimal context" for r in rc), rc[-2:])
    gates = [r for r in m.rows("gate") if "only" in (r.get("note") or "") and "messages" in (r.get("note") or "")]
    check("T9: no `skipped: only N messages` gate row, no curation, no landing for the minimal request "
          "(H7 skips the trigger block and the <6 branch)",
          not gates and m.curations() == 0, (len(gates), m.curations()))
    side = m.side()
    om = list((side.get("open_minimal") or {}).values())
    check("T9: the stretch opened on the 200: open_minimal names rule heartbeat, sent_n 1",
          len(om) == 1 and om[0].get("rule") == "heartbeat" and om[0].get("sent_n") == 1, om)

    # ---- T10: the loop stays minimal while every tool_use is in loop_tools --------------------
    print("T10: the tool loop stays minimal, then the stretch ends; the label survives")
    m.hist += [use("toolu_hb1_0"), result("toolu_hb1_0")]
    pl, got, _ = send(m)
    want2 = GUIDE + TODO + m.hist[-3:]
    check("T10: the continuation (one stat in loop_tools, a pure tool_result) is minimal: 7 messages = the "
          "working set + the whole open group, sha == the selection's",
          got[-1]["n"] == 7 and got[-1]["messages"] == want2 and got[-1]["sha"] == expected_sha(pl, want2),
          got[-1]["n"])
    check("T10: its row is on the minimal stream too", req_rows(m)[-1].get("stream") == "main:minimal:heartbeat",
          req_rows(m)[-1].get("stream"))
    produced = [len(m.hist) - 2]                         # the stat tool_use: produced by the event's minimal request
    m.hist += [a("Keepalive is fresh (14 s); nothing to do."), u("next work item")]
    produced.append(len(m.hist) - 2)                     # the closing reply: produced by the continuation
    pl, got, _ = send(m)
    check("T10: the first request after the stretch is an ORDINARY full-history request: all "
          f"{len(m.hist)} messages, stream main", got[-1]["n"] == len(m.hist)
          and req_rows(m)[-1].get("stream") == "main", (got[-1]["n"], len(m.hist), req_rows(m)[-1].get("stream")))
    ks = keys_of(m.hist)
    check("T10: both pages produced on minimal context are labelled produced-on:minimal:heartbeat",
          {ks[i] for i in produced} <= labelled(m), (sorted(labelled(m)), [ks[i] for i in produced]))
    check("T10: the stretch is closed (open_minimal empty)", not (m.side().get("open_minimal") or {}),
          m.side().get("open_minimal"))
    m.hist += [a("did the next work item")]

    # ---- T10 break-out on a tool outside loop_tools ------------------------------------------
    print("T10: break-out on `hacs read` (Bash, but not the command predicate)")
    m.hist += [u(KA)]
    _pl, got, _ = send(m)
    check("break-out setup: the second keepalive event is minimal (5 messages)", got[-1]["n"] == 5, got[-1]["n"])
    m.hist += [use("toolu_hb2_0"), result("toolu_hb2_0", "age_s=12")]
    _pl, got, _ = send(m)
    check("break-out setup: its in-loop stat continuation is minimal (7)", got[-1]["n"] == 7, got[-1]["n"])
    p_hacs = len(m.hist)
    m.hist += [use("toolu_hb2_1", "hacs read 1797138855841719", description="read"),
               result("toolu_hb2_1", "from lupo: dinner at eight")]
    _pl, got, _ = send(m)
    check(f"T10: a tool_use outside loop_tools breaks out: the stub got the FULL history ({len(m.hist)} "
          "messages: raw + the open group), stream main", got[-1]["n"] == len(m.hist)
          and req_rows(m)[-1].get("stream") == "main", (got[-1]["n"], len(m.hist)))
    rc = receipts_min(m)
    check("T10: receipt `minimal: broke out on Bash:command` (the card's spelling, the tool named)",
          any(r.get("outcome") == "minimal: broke out on Bash:command" for r in rc), [r.get("outcome") for r in rc][-3:])
    check("T10: the request row carries minimal_broke_out=Bash:command",
          "minimal_broke_out=Bash:command" in tp.marks(req_rows(m)[-1]), req_rows(m)[-1].get("note"))
    m.hist += [use("toolu_hb2_2"), result("toolu_hb2_2", "age_s=13")]
    _pl, got, _ = send(m)
    check("T10: after the break-out a LATER in-loop stat in the same group is still FULL (no re-entry)",
          got[-1]["n"] == len(m.hist), (got[-1]["n"], len(m.hist)))
    ks = keys_of(m.hist)
    check("T10 (Crossing F-5): the page produced on minimal context that broke out (the `hacs read` tool_use) "
          "keeps produced-on:minimal:heartbeat after the break-out", ks[p_hacs] in labelled(m),
          (ks[p_hacs], sorted(labelled(m))))
    check("T10: a page produced on FULL context after the break-out is NOT labelled",
          ks[len(m.hist) - 2] not in labelled(m), ks[len(m.hist) - 2])
    m.hist += [a("Lupo wrote: dinner at eight."), u("work after the mail")]
    _pl, got, _ = send(m)
    check("T10: the group closed; the next request is ordinary FULL (all its pages) and the stretch is over",
          got[-1]["n"] == len(m.hist) and not (m.side().get("open_minimal") or {}),
          (got[-1]["n"], len(m.hist), m.side().get("open_minimal")))
    check("T10: the label survived the stretch ending (the record never claims that turn had full context)",
          ks[p_hacs] in labelled(m), sorted(labelled(m)))
    m.hist += [a("ok")]

    # ---- T10: a ring riding in the tool_result message ---------------------------------------
    print("T10: break-out on message-content (a ring delivered mid-turn beside the tool_result)")
    m.hist += [u(KA)]
    _pl, got, _ = send(m)
    check("message-content setup: the third keepalive event is minimal", got[-1]["n"] == 5, got[-1]["n"])
    m.hist += [use("toolu_hb3_0"), result("toolu_hb3_0", "age_s=9", extra_text=fx.ring_text(fx.ring_body(ids="777")))]
    _pl, got, _ = send(m)
    check("T10: text riding in the tool_result message breaks out: FULL", is_full(got[-1], m.hist, 3),
          (got[-1]["n"], len(m.hist)))
    check("T10: receipt `minimal: broke out on message-content`",
          any(r.get("outcome") == "minimal: broke out on message-content" for r in receipts_min(m)),
          [r.get("outcome") for r in receipts_min(m)][-3:])
    m.hist += [a("Noted the ring; keepalive fresh."), u("work after the ring")]
    send(m)
    m.hist += [a("ok")]

    # ---- T10: past minimal_max_tool_steps (2) -------------------------------------------------
    print("T10: past minimal_max_tool_steps the loop stays minimal, a tag row says so")
    seq = hb_cycle(m, 4, steps=3)
    check("T10: event + 3 in-loop stats all minimal (5, 7, 9, 11 messages), then FULL after",
          [n for (_l, n) in seq[:4]] == [5, 7, 9, 11] and seq[4][1] > 11, seq)
    ex = [r for r in min_rows(m) if "minimal: tool loop exceeded" in (r.get("note") or "")]
    check("T10: exactly one tag row `minimal: tool loop exceeded (3 > 2); stays minimal`",
          len(ex) == 1 and "(3 > 2)" in ex[0]["note"], [r.get("note") for r in ex])

    # ---- T7(b): a probe of the heartbeat's history first -------------------------------------
    print("T7(b): a count_tokens probe first; the turn after it is still answered minimal")
    m.hist += [u(KA)]
    pl = fx.payload(m.hist)
    nb = len(rec.got)
    n0 = nrows(m)
    pr = tp.send(m.px.port, pl, path="/v1/messages/count_tokens?beta=true", session="sess-min")
    wait_row(m, n0)
    probe = [g for g in rec.got[nb:] if "count_tokens" in g["path"]]
    check("T7(b): the probe reached the stub UNTOUCHED (all messages, the client's bytes) and its answer was "
          "relayed", len(probe) == 1 and probe[0]["n"] == len(m.hist) and probe[0]["sha"] == hashlib.sha256(
              json.dumps(pl).encode()).hexdigest() and b"probe-reply-verbatim" in pr,
          (len(probe), probe and probe[0]["n"]))
    _pl, got, _ = send(m)
    check("T7(b): the turn after the probe is minimal (5 messages: the probe marked nothing seen)",
          got[-1]["n"] == 5, got[-1]["n"])
    m.hist += [use("toolu_hb5_0"), result("toolu_hb5_0")]
    send(m)
    m.hist += [a("fresh"), u("work item 5")]
    send(m)
    m.hist += [a("ok 5")]

    # ---- T8(b): three byte-identical keepalives = three minimal requests -----------------------
    print("T8(b): three byte-identical keepalives are three minimal requests")
    n0 = len([r for r in receipts_min(m) if r.get("outcome") == "applied: answered on minimal context"])
    shas = []
    for k in range(3):
        m.hist += [u(KA)]
        _pl, got, _ = send(m)
        shas.append((got[-1]["n"], got[-1]["sha"]))
        m.hist += [use(f"toolu_hb8_{k}"), result(f"toolu_hb8_{k}")]
        send(m)
        m.hist += [a("fresh"), u(f"work 8.{k}")]
        send(m)
        m.hist += [a("ok")]
    n1 = len([r for r in receipts_min(m) if r.get("outcome") == "applied: answered on minimal context"])
    check("T8(b): three identical keepalive events -> three minimal event bodies (5 messages each), "
          "byte-identical to each other (same working set, same event)",
          [n for (n, _s) in shas] == [5, 5, 5] and len({s for (_n, s) in shas}) == 1, shas)
    check("T8(b): three `answered on minimal context` receipts (each identical prompt is NEW by the occurrence "
          "ledger)", n1 - n0 == 3, (n0, n1))

    # ---- kill switch mid-stretch --------------------------------------------------------------
    print("kill switch: full context at the next request; no re-entry into minimal after it lifts")
    m.hist += [u(KA)]
    _pl, got, _ = send(m)
    check("kill-switch setup: the event is minimal", got[-1]["n"] == 5, got[-1]["n"])
    KS.parent.mkdir(parents=True, exist_ok=True)
    KS.write_text("off\n")
    m.hist += [use("toolu_ks_0"), result("toolu_ks_0")]
    _pl, got, _ = send(m)
    check("kill switch ON: the continuation goes out FULL (every page Claude Code sent: the switch lifts every "
          "overlay, the kind removal too)", got[-1]["n"] == len(m.hist) and req_rows(m)[-1].get("stream") == "main",
          (got[-1]["n"], len(m.hist)))
    KS.unlink()
    m.hist += [use("toolu_ks_1"), result("toolu_ks_1")]
    _pl, got, _ = send(m)
    check("kill switch lifted mid-loop: FULL (`gap`: never re-enter minimal on a loop Ferry did not shape)",
          is_full(got[-1], m.hist, 5) and any(r.get("outcome") == "minimal: broke out on gap" for r in receipts_min(m)),
          (got[-1]["n"], [r.get("outcome") for r in receipts_min(m)][-2:]))
    m.hist += [a("fresh"), u("work after the switch")]
    send(m)
    m.hist += [a("ok")]

    # ---- not main: an agent-id owner is never minimal ----------------------------------------
    print("T9: a non-main owner (a subagent) is never answered minimal")
    # The subagent carries the main mind's COMPLETE history (GUIDE and TODO both present), so the
    # only thing standing between it and a minimal body is `if not d.main` (review M6: the earlier
    # case lacked TODO and fell back on "ws: page unavailable", the wrong reason; its planted
    # control is in test_tags_minimal_review.py M6).
    sub = m.hist + [u(KA)]
    nb = len(rec.got)
    n0 = nrows(m)
    tp.send(m.px.port, fx.payload(sub), session="sess-min", extra_headers={"x-claude-code-agent-id": "agent-zz"})
    wait_row(m, n0)
    g = [x for x in rec.got[nb:] if "count_tokens" not in x["path"]]
    check("T9: the subagent's keepalive over the complete working set goes out on FULL context (its history from "
          "the first page, older keepalive groups removed as their kind; minimal is main only)",
          g and g[-1]["messages"][0] == json.loads(json.dumps(sub[0])) and g[-1]["n"] > 7
          and g[-1]["messages"][-1] == json.loads(json.dumps(sub[-1])), ([x["n"] for x in g], len(sub)))
    check("T9: ... for the right reason: the row says `not minimal: owner is not main`",
          any("not minimal: owner is not main" in (r.get("note") or "") for r in min_rows(m)[-2:]),
          [r.get("note") for r in min_rows(m)][-2:])

    # ---- ws_oversize ---------------------------------------------------------------------------
    print("T9: a working set over minimal_max_tokens falls back to FULL with a tag row")
    try:
        mo = Mind(root, "m-oversize", block(minimal_max_tokens=10), rec, PROCS)
    except tp.CouldNotLook as e:
        print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
    setup_mind(mo)
    mo.hist += [u(KA)]
    _pl, got, _ = send(mo)
    check("ws_oversize: the heartbeat goes out FULL", got[-1]["n"] == len(mo.hist), (got[-1]["n"], len(mo.hist)))
    check("ws_oversize: a tag row `ws_oversize: working set N est > minimal_max_tokens 10; FULL`",
          any("ws_oversize" in (r.get("note") or "") and "minimal_max_tokens 10" in r["note"] for r in min_rows(mo)),
          [r.get("note") for r in min_rows(mo)][-2:])
    mo.stop()

    # ---- T9: a working-set group that curation already swept into the prefix -------------------
    print("T9: a tagged group already curated away still rides the minimal body verbatim")
    OVER = {"on": False}
    rec9 = tp.Recorder(tokens_for_body=lambda ms: max(200500, honest(ms)) if OVER["on"] else honest(ms))

    def swept_run(name, tree=REPO, compacted=False):
        """GUIDE is tagged, a curation sweeps it behind the prefix, then a keepalive. compacted: then the
        client's history LOSES the page (a /compact) and another keepalive follows."""
        ms_ = Mind(root, name, block(), rec9, PROCS, tree=tree, trigger=200000, target=60000)
        ms_.hist = work(2, "c0", 600) + GUIDE + work(230, "c1") + [u("tag it")]
        send(ms_)
        oid = ms_.queue("add", "for:heartbeat", "--grep", "PILOTS-GUIDE")[0]
        send(ms_)
        OVER["on"] = True
        send(ms_)
        cur = tp.wait_until(lambda: ms_.curations() >= 1, timeout=90)
        OVER["on"] = False
        ms_.hist += [a("r"), u("landed")]
        _pl, got, _ = send(ms_)
        grp = next(iter((ms_.side()["sets"].get("for:heartbeat") or {}).get("groups", {}).values()), {})
        o = {"tag": ms_.status(oid)[0], "cur": cur, "wire_has": any("PILOTS-GUIDE" in json.dumps(x)
                                                                   for x in got[-1]["messages"][1:]),
             "ptrs": grp.get("pointers") or [], "members": set((ms_.side()["sets"]["for:heartbeat"]["members"]).values())}
        o["archive"] = [(ms_.fetch(p) or [None])[0] for p in o["ptrs"]]
        ms_.hist += [a("ok"), u(KA)]
        _pl, got, _ = send(ms_)
        o["hb"], o["stream"] = got[-1]["messages"], req_rows(ms_)[-1].get("stream")
        if compacted:
            ms_.hist = [u("This session is being continued from a previous conversation."), a("ok")] \
                + work(4, "after-compact", 600) + [u("on we go")]
            send(ms_)
            # Two byte-identical keepalives after the compact, each a new event (T8). Before 2026-12-25 the
            # ledger kept the old history's counts, and the first one read as already seen (the control below).
            n_rows = len(min_rows(ms_))
            ms_.hist += [a("ok"), u(KA)]
            send(ms_)
            o["first_rows"] = len(min_rows(ms_)) - n_rows
            ms_.hist += [a("fresh"), u("more work")]
            send(ms_)
            ms_.hist += [a("ok"), u(KA)]
            _pl, got, _ = send(ms_)
            o["rows2"] = len(min_rows(ms_)) - n_rows - o["first_rows"]
            o["hb2"], o["hist2"] = got[-1]["messages"], json.loads(json.dumps(ms_.hist))
            o["row2"] = (min_rows(ms_)[-1].get("note") or "") if min_rows(ms_) else ""
        ms_.stop()
        return o

    o9 = swept_run("m-swept", compacted=True)
    check("T9 swept setup: the tag applied, a curation ran, the group is behind the prefix (state `archived`, off the "
          "main wire) with one archive pointer per page", o9["tag"] == 0 and o9["cur"] and not o9["wire_has"]
          and o9["members"] == {"archived"} and len(o9["ptrs"]) == 2, {k: o9[k] for k in ("tag", "cur", "wire_has",
                                                                                         "members", "ptrs")})
    check("T9: the keepalive after it is MINIMAL and carries the already-curated group: 3 messages, GUIDE + the event",
          o9["hb"] == json.loads(json.dumps(GUIDE + [u(KA)])) and o9["stream"] == "main:minimal:heartbeat",
          (len(o9["hb"]), o9["stream"]))
    check("T9: verbatim: those pages equal their ARCHIVE records, byte for byte (bin/ferry-fetch on their pointers)",
          o9["archive"] == o9["hb"][:2] and None not in o9["archive"], o9["archive"])
    check("T9: a history that no longer carries the page (a /compact) sends the keepalive FULL, whole, with a row `ws: "
          "page unavailable` (never a partial working set)", o9["hb2"] == o9["hist2"] and o9["rows2"] == 1
          and "ws: page unavailable" in o9["row2"], (len(o9["hb2"]), len(o9["hist2"]), o9["rows2"], o9["row2"]))
    check("T8 `byte-identical repeated events are each new` ACROSS A /COMPACT: the first keepalive after it is seen as a "
          "new event (one `minimal` row for it)", o9["first_rows"] == 1, o9["first_rows"])
    t8tree, t8sha, _i = tp.history_tree(root, "before-t8", "T8: a /compact's history starts its own count",
                                        "proxy/ferry_tags.py")
    check("control setup: the tree before it, from history", t8tree is not None, t8sha)
    if t8tree is not None:
        ob = swept_run("m-swept-before-t8", t8tree, compacted=True)
        check(f"CONTROL (must fail T8 across a /compact): on {t8sha[:10]} the first keepalive after it leaves no row at all",
              ob["cur"] and ob["first_rows"] == 0, ob["first_rows"])
    check.finding("T9 `re-read verbatim from the archive by pointer`: after a /compact the page is still in the archive "
                  "under its pointer; the keepalive would be minimal with GUIDE read back from there",
                  o9["hb2"][:2] == json.loads(json.dumps(GUIDE)), f"FULL, {len(o9['hb2'])} messages")
    WS = "                if s >= gs:\n                    continue\n                if closed.get(s) != e"
    wtree, problems = tp.plant_tree(root, "plant-ws-swept", {"proxy/ferry_tags.py": [(WS, WS.replace(
        "if s >= gs:", "if s >= gs or s < int(self._overlay_of(d).get('evicted') or 0):  # PLANTED"))]})
    check("control setup: the working-set site occurs exactly once in ferry_tags.py", not problems, problems)
    if not problems:
        oc9 = swept_run("m-swept-plant", wtree)
        check("CONTROL (must fail the claim): with groups behind the prefix skipped the curated-away group is not on the "
              "heartbeat's working set (the keepalive is not the 3-message body)",
              oc9["cur"] and oc9["hb"] != json.loads(json.dumps(GUIDE + [u(KA)])), len(oc9["hb"]))
    rec9.server.shutdown()

    # ---- CONTROL: the tree before stage 4, from history -----------------------------------
    print("CONTROL (T9): the tree BEFORE stage 4, taken from history")
    htree, hsha = history_tree("before-stage4")
    check("control setup: a before-stage-4 tree from history (git log -S `_minimal`, its parent; or HEAD "
          "while the stage is uncommitted)", htree is not None, hsha)
    if htree is not None:
        try:
            mh = Mind(root, "m-history", block(), rec, PROCS, tree=htree)
        except tp.CouldNotLook as e:
            print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
        setup_mind(mh)
        mh.hist += [u(KA)]
        _pl, got, _ = send(mh)
        check(f"CONTROL (must fail the claim): on {hsha[:10]} the same keepalive ships the WHOLE history "
              f"({len(mh.hist)} messages), not the 5-message selection", got[-1]["n"] == len(mh.hist)
              and got[-1]["n"] != 5, (got[-1]["n"], len(mh.hist)))
        mh.stop()

    # ---- CONTROL: the private exclusion removed ------------------------------------------------
    PRIV = ("                if private & set(keys[s:e]):\n"
            "                    n_priv += 1\n"
            "                    continue\n")
    ptree, problems = tp.plant_tree(root, "plant-noprivate",
                                    {"proxy/ferry_tags.py": [(PRIV, "                pass  # PLANTED: no private exclusion\n")]})
    check("control setup: the private exclusion occurs exactly once in ferry_tags.py", not problems, problems)
    if not problems:
        mp = Mind(root, "m-noprivate", block(), rec, PROCS, tree=ptree)
        setup_mind(mp)
        mp.hist += [u(KA)]
        _pl, got, _ = send(mp)
        check("CONTROL (must fail the claim): without the exclusion the private page rides the minimal body",
              any("SECRET-DIARY" in json.dumps(x) for x in got[-1]["messages"]), got[-1]["n"])
        mp.stop()

    # ---- CONTROL: the break-out removed --------------------------------------------------------
    BRK = ("        if what:\n"
           "            self._break_out(d, op_, what)\n"
           "            return None\n")
    btree, problems = tp.plant_tree(root, "plant-nobreakout",
                                    {"proxy/ferry_tags.py": [(BRK, "        if False:  # PLANTED: no break-out\n"
                                                                   "            return None\n")]})
    check("control setup: the break-out site occurs exactly once", not problems, problems)
    if not problems:
        mb = Mind(root, "m-nobreakout", block(), rec, PROCS, tree=btree)
        setup_mind(mb)
        mb.hist += [u(KA)]
        send(mb)
        mb.hist += [use("toolu_c_0", "hacs read 42", description="read"), result("toolu_c_0", "from lupo: hello")]
        _pl, got, _ = send(mb)
        check("CONTROL (must fail the claim): without the break-out `hacs read` stays MINIMAL (7 messages: a "
              "human's message read on zero history)", got[-1]["n"] == 7, got[-1]["n"])
        mb.stop()
    m.stop()

    # =========================================================================================
    print("T11: a 400/413 on a minimal body goes through F13 with the RAW body")
    # =========================================================================================
    PLAIN_400 = b'{"type":"error","error":{"type":"invalid_request_error","message":"thinking signature invalid"}}'

    def f13_mind(name, tree=REPO):
        mf = Mind(root, name, block(), rec, PROCS, tree=tree)
        setup_mind(mf)
        return mf

    mf = f13_mind("f13")
    mf.hist += [u(KA)]
    rec.statuses[:] = [(400, PLAIN_400)]
    try:
        code = 200
        pl, got, body = send(mf)
    except urllib.error.HTTPError as e:
        code, got = e.code, []
    got = [g for g in rec.got[-2:]]
    rec.statuses.clear()
    check("T11(b): the stub got the minimal body (5, answered 400) then EXACTLY ONE retry with the RAW body "
          f"(all {len(mf.hist)} messages); the client got 200",
          code == 200 and len(got) == 2 and got[0]["n"] == 5 and got[1]["n"] == len(mf.hist)
          and got[1]["messages"] == json.loads(json.dumps(mf.hist)), (code, [g["n"] for g in got]))
    check("T11(b): receipt `minimal: upstream 400 on the minimal body; raw via F13`",
          any(r.get("outcome") == "minimal: upstream 400 on the minimal body; raw via F13" for r in receipts_min(mf)),
          [r.get("outcome") for r in receipts_min(mf)][-2:])
    al = [r for r in mf.rows("alarm") if "tags: overlay dropped on retry" in (r.get("note") or "")]
    check("T11(b): an alarm row `tags: overlay dropped on retry` (kind tags-overlay)", len(al) == 1, len(al))
    check("T11(b): the retry's row is an ordinary MAIN-chain row (no minimal mark) and nothing opened",
          req_rows(mf)[-1].get("stream") == "main" and "minimal=heartbeat" not in tp.marks(req_rows(mf)[-1])
          and not (mf.side().get("open_minimal") or {}), (req_rows(mf)[-1].get("stream"), mf.side().get("open_minimal")))
    mf.hist += [use("toolu_f_0"), result("toolu_f_0")]
    _pl, got, _ = send(mf)
    check("T11(b): never a second minimal attempt: the loop's next request is FULL", is_full(got[-1], mf.hist, 3),
          got[-1]["n"])
    mf.hist += [a("fresh"), u("work")]
    send(mf)
    mf.hist += [a("ok")]
    # a second 400 on the raw retry: F13 proper takes it; still no minimal-shaped third body
    mf.hist += [u(KA)]
    rec.statuses[:] = [(400, PLAIN_400), (400, PLAIN_400)]
    nb = len(rec.got)
    try:
        code = 200
        send(mf)
    except urllib.error.HTTPError as e:
        code = e.code
    got = [g for g in rec.got[nb:] if "count_tokens" not in g["path"]]
    rec.statuses.clear()
    check("T11(b): minimal 400 then raw 400: F13 proper handles the raw one (curation cannot shrink this small "
          "history: the client gets the 400); the stub saw exactly [minimal 5, raw] -- no second minimal body",
          code == 400 and [g["n"] for g in got] == [5, len(mf.hist)], (code, [g["n"] for g in got]))
    mf.hist = mf.hist[:-1]
    mf.stop()

    # CONTROL: the raw retry on a minimal body removed
    PRE = "            if resp.status in (400, 413) and _is_min:\n"
    ctree, problems = tp.plant_tree(root, "plant-nominimal-f13",
                                    {"proxy/server.py": [(PRE, "            if False:  # PLANTED: no raw retry for minimal\n")]})
    check("control setup: the minimal-400 site occurs exactly once in server.py", not problems, problems)
    if not problems:
        mc = f13_mind("f13-control", ctree)
        mc.hist += [u(KA)]
        rec.statuses[:] = [(400, PLAIN_400)]
        try:
            send(mc)
        except urllib.error.HTTPError:
            pass
        rec.statuses.clear()
        rr = req_rows(mc)[-1] if req_rows(mc) else {}
        check("CONTROL (must fail the claim): without the raw retry there is no `raw via F13` receipt and the "
              "request is still recorded as minimal (or failed): the minimal 400 was not taken through F13 raw",
              not any("raw via F13" in (r.get("outcome") or "") for r in receipts_min(mc))
              and (rr.get("stream") == "main:minimal:heartbeat" or (mc.side().get("open_minimal") or {})
                   or rr.get("event") != "request"),
              ([r.get("outcome") for r in receipts_min(mc)][-2:], rr.get("stream")))
        mc.stop()

    # ---- T11: the break-out continuation's 400 (an OVERLAID FULL body: a ring removed) ----------
    print("T11: the break-out continuation 400s -> `broke out on <tool>; raw via F13`; (a) overlaid -> raw")
    mr2 = f13_mind("f13-breakout")
    mr2.hist += fx.ring_group("r1") + fx.ring_group("r2") + [u("carry on 2")]
    send(mr2)
    mr2.hist += [a("ok")]
    mr2.hist += [u(KA)]
    _pl, got, _ = send(mr2)
    check("break-out-400 setup: the event is minimal", got[-1]["n"] == 5, got[-1]["n"])
    mr2.hist += [use("toolu_b_0", "hacs read 9", description="read"), result("toolu_b_0", "from lupo: hi")]
    rec.statuses[:] = [(400, PLAIN_400)]
    nb = len(rec.got)
    try:
        code = 200
        send(mr2)
    except urllib.error.HTTPError as e:
        code = e.code
    got = [g for g in rec.got[nb:] if "count_tokens" not in g["path"]]
    rec.statuses.clear()
    check("T11: the break-out body is FULL and OVERLAID (one ring removed: n-2), answered 400; then exactly one "
          f"retry with the RAW body ({len(mr2.hist)}); client 200",
          code == 200 and [g["n"] for g in got] == [len(mr2.hist) - 2, len(mr2.hist)], (code, [g["n"] for g in got]))
    check("T11: receipt `minimal: broke out on Bash:command; raw via F13` (the card's one spelling)",
          any(r.get("outcome") == "minimal: broke out on Bash:command; raw via F13" for r in receipts_min(mr2)),
          [r.get("outcome") for r in receipts_min(mr2)][-3:])
    check("T11(a): an alarm row `tags: overlay dropped on retry` for the overlaid body",
          any("tags: overlay dropped on retry" in (r.get("note") or "") for r in mr2.rows("alarm")),
          [r.get("note", "")[:80] for r in mr2.rows("alarm")])
    mr2.stop()

    # CONTROL (a): the raw fallback for an overlaid body removed
    FB = ("                if retry is None and _overlaid:\n"
          "                    _raw_fallback = True\n")
    atree, problems = tp.plant_tree(root, "plant-noraw-fallback",
                                    {"proxy/server.py": [(FB, "                if False:  # PLANTED: no raw fallback\n"
                                                              "                    _raw_fallback = True\n")]})
    check("control setup: the raw-fallback site occurs exactly once in server.py", not problems, problems)
    if not problems:
        mq = Mind(root, "m-noraw", block(), rec, PROCS, tree=atree)
        mq.hist = work(3, "q", 600) + fx.ring_group("q1") + fx.ring_group("q2") + work(1, "q2", 600) + [u("go")]
        rec.statuses[:] = [(400, PLAIN_400)]
        nb = len(rec.got)
        try:
            code = 200
            send(mq)
        except urllib.error.HTTPError as e:
            code = e.code
        got = [g for g in rec.got[nb:] if "count_tokens" not in g["path"]]
        rec.statuses.clear()
        check("CONTROL (must fail the claim): without the fallback the overlaid non-size 400 reaches the client "
              "(one POST, no raw retry)", code == 400 and len(got) == 1, (code, [g["n"] for g in got]))
        mq.stop()
    mz = Mind(root, "m-raw", block(), rec, PROCS)
    mz.hist = work(3, "q", 600) + fx.ring_group("q1") + fx.ring_group("q2") + work(1, "q2", 600) + [u("go")]
    rec.statuses[:] = [(400, PLAIN_400)]
    nb = len(rec.got)
    try:
        code = 200
        send(mz)
    except urllib.error.HTTPError as e:
        code = e.code
    got = [g for g in rec.got[nb:] if "count_tokens" not in g["path"]]
    rec.statuses.clear()
    check("T11(a): an overlaid (ring removed) non-size 400 curation cannot shrink: exactly one retry with the RAW "
          f"body ({len(mz.hist)}), client 200", code == 200 and [g["n"] for g in got] == [len(mz.hist) - 2, len(mz.hist)],
          (code, [g["n"] for g in got]))
    mz.stop()

    # =========================================================================================
    print("U3: the main chain's tokens_in series is identical with and without the heartbeats")
    # =========================================================================================
    def u3_run(name, with_hb, tree=REPO):
        r3 = tp.Recorder(tokens_for_body=honest)
        mm = Mind(root, name, block(), r3, PROCS, tree=tree)
        setup_mind(mm, "sess-u3")
        for k in range(3):
            mm.hist += [u(KA)]
            if with_hb:
                send(mm, "sess-u3")
            mm.hist += [use(f"toolu_u3_{k}"), result(f"toolu_u3_{k}")]
            if with_hb:
                send(mm, "sess-u3")
            mm.hist += [a("fresh"), u(f"u3 work {k} " + "dolor " * (40 * (k + 1)))]
            send(mm, "sess-u3")
            mm.hist += [a(f"did u3 work {k}")]
        rows = [(r.get("context_tokens"), r.get("tokens_in")) for r in req_rows(mm) if r.get("stream") == "main"]
        mins = [r for r in req_rows(mm) if r.get("stream") == "main:minimal:heartbeat"]
        mm.stop()
        r3.server.shutdown()
        return rows, mins

    with_rows, with_min = u3_run("u3-with", True)
    without_rows, _ = u3_run("u3-without", False)
    check("U3: 6 minimal rows in the interleaved run, all on stream main:minimal:heartbeat", len(with_min) == 6,
          len(with_min))
    check("U3: the main chain's (context_tokens, tokens_in) series is IDENTICAL with and without the 6 "
          f"heartbeat requests ({len(with_rows)} main rows)", with_rows == without_rows and len(with_rows) >= 5,
          (with_rows, without_rows))
    SUFFIX = '        return f"main:minimal:{r}", f"{stream_key}|minimal:{r}"\n'
    utree, problems = tp.plant_tree(root, "plant-nosuffix",
                                    {"proxy/ferry_tags.py": [(SUFFIX, "        return stream, stream_key  # PLANTED\n")]})
    check("control setup: the |minimal stream site occurs exactly once", not problems, problems)
    if not problems:
        c_rows, _ = u3_run("u3-control", True, utree)
        check("CONTROL (must fail the claim): without the |minimal suffix the minimal requests ARE main-chain "
              "readings: the main series differs", c_rows != without_rows, (c_rows, without_rows))

    # The exact spelling of the stream KEY (Zara G2): what metrics' delta chain is keyed on. The key is
    # not a CSV column, so a copy of metrics.py writes each one it is handed beside metrics.csv.
    CHAIN = '                    self._apply_delta(fields, (session or "") + "|" + (stream_key or ""))\n'
    PROBE = CHAIN + ('                    with open(self.path + ".keys", "a", encoding="utf-8") as _kf:  # INSTRUMENT\n'
                     '                        _kf.write(f"{fields.get(\'stream\')}\\t{session}\\t{stream_key}\\n")\n')

    def key_run(name, edits):
        """-> [(stream, session, stream_key)] of every request row, in order; or None (a plant missed)."""
        ktree, probs = tp.plant_tree(root, name, dict(edits, **{"proxy/metrics.py": [(CHAIN, PROBE)]}))
        if probs:
            return None, probs
        mk_ = Mind(root, name + "-m", block(), rec, PROCS, tree=ktree)
        setup_mind(mk_, "sess-key")
        mk_.hist += [u(KA)]
        send(mk_, "sess-key")
        mk_.stop()
        f = mk_.data / "metrics.csv.keys"
        return [tuple(ln.split("\t")) for ln in f.read_text(encoding="utf-8").splitlines()] if f.exists() else [], []

    def key_claim(rows_):
        mains = {k for (s, _sess, k) in rows_ if s == "main"}
        hb = [k for (s, _sess, k) in rows_ if s == "main:minimal:heartbeat"]
        return len(mains) == 1 and len(hb) == 1 and bool(next(iter(mains))) and hb[0] == next(iter(mains)) + "|minimal:heartbeat"

    krows, probs = key_run("probe-key", {})
    check("U3: the heartbeat's stream_key is EXACTLY `<the main rows' F3 key>|minimal:heartbeat` as metrics' delta chain "
          f"receives it ({krows[-1][2] if krows else None!r})", not probs and krows and key_claim(krows), (probs, krows))
    crows, probs = key_run("probe-key-plant", {"proxy/ferry_tags.py": [(
        SUFFIX, '        return f"main:minimal:{r}", f"{stream_key}:minimal:{r}"  # PLANTED: another spelling\n')]})
    check("CONTROL (must fail the claim): `<key>:minimal:<rule>` (one character off, the stream value unchanged) is caught "
          "by the same comparison", not probs and crows and not key_claim(crows)
          and crows[-1][0] == "main:minimal:heartbeat", (probs, crows and crows[-1]))

    # =========================================================================================
    print("T39: heartbeat cache math on a fake longest-common-prefix cache with a TTL (Hark's model, NOT the API)")
    # =========================================================================================
    # The proxy runs each policy once against the stub; the stub's RECEIVED bodies (tools + system +
    # messages, as JSON) are then priced on the model, for each TTL:
    #   a request reads the longest prefix it shares with a LIVE entry (one used within TTL of now;
    #   a read refreshes that entry), and the rest of its body is WRITTEN (cache_creation); nothing
    #   is billed uncached (Claude Code's breakpoint sits on the last message). Cost per request =
    #   uncached + 1.25 x cache_creation + 0.1 x cache_read (tokens = chars/4).
    # Timeline per cycle: a main turn; an idle stretch of N_HB heartbeats DT apart (each the event
    # and one in-loop stat 5 s later); the next main turn DT after the last heartbeat.
    W_UNCACHED, W_CREATE, W_READ = 1.0, 1.25, 0.1
    TTLS = (("5min", 300.0), ("1h", 3600.0))
    DT, N_HB, N_CYCLES = 1200.0, 3, 3               # 20 min apart: the idle stretch is 80 min (> 1 h)

    def lcp(x, y):
        lo, hi = 0, min(len(x), len(y))
        while lo < hi:                               # binary search on C-speed slice compares
            mid = (lo + hi + 1) // 2
            if x[:mid] == y[:mid]:
                lo = mid
            else:
                hi = mid - 1
        return lo

    def body_str(g):
        p = g["payload"]
        return json.dumps(p.get("tools")) + json.dumps(p.get("system")) + json.dumps(p.get("messages"))

    def cache_run(policy, rules, early_marker=False):
        r4 = tp.Recorder(tokens_for_body=honest)
        mm = Mind(root, f"t39-{policy}{'-marker' if early_marker else ''}", block(rules=rules), r4, PROCS)
        clock, series, nonce = [0.0], [], [0]

        def go(kind, dt):
            clock[0] += dt
            nonce[0] += 1
            pl = fx.payload(mm.hist)
            if early_marker:
                pl["system"] = [{"type": "text", "text": f"nonce-{nonce[0]} sys"}]
            _pl, got, _ = send(mm, "sess-t39", pl=pl)
            series.append({"t": clock[0], "kind": kind, "stream": req_rows(mm)[-1].get("stream"),
                           "body": body_str(got[-1]), "body_n": got[-1]["n"]})

        mm.hist = work(30, "slab", 900) + GUIDE + work(2, "s2", 300) + [u("tag please")]
        go("setup", 0)
        mm.queue("add", "for:heartbeat", "--grep", "PILOTS-GUIDE")
        mm.hist += [a("queued"), u("carry on")]
        go("setup", 5)
        mm.hist += [a("ok")]
        for c in range(N_CYCLES):
            mm.hist += [u(f"t39 work {c} " + "dolor " * 30)]
            go("main", DT)
            mm.hist += [a(f"did t39 work {c}")]
            for k in range(N_HB):
                mm.hist += [u(KA)]
                go("hb-event", DT)
                tid = f"toolu_t39_{c}_{k}"
                mm.hist += [use(tid), result(tid)]
                go("hb-step", 5)
                mm.hist += [a("Keepalive is fresh; nothing to do.")]
        mm.hist += [u("t39 last work")]
        go("main", DT)
        mm.stop()
        r4.server.shutdown()
        return series

    def price(series, ttl):
        entries, out = [], []                        # entries: [body, last_used]
        for q in series:
            entries = [e for e in entries if q["t"] - e[1] <= ttl]
            best, hit = 0, None
            for e in entries:
                n = lcp(q["body"], e[0])
                if n > best:
                    best, hit = n, e
            if hit is not None:
                hit[1] = q["t"]
            entries.append([q["body"], q["t"]])
            read, create = best // 4, (len(q["body"]) - best) // 4
            out.append(dict({k: v for k, v in q.items() if k != "body"}, tokens=len(q["body"]) // 4, cache_read=read,
                            cache_creation=create, uncached=0,
                            cost=W_UNCACHED * 0 + W_CREATE * create + W_READ * read))
        return out

    hbr = dict(HB, prompt=KA)
    policies = {"i-carry": [], "ii-remove": [KEEP], "iii-minimal": [hbr], "iv-both": [KEEP, hbr]}
    runs = {pol: cache_run(pol, rules) for pol, rules in policies.items()}
    priced = {(pol, tn): price(series, ttl) for pol, series in runs.items() for (tn, ttl) in TTLS}
    out_dir = REPO / "tests" / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "heartbeat_cache_math.csv"
    cols = ("policy", "ttl", "t", "kind", "stream", "body_n", "tokens", "uncached", "cache_creation", "cache_read", "cost")
    lines = [",".join(cols)]
    for (pol, tn), rows in priced.items():
        for r in rows:
            lines.append(",".join(str(v) for v in [pol, tn] + [r[c] for c in cols[2:]]))
    csv_path.write_text("\n".join(lines) + "\n")
    table = [f"  T39 cost = {W_UNCACHED:g} x uncached + {W_CREATE:g} x cache_creation + {W_READ:g} x cache_read "
             f"(tokens = chars/4; setup requests excluded; {N_CYCLES} cycles of a main turn + {N_HB} heartbeats "
             f"{DT / 60:.0f} min apart)",
             f"  {'policy':12s} {'ttl':>5s} {'uncached':>9s} {'creation':>9s} {'read':>9s} {'cost':>11s} "
             f"{'main cost':>11s} {'hb cost':>11s}"]
    for (pol, tn), rows in priced.items():
        w = [r for r in rows if r["kind"] != "setup"]
        table.append(f"  {pol:12s} {tn:>5s} {sum(r['uncached'] for r in w):9d} {sum(r['cache_creation'] for r in w):9d} "
                     f"{sum(r['cache_read'] for r in w):9d} {sum(r['cost'] for r in w):11.1f} "
                     f"{sum(r['cost'] for r in w if r['kind'] == 'main'):11.1f} "
                     f"{sum(r['cost'] for r in w if r['kind'] != 'main'):11.1f}")
    table.append("  T39 which policy is cheaper on the real API: real-API run required (Forge)")
    print("\n".join(table))
    check("T39: the costed comparison PRINTED: the weights line, a row per policy x TTL (8) with a cost, and the "
          "real-API line", len(table) == 2 + 8 + 1 and "1.25 x cache_creation" in table[0]
          and all(any(ln.split()[:2] == [p, tn] for ln in table) for p in policies for (tn, _t) in TTLS)
          and table[-1].endswith("real-API run required (Forge)"), table)
    check(f"T39: the CSV is written where the card says ({csv_path.relative_to(REPO)}): {len(lines) - 1} rows, "
          f"every policy x TTL", csv_path.exists() and len(lines) - 1 == sum(len(v) for v in priced.values())
          and all(f"{p},{tn}," in csv_path.read_text() for p in policies for (tn, _t) in TTLS), len(lines))
    mins = [r for r in priced[("iii-minimal", "1h")] if r["kind"] == "hb-event"]
    check("T39: in (iii) every heartbeat event is minimal (3 messages: GUIDE + the event, stream "
          "main:minimal:heartbeat)", len(mins) == N_CYCLES * N_HB
          and all(r["body_n"] == 3 and r["stream"] == "main:minimal:heartbeat" for r in mins), mins[:2])
    later = [r for i, r in enumerate(mins) if i % N_HB]
    check("T39 (TTL 1 h): consecutive minimal events in a stretch (20 min apart) read their WHOLE body from the "
          "cache (>= 99%)", later and all(r["cache_read"] >= 0.99 * r["tokens"] for r in later),
          [(r["cache_read"], r["tokens"]) for r in later])
    frame_tok = len(json.dumps(fx.TOOLS_MAIN) + json.dumps([{"type": "text", "text": "sys"}])) // 4
    m3 = [r for r in priced[("iii-minimal", "1h")] if r["kind"] == "main"][1:]
    m1 = [r for r in priced[("i-carry", "1h")] if r["kind"] == "main"][1:]
    print("  T39 main-chain expiry (TTL 1 h, idle stretch 80 min): main turns' cache_read/tokens, (iii) "
          + ", ".join(f"{r['cache_read']}/{r['tokens']}" for r in m3) + "; (i) "
          + ", ".join(f"{r['cache_read']}/{r['tokens']}" for r in m1))
    check("T39 (main-chain expiry, the model's TTL): under (iii) an idle stretch longer than the TTL leaves the "
          "main chain's entry unused (the minimal heartbeats share only the frame with it), so the next main turn "
          "reads no more than the frame and pays creation on the rest",
          m3 and all(r["cache_read"] <= frame_tok + 64 and r["cache_creation"] >= r["tokens"] - frame_tok - 64
                     for r in m3), ([(r["cache_read"], r["cache_creation"]) for r in m3], frame_tok))
    check("T39 (the same model): under (i) the full-history heartbeats keep the main chain live: its next main "
          "turn reads >= 90% of its body", m1 and all(r["cache_read"] >= 0.9 * r["tokens"] for r in m1),
          [(r["cache_read"], r["tokens"]) for r in m1])
    # CONTROL: an early marker (a per-request nonce in the system text) must collapse cache_read
    mk = price(cache_run("iii-minimal", [hbr], early_marker=True), 3600.0)
    mm_ = [r for r in mk if r["kind"] == "hb-event"]
    tools_tok = len(json.dumps(fx.TOOLS_MAIN)) // 4
    print("  T39 early-marker control (TTL 1 h): " + ", ".join(f"{r['cache_read']}/{r['tokens']}" for r in mm_[:N_HB]))
    check("CONTROL (must fail the claim): a per-request nonce early in the system text collapses cache_read on the "
          "consecutive minimal events to the prefix BEFORE it (the tools): the whole-body claim (>= 99%) fails -- "
          "the instrument can see the effect it exists to see (else NO VERDICT)",
          len(mm_) == N_CYCLES * N_HB and all(r["cache_read"] <= tools_tok + 16 and r["cache_read"] < 0.99 * r["tokens"]
                                               for i, r in enumerate(mm_) if i % N_HB), (mm_[:3], tools_tok))
finally:
    teardown()

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
