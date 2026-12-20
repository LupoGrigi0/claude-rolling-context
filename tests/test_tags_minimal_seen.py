#!/usr/bin/env python3
r"""Ferry tags STAGE 4 `minimal` x T8a: a request answered on MINIMAL context marks its pages seen
only when the relay COMPLETED (ferry_tags.relay_completed).

The claim was confirmed only by reading server.py (mark_seen is handed "incomplete" unless the
stream relayed message_stop with no `event: error`); this suite runs it. A REAL proxy against
tests/_tags_stub.ShapedStub, a keepalive rule declared minimal (the `command_exact` loop of
tests/_tags_min.py), the mind's history tagged for:heartbeat. For each broken 200 --

  "truncate-cl"  Content-Length 200 closed cleanly after 3 of 6 events (no message_stop)
  "sse-error"    chunked 200 carrying `event: error` (overloaded) after 3 events, no message_stop

-- the evidence is read from outside, in tags.json: the owner's seen-ledger (kinds counted), the open_minimal stretch (only a completed minimal 200 opens it) and the minimal receipts;
and on the wire: the stub's body IS a minimal one. After the broken 200 nothing may have moved and
no minimal receipt may claim success; the next complete 200 (the same, still-new event) marks
normally: the ledger grows and the stretch opens.

CONTROL, from HISTORY (never a branch name): the stage-4 tree just before relay_completed reached it
(5630d06's first parent). NOT the parent of the commit `git log -S relay_completed` names: that commit
(1c46ae5) sits on the PR #24 branch whose parent 8c5a33e predates stage 4 and has no `minimal`.
On the control both broken minimal 200s DO open the stretch (mark seen).

Ports: stub on 0, proxies on free ports. Private temp root, removed unless a check failed.
Prints "N passed, M failed". Hark, 2026-12-19.
"""
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_min as T  # noqa: E402
from _tags_min import tp, Mind, Checker, u, KA  # noqa: E402
from _tags_stub import ShapedStub  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-min-seen-"))
PROCS = []
KS = root / "fleet" / "tags-kill-switch"
BROKEN = (("truncate-cl", "a minimal 200 whose Content-Length body is closed after 3 of 6 events (no message_stop)"),
          ("sse-error", "a minimal 200 whose stream carries `event: error` (overloaded) and no message_stop"))


def teardown():
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


def control_tree(name):
    """The tree BEFORE relay_completed reached the stage-4 line, from HISTORY (never a branch name).
    NOT the parent of the commit that first wrote it (`git log -S`: that parent, on the PR #24
    branch, predates stage 4 and has no `minimal` at all, so a minimal request cannot run there):
    the first-parent commit that brought it in (the merge of PR #24 into tags-stage4) and ITS first
    parent, the stage-4 tree with `minimal` and without the completion check. -> (tree, sha, intro)."""
    def git(*a):
        return subprocess.run(["git", "-C", str(REPO), *a], capture_output=True, text=True)
    intro = git("log", "--first-parent", "-S", "relay_completed", "--reverse", "--format=%H", "--", "proxy/server.py").stdout.split()
    if not intro:
        return None, "", ""
    sha = git("rev-parse", intro[0] + "^1").stdout.strip()
    ar = subprocess.run(["git", "-C", str(REPO), "archive", sha, *tp.TREE_DIRS], capture_output=True)
    tree = Path(root) / name
    tree.mkdir(parents=True, exist_ok=True)
    ok = ar.returncode == 0 and subprocess.run(["tar", "-x", "-C", str(tree)], input=ar.stdout).returncode == 0
    return (tree if ok else None), sha, intro[0]


def fire(m, session="s"):
    """Send the history as it is; the relay may be cut, so never wait on a request row. -> the last
    non-count_tokens body the stub received."""
    b = len(m.rec.got)
    try:
        tp.send(m.px.port, T.fx.payload(m.hist), session=session)
    except Exception:
        pass
    time.sleep(1.0)
    g = [x for x in m.rec.got[b:] if "count_tokens" not in x["path"]]
    return g[-1] if g else None


def seen_state(m):
    """Read from /health (in memory, never a lagging tags.json): (the keepalive kind's counted pages,
    open minimal stretches, minimal receipts claiming success). Both of the first two move only in
    mark_seen (kinds are counted once per page key there; the stretch opens there)."""
    h = tp.health(m.px.port)["tags"]
    kc = (h.get("kinds") or {}).get("keepalive-check", 0)
    ok = sum(1 for r in T.receipts_min(m) if "applied: answered on minimal" in (r.get("outcome") or ""))
    return kc, h.get("open_minimal", 0), ok


