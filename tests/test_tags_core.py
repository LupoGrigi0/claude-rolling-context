#!/usr/bin/env python3
"""Ferry tags, stage 1 CORE: the module's load-bearing claims, each with a planted control.

Card rows, in the order the stage brief lists them (30-STAGE-1-BRIEF.md):
  T8(a)  the seen-ledger counts OCCURRENCES: three byte-identical keepalive groups
         are three ledger occurrences and three kind fires (count == 3)
         control: a set-based ledger (planted) counts one
  T35    owner = (session, agent-id, F3 shape key): main interleaved with two
         same-session short conversations gives zero history-reset/-rewrite rows,
         a constant main head, >= 2 owners, no cross-contamination
         control: owner = session id alone (planted) yields reset rows
  T6     shapes: n < 6 is SHORT (never acted on, nothing marked, with or without a
         `system` key); a post-/compact n=9 is FULL + history-reset and the rule
         fires on that very request; an edited resend is history-rewrite;
         reattach 106-after-594 is history-reset; neither locks pass-through
         control: the 0.5 x last_full heuristic (planted) reads n=9 as a delta
  T7(a)  a count_tokens probe marks nothing, removes nothing, is relayed unchanged;
         the ring kind still fires on the turn after it
         control: marking seen on any 200 (planted) moves the ledger on the probe
  T30(a) the kill switch: a flag file checked EVERY request, no restart: the ring
         ships again, state off:kill-switch, sha256(tags.json) unchanged; removing
         the file restores the removal at the next request
         control: the decision not conditioned on the flag (planted) still matches
  T21    the sidecar: one file, 0600, atomic (no *.tmp* left), reload-identical,
         survives kill -9, never message content, a wrong schema is set aside
         (tags off + alarm, proxy UP), concurrent owners under one lock
         controls: a planted gist IS found by the grep (the grep works);
                   no lock (planted) loses increments
  T31    ferry_config validates the whole block: seven bad blocks refused at
         install (exit non-zero, the field named, settings.json unchanged); the
         same block at the proxy: /health 200, config-error, alarm, body == raw
         control: a planted ferry_config with no validation installs the bad block

Added 2026-12-19 (the card's UNBUILT clauses for T6, T8, T35; one block, "T6 + T35 + T8"):
  T6     a front-truncated resend is FULL + history-rewrite, rules act, not locked
         (control: the head verdict dropped); the tail-truncated resend is a plain FULL
         with NO row: printed as a FINDING against the card's wording
  T35    Zara's 730-message non-streamed background call interleaved with main, both
         orders (control: owner = session); a same-session subagent WITH an agent id and
         main's own tool set (control: agent id left out of the owner); the owner LRU
         holds 8 and main, owner of the latest FULL request, is never evicted (controls:
         the bound lifted in-process; an MRU eviction)
  T8(a)  a 529 marks nothing and the 200 after it marks once (control: the status gate
         dropped). The wire half (529, a dropped stream) is tests/test_tags_t8.py.

In-process where the claim is the module's (proxy/ferry_tags.py driven directly,
the hashes from pagekey as server.py computes them); a REAL proxy process where
the claim is about the wire or the process (what the stub upstream received, the
response bytes relayed, /health, kill -9). The stub records the message count and
sha256 of every body it receives, so the wire evidence is the receiver's record,
never the sender's.

Fixtures: tests/fixtures/tags/ring_api_form.json (the ring text is BUILT from the
captured form: preface + open tag + body + close tag + versioned tail, never
typed), keepalive_forge.json (Forge's real prompt), ring_captured.json (Hark's own
ring as forwarded). Private temp dirs, removed at exit unless a check failed.

Hark, 2026-12-13. Design v1 §3.2-3.5, §4, §5, "The off switch", §9.
"""
import contextlib
import csv
import hashlib
import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
sys.path.insert(0, str(REPO / "hooks"))
from _isolate import home_env  # noqa: E402
import ferry_tags as ft  # noqa: E402
import metrics as mx  # noqa: E402
import ferry_config as fc  # noqa: E402
from pagekey import hash_messages  # noqa: E402
import _tags_proxy as tp  # noqa: E402

FIXDIR = REPO / "tests" / "fixtures" / "tags"
passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:400]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-tags-core-"))
PROCS = []


def teardown():
    for p in PROCS:
        if p.poll() is None:
            p.terminate()
    for p in PROCS:
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


# ---- fixtures ------------------------------------------------------------------------------
FORM = json.loads((FIXDIR / "ring_api_form.json").read_text(encoding="utf-8"))["api_form"]
KEEPALIVE = json.loads((FIXDIR / "keepalive_forge.json").read_text(encoding="utf-8"))
CAPTURED = json.loads((FIXDIR / "ring_captured.json").read_text(encoding="utf-8"))["ring_user_message"]
# The ring as the model receives it, assembled from the CAPTURED form (card T2: derived, never typed).
RING_TEXT = (FORM["preface"] + FORM["open_tag_example"] + FORM["body_example"] + FORM["close_tag"]
             + FORM["harness_tail"])
BLOCK = {"enabled": True, "kill_switch": str(root / "fleet" / "tags-kill-switch"),
         "rules": [{"name": "keepalive-check", "prompt": KEEPALIVE["prompt"]}]}
TOOLS_MAIN = [{"name": f"tool{i}", "description": "t", "input_schema": {"type": "object", "properties": {}}}
              for i in range(187)]
TOOLS_SHORT = TOOLS_MAIN[:3]


def ring_group(nonce):
    return [{"role": "user", "content": [{"type": "text", "text": RING_TEXT}]},
            {"role": "assistant", "content": [{"type": "text", "text": f"Noted ({nonce})."}]}]


def keepalive_group():
    return json.loads(json.dumps(KEEPALIVE["group_plain"]))


def slab(n, tag="turn", start=0):
    out = []
    for i in range(start, start + n):
        out.append({"role": "user", "content": f"{tag} {i}: " + ("lorem ipsum " * 20)})
        out.append({"role": "assistant", "content": [{"type": "text", "text": f"reply {tag} {i}"}]})
    return out


def event(text):
    return [{"role": "user", "content": [{"type": "text", "text": text}]}]


def payload(messages, tools=TOOLS_MAIN, system=True, model="claude-opus-5-5"):
    p = {"model": model, "max_tokens": 16, "stream": True, "tools": tools, "messages": messages}
    if system:
        p["system"] = [{"type": "text", "text": "sys"}]
    return p


# ---- in-process harness --------------------------------------------------------------------
class Rows:
    """A MetricsWriter stand-in: every row kept, `tag` rows through metrics.tag_row."""
    def __init__(self):
        self.rows = []

    def row(self, event, session=None, stream_key=None, **fields):
        self.rows.append(dict(fields, event=event, session=session))

    def of(self, event):
        return [r for r in self.rows if r["event"] == event]

    def tags(self, op):
        return [r for r in self.of("tag") if f"op={op}" in (r.get("note") or "")]


class Alarms:
    def __init__(self):
        self.raised = []

    def __call__(self, why, **d):
        self.raised.append((why, d))


def make(name, cls=ft.Tags, block=None, **kw):
    data = root / name
    data.mkdir(parents=True, exist_ok=True)
    rows, alarms = Rows(), Alarms()
    t = cls(block or BLOCK, str(data), metrics=rows, tag_row=mx.tag_row, raise_alarm=alarms,
            flush_seconds=0, **kw)
    return t, data, rows, alarms


def turn(t, messages, *, session="sess-core", agent=None, tools=TOOLS_MAIN, system=True,
         path="/v1/messages?beta=true", status=200, model="claude-opus-5-5"):
    """classify -> resolve -> mark_seen, the handler's three hook calls, in order.
    -> (decision, wire or None)."""
    hashes = hash_messages(messages)
    headers = {"x-claude-code-session-id": session}
    if agent:
        headers["x-claude-code-agent-id"] = agent
    d = t.classify(messages, hashes, path, headers, payload(messages, tools, system, model))
    wire = t.resolve(d, messages, lambda w: w) if d.live else None
    t.mark_seen(d, status)
    return d, wire


def main_owner(t, session="sess-core"):
    return t.owner_key(session, None, t.f3_key("claude-opus-5-5", len(TOOLS_MAIN), True))


def counts(t, owner):
    with t.lock:
        rec = t.state["ledger"].get(owner)
        return dict(rec["counts"]) if rec else {}


