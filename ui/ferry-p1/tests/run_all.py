#!/usr/bin/env python3
"""The proof pass: one command, every MUST row a machine can judge (v1 card O1..O16, v2 card P1..P6, Pinned/Filters PF1..PF15, whose curation OC1..OC3).

    python3 ui/ferry-p1/tests/run_all.py                 # rows + the three earlier suites + every control
    python3 ui/ferry-p1/tests/run_all.py --only O4,O9    # some rows (and their controls)
    python3 ui/ferry-p1/tests/run_all.py --no-controls   # rows and suites only

Each row is one test module (tests/test_ONN_*.py, stdlib unittest), run in its own process on a SYNTHETIC
fixture with its own server on 127.0.0.1 + an ephemeral port. A row is
    PASS           every test in it ran and passed
    FAIL           any test failed or errored
    COULD-NOT-RUN  something it needs is absent (Chrome, node, git, live data): NEVER counted as a pass
Then each row's CONTROL (tests/controls.py) re-runs the same module against a deliberately broken product;
the control is demonstrated only if the row then FAILS. A control that passes means the check cannot fail; one that
breaks before a single test has run (BROKE) has shown nothing either.
Exit status: 0 only if every row PASSES, every suite PASSES and every control FAILS. Prints "N passed of M".
"""
import argparse
import concurrent.futures as cf
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import controls  # noqa: E402

