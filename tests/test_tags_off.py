#!/usr/bin/env python3
"""T28(a): Ferry off = tags off. /rolling-context:off (the session marker) and the
machine-wide flag each lift the ring removal; the sidecar is untouched meanwhile.

Stage-1 review (31-STAGE-1-REVIEW-FINDINGS.json, high #2): the row had NO evidence --
only the one line in server.py (`_tdec = _tagger.null(_tdec, "disabled")`) existed, and
plant P11 (that line replaced by `pass`) left core 62/62, rules 60/60, discard 25/25
green. This suite is the evidence, on the WIRE: a real proxy, tags on, a recording stub
upstream, the 17-message history test_tags_core uses (three rings: two leave the wire,
13 messages reach the stub).

  1. baseline: 13 of 17 reach the stub (the removal is live); tags.json appears.
  2. the session marker `<<rolling-context:session-off>>` inside a
     <local-command-stdout> block (what commands/off.md prints through switch.py, read
     from switch.MARKER_OFF, never retyped): ALL 17 reach the stub, the request row is
     marked `off`, sha256(tags.json) unchanged, no new discard row.
  3. the latch: the next request of the SAME session without the marker still ships 17
     (server.py's SessionToggleStore: subagents and later turns inherit it).
  4. another session is unaffected: 13.
  5. `<<rolling-context:session-on>>` in the first session: 13 again (newest marker wins).
  6. the machine-wide flag (switch.flag_path() under ROLLING_CONTEXT_HOME): 17 for the
     untouched session, row `off`, sha256 unchanged; flag removed: 13.

CONTROL (must fail the claim) = plant P11: a copy of the tree with the `disabled` null
replaced by `pass`. Through it, the marker request and the flagged request both reach
the stub with 13 messages while their rows say `off`: Ferry believed itself off and the
tags layer removed rings anyway. The plant is refused unless its needle occurs exactly
once (a control that silently missed measures nothing).

Private temp root, removed at exit unless a check failed. Ports: the stub on 0, the
proxies on free ports. Hark, 2026-12-13. Design v1 §4 ("Ferry off = tags off"), card T28.
"""
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
from _tags_fixtures import ring_group, slab, event, payload, block_for  # noqa: E402
import _tags_proxy as px  # noqa: E402
import switch  # noqa: E402  (MARKER_OFF / MARKER_ON: what /rolling-context:off prints)

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:400]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-tags-off-"))
PROCS = []


def teardown():
    px.stop_all(PROCS)
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


def stdout_block(marker):
    """Slash-command output as it lands in the transcript (server.py matches ONLY
    inside <local-command-stdout>...</local-command-stdout>)."""
    return f"<local-command-stdout>{marker}</local-command-stdout>"


HIST = slab(3) + ring_group("w1") + ring_group("w2") + ring_group("w3") + slab(2, "y", 70) + event("go")
RAW_N = len(HIST)                                                     # 17
WIRE_N = RAW_N - 4                                                    # w1, w2 removed; w3 (latest) stays
MARK_IDX = 12                                                         # the "y 70" user page carries the marker


def with_marker(marker):
    h = list(HIST)
    h[MARK_IDX] = {"role": "user", "content": stdout_block(marker)}
    return h


HIST_OFF, HIST_ON = with_marker(switch.MARKER_OFF), with_marker(switch.MARKER_ON)
BLOCK = block_for(root)
check("history: 17 messages, the marker variants keep 17 and put the marker in a user text page",
      RAW_N == 17 and len(HIST_OFF) == len(HIST_ON) == 17 and HIST_OFF[MARK_IDX]["role"] == "user"
      and switch.MARKER_OFF in HIST_OFF[MARK_IDX]["content"] and switch.MARKER_ON in HIST_ON[MARK_IDX]["content"])

rec = px.Recorder()


def last_request_row(data):
    rows = px.request_rows(data)
    return rows[-1] if rows else {}


def discard_rows(data):
    return [r for r in px.rows_of(data) if r["event"] == "tag" and "op=discard" in (r.get("note") or "")]