def receipts(t, op):
    with t.lock:
        return [r for r in t.state.get("receipts", []) if r.get("op") == op]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


try:
    # =========================================================================================
    print("T8(a): the seen-ledger counts occurrences; three identical keepalives are three fires")
    # =========================================================================================
    hist = slab(2) + keepalive_group() + keepalive_group() + keepalive_group() + slab(1, "x", 50)
    msgs = hist + event("what now?")
    t, data, rows, alarms = make("t8a")
    d, wire = turn(t, msgs)
    ka_hash = hash_messages(keepalive_group()[:1])[0]
    own = main_owner(t)
    c = counts(t, own)
    check("FULL request: the keepalive prompt's hash has 3 ledger occurrences (not 1)",
          c.get(ka_hash) == 3, c.get(ka_hash))
    k = t.state["kinds"].get("keepalive-check", {})
    check("kind record keepalive-check: count == 3 (recognised fires, the resident one included), copies == 3",
          k.get("count") == 3 and k.get("copies") == 3, k)
    check("three matches classified, two removed on the wire (the most recent instance stays), 4 pages each",
          len(d.matches) == 3 and wire is not None and len(wire) == len(msgs) - 8,
          (len(d.matches), wire and len(wire), len(msgs)))
    check("every wire element IS an element of the raw list (nothing synthesised)",
          wire is not None and all(any(w is r for r in msgs) for w in wire))
    check("two `tag` rows op=discard, each saying WHAT (kind, key, chars) and WHY",
          len(rows.tags("discard")) == 2
          and all("kind=keepalive-check" in r["note"] and "why=" in r["note"] and "chars=" in r["note"]
                  for r in rows.tags("discard")), [r["note"][:160] for r in rows.tags("discard")])
    # the identical request again: nothing is new, so no fourth fire, no extra ledger occurrence
    d2, wire2 = turn(t, msgs)
    check("the identical request resent: still 3 occurrences, still count == 3 (fires are per instance, by page key)",
          counts(t, own).get(ka_hash) == 3 and t.state["kinds"]["keepalive-check"]["count"] == 3,
          (counts(t, own).get(ka_hash), t.state["kinds"]["keepalive-check"]["count"]))

    # CONTROL: a set-based ledger (page key = the hash, presence not occurrence) -- must FAIL the claim
    class SetLedgerTags(ft.Tags):
        @staticmethod
        def page_keys_of(hashes):
            return [f"{h}.1" for h in hashes]            # the same prompt is ONE key: a set

        def _mark(self, d):
            changed = super()._mark(d)
            rec = self.state["ledger"][d.owner]
            rec["counts"] = {h: 1 for h in rec["counts"]}   # presence, not occurrences
            return changed

    tc, _, _, _ = make("t8a-control", SetLedgerTags)
    turn(tc, msgs)
    cc = counts(tc, main_owner(tc)).get(ka_hash)
    kc = tc.state["kinds"].get("keepalive-check", {}).get("count")
    check("CONTROL (must fail the claim): a set-based ledger reads 1 occurrence and 1 fire, not 3",
          cc == 1 and kc == 1, (cc, kc))

    # =========================================================================================
    print("T35: owner = (session, agent-id, F3 key); interleaving main with short conversations")
    # =========================================================================================
    t, data, rows, alarms = make("t35")
    S = "sess-35"
    main_hist = slab(600)                                # 1,200 messages, opus/187t/s
    d1, _ = turn(t, main_hist + event("heartbeat 1"), session=S)
    own = main_owner(t, S)
    head0 = t.state["ledger"][own]["head"]
    conv7 = slab(3, "conv-a") + event("conv-a q")
    conv9 = slab(4, "conv-b") + event("conv-b q")
    # same session, no agent id, 0 and 3 tools (the card's fixture: short conversations at
    # 0-3t/s). Two short conversations with the IDENTICAL tool set would share one owner
    # and read as a rewrite of each other: that is the known inherited limit T35 states.
    turn(t, conv7, session=S, tools=[])
    turn(t, conv9, session=S, tools=TOOLS_SHORT)
    turn(t, slab(600) + event("heartbeat 1") + [{"role": "assistant", "content": [{"type": "text", "text": "ok"}]}]
         + event("heartbeat 2"), session=S)
    led = t.state["ledger"]
    short_hashes = set(hash_messages(conv7) + hash_messages(conv9))
    check("zero history-reset / history-rewrite receipts across the interleave",
          not receipts(t, "history-reset") and not receipts(t, "history-rewrite"),
          (len(receipts(t, "history-reset")), len(receipts(t, "history-rewrite"))))
    check("main's head is constant", led[own]["head"] == head0 and head0 is not None, (head0, led[own]["head"]))
    check("3 owners in the sidecar (main + two short-conversation shapes)", len(led) == 3, list(led))
    check("none of the short conversations' hashes is in main's ledger",
          not (short_hashes & set(led[own]["counts"])), len(short_hashes & set(led[own]["counts"])))
    check("main's last_full_n is the latest main request (1,203), not a short conversation's",
          led[own]["last_full_n"] == 1203, led[own]["last_full_n"])

    # CONTROL: owner keyed by session id alone -- must FAIL (heads flap: reset rows appear)
    class SessionOnlyTags(ft.Tags):
        @staticmethod
        def owner_key(session, agent, f3):
            return session or "-"

    tc, _, _, _ = make("t35-control", SessionOnlyTags)
    turn(tc, main_hist + event("heartbeat 1"), session=S)
    turn(tc, conv7, session=S, tools=[])
    turn(tc, conv9, session=S, tools=TOOLS_SHORT)
    check("CONTROL (must fail the claim): owner = session alone yields history-reset rows",
          len(receipts(tc, "history-reset")) >= 1, len(receipts(tc, "history-reset")))

    # =========================================================================================
    print("T6: SHORT never acted on; post-compact is FULL + history-reset; edited = rewrite")
    # =========================================================================================
    t, data, rows, alarms = make("t6")
    S = "sess-6"
    full = slab(597) + ring_group("r1") + ring_group("r2") + event("go")      # 1,199 msgs; two rings in history
    d, wire = turn(t, full, session=S)
    own = main_owner(t, S)
    check("baseline FULL request: one ring removed (the later instance stays), last_full_n = 1,199",
          wire is not None and len(wire) == 1197 and t.state["ledger"][own]["last_full_n"] == 1199,
          (wire and len(wire), t.state["ledger"][own]["last_full_n"]))
    before = counts(t, own)
    short_ok = True
    for n, system in ((1, True), (2, True), (3, True), (5, True), (1, False), (2, False)):
        # a delta carries the ring too (n=5: ring + reply + ring + reply + event) so a rule WOULD match
        msgs = (ring_group("d") + ring_group("d2") + event("delta"))[:n] if n >= 5 else full[-n:]
        if n == 5:
            msgs = ring_group("d") + ring_group("d2") + event("delta")
        d, w = turn(t, msgs, session=S, system=system)
        if not (d.live and d.shape == "SHORT" and w is None and not d.matches and counts(t, own) == before):
            short_ok = False
            check(f"n={n} system={system}: SHORT, no overlay, no match acted on, ledger unchanged", False,
                  (d.shape, w and len(w), d.matches, counts(t, own) == before))
    check("n=1,2,3,5, with and without a `system` key: SHORT, body untouched, nothing marked",
          short_ok)
    check("a `gate` row only where a rule WOULD have matched: 2 of the 6 short requests (n=3 is the last "
          "ring group + the event; n=5 carries one), none for the other four",
          len(rows.of("gate")) == 2 and all("would have matched" in r["note"] for r in rows.of("gate"))
          and {int(r["note"].split("n=")[1].split(",")[0]) for r in rows.of("gate")} == {3, 5},
          [r["note"] for r in rows.of("gate")])
    # edited resend: a new messages[0], n = 1,180 >= 0.5 x 1,199 -> history-rewrite, FULL, rules resume
    edited = [{"role": "user", "content": "turn 0 EDITED"}] + full[21:]      # n=1,179: rings + event kept
    d, w = turn(t, edited, session=S)
    check("edited resend (n=1,179, new head): FULL, history-rewrite, a receipt + tag row, ring still removed",
          d.shape == "FULL" and d.rewrite and not d.reset and len(receipts(t, "history-rewrite")) == 1
          and len(rows.tags("history-rewrite")) == 1 and w is not None and len(w) == len(edited) - 2,
          (d.shape, d.rewrite, d.reset, w and len(w)))
    # post-/compact: n = 9 < 0.5 x 1,180, a new messages[0], same owner -> history-reset; the rule fires NOW
    compact = ([{"role": "user", "content": "compact summary of everything so far"},
                {"role": "assistant", "content": [{"type": "text", "text": "understood"}]}]
               + ring_group("c1") + ring_group("c2") + ring_group("c3") + slab(1, "post", 900) + event("next"))
    d, w = turn(t, compact, session=S)
    check("post-compact n=11: FULL, history-reset (11 < 590), two rings removed on that very request",
          d.shape == "FULL" and d.reset and len(d.matches) == 3 and w is not None and len(w) == 7,
          (d.shape, d.reset, len(d.matches), w and len(w)))
    check("history-reset receipt names the owner and both heads; the third ring (a new page key) is a fire "
          "discovered on the reset request: backfilled (ts null, note), c1/c2 re-occupy r1/r2's keys and are not recounted",
          len(receipts(t, "history-reset")) == 1 and receipts(t, "history-reset")[0]["owner"] == own
          and receipts(t, "history-reset")[0]["old_head"] != receipts(t, "history-reset")[0]["new_head"]
          and ft.fire_ts(t.state["kinds"]["doorbell-ring"]["fired"][-1]) is None
          and t.state["kinds"]["doorbell-ring"].get("note") == "backfilled"
          and t.state["kinds"]["doorbell-ring"]["count"] == 3,
          (receipts(t, "history-reset"), t.state["kinds"]["doorbell-ring"].get("fired")))
    check("after the reset the owner is NOT locked: the next FULL request (n=13) is plain FULL, no row",
          (lambda d: d.shape == "FULL" and not d.reset and not d.rewrite)(
              turn(t, compact[:-1] + [{"role": "assistant", "content": [{"type": "text", "text": "k"}]}]
                   + event("again"), session=S)[0]))
    # reattach shape 106 after 594 (Zara): a fresh owner
    S2 = "sess-6b"
    turn(t, slab(297) + event("x"), session=S2)          # n=595 wait: 594 + event = 595? slab(297)=594, +1
    d, _ = turn(t, [{"role": "user", "content": "reattached head"}] + slab(52, "re") + event("y"), session=S2)
    check("reattach 106-after-595 (106 < 0.5 x 595): history-reset, FULL, not a delta",
          d.n == 106 and d.shape == "FULL" and d.reset, (d.n, d.shape, d.reset, d.rewrite))

    # CONTROL: the 0.5 x last_full heuristic as the SHORT rule -- must FAIL (post-compact reads as a delta)
    class RelativeShapeTags(ft.Tags):
        @staticmethod
        def _shape(n, last_full_n):
            return "SHORT" if (last_full_n and n < 0.5 * last_full_n) or n < ft.SHORT_FLOOR else "FULL"

    tc, _, rc, _ = make("t6-control", RelativeShapeTags)
    turn(tc, full, session=S)
    d, w = turn(tc, compact, session=S)
    check("CONTROL (must fail the claim): the relative heuristic reads the n=11 post-compact request as SHORT, "
          "nothing removed, no reset", d.shape == "SHORT" and w is None and not d.reset, (d.shape, w, d.reset))

    # =========================================================================================
    print("T8 across a /compact: a repeated event is new again, and nothing old is acted on twice (2026-12-25)")
    # =========================================================================================
    HEARTBEAT = {"name": "heartbeat", "policy": "minimal", "context": ["for:heartbeat"],
                 "match": {"role": "user", "text_prefix": [KEEPALIVE["prompt"]], "only_content": True},
                 "loop_tools": [{"tool": "Bash", "command_exact": [KEEPALIVE["reply_command"]]}]}
    BMIN = dict(BLOCK, rules=BLOCK["rules"] + [HEARTBEAT])
    KA_PAGE = keepalive_group()[:1]                       # the keepalive as an EVENT: the last page, unanswered
    OLD = (slab(40) + ring_group("o1") + ring_group("o2") + keepalive_group() + keepalive_group() + slab(1, "x", 50)
           + event("before the compact"))
    HEAD2 = [{"role": "user", "content": "This session is being continued: a summary"},
             {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}]

    def compacted(name, mod, after):
        """OLD, then the compacted history `after`, then the same again. -> what each of the last two did."""
        t_, _d, r_, _a = make(name, mod.Tags, block=BMIN)
        turn(t_, OLD)
        def seen():
            return {"count": {k_: v_.get("count") for k_, v_ in t_.state["kinds"].items()}, "minimal": len(r_.tags("minimal")),
                    "discard": len(r_.tags("discard")), "receipts": len(receipts(t_, "discard"))}
        out = [seen()]
        for _ in range(2):
            d_, _w = turn(t_, after)
            out.append(dict(seen(), reset=d_.reset, last_new=(d_.n - 1) in d_.new_idx))
        return out

    ka_event = HEAD2 + slab(3, "post", 900) + KA_PAGE
    b0, b1, b2 = compacted("t8-compact-event", ft, ka_event)
    check("the first request after the /compact ends in a keepalive byte-identical to two of the old history's: it is a "
          "history-reset, the keepalive reads as NEW, and the minimal rule decides it (one `minimal` row)",
          b1["reset"] and b1["last_new"] and b1["minimal"] == b0["minimal"] + 1, (b0, b1))
    check("the same request resent after its 200: no second reset, the keepalive is seen, no second `minimal` row",
          not b2["reset"] and not b2["last_new"] and b2["minimal"] == b1["minimal"], (b1, b2))
    c0, c1, c2 = compacted("t8-compact-old", ft, HEAD2 + ring_group("o1") + ring_group("o2") + keepalive_group()
                           + keepalive_group() + slab(1, "post", 900) + event("after the compact"))
    check("a /compact that KEEPS two old rings and two old keepalives, answered and discarded once already: no fire is "
          "counted again, no second discard row or receipt, nothing answered minimal",
          c0["discard"] == c0["receipts"] == 2 and c1["reset"]
          and all(x[k_] == c0[k_] for x in (c1, c2) for k_ in ("count", "discard", "receipts", "minimal")), (c0, c1, c2))
    htree, hsha, _i = tp.history_tree(root, "before-t8-compact", "T8: a /compact's history starts its own count",
                                      "proxy/ferry_tags.py")
    check("CONTROL setup: the tree before it, from history", htree is not None, hsha)
    if htree is not None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("ferry_tags_before_t8", str(htree / "proxy" / "ferry_tags.py"))
        old_ft = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(old_ft)
        h0, h1, _h2 = compacted("t8-compact-before", old_ft, ka_event)
        check(f"CONTROL (must fail the claim): on {hsha[:10]} the same keepalive reads as already seen and leaves no row",
              h1["reset"] and not h1["last_new"] and h1["minimal"] == h0["minimal"], (h0, h1))

    # =========================================================================================
    print("T6 + T35 + T8, added 2026-12-19 (the card's UNBUILT clauses, in-process)")
    # =========================================================================================
    def turn_x(t, messages, *, session, agent=None, tools=TOOLS_MAIN, stream=True, status=200):
        """turn() with the streaming flag free (a background call is not streamed)."""
        hashes = hash_messages(messages)
        headers = {"x-claude-code-session-id": session}
        if agent:
            headers["x-claude-code-agent-id"] = agent
        pl = dict(payload(messages, tools), stream=stream)
        d = t.classify(messages, hashes, "/v1/messages?beta=true", headers, pl)
        wire = t.resolve(d, messages, lambda w: w) if d.live else None
        t.mark_seen(d, status)
        return d, wire

    def rows_of_kind(t):
        return len(receipts(t, "history-reset")), len(receipts(t, "history-rewrite"))

    # ---- T6: a TRUNCATED resend (front-truncated: messages[0] is a different page) ------------------
    print("T6 truncated resend: FULL + history-rewrite, rules act on that request, the owner is not locked")
    t, data, rows, alarms = make("t6-trunc")
    S = "sess-6t"
    full = slab(597) + ring_group("r1") + ring_group("r2") + event("go")      # 1,199
    turn(t, full, session=S)
    own = main_owner(t, S)
    trunc = full[40:]                                                         # n = 1,159 >= 0.5 x 1,199
    d, w = turn(t, trunc, session=S)
    check("truncated resend (the first 40 pages dropped, n=1,159): FULL, history-rewrite (not reset), one receipt "
          "and one tag row, the ring still removed on that very request",
          d.shape == "FULL" and d.rewrite and not d.reset and rows_of_kind(t) == (0, 1)
          and len(rows.tags("history-rewrite")) == 1 and w is not None and len(w) == len(trunc) - 2,
          (d.shape, d.rewrite, d.reset, rows_of_kind(t), w and len(w)))
    d, w = turn(t, trunc[:-1] + [{"role": "assistant", "content": [{"type": "text", "text": "k"}]}] + event("again"),
                session=S)
    check("after the truncated resend the owner is NOT locked: the next request is plain FULL, no new row, last_full_n "
          "re-adopted", d.shape == "FULL" and not d.rewrite and not d.reset and rows_of_kind(t) == (0, 1)
          and t.state["ledger"][own]["last_full_n"] == len(trunc) + 1, (d.shape, rows_of_kind(t)))
    # The TAIL-truncated resend (the same messages[0], later turns dropped: a rewind). Design §3.2
    # detects a rewrite only by a changed messages[0], so this is a plain FULL with NO row. Asserted
    # as what it is (FULL, rules act, not locked); the card's "truncated resend is history-rewrite"
    # does not hold for this shape: reported as a finding, not tested as a pass.
    t2, _, rows2, _ = make("t6-tailtrunc")
    turn(t2, full, session=S)
    tail = full[:899] + event("rewound")
    d, w = turn(t2, tail, session=S)
    check("tail-truncated resend (same head, n=900): FULL, rules act, not locked (no reset)",
          d.shape == "FULL" and not d.reset and t2.state["ledger"][main_owner(t2, S)]["last_full_n"] == 900,
          (d.shape, d.reset))
    print(f"  FINDING (card T6 wording): the tail-truncated resend wrote history-rewrite rows = "
          f"{len(rows2.tags('history-rewrite'))} (the card says a truncated resend is FULL WITH history-rewrite; "
          f"the design detects a rewrite only by a changed messages[0])")

    class NoRewriteTags(ft.Tags):                # PLANTED: the head comparison's verdict dropped
        def _classify(self, d, messages, hashes, path, headers, payload):
            d = super()._classify(d, messages, hashes, path, headers, payload)
            d.rewrite = d.reset = False
            return d

    tc, _, rc, _ = make("t6-trunc-ctl", NoRewriteTags)
    turn(tc, full, session=S)
    d, _ = turn(tc, trunc, session=S)
    check("CONTROL (must fail the claim): with the head verdict dropped the truncated resend writes NO history-rewrite",
          not d.rewrite and rows_of_kind(tc) == (0, 0) and not rc.tags("history-rewrite"), rows_of_kind(tc))

    # ---- T35: Zara's 730-message background call, both orders ----------------------------------------
    print("T35 background call: a same-session 730-message non-streamed side call interleaved with main, both orders")
    t, data, rows, alarms = make("t35-bg")
    S = "sess-35bg"
    main_hist = slab(600)                                                     # 1,200 messages, opus/187t/s
    bg = ([{"role": "user", "content": "background task: summarise the session so far"}]
          + slab(364, "bg") + event("bg go"))                                 # 730 messages, its own head
    seq = []
    m_n = 0

    def main_turn(k):
        h = main_hist + [m for j in range(k) for m in (event(f"hb {j}")[0],
                                                      {"role": "assistant", "content": [{"type": "text", "text": f"ok {j}"}]})]
        return turn_x(t, h + event(f"hb {k}"), session=S)

    d, _ = main_turn(0)
    own = main_owner(t, S)
    head0 = t.state["ledger"][own]["head"]
    bg_own = t.owner_key(S, None, t.f3_key("claude-opus-5-5", 0, False))
    main_untouched = True
    for k, order in enumerate(("bg-first", "main-first", "bg-first")):
        before = counts(t, own)
        if order == "bg-first":
            turn_x(t, bg, session=S, tools=[], stream=False)
            main_untouched &= counts(t, own) == before
            main_turn(k + 1)
        else:
            main_turn(k + 1)
            before = counts(t, own)
            turn_x(t, bg, session=S, tools=[], stream=False)
            main_untouched &= counts(t, own) == before
    led = t.state["ledger"]
    check("730-message background call x3, both orders: zero history-reset / history-rewrite receipts",
          len(bg) == 730 and rows_of_kind(t) == (0, 0), (len(bg), rows_of_kind(t)))
    check("main's head is constant and its last_full_n is main's own latest request (1,207), not the background call's",
          led[own]["head"] == head0 and led[own]["last_full_n"] == 1207, (led[own]["last_full_n"],))
    check("the background call is its OWN owner (session|-|opus/0t/n) with its own head; 2 owners in the sidecar",
          bg_own in led and led[bg_own]["head"] == hash_messages(bg)[0] and len(led) == 2, list(led))
    check("main's ledger is untouched by every background call, and none of the background pages is in it",
          main_untouched and not (set(hash_messages(bg)) - set(hash_messages(main_hist))) & set(led[own]["counts"]),
          main_untouched)

    class SessionOnlyTags2(ft.Tags):
        @staticmethod
        def owner_key(session, agent, f3):
            return session or "-"

    tc, _, _, _ = make("t35-bg-ctl", SessionOnlyTags2)
    turn_x(tc, main_hist + event("hb 0"), session=S)
    turn_x(tc, bg, session=S, tools=[], stream=False)
    turn_x(tc, main_hist + event("hb 0"), session=S)
    check("CONTROL (must fail the claim): owner = session alone: the background call and main rewrite each other's head",
          sum(rows_of_kind(tc)) >= 2, rows_of_kind(tc))

    # ---- T35: a same-session subagent WITH an agent id, identical tool set -----------------------------
    print("T35 agent id: a same-session subagent with x-claude-code-agent-id and main's own tool set is its own owner")
    t, data, rows, alarms = make("t35-agent")
    S = "sess-35a"
    turn_x(t, main_hist + event("hb 0"), session=S)
    own = main_owner(t, S)
    head0 = t.state["ledger"][own]["head"]
    sub = slab(4, "sub") + event("sub q")                                     # 9 messages, FULL
    before = counts(t, own)
    turn_x(t, sub, session=S, agent="agent-sub-1")
    turn_x(t, main_hist + event("hb 0") + [{"role": "assistant", "content": [{"type": "text", "text": "k"}]}]
           + event("hb 1"), session=S)
    turn_x(t, sub + [{"role": "assistant", "content": [{"type": "text", "text": "k"}]}] + event("sub q2"),
           session=S, agent="agent-sub-1")
    led = t.state["ledger"]
    sub_own = t.owner_key(S, "agent-sub-1", t.f3_key("claude-opus-5-5", len(TOOLS_MAIN), True))
    check("same session, same model, same 187 tools, streaming, agent id set: two owners, zero reset/rewrite, "
          "main's head constant, the subagent's pages not in main's ledger",
          sub_own in led and own in led and len(led) == 2 and rows_of_kind(t) == (0, 0) and led[own]["head"] == head0
          and not set(hash_messages(sub)) & set(led[own]["counts"]),
          (list(led), rows_of_kind(t)))

    class NoAgentTags(ft.Tags):                  # PLANTED: the agent id left out of the owner
        @staticmethod
        def owner_key(session, agent, f3):
            return ft.Tags.owner_key(session, None, f3)

    tc, _, _, _ = make("t35-agent-ctl", NoAgentTags)
    turn_x(tc, main_hist + event("hb 0"), session=S)
    turn_x(tc, sub, session=S, agent="agent-sub-1")
    check("CONTROL (must fail the claim): with the agent id left out the subagent resets main's head",
          receipts(tc, "history-reset"), rows_of_kind(tc))

    # ---- T35: the owner LRU holds 8; main, owner of the latest FULL request, is never evicted ------------
    print("T35 owner LRU: 8 owners kept; main, the owner of the most recent FULL request, survives every eviction")

    def lru_run(cls, name, n_new=12):
        tl, _, _, _ = make(name, cls)
        Sm = "sess-lru-main"
        small = slab(3, "m") + event("m")
        turn_x(tl, small, session=Sm)
        mo = main_owner(tl, Sm)
        sizes, main_present, first_gone = [], True, None
        for i in range(n_new):
            turn_x(tl, slab(3, f"o{i}") + event(f"o{i}"), session=f"sess-lru-{i}")     # a new owner arrives
            led_ = tl.state["ledger"]
            sizes.append(len(led_))
            main_present &= mo in led_
            if first_gone is None and tl.owner_key("sess-lru-0", None, tl.f3_key("claude-opus-5-5", len(TOOLS_MAIN), True)) not in led_:
                first_gone = i
            turn_x(tl, small[:-1] + [{"role": "assistant", "content": [{"type": "text", "text": f"k{i}"}]}]
                   + event(f"m{i}"), session=Sm)                                     # main: the most recent FULL again
            main_present &= mo in tl.state["ledger"]
        return sizes, main_present, first_gone

    sizes, main_present, first_gone = lru_run(ft.Tags, "t35-lru")
    check("12 new owners, main FULL between each: the ledger never holds more than 8 owners (OWNERS_MAX)",
          ft.OWNERS_MAX == 8 and max(sizes) == 8, sizes)
    check("main is present after every eviction; the evicted one is the least recently used (the first new owner "
          "goes when the 9th owner arrives)", main_present and first_gone == 7, (main_present, first_gone))
    saved_max = ft.OWNERS_MAX
    ft.OWNERS_MAX = 100                          # PLANTED in-process: the bound lifted (the module file untouched)
    try:
        sizes_c, _, _ = lru_run(ft.Tags, "t35-lru-ctl-bound")
    finally:
        ft.OWNERS_MAX = saved_max
    check("CONTROL (must fail the claim): with the bound lifted the ledger grows past 8 (13 owners)",
          max(sizes_c) == 13, sizes_c)

    class MRUEvictTags(ft.Tags):                 # PLANTED: evict the most recently used other owner
        def _owner_rec(self, owner, create):
            led_ = self.state["ledger"]
            if owner in led_ or not create:
                return super()._owner_rec(owner, create)
            rec = {"head": None, "last_full_n": 0, "next_ord": 1, "counts": {}}
            led_[owner] = rec
            while len(led_) > ft.OWNERS_MAX:
                del led_[[k for k in led_ if k != owner][-1]]
            return rec

    _, main_c, _ = lru_run(MRUEvictTags, "t35-lru-ctl-mru")
    check("CONTROL (must fail the claim): an eviction that takes the most recently used owner evicts main",
          not main_c, main_c)
    # Observation, stated: eviction is plain LRU, so a burst of 8 NEW owners with no main request in
    # between does evict main (it is then no longer the owner of the most recent FULL request). The
    # design calls that loss conservative (everything reads new on main's next FULL request).

    # ---- T8(a), in-process half: seen only on a 200 ----------------------------------------------------
    print("T8(a) in-process: a non-200 marks nothing; the 200 after it marks exactly once")
    t, data, rows, alarms = make("t8-status")
    S = "sess-8s"
    h8 = slab(3) + ring_group("n1") + ring_group("n2") + event("go")
    own = main_owner(t, S)
    d, _ = turn_x(t, h8, session=S, status=529)
    k8 = t.state["kinds"].get("doorbell-ring", {})
    check("status 529: nothing marked SEEN: no ledger for the owner, the ring kind's count 0 and fired[] empty "
          "(the overlay's discard record is resolve's, written before the forward; mark_seen wrote nothing)",
          not counts(t, own) and k8.get("count", 0) == 0 and not k8.get("fired") and own not in t.state["ledger"],
          (counts(t, own), k8))
    d, _ = turn_x(t, h8, session=S, status=200)
    c8 = counts(t, own)
    check("then 200: every page's hash exactly at its occurrence count (one seen mark, not two), ring count 2",
          c8 and all(v == hash_messages(h8).count(k) for k, v in c8.items())
          and t.state["kinds"].get("doorbell-ring", {}).get("count") == 2, (c8, t.state["kinds"]))

    class MarkAnyStatusTags(ft.Tags):             # PLANTED: the status gate dropped
        def mark_seen(self, d, status):
            return super().mark_seen(d, 200)

    tc, dc, _, _ = make("t8-status-ctl", MarkAnyStatusTags)
    turn_x(tc, h8, session=S, status=529)
    check("CONTROL (must fail the claim): with the status gate dropped the 529 marks the event seen",
          bool(counts(tc, main_owner(tc, S))), counts(tc, main_owner(tc, S)))

    # =========================================================================================
    print("T7(a): a count_tokens probe marks nothing and removes nothing; the next turn still fires")
    # =========================================================================================
    t, data, rows, alarms = make("t7a")
    S = "sess-7"
    hist = slab(3) + ring_group("p1") + ring_group("p2") + ring_group("p3") + event("probe me")
    d, w = turn(t, hist, session=S, path="/v1/messages/count_tokens?beta=true")
    own = main_owner(t, S)
    check("probe: shape PROBE, no overlay (resolve None), nothing marked (no ledger for the owner), no kind",
          d.live and d.shape == "PROBE" and w is None and not counts(t, own) and not t.state["kinds"],
          (d.shape, w, counts(t, own), t.state["kinds"]))
    check("probe: no tags.json written at all", not (data / "tags.json").exists())
    d, w = turn(t, hist, session=S)
    check("the identical turn after the probe: FULL, ring kind fires (count 3), two removed, discard rows",
          d.shape == "FULL" and t.state["kinds"].get("doorbell-ring", {}).get("count") == 3
          and w is not None and len(w) == len(hist) - 4 and len(rows.tags("discard")) == 2,
          (d.shape, t.state["kinds"].get("doorbell-ring"), w and len(w)))

    # CONTROL: marking seen on ANY 200 (shape ignored) -- must FAIL (the probe moves the ledger)
    class MarkAnyTags(ft.Tags):
        def mark_seen(self, d, status):
            if d.live and status == 200:
                d.shape = "FULL"
            return super().mark_seen(d, status)

    tc, dc, _, _ = make("t7a-control", MarkAnyTags)
    dd, _ = turn(tc, hist, session=S, path="/v1/messages/count_tokens")
    check("CONTROL (must fail the claim): mark-on-any-200 writes the ledger (every page of the probe) and tags.json",
          len(counts(tc, main_owner(tc, S))) == len(set(hash_messages(hist))) and (dc / "tags.json").exists(),
          (len(counts(tc, main_owner(tc, S))), os.listdir(dc)))

    # =========================================================================================
    print("T30(a), in-process: the flag file is checked on every request")
    # =========================================================================================
    t, data, rows, alarms = make("t30")
    flag = Path(t.kill_switch)
    flag.parent.mkdir(parents=True, exist_ok=True)
    hist = slab(3) + ring_group("k1") + ring_group("k2") + event("go")
    d, w = turn(t, hist)
    check("flag absent: live decision, one ring removed, health state on",
          d.live and w is not None and len(w) == len(hist) - 2 and t.health()["state"] == "on")
    s0 = sha(data / "tags.json")
    flag.write_text("Hark, test\n")
    d, w = turn(t, hist + [{"role": "assistant", "content": [{"type": "text", "text": "r"}]}] + event("more"))
    check("flag present: the NULL decision (hashes still carried), no overlay, nothing marked, state off:kill-switch",
          not d.live and d.reason == "off:kill-switch" and d.hashes is not None and len(d.hashes) == len(hist) + 2
          and w is None and t.health()["state"] == "off:kill-switch" and t.health()["switch_path"] == str(flag),
          (d.live, d.reason, w, t.health()["state"]))
    check("flag present: sha256(tags.json) unchanged (the sidecar is byte-for-byte untouched)",
          sha(data / "tags.json") == s0)
    flag.unlink()
    d, w = turn(t, hist)
    check("flag removed: the next request is live again and the ring is removed (no restart)",
          d.live and w is not None and len(w) == len(hist) - 2 and t.health()["state"] == "on")

    # CONTROL: the decision not conditioned on the flag -- must FAIL (the flag is on, the ring still goes)
    class IgnoresFlagTags(ft.Tags):
        def kill_switch_on(self):
            return False

    tc, _, _, _ = make("t30-control", IgnoresFlagTags)
    flag.write_text("on\n")
    d, w = turn(tc, hist)
    flag.unlink()
    check("CONTROL (must fail the claim): with the flag present the unconditioned plant still removes the ring",
          d.live and w is not None and len(w) == len(hist) - 2, (d.live, w and len(w)))

    # =========================================================================================
    print("T21, in-process: one file, 0600, atomic, no content, reload-identical, schema guard, one lock")
    # =========================================================================================
    BEACON = "BEACON-7f3a9c-this-text-must-never-reach-the-sidecar"
    t, data, rows, alarms = make("t21")
    hist = slab(3) + ring_group("s1") + ring_group("s2") + [
        {"role": "user", "content": BEACON}, {"role": "assistant", "content": [{"type": "text", "text": BEACON}]}
    ] + event(BEACON)
    for i in range(20):
        turn(t, hist + [{"role": "assistant", "content": [{"type": "text", "text": f"r{i}"}]}] + event(f"e{i}"))
    files = sorted(os.listdir(data))
    check("exactly one sidecar file tags.json under $FERRY_DATA (plus the archive dir), no *.tmp* left after 20 writes",
          "tags.json" in files and not [f for f in files if ".tmp" in f]
          and not [f for f in files if f.startswith("tags.") and f != "tags.json"], files)
    mode = os.stat(data / "tags.json").st_mode & 0o777
    check("tags.json is mode 0600", mode == 0o600, oct(mode))
    raw = (data / "tags.json").read_bytes()
    check("the sidecar never contains message content (planted beacon: 0 hits)", BEACON.encode() not in raw)
    check("the sidecar is the versioned schema ferry-tags/1 with ledger, kinds, receipts",
          (lambda st: st.get("schema") == ft.SCHEMA and st["ledger"] and st["kinds"] and st["receipts"])(json.loads(raw)))
    t2 = ft.Tags(BLOCK, str(data), flush_seconds=0)
    check("a fresh module on the same dir loads the identical state (restart-identical)",
          t2.state == json.loads(raw) and t2.off is None)
    # CONTROL for the beacon grep: a planted writer that stores the text IS found (the grep can see)
    planted = json.loads(raw)
    planted["elements"]["gist"] = BEACON
    (root / "t21-plant.json").write_text(json.dumps(planted))
    check("CONTROL (must fail the claim): a planted gist in the file is found by the same grep",
          BEACON.encode() in (root / "t21-plant.json").read_bytes())
    # wrong schema: set aside, tags off, alarm, the module still constructs (the proxy stays up)
    bad = root / "t21-bad"
    bad.mkdir()
    (bad / "tags.json").write_text(json.dumps({"schema": "ferry-tags/99", "ledger": {}}))
    al = Alarms()
    tb = ft.Tags(BLOCK, str(bad), raise_alarm=al, flush_seconds=0)
    d = tb.classify(hist, hash_messages(hist), "/v1/messages", {"x-claude-code-session-id": "s"}, payload(hist))
    check("schema ferry-tags/99: set aside as tags.json.corrupt.<ts>, off:sidecar-corrupt, alarm raised, "
          "the decision is null (pass-through), no exception",
          tb.off == "sidecar-corrupt" and [f for f in os.listdir(bad) if f.startswith("tags.json.corrupt.")]
          and al.raised and al.raised[0][0] == "tags: sidecar unusable" and not d.live
          and tb.health()["state"] == "off:sidecar-corrupt",
          (tb.off, os.listdir(bad), al.raised[:1], d.live))
    # concurrency: two owners, 2 x 60 requests in 12 threads, every ledger increment present
    def hammer(tg, n_threads=12, per=10):
        def work(k):
            sess = f"own-{k % 2}"
            for j in range(per):
                m = slab(3, f"c{k}-{j}") + event(f"e{k}-{j}")      # 7 unique pages per request
                turn(tg, m, session=sess)
        th = [threading.Thread(target=work, args=(k,)) for k in range(n_threads)]
        for x in th:
            x.start()
        for x in th:
            x.join()
        got = {}
        for k in range(2):
            o = tg.owner_key(f"own-{k}", None, tg.f3_key("claude-opus-5-5", len(TOOLS_MAIN), True))
            got[k] = len(counts(tg, o))
        return got

    tcc, dcc, _, _ = make("t21-conc")
    got = hammer(tcc)
    expect = 6 * 10 * 7            # 6 threads per owner x 10 requests x 7 unique pages
    check(f"2 owners x 60 concurrent requests: every ledger increment present ({expect} hashes each)",
          got == {0: expect, 1: expect}, got)
    check("after the hammer: still one file, no *.tmp*, under 4 MB",
          not [f for f in os.listdir(dcc) if ".tmp" in f] and os.path.getsize(dcc / "tags.json") < 4 * 1024 * 1024)

    # CONTROL: no lock -- must FAIL (lost increments). The plant does NOT rewrite _mark: it
    # monkeypatches _owner_rec, a hook _mark already calls inside the locked section, so the
    # record it hands back yields (time.sleep) at the module's OWN write `rec["counts"] = ...`,
    # i.e. between the read `dict(rec["counts"])` and the write-back. The yield has to sit
    # there: a yield before the read never loses an increment even with the lock removed (the
    # GIL serialises the short read-modify-write; measured at widths 0 .. 5 ms, 420/420 every
    # run), which is exactly how the old control was a tautology. The SAME plant runs against
    # the real module (lock kept: every increment present) and against the module with its lock
    # replaced by a no-op context manager (increments lost). The width is widened until the
    # lockless module loses, and the width that did it is recorded in the check.
    class NoLockTags(ft.Tags):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.lock = contextlib.nullcontext()

    class YieldAtWriteRec(dict):
        width = 0.0

        def __setitem__(self, key, value):
            if key == "counts":
                time.sleep(YieldAtWriteRec.width)         # another request's read-modify-write lands here
            super().__setitem__(key, value)

    _orig_owner_rec = ft.Tags._owner_rec

    def _yielding_owner_rec(self, owner, create):
        rec = _orig_owner_rec(self, owner, create)
        if rec is not None and not isinstance(rec, YieldAtWriteRec):
            rec = YieldAtWriteRec(rec)
            self.state["ledger"][owner] = rec
        return rec

    ft.Tags._owner_rec = _yielding_owner_rec
    try:
        width_used, got_nolock = None, None
        for w in (0.0, 1e-5, 1e-4, 1e-3, 1e-2):
            YieldAtWriteRec.width = w
            tnl, _, _, _ = make(f"t21-nolock-{w}", NoLockTags)
            got_nolock = hammer(tnl)
            if got_nolock[0] < expect or got_nolock[1] < expect:
                width_used = w
                break
        check(f"CONTROL (must fail the claim): the lock replaced by a no-op, the same yield-at-write plant "
              f"loses increments (yield width {width_used}s)",
              width_used is not None, got_nolock)
        if width_used is not None:
            YieldAtWriteRec.width = width_used
            tyl, dyl, _, _ = make("t21-yield-locked")
            got_locked = hammer(tyl)
            check(f"the real module under the same yield-at-write plant (width {width_used}s): "
                  f"every ledger increment present ({expect} hashes each), so the lock is what keeps them, "
                  f"not the GIL (lockless lost {expect - min(got_nolock.values())} at this width)",
                  got_locked == {0: expect, 1: expect}, got_locked)
            check("after the planted hammer: still one file, no *.tmp*",
                  not [f for f in os.listdir(dyl) if ".tmp" in f] and (dyl / "tags.json").exists())
    finally:
        ft.Tags._owner_rec = _orig_owner_rec

    # =========================================================================================
    print("T21, real proxy: the data dir is 0700 (new and pre-existing), tags.json 0600 inside it")
    # =========================================================================================
    # Card T21: "0600 in a 0700 dir (umask 0o077, server.py:23)". Two ways a data dir comes
    # to exist: the proxy makes it (FERRY_DATA names a path that does not exist yet: the
    # umask decides its mode) or it is already there with loose bits (the start-up tighten
    # walk decides). CONTROL: a COPY of the tree with BOTH the umask and the tighten walk's
    # chmod planted out; the module under test is never edited.
    import _tags_proxy as _px21
    if os.name == "nt":
        print("  SKIP(env): T21 dir mode is POSIX mode bits -- UNMEASURED on Windows")
    else:
        _rec21 = _px21.Recorder()
        _hist21 = slab(3) + ring_group("d1") + ring_group("d2") + ring_group("d3") + event("go")

        def t21_dir_run(tree, name):
            base = root / name
            fresh = base / "made-by-proxy" / "ferry-data"         # does not exist: the proxy creates it
            loose = base / "loose-ferry-data"
            loose.mkdir(parents=True)
            os.chmod(loose, 0o755)
            out = {}
            for label, data, env in (("fresh", fresh, {"FERRY_DATA": str(fresh)}), ("loose", loose, None)):
                try:
                    p = _px21.start_proxy(base, f"{label}", BLOCK, _rec21.port, PROCS, tree=tree,
                                          data=(None if env else data), extra_env=env)
                except _px21.CouldNotLook as e:
                    return {"could_not_look": str(e)}
                _px21.send(p.port, payload(_hist21), session=f"sess-t21-{label}")
                _px21.wait_until(lambda: (data / "tags.json").exists())
                time.sleep(0.3)
                sj = data / "tags.json"
                out[label] = {"dir": oct(os.stat(data).st_mode & 0o777),
                              "tags_json": oct(os.stat(sj).st_mode & 0o777) if sj.exists() else None}
                p.stop()
            return out

        r21d = t21_dir_run(REPO, "t21-dir")
        if "could_not_look" in r21d:
            print(f"COULD-NOT-LOOK: {r21d['could_not_look']}"); teardown(); sys.exit(3)
        check("T21: a data dir the proxy CREATES is mode 0700, and tags.json in it is 0600",
              r21d["fresh"] == {"dir": "0o700", "tags_json": "0o600"}, r21d)
        check("T21: a pre-existing 0755 data dir is tightened to 0700 at start; tags.json in it is 0600",
              r21d["loose"] == {"dir": "0o700", "tags_json": "0o600"}, r21d)
        _tree21, _p21 = _px21.plant_tree(root, "plant-t21-umask", {"proxy/server.py": [
            ("os.umask(0o077)\n", "os.umask(0o022)  # PLANTED: no owner-only umask\n"),
            ("                    os.chmod(_name, _mode)\n", "                    pass  # PLANTED: no tighten\n")]})
        r21p = t21_dir_run(_tree21, "t21-dir-plant") if not _p21 else {}
        check("CONTROL (must fail the claim): with the umask and the tighten walk planted out of a tree copy, the "
              "created dir is 0755 and the pre-existing dir stays 0755",
              not _p21 and (r21p.get("fresh") or {}).get("dir") == "0o755"
              and (r21p.get("loose") or {}).get("dir") == "0o755", (_p21, r21p))
        _rec21.server.shutdown()

    # =========================================================================================
    print("T31: ferry_config validates the whole block; install refuses; the proxy stays up")
    # =========================================================================================
    home = root / "t31-home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "settings.json").write_text('{"env": {}}\n')
    settings_sha0 = sha(home / ".claude" / "settings.json")
    ENV31 = {k: v for k, v in os.environ.items()
             if not k.startswith(("ROLLING_CONTEXT_", "FERRY_", "ANTHROPIC_")) and k != "CLAUDE_CONFIG_DIR"}
    ENV31.update(home_env(home), CLAUDE_CONFIG_DIR=str(home / ".claude"))

    def install(tags, hooks_dir=REPO / "hooks"):
        (home / "preferences.json").write_text(json.dumps(
            {"ferry": {"port": 15751, "trigger": 800000, "target": 600000, "tags": tags}}))
        r = subprocess.run([sys.executable, str(hooks_dir / "ferry_config.py"), "install"], env=ENV31,
                           capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    BAD = [
        ({"enabled": "yes"}, "tags.enabled"),
        ({"enabled": True, "kill_switch": "relative/flag"}, "tags.kill_switch"),
        ({"enabled": True, "rules": {"name": "doorbell-ring"}}, "tags.rules"),
        ({"enabled": True, "rules": [{"name": "doorbell-wring", "kind": "builtin"}]}, "tags.rules[doorbell-wring].kind"),
        ({"enabled": True, "rules": [{"name": "junk", "match": {"text_prefix": ["[junk]"]}, "policy": "discard",
                                      "found_markers": ["mail"], "reply_max_chars": 200}]}, "tags.rules[junk].why"),
        ({"enabled": True, "rules": [{"name": "hb", "match": {"text_prefix": ["[keepalive check]"]},
                                      "policy": "minimal", "loop_tools": ["Bash"]}]}, "tags.rules[hb].loop_tools[0]"),
        ({"enabled": False, "pin_budget_tokens": 300000}, "tags.pin_budget_tokens"),
    ]
    all_ok = True
    for blk, field in BAD:
        code, out = install(blk)
        ok = code != 0 and f'"{field}"' in out
        if not ok:
            all_ok = False
            check(f"install refuses {json.dumps(blk)[:60]} naming {field}", False, (code, out[-300:]))
    check("seven bad blocks through `ferry_config.py install`: exit non-zero, the field named", all_ok)
    check("settings.json sha256 unchanged by the seven refusals (nothing written)",
          sha(home / ".claude" / "settings.json") == settings_sha0)
    code, out = install({"enabled": False, "pin_budget_tokens": 200000})
    check("pin_budget_tokens 200,000 with trigger 800,000 (exactly 25%): accepted, exit 0, no WARN",
          code == 0 and "WARN" not in out, (code, out[-200:]))
    check("the proxy's own resolver agrees: tags_error names the same seven fields in-process",
          all((fc.tags_error(json.dumps(b), 800000, 600000) or ("",))[0] == f for b, f in BAD))

    # CONTROL: a planted ferry_config with NO validation installs the bad block -- must FAIL
    phooks = root / "t31-plant" / "hooks"
    shutil.copytree(REPO / "hooks", phooks, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REPO / "proxy", root / "t31-plant" / "proxy", ignore=shutil.ignore_patterns("__pycache__"))
    src = (phooks / "ferry_config.py").read_text(encoding="utf-8")
    needle = "def tags_error(raw, trigger=None, target=None):\n"
    assert needle in src
    (phooks / "ferry_config.py").write_text(src.replace(needle, needle + "    return None  # PLANTED: no validation\n", 1),
                                            encoding="utf-8")
    code, out = install(BAD[6][0], hooks_dir=phooks)
    check("CONTROL (must fail the claim): the planted no-validation ferry_config installs the 300,000 pin cap (exit 0)",
          code == 0 and "refusing" not in out, (code, out[-200:]))

    # =========================================================================================
    print("REAL PROXY: the wire (stub upstream's record), /health, kill -9, config-error")
    # =========================================================================================
    GOT = []     # (path, n_messages, sha256(body)) as the STUB received them

    class Stub(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def log_message(self, *a): pass
        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0)); raw = self.rfile.read(n)
            msgs = json.loads(raw).get("messages", [])
            GOT.append((self.path, len(msgs), hashlib.sha256(raw).hexdigest()))
            if "count_tokens" in self.path:
                body = json.dumps({"input_tokens": 4242, "stub": "probe-reply-verbatim"}).encode()
                ctype = "application/json"
            else:
                ev = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant",
                       "model": "m", "content": [], "usage": {"input_tokens": 1000, "output_tokens": 1}}},
                      {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
                      {"type": "message_stop"}]
                body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev).encode()
                ctype = "text/event-stream"
            self.send_response(200); self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    stub = HTTPServer(("127.0.0.1", 0), Stub); UP = stub.server_port
    threading.Thread(target=stub.serve_forever, daemon=True).start()

    def free_port():
        s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

    def start_proxy(name, tags_block, data=None):
        data = data or (root / name / "ferry-data")
        data.mkdir(parents=True, exist_ok=True)
        phome = root / name / "home"; (phome / ".claude").mkdir(parents=True, exist_ok=True)
        port = free_port()
        (phome / "preferences.json").write_text(json.dumps(
            {"instanceId": name, "ferry": {"port": port, "trigger": 800000, "target": 600000}}))
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("ROLLING_CONTEXT_", "FERRY_", "ANTHROPIC_")) and k != "CLAUDE_CONFIG_DIR"}
        env.update(home_env(phome), CLAUDE_CONFIG_DIR=str(phome / ".claude"), FERRY_DATA=str(data),
                   ROLLING_CONTEXT_CURATION="ferry", ROLLING_CONTEXT_PORT=str(port),
                   ROLLING_CONTEXT_UPSTREAM=f"http://127.0.0.1:{UP}", ROLLING_CONTEXT_TRIGGER="800000",
                   ROLLING_CONTEXT_TARGET="600000", ROLLING_CONTEXT_LOG=str(root / name / "debug.log"),
                   ROLLING_CONTEXT_HOME=str(root / name / "rch"))
        if tags_block is not None:
            env["FERRY_TAGS_JSON"] = json.dumps(tags_block)
        logf = open(root / name / "proxy.log", "a")
        p = subprocess.Popen([sys.executable, "server.py"], cwd=str(REPO / "proxy"), env=env,
                             stdout=logf, stderr=subprocess.STDOUT)
        PROCS.append(p)
        for _ in range(80):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1); return p, port, data
            except Exception:
                if p.poll() is not None:
                    break
                time.sleep(0.25)
        print(f"COULD-NOT-LOOK: proxy {name} never answered /health"); teardown(); sys.exit(3)

    def health(port):
        return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=10).read())

    def send(port, pl, path="/v1/messages?beta=true", session="sess-proxy"):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(pl).encode(),
                                     headers={"Content-Type": "application/json", "x-api-key": "t",
                                              "X-Claude-Code-Session-Id": session}, method="POST")
        return urllib.request.urlopen(req, timeout=60).read()

    def rows_of(data):
        p = data / "metrics.csv"
        return list(csv.DictReader(open(p, encoding="utf-8"))) if p.exists() else []

    def wait_until(pred, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            if pred():
                return True
            time.sleep(0.1)
        return pred()

    hist = slab(3) + ring_group("w1") + ring_group("w2") + ring_group("w3") + slab(2, "y", 70) + event("go")
    RAW_N = len(hist)                                        # 17
    pl = payload(hist)
    flag = Path(BLOCK["kill_switch"])
    flag.parent.mkdir(parents=True, exist_ok=True)
    if flag.exists():
        flag.unlink()
    p, port, data = start_proxy("live", BLOCK)
    h = health(port)["tags"]
    check("live proxy: /health.tags.state == on, switch_path is the configured flag, the four rules listed",
          h.get("state") == "on" and h.get("switch_path") == str(flag)
          and set(h.get("rules") or []) == set(ft.BUILTIN_KINDS), h)
    # T7(a) on the wire: the probe first
    probe_bytes = send(port, pl, path="/v1/messages/count_tokens?beta=true")
    check("probe: the stub received the body UNTOUCHED (17 messages: the three rings still there)",
          GOT and GOT[-1][0].startswith("/v1/messages/count_tokens") and GOT[-1][1] == RAW_N, GOT[-1:])
    check("probe: the response bytes are exactly what the stub sent (relayed unchanged)",
          json.loads(probe_bytes).get("stub") == "probe-reply-verbatim", probe_bytes[:120])
    check("probe: no tags.json written (nothing marked seen), the row is `probe`",
          wait_until(lambda: any(r["event"] == "probe" for r in rows_of(data))) and not (data / "tags.json").exists())
    # the turn: two rings leave the wire
    send(port, pl)
    check("turn after the probe: the stub received 13 messages (two ring groups removed, the latest kept)",
          GOT[-1][1] == RAW_N - 4, GOT[-1])
    def ring_kind():
        # The discard rows are written at H2, the kind record persisted at H4 after the relay
        # (card follow-up 28), so wait for the RECORD itself, not the file or the rows (Crossing).
        try:
            return json.loads((data / "tags.json").read_text(encoding="utf-8"))["kinds"].get("doorbell-ring")
        except (OSError, ValueError, KeyError):
            return None
    check("the sidecar appears (0600), kind doorbell-ring count 3, two `tag` discard rows",
          wait_until(lambda: (ring_kind() or {}).get("count") == 3 and len([r for r in rows_of(data)
                      if r["event"] == "tag" and "op=discard" in r["note"]]) == 2)
          and (os.stat(data / "tags.json").st_mode & 0o777) == 0o600,
          (os.listdir(data), [r["note"][:100] for r in rows_of(data) if r["event"] == "tag"]))
    check("the kind's one verbatim example is archived as an ordinary record under archive/, the later instance is not",
          (lambda ex: ex and (data / "archive" / ex.split("#")[0]).exists()
           and sum(1 for ln in open(data / "archive" / ex.split("#")[0]) if "Noted (w1)" in ln) == 1
           and not any("Noted (w2)" in ln for ln in open(data / "archive" / ex.split("#")[0])))(
              (ring_kind() or {}).get("example")),
          ring_kind())
    # T30(a) on the wire
    s_before = sha(data / "tags.json")
    flag.write_text("Hark: test\n")
    send(port, pl)
    check("kill switch ON (no restart): the next body carries all 17 messages (the rings ship again)",
          GOT[-1][1] == RAW_N, GOT[-1])
    h = health(port)["tags"]
    check("kill switch ON: /health.tags.state == off:kill-switch, switch_path reported",
          h.get("state") == "off:kill-switch" and h.get("switch_path") == str(flag), h)
    time.sleep(0.3)
    check("kill switch ON: sha256(tags.json) unchanged", sha(data / "tags.json") == s_before)
    flag.unlink()
    send(port, pl)
    check("kill switch removed: the next body is overlaid again (13 messages), state on",
          GOT[-1][1] == RAW_N - 4 and health(port)["tags"].get("state") == "on", GOT[-1])
    # T21 kill -9 + restart: the sidecar is what it was
    time.sleep(0.3)
    s_k9 = sha(data / "tags.json")
    os.kill(p.pid, signal.SIGKILL); p.wait(timeout=10)
    p2, port2, _ = start_proxy("live", BLOCK, data=data)
    h = health(port2)["tags"]
    check("kill -9 + restart on the same data dir: tags.json byte-identical, one owner and the kind count 3 in /health",
          sha(data / "tags.json") == s_k9 and h.get("owners") == 1 and (h.get("kinds") or {}).get("doorbell-ring") == 3, h)
    send(port2, pl)
    check("after the restart the ledger is live: the body is overlaid again (13 messages)", GOT[-1][1] == RAW_N - 4, GOT[-1])
    p2.terminate(); p2.wait(timeout=10)
    # T21: a wrong-schema sidecar never kills the proxy
    bad = root / "badschema" / "ferry-data"; bad.mkdir(parents=True)
    (bad / "tags.json").write_text(json.dumps({"schema": "ferry-tags/99", "ledger": {}}))
    p3, port3, _ = start_proxy("badschema", BLOCK, data=bad)
    h = health(port3)
    send(port3, pl)
    check("schema ferry-tags/99 at start: proxy UP, /health.tags.state == off:sidecar-corrupt, alarm, file set aside, "
          "the body passes through with all 17 messages",
          h["tags"].get("state") == "off:sidecar-corrupt" and h.get("alarm")
          and [f for f in os.listdir(bad) if f.startswith("tags.json.corrupt.")] and GOT[-1][1] == RAW_N,
          (h["tags"].get("state"), h.get("alarm"), os.listdir(bad), GOT[-1]))
    p3.terminate(); p3.wait(timeout=10)
    # T31: the bad block at the proxy: UP, config-error, alarm, body == raw
    p4, port4, d4 = start_proxy("badblock", {"enabled": True, "pin_budget_tokens": 300000,
                                             "kill_switch": BLOCK["kill_switch"]})
    h = health(port4)
    send(port4, pl)
    al = [r for r in rows_of(d4) if r["event"] == "alarm" and "tags config invalid" in r["note"]]
    check("pin_budget_tokens 300,000 at the proxy: /health 200, tags.state config-error naming pin_budget_tokens, "
          "an alarm row, tags OFF, and the forwarded body is the raw 17 messages (master's)",
          h["tags"].get("state") == "config-error" and "pin_budget_tokens" in (h["tags"].get("reason") or "")
          and h["tags"].get("enabled") is False and al and GOT[-1][1] == RAW_N
          and not (d4 / "tags.json").exists(),
          (h["tags"], al[:1], GOT[-1]))
    ps = [r for r in rows_of(d4) if r["event"] == "proxy_start"]
    check("proxy_start row says tags=config-error (the Observatory reads the set-point)",
          ps and "tags=config-error" in ps[-1]["note"], ps and ps[-1]["note"])
    p4.terminate(); p4.wait(timeout=10)

finally:
    teardown()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