ROWS = [
    ("O1", "test_O01_window", "Now's total equals the latest measured main-chain reading"),
    ("O2", "test_O02_relief", "Time-to-relief is computed from data, never hardcoded"),
    ("O3", "test_O03_main_chain", "The main chain excludes subagent and side calls"),
    ("O4", "test_O04_private", "Private events never serve content, time, duration or metrics"),
    ("O5", "test_O05_archive", "No archive bodies; no gist on private archive lines"),
    ("O6", "test_O06_readonly", "Read-only: nothing written to Ferry's data or the transcript"),
    ("O7", "test_O07_logs", "The server never logs content"),
    ("O8", "test_O08_loopback", "Loopback by default; non-loopback refused without --allow-remote"),
    ("O9", "test_O09_could_not_look", "COULD-NOT-LOOK is never shown as zero or empty-fine"),
    ("O10", "test_O10_blank_estimate", "Blank is not zero; an estimate never looks measured"),
    ("O11", "test_O11_unknown", "Unknown columns and event types are shown, not dropped"),
    ("O12", "test_O12_names", "Names, glyph, pronouns from config; none hardcoded"),
    ("O13", "test_O13_layout", "Phone + desktop: no sideways scroll, no target under 44 px, no console error"),
    ("O14", "test_O14_touch", "A pinch zooms the chart, not the page; outside charts the page scrolls"),
    ("O15", "test_O15_separate", "A separate process: killing it changes nothing for Ferry"),
    ("O16", "test_O16_deployed", "Deployed equals the repo"),
    # v2 ship card (60): declared privacy, rows P1-P6 (P7 and the K rows wait for the map)
    ("P1", "test_P1_declared", "Declared privacy in the mind's own preferences.json, withhold and show modes"),
    ("P2", "test_P2_fail_closed", "Fail closed: an unreadable or invalid rule withholds, and the page says why"),
    ("P3", "test_P3_archive", "The same marks cover Ferry's archive gists"),
    ("P4", "test_P4_retroactive", "Retroactive: declaring protects the existing transcript, archive and map"),
    ("P5", "test_P5_mark_event", "Mark a single event private by hand (private_events)"),
    ("P6", "test_P6_map_gate", "The map's ingest is an allow-list; never-list and declared paths never enter"),
    # one classifier for every main-chain shrink (2026-12-10): witness, Tide and Events give one answer
    ("T1", "test_T1_curation_before", "A curation 10 min before the shrink is Ferry's on witness, Tide and Events"),
    ("T2", "test_T2_unexplained", "An unmatched shrink is \"unexplained\"; \"not Ferry\" is served nowhere"),
    ("T3", "test_T3_above_target", "A curation landing above target is felt, with its distance from target"),
    ("T4", "test_T4_model_jump", "A jump next to a model change is labelled \"tokenizer may count differently\""),
    ("TA", "test_TA_agree", "Witness kind == Events kind for every shrink"),
    # the Kept tab (Ferry's tags, 2026-12-24): rows K1-K6
    ("K1", "test_K1_quota", "Kept: the pinned total is the sum of the pins, drawn against Ferry's target"),
    ("K2", "test_K2_private", "Kept: a private pin shows no gist and no transcript preview anywhere"),
    ("K3", "test_K3_fallback", "Kept: no /tags/view -> /health tags numbers + \"needs a newer Ferry\", never zeros"),
    ("K4", "test_K4_wording", "Kept: removed kinds read \"discarded: N× kind — why\", never \"yeet\""),
    ("K5", "test_K5_off", "Kept: tags off -> a calm state, no numbers drawn"),
    ("K6", "test_K6_join", "Kept: page keys join to transcript lines (current, then legacy); unjoined = could not look"),
    # Pinned + Filters (spec 91, ferry-tags-view/1, 2026-12-26): rows PF1-PF7
    ("PF1", "test_PF1_privacy_api", "Declared privacy enforced in the raw JSON of /api/v1/tags and /api/v1/filters; fails closed"),
    ("PF2", "test_PF2_privacy_render", "The rendered Pinned tab under withhold leaks nothing; presentation mode hides the private count"),
    ("PF3", "test_PF3_composer", "One composer: one-line && commands from <clone>/proxy, no private ord, honest timing, undo"),
    ("PF4", "test_PF4_source", "Source order: /tags/view, then ls --json (read-only), then \"needs a newer Ferry\""),
    ("PF5", "test_PF5_filters", "Filters: main is exactly stream main; a person never served; tokens est., no saving"),
    ("PF6", "test_PF6_never_acts", "Never acts: no write route; the one process is the read ls --json"),
    ("PF7", "test_PF7_pins_page", "Pinned: state, provider line and label honest; estimates marked; fits a phone"),
    ("PF8", "test_PF8_plain_words", "Pinned + Filters: plain words, no internal ticket id on the page"),
    # the real-Ferry check (2026-12-26): rows PF9, PF10
    ("PF9", "test_PF9_ferry_marks", "Ferry's private marks bind every route and tab; unreadable marks withhold everything"),
    ("PF10", "test_PF10_reads_like_a_person", "Pinned on real records: true words, her name first, no command it can't write"),
    # the re-test on a real Ferry (2026-12-27): rows PF11-PF13
    ("PF11", "test_PF11_private_turns", "A private turn is private whole: parallel calls, a filled-in Edit, a page known only by its place"),
    ("PF12", "test_PF12_store_and_off", "A torn or missing tag store, and tags declared but off, withhold everything, in every mode"),
    ("PF14", "test_PF14_not_on_yet", "Pins not switched on, a Ferry from before pins, no answer: three states, three texts, both tabs"),
    ("PF15", "test_PF15_left_history", "A pin that left the history: what it means; a compaction is named only when the transcript shows it"),
    # whose curation is it (2026-12-28): Ferry stores helpers' curations beside the mind's own
    ("OC1", "test_OC1_own_curation", "Notes, lines and cut are the mind's own; a helper's or a fork's words are served nowhere"),
    ("OC2", "test_OC2_one_count", "Curated N times: one number, what landed in this mind's window (18 + 10 + 58 = 86 rows)"),
    ("OC3", "test_OC3_pages", "Tide, Yeeted, Events, Ferry print that number; three buttons and five cards, however many there are"),
    ("PF13", "test_PF13_warnings", "Pinned warns first: a page NOT private, privacy off since; the provider line once; plain words"),
]
SUITES = [("identity", "test_identity"), ("main chain", "test_main_chain"),
          ("windows D.2", "test_D2_windows")]