try:
    try:
        live = px.start_proxy(root, "live", BLOCK, rec.port, PROCS)
    except px.CouldNotLook as e:
        print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
    h = px.health(live.port)["tags"]
    check("live proxy: /health.tags.state == on", h.get("state") == "on", h)

    # 1. baseline
    px.send(live.port, payload(HIST), session="sess-A")
    check(f"baseline (session A): the stub received {WIRE_N} of {RAW_N} messages (two rings left the wire)",
          rec.last["n"] == WIRE_N, rec.last["n"])
    check("baseline: tags.json appears and two discard rows are written",
          px.wait_until(lambda: (live.data / "tags.json").exists() and len(discard_rows(live.data)) == 2),
          (os.listdir(live.data), len(discard_rows(live.data))))
    time.sleep(0.5)                                      # mark_seen persists after the relay
    s0 = px.sha(live.data / "tags.json")
    n_disc = len(discard_rows(live.data))

    # 2. the session marker
    px.send(live.port, payload(HIST_OFF), session="sess-A")
    check(f"session marker OFF: ALL {RAW_N} messages reach the stub (the rings ship again)",
          rec.last["n"] == RAW_N, rec.last["n"])
    check("session marker OFF: the request row carries the `off` mark",
          px.wait_until(lambda: "off" in px.marks(last_request_row(live.data))), last_request_row(live.data).get("note"))
    time.sleep(0.5)
    check("session marker OFF: sha256(tags.json) unchanged, no new discard row (the null decision marks nothing)",
          px.sha(live.data / "tags.json") == s0 and len(discard_rows(live.data)) == n_disc,
          (px.sha(live.data / "tags.json") == s0, len(discard_rows(live.data))))
    check("session marker OFF: /health.tags.state stays `on` (Ferry's switch, not the tags kill switch)",
          px.health(live.port)["tags"].get("state") == "on")

    # 3. the latch
    px.send(live.port, payload(HIST), session="sess-A")
    check(f"same session, no marker in the request: still {RAW_N} (the toggle is latched to the session id)",
          rec.last["n"] == RAW_N, rec.last["n"])
    # 4. another session
    px.send(live.port, payload(HIST), session="sess-B")
    check(f"another session: {WIRE_N} (per-session scope: session B is untouched by A's toggle)",
          rec.last["n"] == WIRE_N, rec.last["n"])
    # 5. back on
    px.send(live.port, payload(HIST_ON), session="sess-A")
    check(f"session marker ON in session A: {WIRE_N} again (the newest marker wins)",
          rec.last["n"] == WIRE_N, rec.last["n"])
    time.sleep(0.5)
    s1 = px.sha(live.data / "tags.json")

    # 6. the machine-wide flag
    flag = Path(live.rch) / "disabled"
    saved = os.environ.get("ROLLING_CONTEXT_HOME")
    os.environ["ROLLING_CONTEXT_HOME"] = str(live.rch)        # what start_proxy gave the proxy
    try:
        expected = Path(switch.flag_path())
    finally:
        if saved is None:
            os.environ.pop("ROLLING_CONTEXT_HOME", None)
        else:
            os.environ["ROLLING_CONTEXT_HOME"] = saved
    check("the flag this suite writes is switch.flag_path() for the proxy's ROLLING_CONTEXT_HOME (the path switch.py `off --global` writes)",
          flag == expected, (flag, expected))
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("rolling-context disabled via /rolling-context:off --global\n")
    px.send(live.port, payload(HIST), session="sess-B")
    check(f"machine-wide flag ON (no restart): {RAW_N} messages reach the stub for the untouched session B",
          rec.last["n"] == RAW_N, rec.last["n"])
    check("machine-wide flag ON: the request row carries `off`",
          px.wait_until(lambda: "off" in px.marks(last_request_row(live.data))), last_request_row(live.data).get("note"))
    time.sleep(0.5)
    check("machine-wide flag ON: sha256(tags.json) unchanged", px.sha(live.data / "tags.json") == s1)
    flag.unlink()
    px.send(live.port, payload(HIST), session="sess-B")
    check(f"flag removed: {WIRE_N} again (read fresh on every request)", rec.last["n"] == WIRE_N, rec.last["n"])
    live.stop()

    # ---- CONTROL: plant P11 -----------------------------------------------------------------------
    needle = '                _tdec = _tagger.null(_tdec, "disabled")     # Ferry off = tags off (§4, T28)\n'
    tree, problems = px.plant_tree(root, "plant-p11", {
        "proxy/server.py": [(needle, "                pass  # PLANTED (P11): Ferry off, tags still acting\n")]})
    check("control setup: the `disabled` null site occurs exactly once in server.py (the plant took)", not problems, problems)
    if not problems:
        n0 = len(rec.got)
        try:
            ctl = px.start_proxy(root, "plant-p11", BLOCK, rec.port, PROCS, tree=tree)
        except px.CouldNotLook as e:
            print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
        px.send(ctl.port, payload(HIST), session="sess-C")
        base_ok = rec.last["n"] == WIRE_N
        px.send(ctl.port, payload(HIST_OFF), session="sess-C")
        row = last_request_row(ctl.data) if px.wait_until(lambda: len(px.request_rows(ctl.data)) >= 2) else {}
        check(f"CONTROL (must fail the claim): through the planted proxy the marker request reaches the stub with "
              f"{WIRE_N} messages while its row says `off` (Ferry off, rings removed anyway)",
              base_ok and rec.last["n"] == WIRE_N and "off" in px.marks(row), (base_ok, rec.last["n"], row.get("note")))
        cflag = Path(ctl.rch) / "disabled"
        cflag.parent.mkdir(parents=True, exist_ok=True)
        cflag.write_text("x\n")
        px.send(ctl.port, payload(HIST), session="sess-D")
        row = last_request_row(ctl.data) if px.wait_until(lambda: len(px.request_rows(ctl.data)) >= 3) else {}
        check(f"CONTROL (must fail the claim): the machine-wide flag through the plant: {WIRE_N} on the wire, row `off`",
              rec.last["n"] == WIRE_N and "off" in px.marks(row), (rec.last["n"], row.get("note")))
        check("control: every request of this suite was recorded by the stub (no silent 502)",
              len(rec.got) == n0 + 3, len(rec.got) - n0)
        ctl.stop()
finally:
    teardown()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
