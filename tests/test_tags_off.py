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

  7. (2026-12-19, card UNBUILT) an op QUEUED while off -- under the session marker and under the
     machine flag: the off request ships all 17, `status` exits 1, the spool and tags.json are
     byte-unchanged; the first live request applies it (status 0).
  8. a base URL moved UPSTREAM: the client talks to the stub directly (with an op queued and turns the
     proxy never sees); meanwhile status 1, spool and sidecar unchanged; the first request back is
     overlaid, the op applies, and no history-reset/-rewrite receipt is written (a sensitivity check:
     a return with a changed first page DOES write one). "No proxy at all" has no further proxy-side
     claim: the client's own history is complete by construction here (recommended to v2: only a
     real Claude Code transcript could falsify it).
  9. T30 fixture 2: the kill switch with no curation before it: the body is byte-identical to a MASTER
     proxy's, master = git archive of the parent of the commit that `log -S "import ferry_tags" --
     proxy/server.py` names (history, never a branch name).

  10. (T28, "nothing is minimal") a mind with a minimal heartbeat rule and a tagged working set, on
     each Ferry-off path -- the session marker, the machine-wide flag, a base URL moved upstream: the
     keepalive goes out FULL (the client's history whole), no minimal row, the sidecar unchanged;
     live again, the next keepalive is minimal. The live heartbeat just before each path is the
     sensitivity check. CONTROL: through P11 the marker's and the flag's keepalive are still MINIMAL.

CONTROL (must fail the claim) = plant P11: a copy of the tree with the `disabled` null
replaced by `pass`. Through it, the marker request and the flagged request both reach
the stub with 13 messages while their rows say `off`: Ferry believed itself off and the
tags layer removed rings anyway. The plant is refused unless its needle occurs exactly
once (a control that silently missed measures nothing). Through P11 an op queued before the
marker request is CONSUMED by it (status 0). T30 fixture 2's control: a tree copy whose classify()
never reads the kill switch ships 13 under the flag, not the master body.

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
from _tags_fixtures import ring_group, slab, event, payload, block_for, assistant  # noqa: E402
import subprocess  # noqa: E402
import _tags_proxy as px  # noqa: E402
import _tags_min as mn  # noqa: E402  (section 10: the stage-4 heartbeat mind)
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


def cli(data, *args, tree=REPO, session=None):
    argv, env = px.typed_in(tree, session, args) if session else (args, None)
    r = subprocess.run([sys.executable, str(Path(tree) / "proxy" / "ferry_tag.py"), "--data", str(data), *argv],
                       capture_output=True, text=True, timeout=30, env=env)
    return r.returncode, r.stdout + r.stderr


def queue_op(data, session, tree=REPO, text="turn 1:"):
    """One `add notes --grep` op through the real CLI -> op_id (None when not queued). An add
    changes nothing on the wire, so the ring counts below still read the overlay alone."""
    rc, out = cli(data, "add", "notes", "--grep", text, tree=tree, session=session)
    return px.queued_id(out) if rc == 0 else None         # (tags off: a line about that comes first; test_tags_off_said.py)


def status(data, op, tree=REPO):
    return cli(data, "status", op, tree=tree)[0]          # 0 applied, 1 queued, 2 failed, 3 refused


def spool_bytes(data):
    f = Path(data) / "tags.ops.jsonl"
    return f.read_bytes() if f.exists() else None


def resets(data):
    """history-reset / history-rewrite receipts (they live in the sidecar's `receipts`, not the op
    receipts file)."""
    f = Path(data) / "tags.json"
    if not f.exists():
        return 0
    return sum(1 for r in json.loads(f.read_text()).get("receipts", [])
               if r.get("op") in ("history-reset", "history-rewrite"))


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

    # 7. an op QUEUED while Ferry is off (card T28: the spool is not consumed, ops stay queued,
    #    status exit 1, and apply at the first live request; nothing is refused). Session marker
    #    first (a fresh session E), then the machine-wide flag (session F).
    for label, sess, set_off, req_off, set_on, req_on in (
            ("session marker", "sess-E", lambda: None, HIST_OFF, lambda: None, HIST_ON),
            ("machine-wide flag", "sess-F", lambda: (flag.parent.mkdir(parents=True, exist_ok=True),
                                                    flag.write_text("x\n")), HIST, lambda: flag.unlink(), HIST)):
        set_off()
        op = queue_op(live.data, sess)
        sp0, s_side = spool_bytes(live.data), px.sha(live.data / "tags.json")
        px.send(live.port, payload(req_off), session=sess)
        n_off = rec.last["n"]
        time.sleep(0.5)
        check(f"op queued while off ({label}): the off request ships ALL {RAW_N}; status <op> exits 1 (queued); "
              f"the spool and sha256(tags.json) are byte-for-byte unchanged",
              op is not None and n_off == RAW_N and status(live.data, op) == 1
              and spool_bytes(live.data) == sp0 and px.sha(live.data / "tags.json") == s_side,
              (op, n_off, status(live.data, op) if op else None, spool_bytes(live.data) == sp0))
        set_on()
        px.send(live.port, payload(req_on), session=sess)
        check(f"op queued while off ({label}): the first live request applies it (status exit 0) and the "
              f"overlay is back ({WIRE_N} on the wire)",
              op is not None and status(live.data, op) == 0 and rec.last["n"] == WIRE_N,
              (status(live.data, op) if op else None, rec.last["n"]))

    # 8. a base URL moved UPSTREAM (the client talks to the upstream directly; no proxy in the path)
    #    while an op is queued, with the history growing by turns the proxy never sees. While bypassed
    #    nothing of Ferry's runs, so the measurable claim is the proxy's: its sidecar and spool are
    #    untouched meanwhile, and the first request BACK through it is an ordinary FULL request (the
    #    overlay is back, the op applies, no history-reset / -rewrite receipt locks the owner).
    op = queue_op(live.data, "sess-G")
    sp0, s_side, r0 = spool_bytes(live.data), px.sha(live.data / "tags.json"), resets(live.data)
    HIST_GAP = HIST + [assistant("go: done")] + slab(1, "z", 80) + event("go again")
    px.send(rec.port, payload(HIST_GAP), session="sess-G")             # straight to the upstream
    check(f"base URL moved upstream: the upstream received the client's {len(HIST_GAP)} messages whole (rings included)",
          rec.last["n"] == len(HIST_GAP), rec.last["n"])
    check("base URL moved upstream: meanwhile status <op> exits 1 and the spool and sha256(tags.json) are unchanged",
          op is not None and status(live.data, op) == 1 and spool_bytes(live.data) == sp0
          and px.sha(live.data / "tags.json") == s_side)
    HIST_BACK = HIST_GAP + [assistant("again: done")] + event("back through Ferry")
    px.send(live.port, payload(HIST_BACK), session="sess-G")
    check(f"base URL moved back: the first request through the proxy is overlaid ({len(HIST_BACK) - 4} of "
          f"{len(HIST_BACK)}: w1, w2 off the wire), the op applies (status 0)",
          rec.last["n"] == len(HIST_BACK) - 4 and op is not None and status(live.data, op) == 0,
          (rec.last["n"], status(live.data, op) if op else None))
    time.sleep(0.5)
    check("base URL moved back: no history-reset / history-rewrite receipt for the unseen turns", resets(live.data) == r0,
          (r0, resets(live.data)))
    # sensitivity: the same receipt count DOES move when the returning history's head changed
    # (the measurement can see a reset; a stand-in for a client that rewrote early history)
    px.send(live.port, payload([{"role": "user", "content": "a rewritten first page"}] + HIST_BACK[1:]), session="sess-G")
    time.sleep(0.5)
    check("sensitivity control: a return whose first page changed DOES write a history-reset/-rewrite receipt",
          resets(live.data) > r0, (r0, resets(live.data)))

    # 9. T30 fixture 2: the kill switch with NO curation before it: the body is byte-identical to
    #    what a MASTER proxy forwards for the same raw history. Master = the tree at the parent of
    #    the commit that brought `import ferry_tags` into server.py (git log -S), via git archive.
    ks = Path(BLOCK["kill_switch"])
    ks.parent.mkdir(parents=True, exist_ok=True)
    ks.write_text("steward: tags off fleet-wide\n")
    px.send(live.port, payload(HIST), session="sess-K")
    ks_sha, ks_n = rec.last["sha"], rec.last["n"]
    check("T30 fixture 2: no curation ran in this proxy (no curation row)",
          not [r for r in px.rows_of(live.data) if r["event"] == "curation"])
    ks.unlink()
    live.stop()

    def _git(*a):
        return subprocess.run(["git", "-C", str(REPO), *a], capture_output=True, text=True)
    intro = _git("log", "--format=%H", "-S", "import ferry_tags", "--", "proxy/server.py").stdout.split()
    master_sha = _git("rev-parse", intro[-1] + "^").stdout.strip() if intro else ""
    mtree = root / "master-hist"
    ok_tree = False
    if master_sha:
        mtree.mkdir()
        arch = subprocess.run(["git", "-C", str(REPO), "archive", master_sha, "proxy", "hooks", "core", "bin"],
                              capture_output=True)
        ok_tree = arch.returncode == 0 and subprocess.run(["tar", "-x", "-C", str(mtree)], input=arch.stdout).returncode == 0
    check(f"T30 fixture 2 setup: master from history = {master_sha[:7]} (parent of {intro[-1][:7] if intro else '?'}, "
          f"the commit `git log -S 'import ferry_tags'` names); its server.py has no tags hook",
          ok_tree and "ferry_tags" not in (mtree / "proxy" / "server.py").read_text(encoding="utf-8"))
    if ok_tree:
        try:
            mst = px.start_proxy(root, "master-hist", BLOCK, rec.port, PROCS, tree=mtree)
        except px.CouldNotLook as e:
            print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
        px.send(mst.port, payload(HIST), session="sess-K")
        check(f"T30 fixture 2: kill switch ON, no curation before it: the body ({ks_n} messages) is byte-identical "
              f"to the master proxy's body for the same raw history",
              ks_n == RAW_N and rec.last["n"] == RAW_N and rec.last["sha"] == ks_sha, (ks_n, rec.last["n"]))
        master_body_sha = rec.last["sha"]
        mst.stop()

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
        cop = queue_op(ctl.data, "sess-C", tree=tree)
        px.send(ctl.port, payload(HIST_OFF), session="sess-C")
        check("CONTROL (must fail the claim): through the planted proxy an op queued while off is CONSUMED by the "
              "marker request (status exit 0, not 1)", cop is not None and status(ctl.data, cop, tree=tree) == 0,
              status(ctl.data, cop, tree=tree) if cop else None)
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

    # 10. T28 "nothing is minimal": a keepalive that a live Ferry answers on its working set goes out
    #     FULL while Ferry is off, whichever of the three ways it was turned off.
    print("T28: nothing is minimal while Ferry is off (session marker, machine-wide flag, base URL moved)")
    rec10 = px.Recorder(tokens_for_body=mn.honest)

    def minimal_off(name, tree, paths):
        """One mind; per path: a heartbeat live, one while off, one after. -> {path: {...}}"""
        m = mn.Mind(root, name, mn.block(root / "fleet" / "tags-kill-switch"), rec10, PROCS, tree=tree)
        out = {"setup": mn.setup(m)}
        mflag = Path(m.px.rch) / "disabled"
        for path in paths:
            o = out[path] = {}
            m.hist += [mn.u(mn.KA)]
            o["live"] = mn.is_minimal(mn.send(m), m)
            mn.close(m, f"before {path}")
            if path == "session marker":
                m.hist += [mn.u(stdout_block(switch.MARKER_OFF)), mn.a("off")]
            elif path == "machine-wide flag":
                mflag.parent.mkdir(parents=True, exist_ok=True)
                mflag.write_text("rolling-context disabled via /rolling-context:off --global\n")
            px.wait_until(lambda: not m.side().get("open_minimal"))
            s_side, n_min, n_req = px.sha(m.data / "tags.json"), len(mn.min_notes(m)), mn.nrows(m)
            m.hist += [mn.u(mn.KA)]
            if path == "base URL moved":
                px.send(rec10.port, mn.fx.payload(m.hist), session="s")          # no proxy in the path
                g = rec10.last
                o["row_ok"] = mn.nrows(m) == n_req                               # Ferry never saw it
            else:
                g = mn.send(m)
                row = mn.last_req(m)
                o["row_ok"] = row.get("stream") == "main" and "off" in px.marks(row)
            o["n"], o["whole"] = g["n"], g["messages"] == json.loads(json.dumps(m.hist))
            o["minimal"] = mn.is_minimal(g, m)
            o["quiet"] = px.sha(m.data / "tags.json") == s_side and len(mn.min_notes(m)) == n_min
            m.hist += [mn.a("fresh")]
            if path == "session marker":
                m.hist += [mn.u(stdout_block(switch.MARKER_ON)), mn.a("on")]
            elif path == "machine-wide flag":
                mflag.unlink()
            m.hist += [mn.u(mn.KA)]
            o["after"] = mn.is_minimal(mn.send(m), m)
            mn.close(m, f"after {path}")
        m.stop()
        return out

    PATHS = ("session marker", "machine-wide flag", "base URL moved")
    try:
        mo = minimal_off("min-off", REPO, PATHS)
    except px.CouldNotLook as e:
        print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
    check("T28 minimal setup: the working set was tagged (status 0)", mo["setup"] == 0, mo["setup"])
    for path in PATHS:
        o = mo[path]
        check(f"T28 {path}: the keepalive just before it was answered MINIMAL (sensitivity: this mind's heartbeat "
              f"is minimal when Ferry is on)", o["live"], o)
        check(f"T28 {path}: NOTHING IS MINIMAL: the same keepalive goes out FULL, the client's {o['n']} messages whole "
              + ("(straight to the upstream: the proxy wrote no row)" if path == "base URL moved"
                 else "(row: stream main, marked `off`)"),
              o["whole"] and not o["minimal"] and o["row_ok"], o)
        check(f"T28 {path}: no minimal row was written and sha256(tags.json) is unchanged", o["quiet"], o)
        check(f"T28 {path}: lifted -> the next keepalive is minimal again", o["after"], o)
    if not problems:
        try:
            mc = minimal_off("min-off-p11", tree, PATHS[:2])
        except px.CouldNotLook as e:
            print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
        check("CONTROL (must fail the claim): through plant P11 the keepalive under the marker and under the flag is "
              "still answered MINIMAL", mc["setup"] == 0
              and all(mc[p]["live"] and mc[p]["minimal"] and not mc[p]["whole"] for p in PATHS[:2]), mc)

    # ---- CONTROL: T30 fixture 2, the kill-switch check planted away -------------------------------
    ks_needle = '            if self.kill_switch_on():\n                d.reason = "off:kill-switch"\n                return d\n'
    tree_ks, problems = px.plant_tree(root, "plant-ks", {
        "proxy/ferry_tags.py": [(ks_needle, "            pass  # PLANTED: the kill switch never read by classify\n")]})
    check("control setup: classify()'s kill-switch return occurs exactly once in ferry_tags.py (the plant took)",
          not problems, problems)
    if not problems and ok_tree:
        try:
            cks = px.start_proxy(root, "plant-ks", BLOCK, rec.port, PROCS, tree=tree_ks)
        except px.CouldNotLook as e:
            print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
        ks.write_text("steward: tags off fleet-wide\n")
        px.send(cks.port, payload(HIST), session="sess-K")
        check(f"CONTROL (must fail the claim): with the kill switch ON the plant ships {WIRE_N} messages, a body "
              f"that is NOT the master proxy's", rec.last["n"] == WIRE_N and rec.last["sha"] != master_body_sha,
              rec.last["n"])
        ks.unlink()
        cks.stop()
finally:
    teardown()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
