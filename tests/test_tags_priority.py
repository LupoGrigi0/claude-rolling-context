#!/usr/bin/env python3
"""Ferry tags, stage 3: PRIORITY, the CAPACITY GUARD, the SYNOPSIS, the set-thrash gate
(card T15, T36, T37, design §6.3, §6.5, §8; T19's plan-honesty half under priority).

  T15  three `priority` groups in the evicted slice, a priority_budget_tokens that fits
       two: after the curation the NEWEST two ride the wire after the ack (verbatim,
       chronological), the oldest is absent with a slug whose pointer resolves to it;
       the plan row's planned_landing, less the index it names, is <= target and within 10% of the measured
       landing (the stub reports chars/4 of what it received: the retained pages are in
       the plan's unevictable count).
       control: the budget planted out retains all three -> the claim fails
  T30  the KILL SWITCH stops priority re-insertion: with the flag file present (no restart) the next
       body is the stored prefix + the raw tail exactly, no retained group on it, tags.json
       unchanged, /health.tags.state off:kill-switch; the flag removed -> the two groups ride again.
       control: classify not honouring the flag keeps them on the wire under it
  T36  `ka-thunk work-dec` with pins that leave no room for its return is REFUSED BEFORE
       ANY WRITE: refused:capacity, status 3, the four numbers in the receipt, the
       archive byte-identical, sha256(tags.json) unchanged across the request; with the
       pin gone it applies with restore_headroom_est; at night's end `ka-thunk night`
       lists work-dec under would_not_fit.
       control: the guard planted out applies the refused ka-thunk
  T37  35 set-sessions of `dnd-1`: each synopsis (a page the MIND wrote) joins the set and
       is auto-pinned; after the ka-thunk it is on the wire while the rest of the set is
       withheld; a second synopsis in the same set-session is refused (status 3); the
       next `set open` releases the auto-pin (receipt "synopsis unpinned") and the page is
       withheld from the next request on; at most ONE pinned synopsis per set at any time
       over the replay; `re-thunk dnd-1` brings every synopsis back in place. Ferry writes
       no prose: every page on every wire is a page of the raw history.
       control: the auto-release planted out leaves 2 synopses pinned after session 2
       BUDGET: the auto-pin is counted against the pin budget: /health.tags.pinned_est grows by the
       synopsis's est, a pin that fits beside the pins alone is REFUSED beside the synopsis and
       APPLIES once the next `set open` released it; a synopsis that does not fit is refused
       (refused:budget, status 3), not pinned and not a member.
       controls: the synopsis recorded with a zero est (uncounted) lets that pin in; the auto-pin's
       budget check planted out pins the synopsis that does not fit
  H6   (T19's second half) a landing measured on a request whose overlay changed by more
       than thrash_overlay_tolerance since the plan is DEFERRED, not judged: a ka-thunked
       set (~31k est) withheld when curation planned, the kill switch on at the landing
       (the set back on the wire, the landing above the thrash ceiling) -> a gate row
       `landing deferred: overlay changed +N est (off path)` and no strike in the log.
       (A curation that merely sweeps withheld pages into the prefix is NOT an overlay
       change: test_tags_sets.py asserts no deferral across the DnD night's two.)
       control: the deferral planted out -> the off-path landing is judged a strike
  GATE more than set_op_max_per_window moving set ops in the window are refused
       (refused:set-thrash, status 3, an alarm row `set_thrash`).
       control: the gate planted out applies the third op

A real proxy for every claim against a recording stub upstream (port 0); private temp dirs
removed at exit unless a check failed. Hark, 2026-12-19.
"""
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
from _tags_s3 import (Mind, Checker, work, table_group, user, asst, honest, pairs_ok, find_run,  # noqa: E402
                      contains, summary_of, is_subsequence)

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-priority-"))
PROCS = []
KS = str(root / "fleet" / "tags-kill-switch")
rec = tp.Recorder(tokens_for_body=honest)


