#!/usr/bin/env python3
"""Ferry tags, stage 3: NAMED SETS on a DnD-shaped night (card T16, T17, T18, T28b/T30b, U2).

One mind, one real proxy (python3 server.py) against a recording stub upstream that reports
input_tokens = chars/4 of the body it received (frame included), and over the trigger only
when the suite asks it to (so curation runs exactly where the story says):

  1. `set open dnd-night`; 300 table-read groups (user / assistant tool_use Read /
     user tool_result / assistant reply) with a BEACON in table 150's tool_result;
     `set close dnd-night`. The set holds every closed group from its open on (301).
  2. `ka-thunk dnd-night` (T16): status 0; the wire SHRINKS to exactly the raw history
     minus the members (nothing inserted: no marker pair; every wire message is a raw
     one, in order); the beacon is absent from the wire, present ONCE in the archive and
     the receipt's pointer resolves via bin/ferry-fetch to the members verbatim. U2: the
     applied tag row's applied_ts is that request row's ts_iso and its withheld_est is
     within 10% of the measured drop.
  3. the KILL SWITCH (T30b): the flag file -> the next body is the raw history exactly
     (the whole set back from the raw history); the flag removed -> withheld again.
  4. two curations (T18's dedupe half): the withheld members are swept into the prefix and
     NOT archived again (beacon still 1 line, TABLE- records still 300); the prefix index
     carries the `[set:dnd-night]` line; every member's state reads `archived`.
  5. `yeet --last 30` (the new selector; the receipt's fp names the 30 groups) frees room;
     `re-thunk dnd-night --budget 5k` (T17): the NEWEST members come back after the ack,
     verbatim, chronological, tool pairs intact, est <= the budget, the rest pointers;
     `set show` reads "<k> of <n> mapped in"; the status output carries no page content;
     U2: the jump is within 10% of mapped_in_est.
  6. the kill switch again: the body is the un-overlaid one (the stored prefix + the raw
     tail): the yeeted groups are back, the mapped-in ones behind the prefix with pointers;
     removed -> the mapped-in groups ride again.

And T28b/T30b on a second mind: a ka-thunked set still in the raw tail AND a pinned group
curation evicted (re-inserted after the ack), then each off path in turn -- the kill switch,
the machine-wide flag, the session marker, a base URL moved upstream (the client talks to the
upstream directly; the proxy writes no row): every hidden page ships again from the raw
history (under the kill switch: the stored prefix + the raw tail; under Ferry off: the raw
history whole), the evicted pin is behind the prefix and its pointer resolves to it, the
sidecar is byte-for-byte unchanged, and a ka-thunk queued meanwhile stays `queued` (status
1, in the spool) and applies at the first request after the path is lifted; then the
overlay is back.

Controls, each planted in a COPY of the tree (tests/_tags_proxy.plant_tree), never by
editing the module under test, each must FAIL the claim it guards:
  * the kill switch not honoured by classify -> the set stays hidden under the flag;
  * archive-first removed (no archive write, the pointer guard gone) -> the beacon is off
    the wire AND absent from the archive;
  * page-key dedupe removed (curation not handed pointer_of) -> curation archives the
    members a second time;
  * Ferry off not forcing the null decision (server.py, the P11 site) -> the set stays
    hidden under the machine-wide flag.

Private temp dirs, removed at exit unless a check failed; ports from the OS (port 0).
Hark, 2026-12-19. Design v1 §3.9, §6.1, §6.5, The off switch.
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
sys.path.insert(0, str(REPO / "proxy"))
import switch  # noqa: E402
from _tags_s3 import (Mind, Checker, work, table_group, user, asst, honest, pairs_ok, find_run,  # noqa: E402
                      is_subsequence, contains, summary_of, payload)

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-sets-"))
PROCS = []
TRIG, TARG = 200000, 60000
FLAG = {"over": False}


def toks(msgs):
    h = honest(msgs)
    return max(TRIG + 500, h) if FLAG["over"] else h


rec = tp.Recorder(tokens_for_body=toks)
KS = root / "fleet" / "tags-kill-switch"
KS.parent.mkdir(parents=True)
BLOCK = {"enabled": True, "kill_switch": str(KS), "capacity_margin_tokens": 1000, "set_op_max_per_window": 50}
BEACON = "BEACON-DND-7731"
TABLE = [table_group(i, beacon=BEACON if i == 150 else None, chars=200) for i in range(300)]
BASE_N = 20                                     # work(10) = 20 pages before the night


def dnd(name, tree=REPO, upto="end"):
    """The night, phase by phase; returns everything the checks read. `upto` stops early
    (the controls need only the phase their claim lives in)."""
    m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=TRIG, target=TARG)
    o = {"m": m}
    FLAG["over"] = False
    m.hist = work(10, "w0") + [user("start the night")]
    m.send()
    o["open"], _ = m.queue("set", "open", "dnd-night")
    m.send()
    m.hist += [asst("the night begins")]
    for g in TABLE:
        m.hist += g
    m.hist += [user("break time")]
    m.send()
    o["close"], _ = m.queue("set", "close", "dnd-night")
    o["w_pre"] = m.send()
    o["side_pre"] = m.side()
    o["kt"], o["kt_cli"] = m.queue("ka-thunk", "dnd-night")
    o["w_k"] = m.send()
    o["kt_status"] = m.status(o["kt"])
    o["hist_k"] = list(m.hist)
    o["beacon_lines_k"] = m.archive_hits(BEACON)
    o["side_k"] = m.side()
    if upto == "ka":
        return o
    KS.touch()
    o["w_ks1"] = m.send()
    KS.unlink()
    o["w_ks1_back"] = m.send()
    if upto == "ks1":
        return o
    # two curations: the withheld members are swept into the prefix
    for c, tag in ((1, "p1"), (2, "p2")):
        m.hist += [asst(f"after {tag}")] + work(200, tag) + [user(f"e-{tag}")]
        FLAG["over"] = True
        m.send()
        ok = tp.wait_until(lambda: m.curations() >= c, timeout=90)
        FLAG["over"] = False
        m.hist += [asst("r"), user(f"e-{tag}-landed")]
        o[f"w_c{c}"] = m.send()
        o[f"curated{c}"] = ok
        o[f"beacon_lines_c{c}"] = m.archive_hits(BEACON)
        o[f"table_lines_c{c}"] = m.archive_hits("TABLE-")
        o[f"side_c{c}"] = m.side()
        if upto == f"c{c}":
            return o
    o["yeet"], _ = m.queue("yeet", "--last", "30")
    o["w_y"] = m.send()
    o["yeet_status"] = m.status(o["yeet"])
    o["rt"], _ = m.queue("re-thunk", "dnd-night", "--budget", "5k")
    o["w_r"] = m.send()
    o["rt_status"] = m.status(o["rt"])
    o["rt_status_raw"] = m.cli("status", o["rt"])
    o["show"] = m.cli("set", "show", "dnd-night")
    o["side_r"] = m.side()
    KS.touch()
    o["w_ks2"] = m.send()
    KS.unlink()
    o["w_ks2_back"] = m.send()
    o["hist_end"] = list(m.hist)
    o["rows"] = m.rows()
    o["reconcile"] = m.reconcile()
    m.stop()
    return o


def thunk_claim(o):
    """T16 at ka-thunk: shrunk to exactly raw-minus-members, beacon off the wire, once in the archive."""
    h = o["hist_k"]
    want = h[:BASE_N] + [h[-1]]
    return (o["kt_status"][0] == 0 and o["w_k"] == want and not contains(o["w_k"], BEACON)
            and o["beacon_lines_k"] == 1)


try:
    print("DnD night: set open, 300 table reads, close, ka-thunk")
    o = dnd("dnd")
    m = o["m"]
    st_pre = o["side_pre"]["sets"]["dnd-night"]
    check("setup: `set open` and `set close` applied (status 0); the set holds every closed group from its open "
          "on: 301 groups (the night's first turn + 300 table reads), 1,202 pages, all resident",
          m.status(o["open"])[0] == 0 and m.status(o["close"])[0] == 0 and len(st_pre["groups"]) == 301
          and list(st_pre["members"].values()).count("resident") == 1202 and st_pre["state"] == "closed",
          (len(st_pre["groups"]), st_pre.get("state")))
    check("setup: before the ka-thunk the wire is the raw history (the set is resident)",
          o["w_pre"] == o["hist_k"], (len(o["w_pre"]), len(o["hist_k"])))
    check("T16 ka-thunk: the op command exited 0 (queued) and `status` exits 0 (applied) at the next request",
          o["kt_cli"][0] == 0 and o["kt_status"][0] == 0, (o["kt_cli"], o["kt_status"]))
    check("T16 ka-thunk: the wire SHRANK to exactly the raw history minus the 1,202 member pages (nothing inserted "
          "where they were: no marker pair)",
          o["w_k"] == o["hist_k"][:BASE_N] + [o["hist_k"][-1]], (len(o["w_k"]), len(o["hist_k"])))
    check("T16 ka-thunk: every wire message is a raw message, in order (never synthesise)",
          is_subsequence(o["w_k"], o["hist_k"]))
    check("T16 ka-thunk: the beacon from inside the set is ABSENT from the wire and present ONCE in the archive",
          not contains(o["w_k"], BEACON) and o["beacon_lines_k"] == 1, o["beacon_lines_k"])
    kr = o["kt_status"][1]
    members_pages = [pg for pg in o["hist_k"][BASE_N:-1]]
    fetched = m.fetch(kr.get("batch")) if kr.get("batch") else None
    check("T16 ka-thunk: the receipt's batch pointer resolves via bin/ferry-fetch to the 1,202 member pages verbatim "
          "(archive-first: written before the hide)",
          fetched == members_pages, (kr.get("batch"), len(fetched or [])))
    sk = o["side_k"]["sets"]["dnd-night"]
    check("T16 ka-thunk: every member's state reads `withheld` and every page holds a pointer",
          list(sk["members"].values()).count("withheld") == 1202
          and all(g.get("pointers") and all(g["pointers"]) for g in sk["groups"].values()),
          {v: list(sk["members"].values()).count(v) for v in set(sk["members"].values())})
    check("T36 (permitted): the receipt carries restore_headroom_est and would_not_fit; withheld_est is the set's est",
          isinstance(kr.get("restore_headroom_est"), int) and kr.get("would_not_fit") == []
          and kr.get("withheld_est", 0) > 30000, {k: kr.get(k) for k in ("restore_headroom_est", "would_not_fit",
                                                                         "withheld_est", "tokens_est")})
    req = [r for r in o["rows"] if r["event"] == "request"]
    kt_rows = [r for r in o["rows"] if r["event"] == "tag" and r["note"].startswith("op=ka-thunk;")
               and "outcome=applied" in r["note"]]

    def note_field(note, k):
        for part in note.split("; "):
            if part.startswith(k + "="):
                return part[len(k) + 1:]
        return None
    applied_ts = note_field(kt_rows[0]["note"], "applied_ts") if kt_rows else None
    withheld = int(note_field(kt_rows[0]["note"], "withheld_est") or 0) if kt_rows else 0
    drop = int(req[3]["context_tokens"]) - int(req[4]["context_tokens"]) if len(req) > 4 else 0
    check("U2: the applied ka-thunk tag row's applied_ts == the ts_iso of the request row it took effect on, and its "
          f"withheld_est ({withheld}) is within 10% of the measured drop ({drop})",
          len(req) > 4 and applied_ts == req[4]["ts_iso"] and drop > 0 and abs(drop - withheld) <= 0.10 * drop,
          (applied_ts, req[4]["ts_iso"] if len(req) > 4 else None, drop, withheld))

    print("the kill switch after the ka-thunk: the whole set back from the raw history")
    check("T30b: with the flag file present the next body is the RAW history exactly (every member back, verbatim)",
          o["w_ks1"] == o["hist_k"], (len(o["w_ks1"]), len(o["hist_k"])))
    check("T30b: the flag removed -> the set is withheld again at the next request",
          o["w_ks1_back"] == o["w_k"], len(o["w_ks1_back"]))

    print("two curations sweep the withheld members: page-key dedupe, no second archive copy")
    check("setup: two curations ran (an archive_write row each) and their prefixes were injected",
          o["curated1"] and o["curated2"] and summary_of(o["w_c1"]) and summary_of(o["w_c2"]),
          (o["curated1"], o["curated2"]))
    check("T18 dedupe: after curation 1 the beacon is still ONE archive line and the 300 TABLE- records are not "
          "rewritten (the members already held pointers)",
          o["beacon_lines_c1"] == 1 and o["table_lines_c1"] == 300, (o["beacon_lines_c1"], o["table_lines_c1"]))
    check("T18 dedupe: the same after curation 2", o["beacon_lines_c2"] == 1 and o["table_lines_c2"] == 300,
          (o["beacon_lines_c2"], o["table_lines_c2"]))
    s1 = summary_of(o["w_c1"])
    check("T16: the prefix index carries the set line `- [set:dnd-night] 1202 turns → <the batch>` (pending_slugs)",
          f"- [set:dnd-night] 1202 turns → {kr.get('batch')}" in s1, [ln for ln in s1.splitlines() if "set:" in ln][:3])
    check("T16: the swept members' slugs carry their EXISTING pointers (the table-150 page's slug names its ka-thunk "
          "pointer)", any("table read 150" in ln and "→ archive_" in ln for ln in s1.splitlines())
          and not contains(o["w_c1"][2:], BEACON))
    sc = o["side_c2"]["sets"]["dnd-night"]
    check("T17: after the curations every member's state reads `archived` (behind the prefix, a pointer only)",
          list(sc["members"].values()).count("archived") == 1202,
          {v: list(sc["members"].values()).count(v) for v in set(sc["members"].values())})
    check("H6: the two curations that swept WITHHELD members into the prefix changed no overlay: no landing was "
          "deferred (the thunked est counts a member wherever it sits)",
          not any(r["event"] == "gate" and "landing deferred" in (r.get("note") or "") for r in o["rows"]),
          [r["note"] for r in o["rows"] if r["event"] == "gate"][:3])
    check("the off paths never touch the wire's shape: every body was tool-pair valid",
          all(pairs_ok(w) for w in (o["w_k"], o["w_c1"], o["w_c2"])))

    print("yeet --last 30, then re-thunk --budget 5k: the newest members back after the ack")
    yr = o["yeet_status"][1]
    check("--last: `yeet --last 30` applied; its receipt names exactly the 30 groups it touched (fp: page key, role, "
          "pages, chars) and the anonymous set it made",
          o["yeet_status"][0] == 0 and len(yr.get("fp") or []) == 30 and str(yr.get("set", "")).startswith("yeet-"),
          {k: yr.get(k) for k in ("outcome", "set", "groups")})
    rr = o["rt_status"][1]
    k = rr.get("mapped_in") or 0
    newest = [pg for g in TABLE[300 - k:] for pg in g] if k else []
    wr = o["w_r"]
    check(f"T17 re-thunk: applied; {k} member groups mapped in, est {rr.get('mapped_in_est')} <= the budget "
          f"{rr.get('budget')} (<= 5,000 and <= the headroom {rr.get('restore_headroom_est')})",
          o["rt_status"][0] == 0 and k >= 1 and (rr.get("mapped_in_est") or 0) <= rr.get("budget", -1) <= 5000
          and rr.get("budget") <= rr.get("restore_headroom_est"), rr)
    check("T17 re-thunk: the NEWEST mapped-in members sit on the wire right after the ack, verbatim, in "
          "chronological order (the raw groups by identity, nothing composed)",
          k >= 1 and find_run(wr, newest) == 2, (k, find_run(wr, newest)))
    check("T17 re-thunk: no older member is on the wire; the beacon (table 150) stays a pointer",
          not contains(wr[2:], f"TABLE-{299 - k} ") and not contains(wr, BEACON))
    check("T17 re-thunk: tool pairs intact on the whole body (every tool_result answers the message before it)",
          pairs_ok(wr))
    check("T17: the receipt lists the remainder as pointers; `set show` reads '<mapped pages> of 1202 mapped in'",
          rr.get("remainder") == 301 - k and rr.get("remainder_pointers")
          and f"{k * 4} of 1202 mapped in" in o["show"][1], (rr.get("remainder"), o["show"][1][:200]))
    check("T17: nothing in the CLI's output is page content (the status line is ids, counts and pointers)",
          "TABLE-" not in o["rt_status_raw"][1] and "goblin" not in o["rt_status_raw"][1])
    # the request row the re-thunk took effect on: the first carrying the overlay's mapped_in_est mark (H5)
    ry = next((i for i, r in enumerate(req) if "mapped_in_est=" in (r.get("note") or "")), None)
    jump = (int(req[ry]["context_tokens"]) - int(req[ry - 1]["context_tokens"])) if ry else 0
    check(f"U2: the re-thunk's jump ({jump}) is within 10% of its mapped_in_est ({rr.get('mapped_in_est')}) on the "
          "request row whose ts_iso == the applied row's applied_ts",
          ry is not None and req[ry]["ts_iso"] == rr.get("applied_ts") and rr.get("mapped_in_est")
          and abs(jump - rr["mapped_in_est"]) <= 0.10 * rr["mapped_in_est"], (ry, jump))

    print("the kill switch at the end: the un-overlaid body, and back")
    w2 = o["w_ks2"]
    he = o["hist_end"]
    check("T30b: with the flag the body is the un-overlaid one: the stored prefix + the raw tail exactly (the yeeted "
          "30 groups back, the mapped-in members behind the prefix)",
          summary_of(w2) and w2[2:] == he[len(he) - (len(w2) - 2):] and find_run(w2, newest) is None,
          (len(w2), len(he)))
    check("T30b: the mapped-in members are fetchable by pointer meanwhile (the first mapped-in group's pointers "
          "resolve to it verbatim)",
          (lambda g: g is not None and m.fetch(g["pointers"][0].split("#L")[0] + "#L"
                                               + g["pointers"][0].split("#L")[1] + "-L"
                                               + g["pointers"][-1].split("#L")[1]) == TABLE[300 - k])(
              next((g for g in o["side_r"]["sets"]["dnd-night"]["groups"].values() if g.get("mapped_in")), None)))
    check("T30b: the flag removed -> the mapped-in members ride after the ack again",
          find_run(o["w_ks2_back"], newest) == 2, find_run(o["w_ks2_back"], newest))
    check("tools/reconcile-archive.py is clean (exit 0) after the night", o["reconcile"][0] == 0, o["reconcile"])

    print("CONTROLS (each must FAIL the claim it guards)")
    tree, prob = tp.plant_tree(root, "plant-ks", {"proxy/ferry_tags.py": [(
        '            if self.kill_switch_on():\n                d.reason = "off:kill-switch"',
        '            if False:  # PLANTED: the flag not honoured\n                d.reason = "off:kill-switch"')]})
    oc = dnd("ctl-ks", tree, upto="ks1")
    check("CONTROL (must FAIL T30b): classify ignoring the flag keeps the set hidden under it",
          not prob and oc["w_ks1"] != oc["hist_k"] and oc["w_ks1"] == oc["w_k"], (prob, len(oc["w_ks1"])))
    oc["m"].stop()
    # Two guards stand between "not archived" and "off the wire" (the second since 2026-12-25): _withhold skips a
    # group without pointers, and the comparison with the archived record says no to a page without one. With
    # the archive write planted out, either alone keeps the pages on the wire; only without both are they lost.
    NO_WRITE = ("            batch = self._archive_groups(d, todo)", "            batch = None  # PLANTED: hide without archiving")
    NO_POINTER_GUARD = ('            if len(ptrs) != len(g["keys"]) or not all(ptrs):', "            if False:  # PLANTED: no pointer guard")
    NO_RECORD_GUARD = ("        out = [bool(p) for (_m, p) in pairs]\n", "        out = [True] * len(pairs)  # PLANTED: no pointer is a yes\n")
    for name, out_, what in (("pointer", NO_RECORD_GUARD, "the pointer guard"), ("record", NO_POINTER_GUARD, "the record comparison")):
        tree, prob = tp.plant_tree(root, f"plant-only-{name}", {"proxy/ferry_tags.py": [NO_WRITE, out_]})
        oc = dnd(f"ctl-only-{name}", tree, upto="ka")
        check(f"archive-first, one guard at a time: no archive write, and {what} alone keeps the beacon on the wire",
              not prob and contains(oc["w_k"], BEACON) and oc["beacon_lines_k"] == 0, (prob, oc["beacon_lines_k"]))
        oc["m"].stop()
    tree, prob = tp.plant_tree(root, "plant-noarchive", {"proxy/ferry_tags.py": [NO_WRITE, NO_POINTER_GUARD, NO_RECORD_GUARD]})
    oc = dnd("ctl-noarchive", tree, upto="ka")
    check("CONTROL (must FAIL T16 archive-first): with no archive write and neither guard the beacon leaves the "
          "wire and is NOT in the archive -- the claim fails",
          not prob and not thunk_claim(oc) and not contains(oc["w_k"], BEACON) and oc["beacon_lines_k"] == 0,
          (prob, oc["beacon_lines_k"]))
    oc["m"].stop()
    tree, prob = tp.plant_tree(root, "plant-nodedupe", {"proxy/compressor.py": [(
        '                _pkw["pointer_of"] = lambda t: _pmap.get(id(t))',
        '                pass  # PLANTED: no page-key dedupe')]})
    oc = dnd("ctl-nodedupe", tree, upto="c1")
    check("CONTROL (must FAIL T18 dedupe): curation not handed pointer_of archives the members AGAIN "
          "(beacon 2 lines, TABLE- 600)",
          not prob and oc["curated1"] and oc["beacon_lines_c1"] == 2 and oc["table_lines_c1"] == 600,
          (prob, oc["beacon_lines_c1"], oc["table_lines_c1"]))
    oc["m"].stop()
    # =====================================================================================
    print("T28b/T30b the off paths with a hidden set and an evicted pin")
    # =====================================================================================
    PIN = table_group(900, beacon="PINNONCE", chars=200)
    SETG = [table_group(950 + i, beacon=f"SETNONCE{i}", chars=200) for i in range(5)]

    def sha(p):
        import hashlib
        return hashlib.sha256(Path(p).read_bytes()).hexdigest() if Path(p).exists() else None

    OFF_PATHS = ("kill-switch", "machine-wide", "session-marker", "base-url")

    def offpaths(name, tree=REPO, only=None):
        m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=TRIG, target=TARG)
        o = {"m": m}
        m.hist = work(2, "o0") + PIN + work(200, "o1")
        for g in SETG:
            m.hist += g
        m.hist += work(3, "o2") + [user("go")]
        m.send()
        o["pin"], _ = m.queue("pin", "--grep", "PINNONCE")
        o["add"], _ = m.queue("add", "s", "--grep", "SETNONCE")
        m.send()
        o["kt"], _ = m.queue("ka-thunk", "s")
        m.send()
        FLAG["over"] = True
        m.send()
        o["cur"] = tp.wait_until(lambda: m.curations() >= 1, timeout=60)
        FLAG["over"] = False
        m.hist += [asst("r"), user("landed")]
        o["w_on"] = m.send()
        m.send()                                          # settle: the pin's pointer recorded, the view stable

        def lifted(path):
            ws, keep = None, {}
            s0 = sha(m.data / "tags.json")
            oid_q, _ = m.queue("ka-thunk", "s")
            if path == "kill-switch":
                KS.touch()
            elif path == "machine-wide":
                f = Path(m.px.rch) / "disabled"
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text("rolling-context disabled via /rolling-context:off --global\n")
            elif path == "session-marker":
                m.hist += [asst("toggling"), user(f"<local-command-stdout>{switch.MARKER_OFF}</local-command-stdout>")]
            if path == "base-url":
                n_rows = len(m.rows())
                tp.send(m.rec.port, payload(m.hist), session="sess-s3")       # straight to the upstream
                ws = m.rec.last["messages"]
                keep["bypassed"] = len(m.rows()) == n_rows
            else:
                ws = m.send()
            keep["hist"] = list(m.hist)
            keep["status_off"] = m.status(oid_q)[0]
            keep["in_spool"] = oid_q in ((m.data / "tags.ops.jsonl").read_text()
                                        if (m.data / "tags.ops.jsonl").exists() else "")
            keep["sha_same"] = sha(m.data / "tags.json") == s0
            if path == "kill-switch":
                KS.unlink()
            elif path == "machine-wide":
                (Path(m.px.rch) / "disabled").unlink()
            elif path == "session-marker":
                m.hist += [asst("toggling"), user(f"<local-command-stdout>{switch.MARKER_ON}</local-command-stdout>")]
            keep["w_back"] = m.send()
            keep["status_back"] = m.status(oid_q)[0]
            keep["w"] = ws
            return keep
        for path in OFF_PATHS:
            if only and path != only:
                continue
            o[path] = lifted(path)
        side = m.side()
        gid = next(iter(side.get("pins") or {}), None)
        ptrs = [side["bindings"][k].get("pointer") for k in (side["pins"][gid]["keys"] if gid else [])]
        o["pin_fetch"] = [m.fetch(p_) for p_ in ptrs] if ptrs and all(ptrs) else None
        m.stop()
        return o

    def back_ok(w):
        return (find_run(w, PIN) == 2 and not any(contains(w, f"SETNONCE{i}") for i in range(5)) and pairs_ok(w))

    oo = offpaths("off")
    check("T28b setup: pin, set add and ka-thunk applied; one curation ran; with tags live the evicted pinned group "
          "rides right after the ack and the 5 set groups are withheld",
          all(oo["m"].status(x)[0] == 0 for x in (oo["pin"], oo["add"], oo["kt"])) and oo["cur"] and back_ok(oo["w_on"]),
          (oo["cur"], find_run(oo["w_on"], PIN)))
    ks_ = oo["kill-switch"]
    w = ks_["w"]
    check("T30b kill switch: the body is the un-overlaid one (the stored prefix + the raw tail exactly): the set's "
          "5 groups are back from the raw history, the evicted pin is behind the prefix (not re-inserted)",
          summary_of(w) and w[2:] == ks_["hist"][len(ks_["hist"]) - (len(w) - 2):] and find_run(w, PIN) is None
          and all(find_run(w, g) is not None for g in SETG), len(w))
    check("T28b base-url: the request went straight to the upstream (the proxy wrote no row for it)",
          oo["base-url"]["bypassed"])
    for path in OFF_PATHS:
        k_ = oo[path]
        if path != "kill-switch":
            check(f"T28b {path}: Ferry off -> the body is the RAW history whole (every hidden page back, nothing "
                  "re-inserted, no prefix)", k_["w"] == k_["hist"], (len(k_["w"]), len(k_["hist"])))
        # `status`: 5 = tags are off, 6 = off for some conversation, and the CLI is not told which one it runs in; past the proxy
        # altogether tags are on in it: 1
        want = {"kill-switch": 5, "machine-wide": 5, "session-marker": 6, "base-url": 1}[path]
        check(f"T28b/T30b {path}: sha256(tags.json) unchanged; a ka-thunk queued meanwhile stays QUEUED "
              f"(status {want}, still in the spool)", k_["sha_same"] and k_["status_off"] == want and k_["in_spool"],
              (k_["sha_same"], k_["status_off"], k_["in_spool"]))
        check(f"T28b/T30b {path}: lifted -> the queued op applies (status 0) and the overlay is back at the next "
              "request (pin after the ack, the set withheld)", k_["status_back"] == 0 and back_ok(k_["w_back"]),
              (k_["status_back"], find_run(k_["w_back"], PIN)))
    check("T30b: the evicted pinned group's pointers resolve via bin/ferry-fetch to its pages meanwhile",
          oo["pin_fetch"] == [[pg] for pg in PIN], oo["pin_fetch"] and len(oo["pin_fetch"]))
    w_ctl = oo["base-url"]["w_back"]
    check("CONTROL (must FAIL T28b base-url): the SAME history sent through the live proxy is not the raw history "
          "(the set withheld, the pin re-inserted, a prefix)", w_ctl != oo["base-url"]["hist"] and back_ok(w_ctl)
          and len(w_ctl) < len(oo["base-url"]["hist"]), (len(w_ctl), len(oo["base-url"]["hist"])))
    tree, prob = tp.plant_tree(root, "plant-p11", {"proxy/server.py": [(
        '                _tdec = _tagger.null(_tdec, "disabled")     # Ferry off = tags off (§4, T28)\n',
        "                pass  # PLANTED (P11): Ferry off, tags still acting\n")]})
    oc = offpaths("off-plant", tree, only="machine-wide")
    check("CONTROL (must FAIL T28b): with Ferry off not forcing the null decision the set stays hidden under the "
          "machine-wide flag", not prob and oc["machine-wide"]["w"] != oc["machine-wide"]["hist"]
          and not any(contains(oc["machine-wide"]["w"], f"SETNONCE{i}") for i in range(5)), prob)
finally:
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
