#!/usr/bin/env python3
"""Ferry tags, stage 3: two claims the stage-3 suites asserted without a control that could
fail them (review F6; card T18, T19; design §3.9).

  P1  plan honesty under a HIDDEN set plus pins (T19): a ka-thunked set withheld in the
      raw tail and a pinned group curation evicts (re-inserted after the ack); one
      curation; the plan row's planned_landing is within 10% of the measured landing.
      control: the hidden pages put back into the plan's arithmetic (compressor's
      msg_chars_wire and _find_keep_index's skip planted to count them) -> the landing
      misses planned_landing by more than 10%. (The ruler alone is a proportion and moves
      the plan by well under 1%; the keep walk is where it bites. A hidden set SWEPT into
      the prefix adds one slug per member to the index: P2.)
  A1  ARCHIVE_LOCK single-holder (T18): a real proxy where a ka-thunk's archive write
      MEETS a live curation's (both runs plant H8's busy check out so the two can meet,
      and FERRY_TEST_SLOW_ARCHIVE holds the lock 2 s); /health's test_archive_lock
      (FERRY_TEST_HOOKS=1) reads max_inside == 1, and the ka-thunk's batch and the
      curation's batch do not interleave (each resolves to its own pages).
      control: ARCHIVE_LOCK planted to a no-op -> max_inside == 2.
      The LEDGER half (T18 "one lock covers all of _archive_turns including the .batches
      write"): both runs' tree is instrumented at the ledger write to record whether the
      WRITING thread owns ARCHIVE_LOCK there; both writers' ledger entries were written
      owned. control: a lock that excludes the ledger write (released for it, taken again
      after) -> the entries are written unowned and a second writer gets inside. The tags
      layer's own archive writer (a kind's example) is checked the same way in process.

  P2  T19 with the hidden set SWEPT into the prefix: planned within 10% of measured, and the same for
      the SAME conversation with the set not hidden, and for a SECOND curation there (its landing also
      carries the lines of the prefix it replaces). The miss was never the hidden set's: the plan
      counted no index line at all.
      control: the tree before it did, from history: all three are over plan by the index.

  D1  (T18 dedupe) a curation sweeping a ka-thunked set writes no duplicate line and its index lines
      carry the pointers the set already had, with the kill switch off AND with it on (then the
      decision is null, and curation used to be handed no pointers at all).
      control: the tree before that, from history: under the switch every page is archived twice.

  L1  (T26 "thrash lockouts 0") a request that arrives while a second curation runs still carries the
      first one's prefix and is not judged as the second one's landing. (It was: a strike for a
      curation that landed well.) Not a tags matter: driven with no tags block; the rule itself
      and its controls are in tests/test_fair_landing.py.

  R1  the curation thread is in its store entry before it runs (review F7): H8's busy check
      sees a curation from its first instruction (FERRY_TEST_HOOKS logs it; 5 of 5).

The lockout guard's control is tests/test_tags_lockout.py (review F1): on the pre-fix
tree it fails.

A real proxy for every claim, a recording stub upstream (port 0) reporting chars/4 of the
body it received, private temp dirs removed at exit unless a check failed.
Hark, 2026-12-19, review F6.
"""
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
from _tags_s3 import Mind, Checker, work, table_group, user, asst, honest, find_run, summary_of  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-controls-"))
PROCS = []
TRIG, TARG = 200000, 60000
FLAG = {"over": False}


def toks(msgs):
    h = honest(msgs)
    return max(TRIG + 500, h) if FLAG["over"] else h


rec = tp.Recorder(tokens_for_body=toks)
BLOCK = {"enabled": True, "kill_switch": str(root / "fleet" / "tags-kill-switch"),
         "capacity_margin_tokens": 1000, "set_op_max_per_window": 50}