def sha_dir(d):
    h = hashlib.sha256()
    for f in sorted(Path(d).rglob("*")) if Path(d).exists() else []:
        if f.is_file():
            h.update(str(f.relative_to(d)).encode())
            h.update(f.read_bytes())
    return h.hexdigest()


def sha(p):
    p = Path(p)
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


try:
    # =====================================================================================
    print("T15 priority: the newest two of three retained after the ack within the budget")
    # =====================================================================================
    TRIG, TARG = 70000, 50000
    PRIO = [table_group(500 + i, chars=1400) for i in range(3)]
    for i, g in enumerate(PRIO):
        g[0]["content"] = f"PRIO-{i} " + g[0]["content"]
    P_EST = [sum(len(json.dumps(pg["content"], ensure_ascii=False)) for pg in g) // 4 for g in PRIO]

    def t15_run(name, tree=tp.REPO):
        blk = {"enabled": True, "kill_switch": KS, "capacity_margin_tokens": 1000,
               "priority_budget_tokens": P_EST[1] + P_EST[2] + 50}
        m = Mind(root, name, blk, rec, PROCS, tree=tree, trigger=TRIG, target=TARG)
        m.hist = work(2, "t0") + PRIO[0] + work(3, "t1") + PRIO[1] + work(3, "t2") + PRIO[2] + work(20, "t3") \
            + [user("go")]
        m.send()
        oid, _ = m.queue("add", "priority", "--grep", "PRIO-")
        m.send()
        st = m.status(oid)
        m.hist += [asst("ok")] + work(200, "t4") + [user("over the trigger")]
        m.send()                                          # honest > trigger: curation
        cur = tp.wait_until(lambda: m.curations() >= 1, timeout=60)
        m.hist += [asst("r"), user("landed")]
        w = m.send()
        landing = honest(w)
        m.send()                                          # settle: the view and the pointers recorded
        s_ks = sha(m.data / "tags.json")
        flag = Path(KS)
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.touch()
        w_ks = m.send()
        ks_state = (tp.health(m.px.port).get("tags") or {}).get("state")
        ks_same = sha(m.data / "tags.json") == s_ks
        flag.unlink()
        w_back = m.send()
        plans = [r["note"] for r in m.rows("plan")]
        planned = None
        if plans:
            try:
                planned = int(plans[-1].split("planned_landing=")[1].split(";")[0])
            except (IndexError, ValueError):
                planned = None
        index = int((plans[-1].split("index_est=") + ["0"])[1].split(";")[0]) if plans else 0
        out = {"st": st, "cur": cur, "w": w, "landing": landing, "planned": planned, "index": index, "m": m,
               "w_ks": w_ks, "ks_state": ks_state, "ks_same": ks_same, "w_back": w_back, "hist": list(m.hist),
               "slug0": [ln for ln in summary_of(w).splitlines() if "PRIO-0" in ln]}
        out["fetch0"] = m.fetch(out["slug0"][0].rsplit("→ ", 1)[1].strip()) if out["slug0"] else None
        m.stop()
        return out

    def t15_claim(o):
        w = o["w"]
        both = PRIO[1] + PRIO[2]
        return (o["cur"] and find_run(w, both) == 2 and find_run(w, PRIO[0]) is None and not contains(w[2:], "PRIO-0 ")
                and pairs_ok(w))

    o = t15_run("t15")
    check("T15 setup: `add priority --grep PRIO-` applied over 3 groups; a curation ran and its prefix was injected",
          o["st"][0] == 0 and o["st"][1].get("groups") == 3 and o["cur"] and summary_of(o["w"]),
          (o["st"][0], o["st"][1].get("groups"), o["cur"]))
    check(f"T15: the budget ({P_EST[1] + P_EST[2] + 50} est) fits two of three: the NEWEST two (PRIO-1, PRIO-2) ride "
          "the wire right after the ack, verbatim and chronological; the oldest is not on the wire",
          t15_claim(o), (find_run(o["w"], PRIO[1] + PRIO[2]), find_run(o["w"], PRIO[0])))
    check("T15: the oldest (PRIO-0) is an ordinary pointer: its slug is in the prefix and resolves via ferry-fetch "
          "to its user page", o["slug0"] and o["fetch0"] == [PRIO[0][0]], (o["slug0"][:1], o["fetch0"]))
    # 2026-12-25: planned_landing also counts the index curation writes (index_est, T19), which the cut does
    # not make room for: what the plan KEEPS is still held to the target.
    check(f"T15: the plan row's planned_landing ({o['planned']}, index_est {o['index']} of it) keeps <= target ({TARG}) and is "
          f"within 10% of the measured landing ({o['landing']}): the retained pages are counted",
          o["planned"] is not None and o["index"] > 0 and o["planned"] - o["index"] <= TARG
          and abs(o["planned"] - o["landing"]) <= 0.10 * o["landing"],
          (o["planned"], o["index"], o["landing"]))
    def t30_claim(o):
        """No priority group is re-inserted: the wire is the stored prefix + the raw tail exactly."""
        w_, h_ = o["w_ks"], o["hist"]
        return (bool(summary_of(w_)) and w_[2:] == h_[len(h_) - (len(w_) - 2):]
                and all(find_run(w_, g) is None for g in PRIO) and not contains(w_[2:], "PRIO-"))

    check("T30: the kill switch ON (no restart) -> priority re-insertion STOPS: the body is the stored prefix + the raw "
          "tail exactly, neither retained group on it", t30_claim(o),
          (len(o["w_ks"]), [find_run(o["w_ks"], g) for g in PRIO]))
    check("T30: meanwhile /health.tags.state is off:kill-switch and sha256(tags.json) is unchanged",
          o["ks_state"] == "off:kill-switch" and o["ks_same"], (o["ks_state"], o["ks_same"]))
    check("T30: the flag removed -> the two retained groups ride after the ack again at the next request",
          find_run(o["w_back"], PRIO[1] + PRIO[2]) == 2 and o["w_back"] == o["w"],
          find_run(o["w_back"], PRIO[1] + PRIO[2]))
    tree, prob = tp.plant_tree(root, "plant-ks-prio", {"proxy/ferry_tags.py": [(
        '            if self.kill_switch_on():\n                d.reason = "off:kill-switch"',
        '            if False:  # PLANTED: the flag not honoured\n                d.reason = "off:kill-switch"')]})
    oc = t15_run("t30-plant", tree)
    check("CONTROL (must FAIL T30): with the flag not honoured the retained groups are still re-inserted under it",
          not prob and oc["cur"] and not t30_claim(oc) and find_run(oc["w_ks"], PRIO[1] + PRIO[2]) == 2,
          (prob, find_run(oc["w_ks"], PRIO[1] + PRIO[2])))
    tree, prob = tp.plant_tree(root, "plant-prio", {"proxy/ferry_tags.py": [(
        "                break                                     # the oldest overflow is released (§6.3)",
        "                pass  # PLANTED: no priority budget")]})
    oc = t15_run("t15-plant", tree)
    check("CONTROL (must FAIL T15): with no budget all three are retained (PRIO-0 on the wire too)",
          not prob and oc["cur"] and not t15_claim(oc) and find_run(oc["w"], PRIO[0]) is not None,
          (prob, find_run(oc["w"], PRIO[0])))

    # =====================================================================================
    print("T36 the capacity guard: refused before any write when the set could not come back")
    # =====================================================================================
    def t36_run(name, tree=tp.REPO):
        blk = {"enabled": True, "kill_switch": KS, "capacity_margin_tokens": 1000, "set_op_max_per_window": 50}
        m = Mind(root, name, blk, rec, PROCS, tree=tree, trigger=200000, target=50000)
        PIN = [user("PINBIG the identity guide " + "p" * 64000), asst("noted")]
        m.hist = work(100, "WORKDEC", chars=1150) + PIN + work(60, "NIGHT", chars=1150) + [user("go")]
        m.send()
        o_add, _ = m.queue("add", "work-dec", "--grep", "WORKDEC-")
        o_pin, _ = m.queue("pin", "--grep", "PINBIG")
        m.send()
        o = {"add": m.status(o_add), "pin": m.status(o_pin)}
        m.send()                                          # a settled view: the refusing request is identical
        tj, arch = sha(m.data / "tags.json"), sha_dir(m.data / "archive")
        o_k, cli = m.queue("ka-thunk", "work-dec")
        w_ref = m.send()
        o.update(cli=cli, k=m.status(o_k), tj_same=sha(m.data / "tags.json") == tj,
                 arch_same=sha_dir(m.data / "archive") == arch, w_ref=w_ref, hist=list(m.hist))
        o_un, _ = m.queue("unpin", "--grep", "PINBIG")
        m.send()
        o_k2, _ = m.queue("ka-thunk", "work-dec")
        o["w_k2"] = m.send()
        o["k2"] = m.status(o_k2)
        o_n, _ = m.queue("add", "night", "--grep", "NIGHT-")
        m.send()
        o_k3, _ = m.queue("ka-thunk", "night")
        m.send()
        o["k3"] = m.status(o_k3)
        o["unpin"] = m.status(o_un)
        o["alarms"] = [r["note"] for r in m.rows("alarm")]
        m.stop()
        return o

    o = t36_run("t36")
    k = o["k"][1]
    check("T36 setup: work-dec (100 groups) added, the big pin applied", o["add"][0] == 0 and o["pin"][0] == 0,
          (o["add"][0], o["pin"][0]))
    check("T36: the op command exits 0 (queued); the proxy REFUSES the ka-thunk at consume time: "
          "refused:capacity, status 3",
          o["cli"][0] == 0 and o["k"][0] == 3 and k.get("outcome") == "refused:capacity", (o["cli"][0], o["k"]))
    check("T36: the receipt names the four numbers (est(set), frame, pinned, synopsis) against target - margin",
          all(isinstance(k.get(f), int) for f in ("tokens_est", "frame_est", "pinned_est", "synopsis_est", "line"))
          and k["tokens_est"] + k["frame_est"] + k["pinned_est"] + k["synopsis_est"] > k["line"]
          and all(str(k.get(f)) in k.get("why", "") for f in ("tokens_est", "frame_est", "pinned_est")),
          {f: k.get(f) for f in ("tokens_est", "frame_est", "pinned_est", "synopsis_est", "line", "why")})
    check("T36: refused BEFORE ANY WRITE: the archive is byte-identical, sha256(tags.json) unchanged across the "
          "refusing request, and the set is still on the wire",
          o["arch_same"] and o["tj_same"] and o["w_ref"] == o["hist"], (o["arch_same"], o["tj_same"]))
    k2 = o["k2"][1]
    check("T36: with the pin gone the same ka-thunk APPLIES; its receipt carries restore_headroom_est "
          "(= target - margin - frame - pinned) and an empty would_not_fit",
          o["unpin"][0] == 0 and o["k2"][0] == 0 and k2.get("restore_headroom_est") == 50000 - 1000 - k2.get("frame_est", 0)
          - k2.get("pinned_est", 0) and k2.get("would_not_fit") == [] and not contains(o["w_k2"], "WORKDEC-"),
          {f: k2.get(f) for f in ("outcome", "restore_headroom_est", "frame_est", "pinned_est", "would_not_fit")})
    k3 = o["k3"][1]
    check("T36: at night's end `ka-thunk night` applies and lists work-dec under would_not_fit (est vs the headroom "
          "left beside night)",
          o["k3"][0] == 0 and any(str(x).startswith("work-dec: ") for x in k3.get("would_not_fit") or []),
          k3.get("would_not_fit"))
    tree, prob = tp.plant_tree(root, "plant-noguard", {"proxy/ferry_tags.py": [(
        "        if guard and (line is None or est_set + frame + pinned_est + syn_est > line):",
        "        if False:  # PLANTED: no capacity guard")]})
    oc = t36_run("t36-plant", tree)
    check("CONTROL (must FAIL T36): with the guard planted out the ka-thunk the pins leave no room for APPLIES "
          "(status 0) and the set leaves the wire", not prob and oc["k"][0] == 0 and oc["w_ref"] != oc["hist"],
          (prob, oc["k"][0]))

    # =====================================================================================
    print("T37 the synopsis over 35 set-sessions")
    # =====================================================================================
    def t37_run(name, sessions, tree=tp.REPO):
        blk = {"enabled": True, "kill_switch": KS, "capacity_margin_tokens": 1000, "set_op_max_per_window": 200}
        m = Mind(root, name, blk, rec, PROCS, tree=tree, trigger=400000, target=300000)
        m.hist = work(3, "pre") + [user("first night")]
        m.send()
        o = {"opens": [], "syn": [], "kt": [], "on_after_kt": [], "others_off": [], "off_after_open": [],
             "max_pinned": 0, "second": None, "raw_ok": True}

        def pinned_syn():
            return sum(1 for p in (m.side().get("pins") or {}).values() if p.get("pin_reason") == "synopsis")
        for k in range(1, sessions + 1):
            oid, _ = m.queue("set", "open", "dnd-1")
            w = m.send()
            o["opens"].append(m.status(oid))
            if k > 1:
                o["off_after_open"].append(not contains(w, f"SYNOPSIS-{k - 1}:"))
            o["max_pinned"] = max(o["max_pinned"], pinned_syn())
            m.hist += [asst(f"night {k} begins")] + work(2, f"night{k}", chars=300) \
                + [user(f"write the synopsis of night {k}"), asst(f"SYNOPSIS-{k}: the party crossed river {k}")] \
                + [user("synopsis written")]
            m.send()
            oid, _ = m.queue("add", "synopsis-of:dnd-1", "--grep", f"SYNOPSIS-{k}:")
            m.send()
            o["syn"].append(m.status(oid))
            o["max_pinned"] = max(o["max_pinned"], pinned_syn())
            if k == 1:
                m.hist += [asst("ok"), user(f"SYNOPSIS-1b: a second try"), asst("noted"), user("again")]
                m.send()
                oid2, _ = m.queue("add", "synopsis-of:dnd-1", "--grep", "SYNOPSIS-1b:")
                m.send()
                o["second"] = m.status(oid2)
            oid, _ = m.queue("ka-thunk", "dnd-1")
            w = m.send()
            o["kt"].append(m.status(oid))
            o["on_after_kt"].append(contains(w, f"SYNOPSIS-{k}:"))
            o["others_off"].append(not contains(w, f"night{k}-0 "))
            o["raw_ok"] = o["raw_ok"] and is_subsequence(w, m.hist)
            o["max_pinned"] = max(o["max_pinned"], pinned_syn())
            m.hist += [asst("thunked"), user(f"night {k + 1} please")]
        oid, _ = m.queue("re-thunk", "dnd-1")
        w = m.send()
        o["rt"] = m.status(oid)
        o["all_back"] = all(contains(w, f"SYNOPSIS-{k}:") for k in range(1, sessions + 1))
        o["rt_raw"] = w == m.hist
        o["open_notes"] = [s[1].get("note", "") for s in o["opens"]]
        m.stop()
        return o

    N = 35
    o = t37_run("t37", N)
    check(f"T37: {N} set-sessions: every `set open`, synopsis add and ka-thunk applied (status 0)",
          all(s[0] == 0 for s in o["opens"] + o["syn"] + o["kt"]), [s[1].get("outcome") for s in o["syn"] + o["kt"]
                                                                   if s[0] != 0][:3])
    check("T37: after each ka-thunk the session's synopsis is ON the wire (auto-pinned) while the session's other "
          "members are withheld", all(o["on_after_kt"]) and all(o["others_off"]),
          (o["on_after_kt"].count(False), o["others_off"].count(False)))
    check("T37: a second synopsis in the same set-session is refused: refused:one-synopsis-per-session, status 3",
          o["second"] and o["second"][0] == 3 and o["second"][1].get("outcome") == "refused:one-synopsis-per-session",
          o["second"])
    check("T37: each later `set open` releases the auto-pin (receipt 'synopsis unpinned') and the previous synopsis is "
          "withheld from that request on (an unpinned member of a thunked set)",
          all("synopsis unpinned" in n for n in o["open_notes"][1:]) and all(o["off_after_open"]),
          (o["open_notes"][1:3], o["off_after_open"].count(False)))
    check(f"T37: at most ONE pinned synopsis per set at any time over the {N}-session replay",
          o["max_pinned"] == 1, o["max_pinned"])
    check("T37: `re-thunk dnd-1` brings every synopsis back in place: the body is the raw history exactly",
          o["rt"][0] == 0 and o["all_back"] and o["rt_raw"], (o["rt"][0], o["all_back"], o["rt_raw"]))
    check("T37: Ferry wrote no prose: every page on every ka-thunked wire is a page of the raw history", o["raw_ok"])
    tree, prob = tp.plant_tree(root, "plant-norelease", {"proxy/ferry_tags.py": [(
        "                released = self._release_synopsis(st)", "                released = 0  # PLANTED: no auto-release")]})
    oc = t37_run("t37-plant", 2, tree)
    check("CONTROL (must FAIL T37): with no auto-release two synopses are pinned after session 2",
          not prob and oc["max_pinned"] == 2, (prob, oc["max_pinned"]))

    print("T37 the auto-pinned synopsis counts against the pin budget")
    PB = 6000

    def big(tag, est):
        """A closed 2-page group of ~est tokens (chars/4 of its content)."""
        return [user(f"{tag} " + "k" * (est * 4 - 60)), asst(f"kept {tag}")]

    def t37b_run(name, tree=tp.REPO):
        blk = {"enabled": True, "kill_switch": KS, "capacity_margin_tokens": 1000, "set_op_max_per_window": 50,
               "pin_budget_tokens": PB}
        m = Mind(root, name, blk, rec, PROCS, tree=tree, trigger=400000, target=300000)
        pins = lambda: (tp.health(m.px.port).get("tags") or {}).get("pinned_est")        # noqa: E731
        m.hist = work(2, "b0") + big("PINA", 3000) + big("PINB", 1500) + big("SYNFITS", 2000) + big("SYNOVER", 2000) \
            + work(2, "b1") + [user("go")]
        m.send()
        o = {}

        def op(key, *args):
            oid, _ = m.queue(*args)
            m.send()
            o[key], o[key + "_pinned"] = m.status(oid), pins()
        op("a", "pin", "--grep", "PINA ")                 # 3,000
        op("open1", "set", "open", "s1")
        op("open2", "set", "open", "s2")
        op("syn", "add", "synopsis-of:s1", "--grep", "SYNFITS ")       # + 2,000 = 5,000
        op("b1", "pin", "--grep", "PINB ")                # + 1,500 = 6,500 > 6,000: refused
        op("over", "add", "synopsis-of:s2", "--grep", "SYNOVER ")      # + 2,000 > 6,000: refused
        side = m.side()
        o["over_member"] = len(((side.get("sets") or {}).get("s2") or {}).get("synopsis") or [])
        op("close1", "set", "close", "s1")
        op("reopen", "set", "open", "s1")                 # releases the auto-pin
        op("b2", "pin", "--grep", "PINB ")                # 3,000 + 1,500 fits
        m.stop()
        return o

    o = t37b_run("t37-budget")
    a_est, s_est = o["a_pinned"], o["syn"][1].get("tokens_est")
    check(f"T37 budget: the synopsis's auto-pin is COUNTED: /health.tags.pinned_est {o['open2_pinned']} -> "
          f"{o['syn_pinned']} (+ its {s_est} est)", o["a"][0] == 0 and o["syn"][0] == 0 and s_est and s_est > 1500
          and o["open2_pinned"] == a_est and o["syn_pinned"] == a_est + s_est, (a_est, s_est, o["syn_pinned"]))
    br = o["b1"][1]
    check(f"T37 budget: beside the synopsis a {br.get('tokens_est')} est pin is refused:budget (status 3) naming pinned "
          f"{br.get('pinned_est')} (the synopsis included) against the cap {PB}",
          o["b1"][0] == 3 and br.get("outcome") == "refused:budget" and br.get("pinned_est") == a_est + s_est
          and a_est + (br.get("tokens_est") or 0) <= PB, br)
    check("T37 budget: a second set's synopsis that does not fit is refused:budget (status 3): not pinned, no synopsis "
          "recorded", o["over"][0] == 3 and o["over"][1].get("outcome") == "refused:budget"
          and o["over_pinned"] == o["b1_pinned"] and o["over_member"] == 0, (o["over"], o["over_member"]))
    check("T37 budget: the next `set open` releases it: pinned_est is back to the pin alone and the refused pin now "
          "APPLIES", o["reopen"][0] == 0 and o["reopen_pinned"] == a_est and o["b2"][0] == 0
          and o["b2_pinned"] == a_est + br.get("tokens_est", 0), (o["reopen_pinned"], o["b2"][0], o["b2_pinned"]))
    tree, prob = tp.plant_tree(root, "plant-syn-uncounted", {"proxy/ferry_tags.py": [(
        '"tokens_est": sum(page_chars(raw[i]) for i in range(s, e)) // 4, "pointer": None,',
        '"tokens_est": 0, "pointer": None,  # PLANTED: the synopsis auto-pin uncounted\n')]})
    oc = t37b_run("t37-budget-plant", tree)
    check("CONTROL (must FAIL T37 budget): with the auto-pin recorded at zero est pinned_est does not move and the "
          "same pin is let in", not prob and oc["syn"][0] == 0 and oc["syn_pinned"] == oc["open2_pinned"]
          and oc["b1"][0] == 0, (prob, oc["syn_pinned"], oc["b1"][0]))
    tree, prob = tp.plant_tree(root, "plant-syn-nobudget", {"proxy/ferry_tags.py": [(
        "        if new and (self.pin_budget is None or new_est + pinned_est > self.pin_budget):   # synopsis auto-pin",
        "        if False:  # PLANTED: no budget check on the synopsis auto-pin")]})
    oc = t37b_run("t37-budget-plant2", tree)
    check("CONTROL (must FAIL T37 budget): with the synopsis's budget check planted out the synopsis that does not fit "
          f"is pinned past the cap ({oc['over_pinned']} > {PB})",
          not prob and oc["over"][0] == 0 and (oc["over_pinned"] or 0) > PB, (prob, oc["over"][0], oc["over_pinned"]))

    # =====================================================================================
    print("H6 the landing judgement is deferred when the overlay changed since the plan")
    # =====================================================================================
    FL = {"over": False}
    # honest chars/4, held under the trigger until the suite wants the curation (then the true count)
    rec_h6 = tp.Recorder(tokens_for_body=lambda msgs: honest(msgs) if FL["over"] else min(honest(msgs), 69000))
    KS6 = root / "fleet6" / "tags-kill-switch"
    KS6.parent.mkdir(parents=True, exist_ok=True)
    BIG = [table_group(3000 + i, beacon=f"BIGSET{i}", chars=400) for i in range(170)]

    def h6_run(name, tree=tp.REPO):
        blk = {"enabled": True, "kill_switch": str(KS6), "capacity_margin_tokens": 1000, "set_op_max_per_window": 50}
        m = Mind(root, name, blk, rec_h6, PROCS, tree=tree, trigger=70000, target=40000)
        m.hist = work(240, "h")
        for g in BIG:
            m.hist += g
        m.hist += [user("go")]
        m.send()
        oa, _ = m.queue("add", "big", "--grep", "BIGSET")
        m.send()
        ok_, _ = m.queue("ka-thunk", "big")
        m.send()
        o = {"add": m.status(oa)[0], "kt": m.status(ok_)[0]}
        FL["over"] = True
        m.send()                                          # the plan: the set withheld
        FL["over"] = False
        o["cur"] = tp.wait_until(lambda: m.curations() >= 1, timeout=60)
        KS6.touch()
        m.hist += [asst("r"), user("landed under the switch")]
        n = len(m.rows("request"))
        w = m.send()                                      # the landing: the set back on the wire
        tp.wait_until(lambda: len(m.rows("request")) > n, timeout=10)     # (it is judged after it is answered)
        KS6.unlink()
        o["landing"] = honest(w)
        o["set_back"] = all(find_run(w, g) is not None for g in BIG[:3])
        o["gates"] = [r["note"] for r in m.rows("gate")]
        log = (root / name / "debug.log").read_text(encoding="utf-8", errors="replace")
        o["strike"] = "-- strike 1/" in log
        m.stop()
        return o

    o = h6_run("h6")
    check("H6 setup: the set was ka-thunked, a curation planned with it withheld, and at the landing the kill switch "
          f"put it back on the wire: landed {o['landing']:,}, above the thrash ceiling ({int(40000 * 1.25):,})",
          o["add"] == 0 and o["kt"] == 0 and o["cur"] and o["set_back"] and o["landing"] > 40000 * 1.25,
          (o["add"], o["kt"], o["cur"], o["set_back"], o["landing"]))
    check("H6: the landing is DEFERRED: a gate row `landing deferred: overlay changed +N est (off path)`, and no "
          "strike was recorded", any(g.startswith("landing deferred: overlay changed +") and g.endswith("(off path)")
                                     for g in o["gates"]) and not o["strike"], (o["gates"], o["strike"]))
    tree, prob = tp.plant_tree(root, "plant-h6", {"proxy/server.py": [(
        "                    if total_input and not _tags_landing_deferred(_tdec, total_input, model):",
        "                    if total_input:  # PLANTED: no deferral")]})
    oc = h6_run("h6-plant", tree)
    check("CONTROL (must FAIL H6): with the deferral planted out the off-path landing is judged: a strike is "
          "recorded against a curation that did its job", not prob and oc["strike"]
          and not any(g.startswith("landing deferred") for g in oc["gates"]), (prob, oc["strike"]))

    # =====================================================================================
    print("GATE the set-op thrash gate")
    # =====================================================================================
    def gate_run(name, tree=tp.REPO):
        blk = {"enabled": True, "kill_switch": KS, "capacity_margin_tokens": 1000, "set_op_max_per_window": 2,
               "set_op_window_seconds": 600}
        m = Mind(root, name, blk, rec, PROCS, tree=tree, trigger=400000, target=300000)
        m.hist = work(6, "g") + [user("go")]
        m.send()
        m.queue("add", "s", "--grep", "g-1 ")
        m.send()
        outs = []
        for verb in ("ka-thunk", "re-thunk", "ka-thunk"):
            oid, _ = m.queue(verb, "s")
            m.send()
            outs.append(m.status(oid))
        alarms = [r["note"] for r in m.rows("alarm")]
        m.stop()
        return outs, alarms

    outs, alarms = gate_run("gate")
    check("GATE: two moving set ops apply; the third inside the window is refused:set-thrash (status 3) with an "
          "alarm row `set_thrash`",
          [s[0] for s in outs] == [0, 0, 3] and outs[2][1].get("outcome") == "refused:set-thrash"
          and any("set_thrash" in a for a in alarms), ([s[0] for s in outs], alarms[-1:]))
    tree, prob = tp.plant_tree(root, "plant-nogate", {"proxy/ferry_tags.py": [(
        "        if len(ts) >= self.set_op_max:", "        if False:  # PLANTED: no thrash gate")]})
    outs_p, _ = gate_run("gate-plant", tree)
    check("CONTROL (must FAIL GATE): with the gate planted out the third op applies",
          not prob and outs_p[2][0] == 0, (prob, [s[0] for s in outs_p]))
finally:
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