def run_module(mod, control=None, timeout=5400):   # long: rows wait their turn for the ONE Chrome (fixture.cdp)
    env = {k: v for k, v in os.environ.items() if k != "OBS_CONTROL"}
    if control:
        env["OBS_CONTROL"] = control
    t0 = time.time()
    try:
        r = subprocess.run([sys.executable, os.path.join(HERE, "_row.py"), mod], capture_output=True, text=True,
                           timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return {"status": "FAIL", "why": "timed out after %d s" % timeout, "secs": timeout, "log": ""}
    lines = [l for l in r.stdout.splitlines() if l.startswith("{")]
    if not lines:
        return {"status": "FAIL", "why": "no result (rc %s): %s" % (r.returncode, r.stderr.strip()[-300:]),
                "secs": time.time() - t0, "log": r.stdout + r.stderr}
    s = json.loads(lines[-1])
    log = "\n".join(l for l in r.stdout.splitlines() if not l.startswith("{"))
    if control and not s["run"] and s["errors"]:      # broke before any test ran: it has shown nothing
        st, why = "BROKE", "; ".join(m for _, m in s["errors"])[:500]
    elif s["failures"] or s["errors"]:
        st, why = "FAIL", "; ".join(m for _, m in (s["failures"] + s["errors"]))[:500]
    elif s["skipped"] or not s["run"]:
        st, why = "COULD-NOT-RUN", "; ".join(m for _, m in s["skipped"])[:300] or "no tests ran"
    else:
        st, why = "PASS", ""
    return {"status": st, "why": why, "secs": time.time() - t0, "log": log, "run": s["run"]}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", default="", help="comma-separated row ids, e.g. O4,O9")
    ap.add_argument("--no-controls", action="store_true")
    ap.add_argument("--no-suites", action="store_true")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("-v", "--verbose", action="store_true", help="print each module's own measurement lines")
    a = ap.parse_args()
    only = {x.strip().upper() for x in a.only.split(",") if x.strip()}
    rows = [r for r in ROWS if not only or r[0] in only]
    jobs = [("row", rid, mod, None) for rid, mod, _ in rows]
    if not a.no_suites and not only:
        jobs += [("suite", sid, mod, None) for sid, mod in SUITES]
    if not a.no_controls:
        jobs += [("control", rid, mod, rid) for rid, mod, _ in rows]
        # extra controls (fix round): each proves a check added after the proof pass can fail
        jobs += [("control", cid, mod, cid) for cid, mod in controls.EXTRA
                 if not only or cid.split("-")[0] in only]
    t0 = time.time()
    with cf.ThreadPoolExecutor(max_workers=max(1, a.jobs)) as ex:
        futs = {j: ex.submit(run_module, j[2], j[3]) for j in jobs}
        res = {j: f.result() for j, f in futs.items()}

    out = {"row": {}, "suite": {}, "control": {}}
    for (kind, rid, mod, _), r in res.items():
        out[kind][rid] = r
    print("Context Observatory proof pass (v1 rows O1..O16, v2 privacy rows P1..P6, shrink rows T1..T4 + TA, Kept rows K1..K6, Pinned/Filters rows PF1..PF15, own-curation rows OC1..OC3); %s" % time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    print()
    for rid, mod, claim in rows:
        r = out["row"][rid]
        c = out["control"].get(rid)
        ctext = "" if c is None else ("control FAILED as it must" if c["status"] == "FAIL" else
                                      "CONTROL DID NOT FAIL (%s)" % c["status"])
        print("%-4s %-14s %-26s %s" % (rid, r["status"], mod + ".py", ctext))
        print("     %s" % claim)
        if r["status"] != "PASS":
            print("     why: %s" % r["why"])
        if c is not None:
            print("     control: %s" % controls.DESCRIPTION[rid])
            print("       -> %s: %s" % (c["status"], (c["why"] or "every test passed")[:220]))
        if a.verbose and r["log"]:
            for l in r["log"].splitlines():
                print("       | " + l)
    for cid, mod in controls.EXTRA:
        c = out["control"].get(cid)
        if c is None:
            continue
        print("%-9s extra control on %s.py: %s" % (cid, mod, controls.DESCRIPTION[cid]))
        print("       -> %s: %s" % ("FAILED as it must" if c["status"] == "FAIL" else "CONTROL DID NOT FAIL (%s)" % c["status"],
                                    (c["why"] or "every test passed")[:220]))
    for sid, mod in ([] if (a.no_suites or only) else SUITES):
        r = out["suite"][sid]
        print("suite %-10s %-14s %s.py %s" % (sid, r["status"], mod, ("why: " + r["why"]) if r["status"] != "PASS" else ""))
    n_pass = sum(1 for rid, _, _ in rows if out["row"][rid]["status"] == "PASS")
    n_cnr = sum(1 for rid, _, _ in rows if out["row"][rid]["status"] == "COULD-NOT-RUN")
    n_fail = len(rows) - n_pass - n_cnr
    print()
    print("%d passed of %d  (%d failed, %d could not run)" % (n_pass, len(rows), n_fail, n_cnr))
    ok = n_pass == len(rows)
    if out["control"]:
        n_c = sum(1 for r in out["control"].values() if r["status"] == "FAIL")
        print("controls: %d of %d failed as they must" % (n_c, len(out["control"])))
        ok = ok and n_c == len(out["control"])
    if out["suite"]:
        n_s = sum(1 for r in out["suite"].values() if r["status"] == "PASS")
        print("earlier suites: %d passed of %d" % (n_s, len(out["suite"])))
        ok = ok and n_s == len(out["suite"])
    print("total time %.0f s" % (time.time() - t0))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
