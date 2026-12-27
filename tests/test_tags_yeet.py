#!/usr/bin/env python3
"""Ferry tags, stage 3: YEET NOW, the --last selector, archive-first under a kill, queued set
ops, a retroactive set mapped in under a budget (card T16 yeet half, T17, T18; design §6.1).

  Y1  `yeet --ord A-B` = an anonymous set ka-thunked at once: status 0, the groups gone from
      the wire (nothing inserted), each pointer resolving via bin/ferry-fetch to the pages
      verbatim, the receipt naming the set and the groups (fp); `re-thunk <that set>` with
      no turn between -> the upstream body is BYTE-IDENTICAL (sha256) to the pre-yeet body.
  L1  `pin --last 1` pins the last closed group of the history the CLI saw -- the mind's
      own turn: a group that ran ferry_tag.py is not counted; the receipt's fp names the
      group's page key. On a history moved under the op (a /compact rewrite) the op FAILS
      CLOSED (failed:history-changed, status 2, nothing pinned).
      control: the stamp check planted out -> the op lands on the moved history
  K1  archive-first under a kill (T16): SIGKILL between the archive append and the sidecar
      write (FERRY_TEST_HOOKS=1 FERRY_TEST_CRASH_AFTER=archive), restart: the replayed yeet
      writes NO duplicate archive line and every withheld page's pointer resolves to it.
      control: hide-before-archive (planted) leaves a withheld group whose pointer does not
      resolve to its pages after the same kill
  Q1  a set op issued while a curation thread is alive (FERRY_TEST_SLOW_CURATION) is
      `queued` (status 1, one receipt line + one tag row) and applied after the thread ends
      (status 0, a second line + row); the other order (op first, then the curation that
      sweeps the yeeted group) writes no duplicate archive line.
      control: the busy check planted out -> applied while the curation is in flight
  R1  a set added RETROACTIVELY over pages curation already archived (`add diagram --grep`)
      finds their pointers in the prefix (no archive write at its ka-thunk); `re-thunk
      diagram --budget 2k` maps in the NEWEST members after the ack within the budget,
      chronological, tool pairs intact; the manifest reads mapped-in + archived.
      control: the budget ignored (planted) maps past it

A real proxy for every claim, a recording stub upstream (port 0), private temp dirs removed
at exit unless a check failed. Hark, 2026-12-19.
"""
import hashlib
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
from _tags_s3 import (Mind, Checker, work, table_group, user, asst, honest, pairs_ok, find_run,  # noqa: E402
                      contains, summary_of, payload)
import ferry_tags as ft  # noqa: E402
from pagekey import hash_messages  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-yeet-"))
PROCS = []
TRIG, TARG = 200000, 60000
FLAG = {"over": False}


def toks(msgs):
    h = honest(msgs)
    return max(TRIG + 500, h) if FLAG["over"] else h


rec = tp.Recorder(tokens_for_body=toks)
KS = str(root / "fleet" / "tags-kill-switch")
BLOCK = {"enabled": True, "kill_switch": KS, "capacity_margin_tokens": 1000, "set_op_max_per_window": 50}


def keys_of(hist):
    return ft.Tags.page_keys_of(hash_messages(hist))


def yeet_group(i, nonce):
    g = table_group(i, chars=200)
    g[2]["content"][0]["content"] += f" {nonce}"
    return g