try:
    # =====================================================================================
    print("P1 the plan's ruler under a hidden set plus an evicted pin (T19)")
    # =====================================================================================
    # Geometry (P1 trigger 150k, target 90k): old work 110k + the hidden set 31k stays under
    # trigger while the set is resident; withheld, the post-set work (44k) carries the wire
    # over. The plan keeps ~85k from the end: the post-set work, the hidden set FOR FREE,
    # then old work, so the set stays in the kept tail (withheld, never swept: no slug per
    # member to confound the measurement) and the pin (oldest) is evicted and re-inserted.
    # With the hidden pages in the ruler the plan believes the messages are ~20% larger
    # than the wire and keeps ~20% too little.
    P1_TRIG, P1_TARG = 150000, 90000
    PIN = table_group(700, beacon="P1PINNONCE", chars=1600)
    HID = [table_group(800 + i, beacon=f"P1HID{i:03d}X", chars=900) for i in range(100)]

    def p1_run(name, tree=REPO):
        m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=P1_TRIG, target=P1_TARG)
        FLAG["over"] = False
        m.hist = work(2, "p0") + PIN + work(55, "p1", chars=8000) + [user("the hidden part")]
        m.send()
        o_pin, _ = m.queue("pin", "--grep", "P1PINNONCE")
        o_open, _ = m.queue("set", "open", "hid")
        m.send()
        m.hist += [asst("hidden begins")]
        for g in HID:
            m.hist += g
        m.hist += [user("hidden ends")]
        m.send()
        o_kt, _ = m.queue("ka-thunk", "hid")
        m.send()
        st = (m.status(o_pin)[0], m.status(o_open)[0], m.status(o_kt)[0])
        withheld = m.status(o_kt)[1].get("withheld_est")
        pre = m.curations()                               # none yet: the plan below is the first
        m.hist += [asst("ok")] + work(40, "p2", chars=4400) + [user("over the trigger")]
        m.send()                                          # honest > trigger: one curation
        cur = tp.wait_until(lambda: m.curations() >= 1, timeout=90)
        m.hist += [asst("r"), user("landed")]
        w = m.send()
        plans = [r["note"] for r in m.rows("plan")]
        planned = None
        if plans:
            try:
                planned = int(plans[-1].split("planned_landing=")[1].split(";")[0])
            except (IndexError, ValueError):
                planned = None
        side = m.side()
        mem = list(((side.get("sets") or {}).get("hid") or {}).get("members", {}).values())
        o = {"st": st, "withheld": withheld, "cur": cur and pre == 0, "w": w, "landing": honest(w),
             "planned": planned, "withheld_after": mem.count("withheld"), "n_mem": len(mem)}
        m.stop()
        return o

    def p1_claim(o):
        return o["planned"] is not None and abs(o["planned"] - o["landing"]) <= 0.10 * o["landing"]

    o = p1_run("p1")
    check(f"P1 setup: pin, set open and ka-thunk applied (withheld_est {o['withheld']}); then (and only then) one curation ran; on the "
          "landing the pinned group rides after the ack and the hidden set is still withheld in the kept tail",
          o["st"] == (0, 0, 0) and (o["withheld"] or 0) > 25000 and o["cur"] and summary_of(o["w"])
          and find_run(o["w"], PIN) == 2 and not any("P1HID" in str(x) for x in o["w"])
          and o["n_mem"] and o["withheld_after"] == o["n_mem"],
          (o["st"], o["withheld"], o["cur"], find_run(o["w"], PIN), o["withheld_after"], o["n_mem"]))
    check(f"T19 P1: planned_landing ({o['planned']}) is within 10% of the measured landing ({o['landing']}): the "
          "withheld pages are kept OUT of the ruler, the re-inserted pin IN it", p1_claim(o),
          (o["planned"], o["landing"]))
    # The hidden pages planted back into the plan's arithmetic: the ruler (msg_chars_wire) AND
    # the keep walk (_find_keep_index's skip). The ruler alone is a proportion (scaffolding's
    # share of the request's characters), so counting the hidden chars there moves the plan by
    # well under 1% (measured 2026-12-19: 91,295 vs 91,316); the walk is where counting a
    # withheld page as kept content costs the landing its size.
    tree, prob = tp.plant_tree(root, "plant-ruler", {"proxy/compressor.py": [
        ("            msg_chars_wire = msg_chars - _hid_chars + _pin_extra",
         "            msg_chars_wire = msg_chars + _pin_extra  # PLANTED: hidden pages counted in the ruler"),
        ("skip=(_pin_idx | _hid_idx)", "skip=(_pin_idx)")]})
    oc = p1_run("p1-plant", tree)
    check("CONTROL (must FAIL T19 P1): with the hidden pages counted (ruler and keep walk) planned_landing misses the "
          f"measured landing by more than 10% ({oc['planned']} vs {oc['landing']})",
          not prob and oc["cur"] and not p1_claim(oc), (prob, oc["planned"], oc["landing"]))

    # =====================================================================================
    print("P2 the plan when the hidden set is SWEPT into the prefix, and when it is not (T19)")
    # =====================================================================================
    P2_HID = [table_group(1100 + i, beacon=f"P2HID{i:03d}X", chars=200) for i in range(150)]

    def p2_plan(m):
        """The last plan row -> (planned_landing, index_est or 0)."""
        n = m.rows("plan")[-1]["note"] if m.rows("plan") else ""
        got = dict(x.split("=", 1) for x in n.split("; ") if "=" in x)
        return int(got.get("planned_landing") or 0) or None, int(got.get("index_est") or 0)

    def p2_run(name, hide=True, tree=REPO, twice=False):
        m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=TRIG, target=TARG)
        FLAG["over"] = False
        m.hist = work(3, "q0")
        for g in P2_HID:
            m.hist += g
        m.hist += work(3, "q1") + [user("go")]
        m.send()
        o_add, _ = m.queue("add", "hid2", "--grep", "P2HID")
        m.send()
        o_kt = m.queue("ka-thunk", "hid2")[0] if hide else o_add
        m.send()
        # Over the trigger by HONEST growth, both times: a reported count above what the body holds (FLAG)
        # would skew the ruler the plan is judged by. 700 groups are ~200k est without the hidden set.
        m.hist += [asst("ok")] + work(700, "q2") + [user("over the trigger")]
        m.send()
        def ready(k):                                     # the k-th prefix is made: the next request lands it
            log = (root / name / "debug.log").read_text(encoding="utf-8", errors="replace")
            return log.count("[BG] Compression ready") >= k and len(m.rows("plan")) >= k
        cur = tp.wait_until(lambda: ready(1), timeout=90)
        m.hist += [asst("r"), user("landed")]
        w = m.send()
        planned, index_est = p2_plan(m)
        s = summary_of(w)
        slugs = [ln for ln in s.splitlines() if "P2HID" in ln or "table read 11" in ln or "table read 12" in ln
                 or "the party learns" in ln or "reading the table" in ln or "[tool_use: Read]" in ln]
        o = {"st": (m.status(o_add)[0], m.status(o_kt)[0], bool(cur)), "planned": planned, "landing": honest(w),
             "index_est": index_est, "slugs": len(slugs), "index_lines": s.count("→ archive_")}
        if twice:                                         # a second curation, over the first one's prefix
            m.hist += [asst("ok")] + work(480, "q3") + [user("over it again")]
            o["grown"] = honest(m.send())
            o["cur2"] = tp.wait_until(lambda: ready(2), timeout=90)
            m.hist += [asst("r"), user("landed again")]
            w2 = m.send()
            o["second"] = {"planned": p2_plan(m)[0], "landing": honest(w2), "lines": summary_of(w2).count("→ archive_")}
        m.stop()
        return o

    o = p2_run("p2")
    check("P2 setup: the 600-page set was added and ka-thunked; one curation swept it into the prefix",
          o["st"] == (0, 0, True) and o["slugs"] >= 400, o)
    c2 = p2_run("p2-not-hidden", hide=False, twice=True)  # the same conversation, the set never ka-thunked
    check("P2 setup: the same conversation with the set NOT hidden: one curation, the same pages behind the prefix",
          c2["st"] == (0, 0, True) and c2["slugs"] == o["slugs"], (c2["st"], c2["slugs"], o["slugs"]))
    over = {k: (v["landing"] or 0) - (v["planned"] or 0) for k, v in (("hidden", o), ("not hidden", c2))}
    print(f"  over plan: set hidden {over['hidden']:+} est ({o['index_lines']} index lines), not hidden "
          f"{over['not hidden']:+} est ({c2['index_lines']} index lines)")
    check(f"T19 with a hidden set SWEPT into the prefix: planned_landing ({o['planned']}, index_est {o['index_est']} of it) within "
          f"10% of the measured landing ({o['landing']})", p1_claim(o) and o["index_est"] > 0, o)
    check(f"T19 with the set NOT hidden: planned_landing ({c2['planned']}) within 10% of the measured landing ({c2['landing']})",
          p1_claim(c2), c2)
    s2 = c2.get("second") or {}
    check(f"T19, the SECOND curation of that conversation ({s2.get('lines')} index lines, some carried forward): planned_landing "
          f"({s2.get('planned')}) within 10% of the measured landing ({s2.get('landing')})", c2.get("cur2") and p1_claim(s2), s2)
    ptree, psha, _i = tp.history_tree(root, "before-index", "planned_index", "proxy/compressor.py")
    check("CONTROL setup: the tree before the plan counted the index, from history", ptree is not None, psha)
    if ptree is not None:
        ob = p2_run("p2-before", hide=False, tree=ptree, twice=True)
        sb = ob.get("second") or {}
        check(f"CONTROL (must FAIL T19): on {psha[:10]}, no set hidden at all, both landings are more than 10% over plan "
              f"({ob['planned']} -> {ob['landing']}, then {sb.get('planned')} -> {sb.get('landing')})",
              ob["st"] == (0, 0, True) and ob.get("cur2") and not p1_claim(ob) and not p1_claim(sb), ob)

    # =====================================================================================
    print("A1 ARCHIVE_LOCK: a ka-thunk's archive write meets a live curation's; one holder at a time (T18)")
    # =====================================================================================
    CUR_SLOW = 2.0
    KT = [table_group(900 + i, beacon=f"A1KT{i:02d}X", chars=200) for i in range(20)]
    # At the ledger write: does the thread that writes the entry own ARCHIVE_LOCK? (all three runs)
    LEDGER = '            with open(ledger, "a", encoding="utf-8") as f:\n'
    PROBE = ('                with open(f"{ledger}.probe", "a", encoding="utf-8") as _pf:  # INSTRUMENT\n'
             '                    _pf.write(f"{ARCHIVE_LOCK._is_owned()} {ARCHIVE_LOCK_STATS[\'inside\']}\\n")\n')
    BUSY_OFF = ("        if verb in SET_MOVE_VERBS and self._busy():",
                "        if False:  # PLANTED (both runs): H8 off, so a ka-thunk can meet a live curation")

    def a1_run(name, tree):
        m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=TRIG, target=TARG,
                 env={"FERRY_TEST_HOOKS": "1", "FERRY_TEST_SLOW_ARCHIVE": str(CUR_SLOW)})
        FLAG["over"] = False
        m.hist = work(300, "a0") + [user("the set")]
        m.send()
        o_open, _ = m.queue("set", "open", "kt")
        m.send()
        m.hist += [asst("set begins")]
        for g in KT:
            m.hist += g
        m.hist += [user("set ends")]
        m.send()
        o_close, _ = m.queue("set", "close", "kt")
        m.send()
        m.hist += [asst("ok")] + work(10, "a1") + [user("over the trigger")]
        FLAG["over"] = True
        m.send()                                          # curation starts; its archive write holds the lock 2 s
        FLAG["over"] = False
        inside = tp.wait_until(lambda: (tp.health(m.px.port).get("test_archive_lock") or {}).get("inside") == 1,
                               timeout=20)
        o_kt, _ = m.queue("ka-thunk", "kt")
        m.hist += [asst("r"), user("ka-thunk now")]
        m.send()                                          # the ka-thunk's archive write, during the curation's
        cur = tp.wait_until(lambda: m.curations() >= 1, timeout=60)
        tp.wait_until(lambda: (tp.health(m.px.port).get("test_archive_lock") or {}).get("inside") == 0, timeout=20)
        stats = tp.health(m.px.port).get("test_archive_lock") or {}
        kst = m.status(o_kt)
        probe = [f for f in (m.data / "archive").glob("*.batches.probe")]
        entries = [ln.split() for f in probe for ln in f.read_text(encoding="utf-8").splitlines()]
        for f in probe:
            f.unlink()                                    # not an archive file: gone before the reconcile
        n_ledger = sum(len(f.read_text(encoding="utf-8").splitlines()) for f in (m.data / "archive").glob("*.batches"))
        side = m.side()
        grp = list(((side.get("sets") or {}).get("kt") or {}).get("groups", {}).values())
        # every set group's pointers resolve, page by page, to that group (the batches did not interleave)
        fetched = []
        for g in grp:
            pages = [m.fetch(p_) for p_ in (g.get("pointers") or [])]
            fetched.append([p_[0] for p_ in pages] if pages and all(p_ and len(p_) == 1 for p_ in pages) else None)
        ok_groups = sum(1 for kg in KT if kg in fetched)
        o = {"open": m.status(o_open)[0], "close": m.status(o_close)[0], "inside": inside, "cur": cur,
             "stats": stats, "kt": kst, "ok_groups": ok_groups, "all_resolve": all(f is not None for f in fetched),
             "reconcile": m.reconcile(), "entries": entries, "n_ledger": n_ledger}
        m.stop()
        return o

    tree, prob = tp.plant_tree(root, "plant-a1", {"proxy/ferry_tags.py": [BUSY_OFF],
                                                  "proxy/curation.py": [(LEDGER, LEDGER + PROBE)]})
    o = a1_run("a1", tree)
    check("A1 setup: set open / close applied; the curation was INSIDE the archive lock when the ka-thunk request "
          "went out; the curation finished and the ka-thunk applied (status 0)",
          not prob and o["open"] == 0 and o["close"] == 0 and o["inside"] and o["cur"] and o["kt"][0] == 0,
          (prob, o["open"], o["close"], o["inside"], o["cur"], o["kt"][0], o["kt"][1].get("outcome")))
    check(f"T18 A1: ARCHIVE_LOCK had ONE holder at a time: test_archive_lock.max_inside == 1 ({o['stats']})",
          o["stats"].get("max_inside") == 1, o["stats"])
    check(f"T18 A1: every set group's pointers resolve to its own pages ({o['ok_groups']} of {len(KT)} table "
          "groups found whole); tools/reconcile-archive.py is clean (no interleaved batch)",
          o["ok_groups"] == len(KT) and o["all_resolve"] and o["reconcile"][0] == 0,
          (o["ok_groups"], o["all_resolve"], o["reconcile"]))
    check(f"T18 A1 ledger: every `.batches` entry ({o['n_ledger']}: the curation's and the ka-thunk's) was written by a "
          f"thread that OWNED ARCHIVE_LOCK, alone inside it ({o['entries']})",
          o["n_ledger"] >= 2 and len(o["entries"]) == o["n_ledger"] and all(e == ["True", "1"] for e in o["entries"]),
          (o["n_ledger"], o["entries"]))
    tree, prob = tp.plant_tree(root, "plant-a1-ledger-out", {
        "proxy/ferry_tags.py": [BUSY_OFF],
        "proxy/curation.py": [
            ("ARCHIVE_LOCK = threading.RLock()\n",
             "ARCHIVE_LOCK = threading.RLock()\n\n\nclass _LedgerOutside:  # PLANTED: the lock excludes the ledger write\n"
             "    def __enter__(self):\n        ARCHIVE_LOCK.release()\n        time.sleep(1.0)\n\n"
             "    def __exit__(self, *a):\n        ARCHIVE_LOCK.acquire()\n"),
            (LEDGER, LEDGER.replace("with open(", "with _LedgerOutside(), open(") + PROBE)]})
    oc = a1_run("a1-ledger-out", tree)
    check("CONTROL (must FAIL T18 A1 ledger): with a lock that excludes the ledger write the entries are written by a "
          f"thread that does not own it ({oc['entries']}), and the second writer got inside meanwhile "
          f"({oc['stats']})", not prob and oc["inside"] and oc["entries"]
          and all(e[0] == "False" for e in oc["entries"]) and oc["stats"].get("max_inside") == 2,
          (prob, oc["entries"], oc["stats"]))

    def example_owned(patch_lock):
        """The tags layer's own writer (a kind's verbatim example): [(suffix, owned)] of its appends."""
        import curation as cur
        import ferry_tags as ft
        seen, d_ = [], root / ("example" + ("-nolock" if patch_lock else ""))
        d_.mkdir()
        t_ = ft.Tags(dict(BLOCK), str(d_), flush_seconds=0)

        def spy(path, mode="r", *a, **k):
            if mode == "a":
                seen.append((str(path).rsplit(".", 1)[1], cur.ARCHIVE_LOCK._is_owned()))
            return open(path, mode, *a, **k)
        saved, ft.open = ft._archive_lock, spy
        if patch_lock:
            ft._archive_lock = lambda: None
        try:
            ptr = t_._archive_records([user("ring"), asst("noted")], "doorbell-ring")
        finally:
            ft._archive_lock = saved
            del ft.open
        return ptr, seen

    ptr, seen = example_owned(False)
    check(f"T18 ledger: the kind example's writer holds the same ARCHIVE_LOCK for the archive append AND its `.batches` "
          f"entry ({seen})", bool(ptr) and seen == [("jsonl", True), ("batches", True)], (ptr, seen))
    ptr, seen = example_owned(True)
    check("CONTROL (must FAIL it): without the lock both appends are unowned", bool(ptr)
          and seen == [("jsonl", False), ("batches", False)], (ptr, seen))
    tree, prob = tp.plant_tree(root, "plant-a1-nolock", {
        "proxy/ferry_tags.py": [BUSY_OFF],
        "proxy/curation.py": [("ARCHIVE_LOCK = threading.RLock()",
                               "ARCHIVE_LOCK = __import__('contextlib').nullcontext()  # PLANTED: no lock")]})
    oc = a1_run("a1-nolock", tree)
    check("CONTROL (must FAIL T18 A1): with ARCHIVE_LOCK planted to a no-op the ka-thunk's write enters while the "
          f"curation's is inside: max_inside == 2 ({oc['stats']})",
          not prob and oc["inside"] and oc["stats"].get("max_inside") == 2, (prob, oc["inside"], oc["stats"]))
    # =====================================================================================
    print("D1 a ka-thunked set swept by a curation that runs UNDER THE KILL SWITCH (T18 dedupe)")
    # =====================================================================================
    D1 = [table_group(1500 + i, beacon=f"D1SET{i:02d}X", chars=200) for i in range(20)]

    def d1_run(name, switch, tree=REPO):
        m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=TRIG, target=TARG)
        FLAG["over"] = False
        m.hist = work(3, "d0")
        for g in D1:
            m.hist += g
        m.hist += work(3, "d1") + [user("go")]
        m.send()
        o_add, _ = m.queue("add", "d1set", "--grep", "D1SET")
        m.send()
        o_kt, _ = m.queue("ka-thunk", "d1set")
        m.send()
        once = [m.archive_hits(f"D1SET{i:02d}X") for i in range(20)]
        m.hist += [asst("ok")] + work(260, "d2") + [user("over the trigger")]
        ks = Path(BLOCK["kill_switch"])
        if switch:
            ks.parent.mkdir(parents=True, exist_ok=True)
            ks.touch()
        FLAG["over"] = True
        m.send()
        cur = tp.wait_until(lambda: m.curations() >= 1, timeout=90)
        FLAG["over"] = False
        ks.unlink(missing_ok=True)
        m.hist += [asst("r"), user("landed")]
        w = m.send()
        ptrs = [p for g in m.side()["sets"]["d1set"]["groups"].values() for p in (g.get("pointers") or [])]
        index = set(summary_of(w).splitlines())
        o = {"st": (m.status(o_add)[0], m.status(o_kt)[0]), "cur": cur, "once": set(once),
             "after": [m.archive_hits(f"D1SET{i:02d}X") for i in range(20)], "wire": "D1SET" in str(w[2:]),
             "ptrs": len(ptrs), "indexed": sum(1 for p in ptrs if any(ln.endswith(f"→ {p}") for ln in index))}
        m.stop()
        return o

    on, off = d1_run("d1-switch", True), d1_run("d1-live", False)
    check("D1 setup: both runs ka-thunked the 20 groups (each page archived once) and one curation swept them behind the "
          "prefix", all(o["st"] == (0, 0) and o["once"] == {1} and o["cur"] and not o["wire"] for o in (on, off)), (on, off))
    check("T18 dedupe, switch off: the sweep writes ZERO duplicate archive lines (each set page still once)",
          set(off["after"]) == {1}, off["after"])
    check("T18 dedupe, a curation that runs while the kill switch is ON: zero duplicate archive lines (each set page still "
          "once)", set(on["after"]) == {1}, on["after"])
    check(f"T18 dedupe: in both the prefix's index names the set's {on['ptrs']} pages at the pointers they already had",
          all(o["ptrs"] == 80 and o["indexed"] == 80 for o in (on, off)), [(o["ptrs"], o["indexed"]) for o in (on, off)])
    dtree, dsha, _i = tp.history_tree(root, "before-known", "curation_known", "proxy/ferry_tags.py")
    check("CONTROL setup: the tree before curation was handed them under a null decision, from history", dtree is not None, dsha)
    if dtree is not None:
        od = d1_run("d1-before", True, dtree)
        check(f"CONTROL (must FAIL T18 dedupe under the switch): on {dsha[:10]} the same sweep archives every page of the set "
              f"again ({sorted(set(od['after']))} lines each)", od["st"] == (0, 0) and od["cur"] and set(od["after"]) == {2}, od)

    # =====================================================================================
    print("L1 a request that arrives while a curation runs is not that curation's landing (T26 `thrash lockouts 0`)")
    # =====================================================================================
    ml = Mind(root, "l1", None, rec, PROCS, trigger=TRIG, target=TARG,
              env={"FERRY_TEST_HOOKS": "1", "FERRY_TEST_SLOW_CURATION": "2"})      # no tags block: the core detector
    ml.hist = work(300, "l0") + [user("go")]
    landings = []
    for c in (1, 2):
        FLAG["over"] = True
        ml.send()                                         # starts curation c (2 is on a body with a prefix)
        ml.hist += [asst("ok"), user(f"a quick tool step {c}")]
        ml.send()                                         # while it runs: still the OLD body, over the trigger
        FLAG["over"] = False
        tp.wait_until(lambda: ml.curations() >= c, timeout=60)
        tp.wait_until(lambda: len(ml.rows("plan")) >= c, timeout=10)
        tp.wait_until(lambda: "[BG] Compression ready" in (root / "l1" / "debug.log").read_text(
            encoding="utf-8", errors="replace").split("Starting compression")[-1], timeout=10)
        ml.hist += [asst("r"), user(f"landed {c}")]
        landings.append(honest(ml.send()))
        ml.hist += [asst("ok")] + work(60, f"l{c}") + [user("go")]
    held = sum(1 for g in ml.rows("gate") if "already running" in g["note"])
    tp.wait_until(lambda: sum("landing=" in (x["note"] or "") for x in ml.rows("request")) >= 2, timeout=10)
    ml.stop()
    strikes = [ln.split("] ", 1)[1].strip() for ln in (root / "l1" / "debug.log").read_text(
        encoding="utf-8", errors="replace").splitlines() if "curation landed at" in ln]
    check(f"L1 setup: two curations, a request held during each, and both landings under target x 1.25 ({landings})",
          ml.curations() == 2 and held == 2 and all(x <= TARG * 1.25 for x in landings), (ml.curations(), held, landings))
    judged = [x for r in tp.request_rows(root / "l1" / "ferry-data") for x in tp.marks(r) if x.startswith("landing=")]
    check(f"L1: no strike is recorded for either of the two good landings, and both were judged ({judged})",
          not strikes and len(judged) == 2, (strikes, judged))

    # =====================================================================================
    print("R1 the curation thread is registered before it runs (H8's busy check sees it from its start)")
    # =====================================================================================
    # Review F7: server.py started the thread, THEN stored it in the entry, so for the first
    # instructions of every curation `curation_busy` (e["thread"] alive) read False and a set
    # op could apply beside a live curation. The FERRY_TEST_HOOKS instrument logs, from the
    # thread's first line, whether the entry already names it. Five curations, every one.
    m = Mind(root, "r1", BLOCK, rec, PROCS, trigger=TRIG, target=TARG, env={"FERRY_TEST_HOOKS": "1"})
    m.hist = work(5, "r0") + [user("go")]
    m.send()
    for c in range(1, 6):
        m.hist += [asst(f"c{c}")] + work(20, f"r{c}") + [user(f"over {c}")]
        FLAG["over"] = True
        m.send()
        tp.wait_until(lambda: m.curations() >= c, timeout=60)
        FLAG["over"] = False
        m.hist += [asst("r"), user(f"landed {c}")]
        m.send()
    m.stop()
    logtxt = (root / "r1" / "debug.log").read_text(encoding="utf-8", errors="replace")
    regs = [ln.rsplit("registered=", 1)[1].strip() for ln in logtxt.splitlines() if "[TEST] curation thread registered=" in ln]
    check(f"R1: every curation thread found itself in its entry from its first instruction ({regs})",
          len(regs) == 5 and all(r == "True" for r in regs), regs)
finally:
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