def scenario(name, mode, tree=REPO):
    stub = ShapedStub("anthropic")
    m = Mind(root, name, T.block(KS), stub, PROCS, tree=tree)
    code = T.setup(m)
    m.hist += [u(KA)]
    before = seen_state(m)
    stub.modes[:] = [mode]
    g1 = fire(m)
    after = seen_state(m)
    g2 = fire(m)                      # the client retries the SAME event: now a complete 200
    done = seen_state(m)
    return m, stub, code, before, g1, after, g2, done


try:
    for name, what in BROKEN:
        print(f"{name}: {what}")
        try:
            m, stub, code, before, g1, after, g2, done = scenario("m-" + name, name)
        except tp.CouldNotLook as e:
            print(f"COULD-NOT-LOOK: {e}")
            teardown()
            sys.exit(3)
        check(f"{name} setup: the working set is tagged for:heartbeat (op applied)", code == 0, code)
        check(f"{name} setup: the broken request reached the stub and its body is a MINIMAL one",
              g1 is not None and T.is_minimal(g1, m), g1 and g1["n"])
        check(f"{name}: after the broken 200 no minimal stretch is open (mark_seen did not run)",
              after[1] == before[1] == 0, (before, after))
        check(f"{name}: after the broken 200 no minimal receipt claims `applied: answered on minimal context` "
              f"(the receipt is written at decision time, before the relay)", after[2] == before[2], (before[2], after[2]))
        outs = [r.get("outcome") or "" for r in T.receipts_min(m)]
        check(f"{name}: the receipts say `not completed` for the broken relay",
              any(o.startswith("not completed") for o in outs), outs)
        check(f"{name}: the retried event is minimal again (it stayed new)", g2 is not None and T.is_minimal(g2, m),
              g2 and g2["n"])
        check(f"{name}: the next complete 200 marks normally: the minimal stretch opens (marked seen)",
              done[1] > 0, (before, done))
        m.px.stop()
        stub.server.shutdown()

    print("CONTROL from history: the stage-4 line just before relay_completed reached it")
    tree_c, c_sha, c_intro = control_tree("hist-pre-completed")
    check(f"control setup: tree = {c_sha[:7]} (first parent of {c_intro[:7] or '?'}, the first-parent commit "
          f"`git log --first-parent -S relay_completed -- proxy/server.py` names); it carries minimal (`def _minimal`) "
          f"and its server.py has no completion check",
          tree_c is not None and "relay_completed" not in (tree_c / "proxy" / "server.py").read_text(encoding="utf-8")
          and "def _minimal(" in (tree_c / "proxy" / "ferry_tags.py").read_text(encoding="utf-8"), (c_sha, c_intro))
    if tree_c is not None:
        for name, what in BROKEN:
            m, stub, code, before, g1, after, g2, done = scenario("ctl-" + name, name, tree=tree_c)
            check(f"CONTROL (must fail the claim): on the pre-fix tree {what} IS marked seen "
                  f"(minimal stretch opened)", g1 is not None and after[1] > 0, (before, after))
            m.px.stop()
            stub.server.shutdown()

    print("CONTROL 2 from history: the parent of the commit that added `_minimal_outcome` (the receipt fix)")
    r = subprocess.run(["git", "-C", str(REPO), "log", "-S", "_minimal_outcome", "--reverse", "--format=%H",
                        "--", "proxy/ferry_tags.py"], capture_output=True, text=True).stdout.split()
    rtree = None
    if r:
        rsha = subprocess.run(["git", "-C", str(REPO), "rev-parse", r[0] + "^1"], capture_output=True, text=True).stdout.strip()
        ar = subprocess.run(["git", "-C", str(REPO), "archive", rsha, *tp.TREE_DIRS], capture_output=True)
        rtree = root / "hist-pre-receipt-fix"
        rtree.mkdir(parents=True, exist_ok=True)
        if not (ar.returncode == 0 and subprocess.run(["tar", "-x", "-C", str(rtree)], input=ar.stdout).returncode == 0):
            rtree = None
    check("control 2 setup: the parent of the `_minimal_outcome` commit (git log -S) is extracted and lacks it",
          rtree is not None and "_minimal_outcome" not in (rtree / "proxy" / "ferry_tags.py").read_text(encoding="utf-8"), r)
    if rtree is not None:
        for name, what in BROKEN:
            m, stub, code, before, g1, after, g2, done = scenario("rcpt-" + name, name, tree=rtree)
            check(f"CONTROL (must fail the claim): before the fix {what} still gets an `applied: answered on "
                  f"minimal context` receipt", g1 is not None and after[2] > before[2], (before, after))
            m.px.stop()
            stub.server.shutdown()
finally:
    teardown()

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