try:
    # =====================================================================================
    print("Y1 yeet --ord: archive-first, withheld, fetchable; re-thunk restores the body byte for byte")
    # =====================================================================================
    m = Mind(root, "y1", BLOCK, rec, PROCS, trigger=TRIG, target=TARG)
    YG = [yeet_group(i, f"YEETNONCE{i}") for i in range(3)]
    m.hist = work(5, "a")
    a = len(m.hist) + 1
    for g in YG:
        m.hist += g
    b = len(m.hist)
    m.hist += work(5, "b") + [user("go on")]
    m.send()
    sha_before = rec.last["sha"]
    w_before = rec.last["messages"]
    oid, cli = m.queue("yeet", "--ord", f"{a}-{b}")
    w = m.send()
    st = m.status(oid)
    r = st[1]
    yset = r.get("set")
    check("Y1: the op command exits 0 (queued); status exits 0 (applied); the receipt names an anonymous set "
          "yeet-<id> and fingerprints the 3 groups (fp: page key, role, pages, chars)",
          cli[0] == 0 and st[0] == 0 and str(yset).startswith("yeet-") and len(r.get("fp") or []) == 3, r)
    check("Y1: the 12 yeeted pages are gone from the wire; nothing else changed and nothing was inserted",
          w == m.hist[:a - 1] + m.hist[b:] and not any(contains(w, f"YEETNONCE{i}") for i in range(3)),
          (len(w), len(m.hist)))
    side = m.side()
    grp = list(side["sets"][yset]["groups"].values())
    check("Y1: archive-first: every yeeted page's pointer resolves via bin/ferry-fetch to the page verbatim",
          len(grp) == 3 and all(m.fetch(p) == [pg] for g, yg in zip(grp, YG) for p, pg in zip(g["pointers"], yg)),
          [g.get("pointers") for g in grp][:1])
    check("Y1: each yeeted page is in the archive exactly once", all(m.archive_hits(f"YEETNONCE{i}") == 1 for i in range(3)))
    oid2, _ = m.queue("re-thunk", yset)
    m.send()
    st2 = m.status(oid2)
    check("Y1: `re-thunk <the yeet set>` applied, landed in-place; with no turn between, the upstream body is "
          "BYTE-IDENTICAL to the pre-yeet body (sha256)",
          st2[0] == 0 and st2[1].get("landed") == "in-place" and rec.last["sha"] == sha_before
          and rec.last["messages"] == w_before, (st2[1].get("landed"), rec.last["sha"][:12], sha_before[:12]))
    m.stop()

    # =====================================================================================
    print("Y2 a page already archived by one set is not archived again by the next (review F7)")
    # =====================================================================================
    # yeet the groups, re-thunk them back in place, yeet another group (a batch between), yeet
    # the first ones AGAIN: the third anonymous set
    # holds no pointers of its own, but set A's pointers name the very same pages (same page
    # keys = same content), so ka-thunk reuses them: no second archive copy.
    m = Mind(root, "y2", BLOCK, rec, PROCS, trigger=TRIG, target=TARG)
    Y2G = [yeet_group(10 + i, f"Y2NONCE{i}") for i in range(2)]
    m.hist = work(4, "y2a")
    for g in Y2G:
        m.hist += g
    m.hist += yeet_group(20, "Y2OTHER") + work(3, "y2b") + [user("go")]
    m.send()
    o1, _ = m.queue("yeet", "--grep", "Y2NONCE")
    m.send()
    set_a = m.status(o1)[1].get("set")
    o2, _ = m.queue("re-thunk", set_a)
    m.send()
    back = all(contains(rec.last["messages"], f"Y2NONCE{i}") for i in range(2))
    ob, _ = m.queue("yeet", "--grep", "Y2OTHER")             # another batch lands between: the trailing-
    m.send()                                               # batch idempotency cannot heal a re-archive
    o3, _ = m.queue("yeet", "--grep", "Y2NONCE")
    w = m.send()
    st3 = m.status(o3)
    side = m.side()
    ga = [g.get("pointers") for g in side["sets"][set_a]["groups"].values()]
    gb = [g.get("pointers") for g in side["sets"][st3[1].get("set")]["groups"].values()] if st3[1].get("set") in \
        (side.get("sets") or {}) else []
    check("Y2 setup: yeet, re-thunk (the pages back on the wire), another yeet, yeet the pages again: all applied; "
          "the last yeet withheld the pages again",
          m.status(o1)[0] == 0 and m.status(o2)[0] == 0 and back and m.status(ob)[0] == 0 and st3[0] == 0
          and not any(contains(w, f"Y2NONCE{i}") for i in range(2)), (set_a, back, st3[0]))
    check("Y2: each page is in the archive exactly ONCE (the second set reused the first one's pointers)",
          all(m.archive_hits(f"Y2NONCE{i}") == 1 for i in range(2)) and gb == ga and all(ga),
          ([m.archive_hits(f"Y2NONCE{i}") for i in range(2)], gb == ga))
    check("Y2: the second receipt wrote no batch", st3[1].get("batch") is None, st3[1].get("batch"))
    m.stop()

    # =====================================================================================
    print("L1 --last N: the mind's last turn, stamped with the view; a moved history fails closed")
    # =====================================================================================
    GUIDE = [user("read the pilots guide"),
             {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_guide", "name": "Read",
                                                "input": {"file_path": "/srv/PILOTS-GUIDE.md"}}]},
             {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_guide",
                                           "content": "GUIDE-NONCE the pilots guide " + "g" * 400}]},
             asst("read the guide")]
    TAGRUN = [user("pin that turn"),
              {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_ft", "name": "Bash",
                                                 "input": {"command": "python3 proxy/ferry_tag.py pin --last 1"}}]},
              {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_ft",
                                            "content": "queued op-x: applies at your next full-history request"}]},
              asst("queued")]

    def l1_run(name, tree=REPO):
        m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=TRIG, target=TARG)
        m.hist = work(4, "c") + GUIDE + TAGRUN + [user("carry on")]
        m.send()
        oid, cli = m.queue("pin", "--last", "1")
        m.send()
        good = m.status(oid)
        guide_key = keys_of(m.hist)[8]
        # the moved history: queue against this view, then the client /compacts (messages[0] rewritten)
        oid_m, _ = m.queue("pin", "--last", "2")
        m.hist = [user("This session is being continued from a previous conversation (compacted).")] + m.hist[1:]
        m.send()
        moved = m.status(oid_m)
        pins = m.side().get("pins") or {}
        m.stop()
        return {"cli": cli, "good": good, "guide_key": guide_key, "moved": moved, "pins": pins}

    o = l1_run("l1")
    check("L1: `pin --last 1` applied (status 0); its fp names exactly ONE group, the guide read (the group that "
          "ran ferry_tag.py is not counted)",
          o["cli"][0] == 0 and o["good"][0] == 0 and [f.get("key") for f in o["good"][1].get("fp") or []] == [o["guide_key"]]
          and o["good"][1]["fp"][0].get("pages") == 4, o["good"][1].get("fp"))
    check("L1: on a history moved under the op (messages[0] rewritten by a /compact) the op FAILS CLOSED: "
          "failed:history-changed, status 2, nothing new pinned",
          o["moved"][0] == 2 and str(o["moved"][1].get("outcome", "")).startswith("failed:history-changed")
          and len(o["pins"]) == 1, (o["moved"], len(o["pins"])))
    tree, prob = tp.plant_tree(root, "plant-last", {"proxy/ferry_tags.py": [(
        "            return Tags._last_changed(d, op)", "            return None  # PLANTED: no stamp check")]})
    oc = l1_run("l1-plant", tree)
    check("CONTROL (must FAIL L1): with the stamp check planted out the op lands on the MOVED history (status 0)",
          not prob and oc["moved"][0] == 0 and len(oc["pins"]) > 1, (prob, oc["moved"][0]))

    # =====================================================================================
    print("L2 --last 1 from inside a working turn: the previous turn, even when it ran ferry_tag.py itself")
    # =====================================================================================
    # Review F2. The mind's real shape: one turn = its prompt, a big Read, then the
    # `ferry_tag.py yeet --last 1` Bash call, then the reply. A group is not countable only
    # when EVERY tool_use in it is a ferry_tag call; a group already withheld is skipped.
    # --last counts COMPLETED turns before the current one (the view the CLI stamps ends
    # mid-turn), so turn k's yeet lands on turn k-1: with a plain read turn 0 first, three
    # read+yeet turns withhold BIG0, BIG1, BIG2, three distinct groups; BIG3 (the last
    # turn's own read) stays.
    def l2_run(name, tree=REPO):
        m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=TRIG, target=TARG)
        m.hist = work(3, "l2")
        oids, starts = [], []
        for k in range(4):
            starts.append(len(m.hist))
            m.hist += [user(f"turn {k}: read the big file {k}")]
            m.send()
            rid, bid = f"toolu_big_{k}", f"toolu_ft_{k}"
            m.hist += [{"role": "assistant", "content": [{"type": "tool_use", "id": rid, "name": "Read",
                                                          "input": {"file_path": f"/srv/big-{k}.md"}}]},
                       {"role": "user", "content": [{"type": "tool_result", "tool_use_id": rid,
                                                     "content": f"BIG{k}NONCE " + ("x" * 6000)}]}]
            m.send()
            if k:
                oids.append(m.queue("yeet", "--last", "1")[0])
            if k == 3:                                    # a second yeet in the same view: the group the
                oids.append(m.queue("yeet", "--last", "1")[0])   # first one withheld is skipped
            m.hist += [{"role": "assistant", "content": [{"type": "tool_use", "id": bid, "name": "Bash",
                                                          "input": {"command": "python3 ferry_tag.py yeet --last 1"}}]},
                       {"role": "user", "content": [{"type": "tool_result", "tool_use_id": bid,
                                                     "content": "queued: applies at your next full-history request"}]}]
            m.send()
            m.hist += [asst(f"done with turn {k}")]
        m.hist += [user("carry on")]
        w = m.send()
        keys = keys_of(m.hist)
        o = {"w": w, "st": [m.status(x) for x in oids], "want": [keys[s_] for s_ in starts[:3]] + [keys[4]]}
        m.stop()
        return o

    o = l2_run("l2")
    fps = [[f.get("key") for f in (st[1].get("fp") or [])] for st in o["st"]]
    check("L2: the four `yeet --last 1` ops applied (status 0), each on ONE group",
          all(st[0] == 0 for st in o["st"]) and all(len(f) == 1 for f in fps), [st[1].get("outcome") for st in o["st"]])
    check("L2: their fp keys are DISTINCT groups: turn k's yeet named turn k-1 (a turn that ran ferry_tag.py "
          "beside other work is the mind's turn); a second yeet in the same view skipped the group the first one "
          "withheld (and the two before it) and named the last plain work group",
          [f[0] if f else None for f in fps] == o["want"], (fps, o["want"]))
    check("L2: BIG0, BIG1 and BIG2 are off the wire; BIG3 (the last turn's own read: --last counts completed turns "
          "before the current one) is still on it",
          not any(contains(o["w"], f"BIG{k}NONCE") for k in range(3)) and contains(o["w"], "BIG3NONCE"),
          [contains(o["w"], f"BIG{k}NONCE") for k in range(4)])

    # =====================================================================================
    print("K1 archive-first under a kill between the archive append and the sidecar write")
    # =====================================================================================
    def k1_run(name, tree=REPO):
        m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=TRIG, target=TARG)
        KG = [yeet_group(i, f"KILLNONCE{i}") for i in range(2)]
        m.hist = work(4, "k")
        a = len(m.hist) + 1
        for g in KG:
            m.hist += g
        b = len(m.hist)
        m.hist += work(3, "k2") + [user("go")]
        m.send()
        oid, _ = m.queue("yeet", "--ord", f"{a}-{b}")
        m.restart(env={"FERRY_TEST_HOOKS": "1", "FERRY_TEST_CRASH_AFTER": "archive"})
        died = False
        try:
            m.send()
        except Exception:
            died = True
        died = died and tp.wait_until(lambda: m.px.proc.poll() is not None, timeout=10)
        lines_at_kill = (sum(m.archive_hits(f"KILLNONCE{i}") for i in range(2)), len(m.archive_lines()))
        m.restart()
        w = m.send()
        st = m.status(oid)
        side = m.side()
        # every withheld group of every set: its pointers resolve to its own pages
        hist = m.hist
        keys = keys_of(hist)
        pos = {k: i for i, k in enumerate(keys)}
        bad, withheld = [], 0
        for sname, sv in (side.get("sets") or {}).items():
            for gid, g in sv["groups"].items():
                if not g.get("hidden"):
                    continue
                s0 = pos.get(gid)
                withheld += 1
                if s0 is None:
                    bad.append(gid)
                    continue
                pages = hist[s0:s0 + len(g["keys"])]
                got = [m.fetch(p) for p in (g.get("pointers") or [])]
                if got != [[pg] for pg in pages]:
                    bad.append(gid)
        out = {"died": died, "lines_at_kill": lines_at_kill, "status": st, "wire": w, "a": a, "b": b,
               "lines_after": (sum(m.archive_hits(f"KILLNONCE{i}") for i in range(2)), len(m.archive_lines())),
               "bad": bad,
               "withheld": withheld, "hist": list(hist), "reconcile": m.reconcile()}
        m.stop()
        return out

    o = k1_run("k1")
    check("K1 setup: the proxy died at the kill point (after the archive append, before the sidecar write); the "
          "8 pages (2 nonce'd tool results) were already in the archive",
          o["died"] and o["lines_at_kill"] == (2, 8), (o["died"], o["lines_at_kill"]))
    check("K1: after the restart the replayed yeet applied (status 0) and wrote NO duplicate archive line "
          "(the trailing-batch digest healed the replay)", o["status"][0] == 0 and o["lines_after"] == (2, 8),
          (o["status"][0], o["lines_after"]))
    check("K1: zero withheld pages lack a pointer: every withheld group's pointers resolve to its own pages",
          o["withheld"] == 2 and not o["bad"], (o["withheld"], o["bad"]))
    check("K1: the 8 pages are off the wire", o["wire"] == o["hist"][:o["a"] - 1] + o["hist"][o["b"]:])
    check("K1: tools/reconcile-archive.py is clean (exit 0)", o["reconcile"][0] == 0, o["reconcile"])
    tree, prob = tp.plant_tree(root, "plant-hidefirst", {"proxy/ferry_tags.py": [(
        "        try:\n            batch = self._archive_groups(d, todo)",
        "        for (_s0, _e0, _g0) in todo:  # PLANTED: hide before archive\n"
        "            _g0[\"hidden\"] = True\n"
        "            _g0[\"pointers\"] = [\"archive_19700101.jsonl#L1\"] * len(_g0[\"keys\"])\n"
        "        self._dirty = True\n        self.persist(force=True)\n"
        "        try:\n            batch = self._archive_groups(d, todo)")]})
    oc = k1_run("k1-plant", tree)
    check("CONTROL (must FAIL K1): hide-before-archive leaves withheld pages whose pointers do NOT resolve to them "
          "after the same kill", not prob and oc["bad"], (prob, oc["bad"], oc["withheld"]))

    # =====================================================================================
    print("Q1 a set op during a live curation is queued, then applied after it; the other order dedupes")
    # =====================================================================================
    SLOW = {"FERRY_TEST_HOOKS": "1", "FERRY_TEST_SLOW_CURATION": "5"}

    def q1_run(name, tree=REPO):
        m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=TRIG, target=TARG, env=SLOW)
        QG = yeet_group(1, "QUEUENONCE")
        m.hist = work(150, "q") + QG + work(3, "q2") + [user("go")]
        m.send()
        FLAG["over"] = True
        m.send()                                         # trips curation: the thread sleeps 5 s first
        FLAG["over"] = False
        oid, _ = m.queue("yeet", "--grep", "QUEUENONCE")
        t0 = time.time()
        m.send()                                         # the curation thread is alive
        during = m.status(oid)
        alive = time.time() - t0 < 4
        done = tp.wait_until(lambda: m.curations() >= 1, timeout=30)
        m.hist += [asst("r"), user("the curation lands on this one")]
        m.send()                                         # the spool is decided before the promotion: still held
        m.hist += [asst("r"), user("after the curation")]
        m.send()
        after = m.status(oid)
        lines = [r_.get("outcome") for r_ in m.receipts(oid)]
        rows = [r_["note"] for r_ in m.tag_rows("yeet") if f"op_id={oid}" in r_["note"]]
        out = {"during": during, "alive": alive, "done": done, "after": after, "lines": lines, "rows": rows}
        # the other order: the op first, then (same request) the curation that sweeps its group
        m.hist += [asst("r"), user("next")] + yeet_group(2, "SWEEPNONCE") + work(150, "q3") + [user("go2")]
        m.send()
        oid2, _ = m.queue("yeet", "--grep", "SWEEPNONCE")
        FLAG["over"] = True
        m.send()                                         # consume applies the yeet, then curation starts
        FLAG["over"] = False
        # The prefix is ready some ms AFTER the archive row: a request in between goes out with the old one, rightly.
        log = root / name / "debug.log"
        out["swept_done"] = tp.wait_until(lambda: m.curations() >= 2 and log.read_text(encoding="utf-8", errors="replace").count("[BG] Compression ready") >= 2, timeout=30)
        m.hist += [asst("r"), user("landed")]
        w = m.send()
        out["other"] = m.status(oid2)
        out["sweep_lines"] = m.archive_hits("SWEEPNONCE")
        out["sweep_in_prefix"] = "table read 2" in summary_of(w)
        m.stop()
        return out

    o = q1_run("q1")
    check("Q1 setup: the request ran while the curation thread was alive; the curation then finished",
          o["alive"] and o["done"], (o["alive"], o["done"]))
    check("Q1: during the curation the yeet is QUEUED (status 1) with one receipt line `queued`",
          o["during"][0] == 1 and o["lines"][:1] == ["queued"], (o["during"], o["lines"]))
    check("Q1: after the curation landed it applied (status 0): two receipt lines (queued, applied) and two tag rows",
          o["after"][0] == 0 and o["lines"] == ["queued", "applied"] and len(o["rows"]) == 2, (o["lines"], o["rows"]))
    check("Q1 (the other order): a yeet applied just before a curation that sweeps its group -> the group is in the "
          "archive ONCE (curation reused the yeet's pointers) and its slug is in the prefix",
          o["other"][0] == 0 and o["swept_done"] and o["sweep_lines"] == 1 and o["sweep_in_prefix"],
          (o["other"][0], o["sweep_lines"], o["sweep_in_prefix"]))
    tree, prob = tp.plant_tree(root, "plant-busy", {"proxy/ferry_tags.py": [(
        "        if verb in SET_MOVE_VERBS and self._busy():",
        "        if False:  # PLANTED: no curation check")]})
    oc = q1_run("q1-plant", tree)
    check("CONTROL (must FAIL Q1): with the busy check planted out the yeet applies while the curation is in flight",
          not prob and oc["alive"] and oc["during"][0] == 0, (prob, oc["during"][0], oc["alive"]))

    # =====================================================================================
    print("Q2 a re-thunk decided around a landing: what it says came back is on the wire (review M2)")
    # =====================================================================================
    LORE = [table_group(500 + i, beacon=f"LAND{i:02d}X", chars=200) for i in range(20)]
    AGENT = [user("you are a subagent"), asst("ok")] + work(4, "agent", 300) + [user("go on")]

    def q2_run(name, tree=REPO, agent=False):
        """A ka-thunked set, a curation that sweeps it; the re-thunk is queued when its result is ready.
        agent: a subagent's request arrives first, so the promotion happens on that one."""
        m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=TRIG, target=TARG)
        m.hist = work(5, "s0") + [p for g in LORE for p in g] + work(3, "s1") + [user("go")]
        m.send()
        m.queue("add", "lore", "--grep", "LAND")
        m.send()
        kt, _ = m.queue("ka-thunk", "lore")
        m.send()
        m.hist += [asst("ok")] + work(220, "night") + [user("long night")]
        FLAG["over"] = True
        m.send()
        FLAG["over"] = False
        out = {"done": tp.wait_until(lambda: m.curations() >= 1, timeout=60), "kt": m.status(kt)[0]}
        out["ready"] = tp.wait_until(lambda: "[BG] Compression ready" in (root / name / "debug.log").read_text(
            encoding="utf-8", errors="replace"), timeout=30)
        time.sleep(0.5)                                  # the thread's last lines: only the pending result is left
        rt, _ = m.queue("re-thunk", "lore", "--budget", "50k")
        if agent:
            tp.send(m.px.port, payload(AGENT), session="sess-s3", extra_headers={"x-claude-code-agent-id": "agent-q"})
        m.hist += [asst("r"), user("landing")]
        w = m.send()
        out["prefix"], out["at_landing"] = bool(summary_of(w)), m.status(rt)[0]
        m.hist += [asst("r"), user("later")]
        w = m.send()
        r = m.status(rt)[1]
        out.update(outcome=r.get("outcome"), in_place=r.get("in_place"), mapped=r.get("mapped_in"),
                   on_wire=sum(contains(w[1:], f"LAND{i:02d}X") for i in range(20)))
        m.stop()
        return out

    for agent in (False, True):
        o = q2_run(f"q2-{agent}", agent=agent)
        check(f"Q2{' (a subagent request promotes it first)' if agent else ''}: queued on the request the curation lands on, "
              "then applied: 20 mapped in after the ack, all 20 on the wire", o["done"] and o["ready"] and o["kt"] == 0 and o["prefix"]
              and o["at_landing"] == 1 and o["outcome"] == "applied" and o["mapped"] == 20 and o["on_wire"] == 20, o)
    treeb, probb = tp.plant_tree(root, "plant-alive-only", {"proxy/server.py": [(
        "curation_busy=lambda: store.any_unlanded(),", "curation_busy=lambda: store.any_alive(),  # PLANTED")]})
    oc = q2_run("q2-plant-alive", treeb)
    check("CONTROL (must FAIL Q2): with `busy` = a live thread only, it reads `applied`, 20 in place, and none comes back",
          not probb and oc["at_landing"] == 0 and oc["in_place"] == 20 and oc["on_wire"] == 0, (probb, oc))
    treeo, probo = tp.plant_tree(root, "plant-old-record", {"proxy/ferry_tags.py": [(
        "        if self._overlays:\n            # The prefix is about", "        if False:  # PLANTED\n            # The prefix is about")]})
    oc = q2_run("q2-plant-record", treeo, agent=True)
    check("CONTROL (must FAIL Q2, the subagent case): with the old record kept across the promotion the same false `in-place`",
          not probo and oc["at_landing"] == 0 and oc["in_place"] == 20 and oc["on_wire"] == 0, (probo, oc))

    # =====================================================================================
    print("R1 a retroactive set over archived pages, mapped in newest first under a budget")
    # =====================================================================================
    DIAG = [table_group(1000 + i, chars=200) for i in range(40)]
    for i, g in enumerate(DIAG):
        g[0]["content"] = f"DIAGRAM-{i} " + g[0]["content"]

    def r1_run(name, tree=REPO):
        m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=TRIG, target=TARG)
        m.hist = work(2, "d0")
        for g in DIAG:
            m.hist += g
        m.hist += work(220, "d1") + [user("go")]
        m.send()
        FLAG["over"] = True
        m.send()
        FLAG["over"] = False
        cur = tp.wait_until(lambda: m.curations() >= 1, timeout=30)
        m.hist += [asst("r"), user("landed")]
        w0 = m.send()
        lines_before = len(m.archive_lines())
        oid_a, _ = m.queue("add", "diagram", "--grep", "DIAGRAM-")
        m.send()
        m.send()                                        # the pointers of the swept members are read from the prefix
        oid_k, _ = m.queue("ka-thunk", "diagram")
        m.send()
        k = m.status(oid_k)
        lines_after_k = len(m.archive_lines())
        oid_y, _ = m.queue("yeet", "--last", "40")      # room under target for the restore
        m.send()
        oid_r, _ = m.queue("re-thunk", "diagram", "--budget", "2k")
        w = m.send()
        r = m.status(oid_r)
        side = m.side()["sets"]["diagram"]
        out = {"cur": cur, "behind": not contains(w0[2:], "DIAGRAM-"), "add": m.status(oid_a), "k": k,
               "lines": (lines_before, lines_after_k), "r": r, "w": w, "side": side, "y": m.status(oid_y)}
        m.stop()
        return out

    def r1_claim(o):
        r = o["r"][1]
        n = r.get("mapped_in") or 0
        newest = [pg for g in DIAG[40 - n:] for pg in g]
        return (o["r"][0] == 0 and n >= 1 and (r.get("mapped_in_est") or 0) <= r.get("budget", -1) <= 2000
                and find_run(o["w"], newest) == 2 and not contains(o["w"][2:], f"DIAGRAM-{39 - n} ")
                and pairs_ok(o["w"]))

    o = r1_run("r1")
    check("R1 setup: curation swept the 40 diagram groups into the prefix before the set existed",
          o["cur"] and o["behind"], (o["cur"], o["behind"]))
    check("R1: `add diagram --grep DIAGRAM-` applied over 40 groups behind the prefix; its ka-thunk applied and "
          "wrote NOTHING to the archive (the pointers came from the prefix's slugs)",
          o["add"][0] == 0 and o["add"][1].get("groups") == 40 and o["k"][0] == 0 and o["lines"][0] == o["lines"][1],
          (o["add"][1].get("groups"), o["k"][0], o["lines"]))
    rr = o["r"][1]
    n = rr.get("mapped_in") or 0
    check(f"R1: `re-thunk diagram --budget 2k` mapped in the NEWEST {n} members right after the ack, verbatim, "
          f"chronological, est {rr.get('mapped_in_est')} <= {rr.get('budget')} <= 2,000, tool pairs intact",
          r1_claim(o), rr)
    cnt = {v: list(o["side"]["members"].values()).count(v) for v in set(o["side"]["members"].values())}
    check(f"R1: the manifest reads per member: {n * 4} mapped-in, {(40 - n) * 4} archived", cnt == {
        "mapped-in": n * 4, "archived": (40 - n) * 4}, cnt)
    tree, prob = tp.plant_tree(root, "plant-budget", {"proxy/ferry_tags.py": [(
        "            if not full and spent + est <= budget:", "            if True:  # PLANTED: no budget")]})
    oc = r1_run("r1-plant", tree)
    check("CONTROL (must FAIL R1): the budget ignored maps every member in (past 2k)",
          not prob and not r1_claim(oc) and (oc["r"][1].get("mapped_in") or 0) == 40, (prob, oc["r"][1].get("mapped_in")))
finally:
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
