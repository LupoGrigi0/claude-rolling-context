#!/usr/bin/env python3
"""Ferry tags, stage 2a: PIN + CAP, the starvation alarm, a pinned group surviving curation.

Card rows (21-SHIP-CARD-ferry-tags-v1.md), each claim with a control that removes or
plants the feature in a COPY of the tree (tests/_tags_proxy.plant_tree), never by
rewriting the module under test:

  T12  a pin past pin_budget_tokens is REFUSED BEFORE ANY WRITE at consume time:
       `ferry_tag.py status <op_id>` exits 3, sha256(tags.json) unchanged across the
       refusing request, one `tag` row refused:budget, one alarm row; under budget it
       applies and /health.tags.pinned_est shows it against pin_budget and target with
       set_by; every op command itself exits 0 (queued). With no pin_budget_tokens and
       trigger 800,000, /health.tags.pin_budget == 200,000 (25% of trigger).
       control: no cap check (planted) applies both -> the claim FAILS
  T31  (the pin half) ferry_config refuses a cap above 25% of trigger, at install and
       at the proxy (/health.tags config-error, proxy UP, tags off).
       control: ferry_config with the cap check removed (planted) accepts it
  T13  starvation fires on purpose: target 50,000, a 45,000-est frame, pin 6,000 est
       -> status.json ok:false, /health.alarm kind pin-starvation, an alarm row, and
       tools/ferry-canary prints "TAGS pin-starvation" and exits 0 (a tags problem never
       fails the canary: its exit drives restarts, card T43); it survives the next 200 and
       clears on unpin. SAFETY: bin/ferry-restart's predicate (rc 0 or 4) reads the starved
       proxy as UP; CONTROL from history: the canary before this fix exits 1 (DOWN).
       control (below the line): a 250-est frame raises nothing, canary exits 0, no TAGS line;
       control (planted): the starvation comparison removed raises nothing -> FAILS
  S1   (review S1) under the kill switch the starvation alarm is re-labelled
       pin-starvation-suspended ("suspended: kill switch"; the canary exits 0: the
       remedy cannot run) and restored when the switch lifts with the pins still there.
       control: the suspension removed (planted) -> a TAGS pin-starvation line under the switch
  S5   (review S5) (a) the curation plan checks starvation itself (a subagent request
       over trigger: no consume step, the plan raises it, where=curation plan); (b) pinned
       beats discard: a pinned older doorbell ring stays on the wire while an unpinned
       one is removed; (c) the alarm clears when the frame shrinks with the pin still
       there. controls: each planted out (the reviewer's plants 4, 5, 6)
  T14  a pinned tool-bearing group inside the evicted slice is archived AND present
       verbatim on the wire after the ack: at the first legal() index (right after a
       plain ack; past the group that closes the tool_use an ack CARRIES), validated
       (no orphan tool_result), its unpinned neighbour absent with a pointer, the
       group's binding pointer resolving via bin/ferry-fetch to the same content, the
       prefix not growing across three further curations (the pinned pages archived
       once; one slug line per archived record).
       control: insertion directly after the ack (planted) orphans the carried
       tool_use's result: the overlay is refused and the group is absent -> FAILS
  M1   (review M1) curation's plan counts the pins: trigger 80,000 / target 60,000, a
       ~19,200-est pin -> the first curation after it lands at or below target x 1.25
       and the plan row's planned_landing is within 10% of the measured landing.
       control: the pins not passed to compress() (planted) -> lands ~79k, plan 60k

A REAL proxy (python3 server.py) for every claim, against a recording stub upstream
(port 0); the wire evidence is what the stub received. Private temp dirs, removed at
exit unless a check failed. Hark, 2026-12-17. Design v1 §3.6, §3.7, §6.4, §9, §10.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "hooks"))
import _tags_proxy as tp  # noqa: E402
import ferry_config as fc  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:500]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-tags-pin-"))
PROCS = []


def teardown():
    tp.stop_all(PROCS)
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


def cli(tree, data, *args):
    r = subprocess.run([sys.executable, str(Path(tree) / "proxy" / "ferry_tag.py"), "--data", str(data), *args],
                       capture_output=True, text=True, timeout=30)
    return r.returncode, r.stdout + r.stderr


def queue(tree, data, *args):
    rc, out = cli(tree, data, *args)
    oid = out.split()[1].rstrip(":") if rc == 0 and out.startswith("queued ") else None
    return rc, oid


def sha(p):
    p = Path(p)
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def page_chars(m):
    return len(json.dumps(m.get("content", ""), ensure_ascii=False))


def est(group):
    return sum(page_chars(m) for m in group) // 4


def tool_group(nonce, body_chars, tid):
    """A closed tool-bearing group: user / assistant(tool_use Read) / user(tool_result) / assistant(text)."""
    return [{"role": "user", "content": f"{nonce} please read the guide " + "g" * body_chars},
            {"role": "assistant", "content": [{"type": "text", "text": "reading"},
                                              {"type": "tool_use", "id": tid, "name": "Read",
                                               "input": {"file_path": f"/srv/{nonce}.md"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid,
                                          "content": f"GUIDE {nonce} " + "c" * 40}]},
            {"role": "assistant", "content": [{"type": "text", "text": f"read {nonce}"}]}]


def plain(n, tag, chars=560):
    out = []
    for i in range(n):
        out.append({"role": "user", "content": f"{tag}{i} " + ("lorem ipsum " * (chars // 12))})
        out.append({"role": "assistant", "content": [{"type": "text", "text": f"ok {tag}{i}"}]})
    return out


def run_pairs(n, tag, chars=520):
    """n tool steps of one unbroken agentic run: assistant(tool_use) / user(tool_result)."""
    out = []
    for i in range(n):
        tid = f"toolu_{tag}_{i:03d}"
        out.append({"role": "assistant", "content": [{"type": "tool_use", "id": tid, "name": "Bash",
                                                      "input": {"command": f"step {tag} {i}"}}]})
        out.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid,
                                                 "content": f"out {tag} {i} " + "o" * chars}]})
    return out


def payload(msgs, system=None):
    pl = {"model": "claude-opus-4-1", "max_tokens": 64, "stream": True, "messages": msgs}
    if system is not None:
        pl["system"] = system
    return pl


def validate_drops(msgs):
    """server._validate_tool_pairs: how many leading messages it would drop."""
    seen, valid_from = set(), 0
    for i, m in enumerate(msgs):
        c = m.get("content")
        if isinstance(c, list):
            for b in c:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    seen.add(b.get("id"))
                elif isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") not in seen:
                    valid_from = i + 1
    return valid_from


def adjacent_ok(msgs):
    """What the API enforces: a tool_result answers a tool_use in the message right before it."""
    for i, m in enumerate(msgs):
        c = m.get("content")
        res = {b.get("tool_use_id") for b in c if isinstance(b, dict) and b.get("type") == "tool_result"} \
            if isinstance(c, list) else set()
        if not res:
            continue
        pc = msgs[i - 1].get("content") if i else None
        uses = {b.get("id") for b in pc if isinstance(b, dict) and b.get("type") == "tool_use"} \
            if isinstance(pc, list) else set()
        if not res <= uses:
            return False
    return True


def alternating(msgs):
    return all(msgs[i]["role"] != msgs[i - 1]["role"] for i in range(1, len(msgs)))


def tag_rows(data):
    return [r for r in tp.rows_of(data) if r["event"] == "tag"]


def alarm_rows(data):
    return [r for r in tp.rows_of(data) if r["event"] == "alarm"]


try:
    rec = tp.Recorder()
    UP = rec.port
    KS = str(root / "fleet" / "tags-kill-switch")
    # The switch's directory exists, as on an armed box: with it missing the canary prints a
    # `TAGS kill-switch-unarmed` warning (pin-rollout fix 3, tests/test_tags_kill_switch_dir.py),
    # which T13's "no TAGS line" control would read as a tags problem.
    (root / "fleet").mkdir(exist_ok=True)

    # =========================================================================================
    print("T12 pin + cap: refused BEFORE ANY WRITE past the budget (a real proxy, the CLI, status)")
    # =========================================================================================
    PIN_A = tool_group("PINA", 5900, "toolu_pina")         # ~1,500 est
    PIN_B = tool_group("PINB", 3900, "toolu_pinb")         # ~1,000 est
    HIST12 = plain(4, "f") + PIN_A + PIN_B + plain(4, "g") + [{"role": "user", "content": "event"}]
    BLOCK12 = {"enabled": True, "kill_switch": KS, "pin_budget_tokens": 2000, "flush_seconds": 3600,
               "capacity_margin_tokens": 1000}

    def t12_run(name, tree):
        px = tp.start_proxy(root, name, BLOCK12, UP, PROCS, tree=tree)
        tp.send(px.port, payload(HIST12))                  # the sidecar exists before the pins
        rc1, o1 = queue(tree, px.data, "pin", "--grep", "PINA")
        tp.send(px.port, payload(HIST12))
        s1 = cli(tree, px.data, "status", o1)
        h1 = tp.health(px.port)["tags"]
        before = sha(px.data / "tags.json")
        n_alarms = len(alarm_rows(px.data))
        rc2, o2 = queue(tree, px.data, "pin", "--grep", "PINB")
        tp.send(px.port, payload(HIST12))
        s2 = cli(tree, px.data, "status", o2)
        after = sha(px.data / "tags.json")
        rows = tag_rows(px.data)
        out = {"rc": (rc1, rc2), "s1": s1, "s2": s2, "h1": h1, "h2": tp.health(px.port)["tags"],
               "same": before is not None and before == after, "rows": rows,
               "alarms": alarm_rows(px.data)[n_alarms:], "o1": o1, "o2": o2,
               "receipts": [json.loads(x) for x in (px.data / "tags.receipts.jsonl").read_text(encoding="utf-8").splitlines()]
               if (px.data / "tags.receipts.jsonl").exists() else []}
        px.stop()
        return out

    def t12_claim(r):
        refused_rows = [x for x in r["rows"] if f"op_id={r['o2']}" in x["note"] and "refused:budget" in x["note"]]
        return (r["rc"] == (0, 0) and r["s1"][0] == 0 and r["s2"][0] == 3 and r["same"]
                and len(refused_rows) == 1
                and any("pin refused: budget" in a["note"] for a in r["alarms"]))

    r12 = t12_run("t12", REPO)
    check("T12: both pin commands exit 0 (queued); the CLI decides nothing", r12["rc"] == (0, 0), r12["rc"])
    check(f"T12: pin 1 ({est(PIN_A)} est) under the 2,000 cap is applied: status exits 0",
          r12["s1"][0] == 0 and '"outcome": "applied"' in r12["s1"][1], r12["s1"])
    check(f"T12: /health.tags.pinned_est == {est(PIN_A)} against pin_budget 2000, target 600000, set_by the block",
          r12["h1"].get("pinned_est") == est(PIN_A) and r12["h1"].get("pin_budget") == 2000
          and r12["h1"].get("target") == 600000 and r12["h1"].get("set_by") == "preferences.json ferry.tags",
          r12["h1"])
    check(f"T12: pin 2 ({est(PIN_B)} est) past the cap is REFUSED: status exits 3, outcome refused:budget",
          r12["s2"][0] == 3 and "refused:budget" in r12["s2"][1], r12["s2"])
    check("T12: sha256(tags.json) is UNCHANGED across the refusing request (refused before any write)",
          r12["same"])
    check("T12: exactly one `tag` row for the refused op (op_id matches, refused:budget) and one alarm row",
          len([x for x in r12["rows"] if f"op_id={r12['o2']}" in x["note"]]) == 1
          and any("refused:budget" in x["note"] for x in r12["rows"] if f"op_id={r12['o2']}" in x["note"])
          and len([a for a in r12["alarms"] if "pin refused: budget" in a["note"]]) == 1,
          ([x["note"] for x in r12["rows"]], [a["note"] for a in r12["alarms"]]))
    check("T12: pinned_est is still the first pin's after the refusal; the refused group is not bound",
          r12["h2"].get("pinned_est") == est(PIN_A) and r12["h2"].get("pins") == 1, r12["h2"])
    check("T22 (pin half): one receipt line per op, ids matching the tag rows, provenance declared:cli:mind",
          sorted(x["op_id"] for x in r12["receipts"]) == sorted([r12["o1"], r12["o2"]])
          and all(x.get("provenance") == "declared:cli:mind" and x.get("by") == "declared:mind" for x in r12["receipts"]),
          r12["receipts"])

    tree_nocap, prob = tp.plant_tree(root, "plant-nocap", {"proxy/ferry_tags.py": [(
        "if new and (self.pin_budget is None or pinned_est + new_est > self.pin_budget):",
        "if False:  # PLANTED: no cap check")]})
    check("CONTROL setup: the no-cap plant applied exactly once", not prob, prob)
    rp = t12_run("t12-plant", tree_nocap)
    check("CONTROL (must FAIL the claim): with no cap check both pins apply (status 0 for the second)",
          not t12_claim(rp) and rp["s2"][0] == 0, (rp["s2"], rp["h2"]))

    # The default cap: 25% of trigger when the block sets none.
    px = tp.start_proxy(root, "t12-default", {"enabled": True, "kill_switch": KS}, UP, PROCS,
                        trigger=800000, target=600000)
    h = tp.health(px.port)["tags"]
    check("T12: no pin_budget_tokens, trigger 800,000 -> /health.tags.pin_budget == 200,000, set_by the default",
          h.get("pin_budget") == 200000 and "25% of trigger" in str(h.get("set_by")), h)
    px.stop()

    # =========================================================================================
    print("T31 (pin half): a cap above 25% of trigger is REFUSED by ferry_config")
    # =========================================================================================
    over = json.dumps({"enabled": True, "pin_budget_tokens": 200001})
    at = json.dumps({"enabled": True, "pin_budget_tokens": 200000})
    e_over = fc.tags_error(over, 800000, 600000)
    check("T31: pin_budget_tokens 200,001 with trigger 800,000 is refused, the field named",
          e_over is not None and e_over[0] == "tags.pin_budget_tokens" and "25%" in e_over[1], e_over)
    check("T31: 200,000 (exactly 25%) is accepted", fc.tags_error(at, 800000, 600000) is None)
    px = tp.start_proxy(root, "t31-over", json.loads(over), UP, PROCS, trigger=800000, target=600000)
    h = tp.health(px.port)
    check("T31: the same block at the proxy: /health answers, tags config-error, tags off (never a dead port)",
          h.get("tags", {}).get("state") == "config-error" and h["tags"].get("enabled") is False
          and "pin_budget_tokens" in str(h["tags"].get("reason")), h.get("tags"))
    px.stop()
    tree_fc, prob = tp.plant_tree(root, "plant-fc", {"hooks/ferry_config.py": [(
        "        if v is not None and v > cap:", "        if False:  # PLANTED: no pin cap")]})
    r = subprocess.run([sys.executable, "-c",
                        "import sys, json; sys.path.insert(0, sys.argv[1]); import ferry_config as f; "
                        "print(json.dumps(f.tags_error(sys.argv[2], 800000, 600000)))",
                        str(tree_fc / "hooks"), over], capture_output=True, text=True)
    check("CONTROL (must FAIL the claim): ferry_config with the cap check removed accepts 200,001",
          not prob and r.stdout.strip() == "null", (prob, r.stdout, r.stderr[-300:]))

    # =========================================================================================
    print("T13 starvation fires on purpose (target 50,000, a 45,000-est frame, pin 6,000 est)")
    # =========================================================================================
    PIN6 = tool_group("PINSIX", 23800, "toolu_pinsix")     # ~6,000 est
    BIG_FRAME = "s" * 180000                               # 45,000 est (chars/4)
    SMALL_FRAME = "s" * 1000                               # 250 est
    HIST13 = plain(3, "h") + PIN6 + plain(3, "k") + [{"role": "user", "content": "event"}]
    BLOCK13 = {"enabled": True, "kill_switch": KS, "capacity_margin_tokens": 1000}

    def t13_run(name, tree, frame):
        px = tp.start_proxy(root, name, BLOCK13, UP, PROCS, tree=tree, trigger=80000, target=50000)
        rc, oid = queue(tree, px.data, "pin", "--grep", "PINSIX")
        tp.send(px.port, payload(HIST13, system=frame))
        st_ = cli(tree, px.data, "status", oid)
        status_json = json.loads((px.data / "status.json").read_text(encoding="utf-8")) if (px.data / "status.json").exists() else {}
        h = tp.health(px.port)
        can = subprocess.run([sys.executable, str(REPO / "tools" / "ferry-canary"), "--port", str(px.port),
                              "--data", os.path.realpath(px.data)], capture_output=True, text=True, timeout=60)
        tp.send(px.port, payload(HIST13 + [{"role": "assistant", "content": "a"}, {"role": "user", "content": "e2"}],
                                 system=frame))
        h_after_200 = tp.health(px.port)
        rcu, ou = queue(tree, px.data, "unpin", "--grep", "PINSIX")
        tp.send(px.port, payload(HIST13 + [{"role": "assistant", "content": "a"}, {"role": "user", "content": "e3"}],
                                 system=frame))
        h_unpinned = tp.health(px.port)
        out = {"status": st_, "status_json": status_json, "alarm": h.get("alarm"), "canary": (can.returncode, can.stdout + can.stderr),
               "rows": [a["note"] for a in alarm_rows(px.data)], "after_200": h_after_200.get("alarm"),
               "unpinned": h_unpinned.get("alarm"), "pinned_est": h["tags"].get("pinned_est")}
        px.stop()
        return out

    def starved(r):
        return (r["status_json"].get("ok") is False and r["status_json"].get("alarm") == "pin_starvation"
                and (r["alarm"] or {}).get("kind") == "pin-starvation"
                and any(n.startswith("pin_starvation") for n in r["rows"]) and r["canary"][0] == 0
                and "ferry-canary: TAGS pin-starvation:" in r["canary"][1])

    r13 = t13_run("t13", REPO, BIG_FRAME)
    check(f"T13 setup: the 6,000-est pin is applied ({est(PIN6)} est, under the 20,000 default cap)",
          r13["status"][0] == 0 and r13["pinned_est"] == est(PIN6), (r13["status"], r13["pinned_est"]))
    check("T13: status.json ok:false with alarm pin_starvation (pinned + frame >= target - margin)",
          r13["status_json"].get("ok") is False and r13["status_json"].get("alarm") == "pin_starvation",
          r13["status_json"])
    check("T13: /health.alarm kind pin-starvation carrying pinned_est, floor_est, target, margin",
          (r13["alarm"] or {}).get("kind") == "pin-starvation" and r13["alarm"].get("floor_est") == 45000
          and r13["alarm"].get("target") == 50000 and r13["alarm"].get("pinned_est") == est(PIN6), r13["alarm"])
    check("T13: an alarm row `pin_starvation` in metrics.csv", any(n.startswith("pin_starvation") for n in r13["rows"]),
          r13["rows"])
    check("T13: tools/ferry-canary exits 0 (never FAIL) and prints `ferry-canary: TAGS pin-starvation: <numbers> -- see RUNBOOK §6`",
          r13["canary"][0] == 0 and "ferry-canary: TAGS pin-starvation: pinned ~" in r13["canary"][1]
          and "see RUNBOOK §6" in r13["canary"][1] and "FAIL" not in r13["canary"][1], r13["canary"])
    check("T13 SAFETY: bin/ferry-restart's bring-up predicate (rc 0 or 4) reads the starved proxy as UP",
          "[ $rc -eq 0 ] || [ $rc -eq 4 ]" in (REPO / "bin" / "ferry-restart").read_text(encoding="utf-8")
          and (r13["canary"][0] == 0 or r13["canary"][0] == 4), r13["canary"])
    check("T13: the alarm survives the next 200 (the pins are still there)",
          (r13["after_200"] or {}).get("kind") == "pin-starvation", r13["after_200"])
    check("T13: unpin -> the next request clears it", r13["unpinned"] is None, r13["unpinned"])

    # CONTROL from history (must FAIL the SAFETY claim): the canary of the parent of the commit that
    # `git log -S 'def warn(' -- tools/ferry-canary` names exits 1 on the same starved proxy -> the
    # restart predicate reads DOWN.
    htree, hsha, hintro = tp.history_tree(root, "hist-pre-warn", "def warn(", "tools/ferry-canary",
                                          dirs=("tools", "hooks"))
    check(f"T13 SAFETY control setup: pre-fix canary from history = {hsha[:7]} (parent of {hintro[:7] or '?'}); no warn()",
          htree is not None and "def warn(" not in (htree / "tools" / "ferry-canary").read_text(encoding="utf-8"), (hsha, hintro))
    if htree is not None:
        pxo = tp.start_proxy(root, "t13-old", BLOCK13, UP, PROCS, trigger=80000, target=50000)
        queue(REPO, pxo.data, "pin", "--grep", "PINSIX")
        tp.send(pxo.port, payload(HIST13, system=BIG_FRAME))
        oc = subprocess.run([sys.executable, str(htree / "tools" / "ferry-canary"), "--port", str(pxo.port),
                             "--data", os.path.realpath(pxo.data)], capture_output=True, text=True, timeout=60)
        ncur = subprocess.run([sys.executable, str(REPO / "tools" / "ferry-canary"), "--port", str(pxo.port),
                               "--data", os.path.realpath(pxo.data)], capture_output=True, text=True, timeout=60)
        check("CONTROL (must FAIL T13 SAFETY): on the same starved proxy the old canary exits 1 (restart predicate reads "
              "DOWN) and the fixed canary exits 0 (UP)",
              (tp.health(pxo.port).get("alarm") or {}).get("kind") == "pin-starvation"
              and oc.returncode == 1 and not (oc.returncode in (0, 4)) and ncur.returncode == 0,
              (oc.returncode, oc.stderr[-200:], ncur.returncode))
        pxo.stop()

    r13c = t13_run("t13-below", REPO, SMALL_FRAME)
    check("CONTROL (below the line): a 250-est frame + the same pin raises nothing; canary exits 0, no TAGS line",
          not starved(r13c) and r13c["alarm"] is None and r13c["status_json"].get("ok") is not False
          and r13c["canary"][0] == 0 and "TAGS" not in r13c["canary"][1], (r13c["alarm"], r13c["canary"], r13c["status_json"]))
    tree_ns, prob = tp.plant_tree(root, "plant-nostarve", {"proxy/ferry_tags.py": [(
        "            if pinned + floor >= line:", "            if False:  # PLANTED: no starvation check")]})
    r13p = t13_run("t13-plant", tree_ns, BIG_FRAME)
    check("CONTROL (must FAIL the claim): the starvation comparison removed (planted) raises nothing",
          not prob and not starved(r13p) and r13p["alarm"] is None, (prob, r13p["alarm"], r13p["canary"]))

    # =========================================================================================
    print("T13 under the kill switch: the starvation alarm is SUSPENDED, restored when the switch lifts (review S1)")
    # =========================================================================================
    def canary_of(px):
        c = subprocess.run([sys.executable, str(REPO / "tools" / "ferry-canary"), "--port", str(px.port),
                            "--data", os.path.realpath(px.data)], capture_output=True, text=True, timeout=60)
        return c.returncode, (c.stdout + c.stderr).strip()

    def ks_run(name, tree):
        ks = root / name / "fleet" / "tags-kill-switch"
        ks.parent.mkdir(parents=True)
        px = tp.start_proxy(root, name, dict(BLOCK13, kill_switch=str(ks)), UP, PROCS, tree=tree,
                            trigger=80000, target=50000)
        h = list(HIST13)

        def turn(tag):
            h.extend([{"role": "assistant", "content": "a"}, {"role": "user", "content": tag}])
            tp.send(px.port, payload(h, system=BIG_FRAME))
            return (tp.health(px.port).get("alarm") or {}).get("kind")
        queue(tree, px.data, "pin", "--grep", "PINSIX")
        tp.send(px.port, payload(h, system=BIG_FRAME))
        out = {"before": ((tp.health(px.port).get("alarm") or {}).get("kind"), canary_of(px)[0])}
        ks.write_text("on\n", encoding="utf-8")
        k1 = turn("ks1")
        k2 = turn("ks2")                                   # a second 200 under the switch
        al = tp.health(px.port).get("alarm") or {}
        out["on"] = (k1, k2, canary_of(px), al.get("suspended"), al.get("pinned_est"))
        ks.unlink()
        out["off"] = (turn("ks3"), canary_of(px)[0])
        px.stop()
        return out

    rks = ks_run("t13-ks", REPO)
    check("S1 setup: pin + a 45,000-est frame -> pin-starvation (canary exits 0 with a TAGS line)", rks["before"] == ("pin-starvation", 0),
          rks["before"])
    check("S1: kill switch on -> the alarm is re-labelled pin-starvation-suspended (\"suspended: kill switch\", "
          "the numbers kept) and survives a second 200",
          rks["on"][0] == rks["on"][1] == "pin-starvation-suspended" and rks["on"][3] == "kill switch"
          and rks["on"][4] == est(PIN6), rks["on"])
    check("S1: ... and tools/ferry-canary exits 0 under the switch with NO TAGS pin-starvation line (the remedy cannot run)",
          rks["on"][2][0] == 0 and "TAGS pin-starvation" not in rks["on"][2][1], rks["on"][2])
    check("S1: switch lifted, the pins still there -> pin-starvation restored at the next request (canary exit 0)",
          rks["off"] == ("pin-starvation", 0), rks["off"])
    tree_ks, prob = tp.plant_tree(root, "plant-ks", {"proxy/server.py": [(
        "                _tagger.suspend_alarms(_tdec)\n", "                pass  # PLANTED: no suspension\n")]})
    rksp = ks_run("t13-ks-plant", tree_ks)
    check("CONTROL (must FAIL S1): without the suspension the alarm stays pin-starvation and the canary prints the "
          "TAGS pin-starvation line under the switch", not prob and rksp["on"][0] == "pin-starvation"
          and "TAGS pin-starvation" in rksp["on"][2][1],
          (prob, rksp["on"]))

    # =========================================================================================
    print("S5 three claims with no test until now (review S5): starvation at the curation plan, "
          "pinned beats discard, the alarm clearing with pins still present")
    # =========================================================================================
    # (a) THE CURATION PLAN checks starvation too, not only the consume step. A subagent's
    # request never consumes the spool (so the consume-step check never runs for it) but its
    # curation does plan: the plan's check is the only one that can see it.
    S5_FLAG = {"over": False}
    rec_s5 = tp.Recorder(tokens_for_body=lambda msgs: 90000 if S5_FLAG["over"] else 1000)

    def s5a_run(name, tree):
        S5_FLAG["over"] = False
        px = tp.start_proxy(root, name, BLOCK13, rec_s5.port, PROCS, tree=tree, trigger=80000, target=50000,
                            extra_env={"ROLLING_CONTEXT_MIN_INTERVAL": "0"})
        queue(tree, px.data, "pin", "--grep", "PINSIX")
        tp.send(px.port, payload(HIST13, system=SMALL_FRAME))          # applied; 250-est frame: not starved
        before = tp.health(px.port).get("alarm")
        S5_FLAG["over"] = True                                           # a subagent's request over trigger
        tp.send(px.port, payload(HIST13 + [{"role": "assistant", "content": "a"}, {"role": "user", "content": "sub"}],
                                 system=BIG_FRAME), extra_headers={"x-claude-code-agent-id": "agent-s5"})
        S5_FLAG["over"] = False
        curated = tp.wait_until(lambda: any(r["event"] in ("plan", "archive_write") for r in tp.rows_of(px.data)),
                                timeout=30)
        al = tp.health(px.port).get("alarm") or {}
        px.stop()
        return {"before": before, "curated": curated, "kind": al.get("kind"), "where": al.get("where")}

    r5a = s5a_run("s5a", REPO)
    check("S5a setup: pinned under a 250-est frame, no alarm; then a subagent request over trigger planned a curation",
          r5a["before"] is None and r5a["curated"], r5a)
    check("S5a: the curation plan raised pin-starvation itself (where=curation plan)",
          r5a["kind"] == "pin-starvation" and r5a["where"] == "curation plan", r5a)
    tree_5a, prob = tp.plant_tree(root, "plant-s5a", {"proxy/server.py": [(
        '                        _tagger.check_starvation(payload, "curation plan", _tdec)\n',
        '                        pass  # PLANTED: no starvation check at the curation plan\n')]})
    r5ap = s5a_run("s5a-plant", tree_5a)
    check("CONTROL (must FAIL S5a): with the plan's check planted out nothing is raised",
          not prob and r5ap["curated"] and r5ap["kind"] is None, (prob, r5ap))

    # (b) PINNED BEATS DISCARD: a pinned doorbell ring is never removed, though it is an older
    # instance of the kind (two older rings; only the unpinned one leaves the wire).
    import _tags_fixtures as fx                                          # noqa: E402
    RING_A, RING_B, RING_C = (fx.ring_group(n) for n in ("1797000000000101", "1797000000000102",
                                                         "1797000000000103"))
    HIST5B = fx.slab(2, "s5b") + RING_A + fx.slab(1, "s5b", 2) + RING_B + fx.slab(1, "s5b", 3) + RING_C \
        + fx.event("what next?")

    def s5b_run(name, tree):
        px = tp.start_proxy(root, name, {"enabled": True, "kill_switch": KS}, UP, PROCS, tree=tree)
        tp.send(px.port, fx.payload(HIST5B), session="sess-s5b")
        rc, oid = queue(tree, px.data, "pin", "--grep", "1797000000000101")
        h = HIST5B + [fx.assistant("ok"), fx.user("and now?")]
        tp.send(px.port, fx.payload(h), session="sess-s5b")
        st_ = cli(tree, px.data, "status", oid)
        wire = rec.last["messages"]
        px.stop()
        return {"status": st_[0], "a_on": RING_A[0] in wire, "b_on": RING_B[0] in wire, "c_on": RING_C[0] in wire,
                "n": (len(h), len(wire))}

    r5b = s5b_run("s5b", REPO)
    check("S5b: the oldest ring, PINNED, stays on the wire; the middle (unpinned) ring is removed; the most "
          "recent stays", r5b["status"] == 0 and r5b["a_on"] and not r5b["b_on"] and r5b["c_on"], r5b)
    tree_5b, prob = tp.plant_tree(root, "plant-s5b", {"proxy/ferry_tags.py": [(
        "        if pinned_keys:\n            removed = [m", "        if False:  # PLANTED\n            removed = [m")]})
    r5bp = s5b_run("s5b-plant", tree_5b)
    check("CONTROL (must FAIL S5b): with pinned-beats-discard planted out the pinned ring is removed",
          not prob and r5bp["status"] == 0 and not r5bp["a_on"], (prob, r5bp))

    # (c) THE ALARM CLEARS when the condition stops holding although the pins are still there
    # (the frame shrank): not only on unpin.
    def s5c_run(name, tree):
        px = tp.start_proxy(root, name, BLOCK13, UP, PROCS, tree=tree, trigger=80000, target=50000)
        queue(tree, px.data, "pin", "--grep", "PINSIX")
        tp.send(px.port, payload(HIST13, system=BIG_FRAME))
        starved_ = (tp.health(px.port).get("alarm") or {}).get("kind")
        tp.send(px.port, payload(HIST13 + [{"role": "assistant", "content": "a"}, {"role": "user", "content": "e2"}],
                                 system=SMALL_FRAME))
        h = tp.health(px.port)
        px.stop()
        return {"starved": starved_, "after": h.get("alarm"), "pinned_est": h["tags"].get("pinned_est")}

    r5c = s5c_run("s5c", REPO)
    check("S5c: starved under a 45,000-est frame; the frame drops to 250 est with the pin STILL there -> cleared",
          r5c["starved"] == "pin-starvation" and r5c["after"] is None and r5c["pinned_est"] == est(PIN6), r5c)
    tree_5c, prob = tp.plant_tree(root, "plant-s5c", {"proxy/ferry_tags.py": [(
        "            self._end_alarm(STARVATION_KIND)\n            self._end_alarm(STARVATION_SUSPENDED)\n            return False\n        except",
        "            return False  # PLANTED: never cleared while pins exist\n        except")]})
    r5cp = s5c_run("s5c-plant", tree_5c)
    check("CONTROL (must FAIL S5c): with the clear planted out the alarm stays though the condition is gone",
          not prob and (r5cp["after"] or {}).get("kind") == "pin-starvation", (prob, r5cp))

    # =========================================================================================
    print("T14 a pinned tool-bearing group survives curation: re-inserted verbatim after the ack")
    # =========================================================================================
    TRIG, TARG = 10000, 6000
    FLAG = {"over": False}

    def toks(msgs):
        if not FLAG["over"]:
            return 1000
        return max(TRIG + 500, len(json.dumps(msgs)) // 4)

    rec14 = tp.Recorder(tokens_for_body=toks)
    PINNED = tool_group("PINNEDNONCE", 400, "toolu_pinned")
    NEIGH = [{"role": "user", "content": "NEIGHBOURNONCE an unpinned turn " + "n" * 300},
             {"role": "assistant", "content": [{"type": "text", "text": "neighbour reply"}]}]
    START = [{"role": "user", "content": "start the long task"}]
    H1 = plain(2, "a") + PINNED + NEIGH + plain(16, "b") + START + run_pairs(40, "r1")
    BLOCK14 = {"enabled": True, "kill_switch": KS, "capacity_margin_tokens": 1000}
    # No minimum interval between cycles (four curations in a few seconds) and no index
    # compaction (so "one slug line per archived record" is countable).
    ENV14 = {"ROLLING_CONTEXT_MIN_INTERVAL": "0", "ROLLING_CONTEXT_MAX_CYCLES": "50",
             "FERRY_INDEX_DETAIL_LINES": "5000"}

    def summary_of(msgs):
        c = msgs[0].get("content") if msgs else None
        return c if isinstance(c, str) and "→ archive_" in c else ""

    def slugs(s):
        return [ln for ln in s.splitlines() if "→ archive_" in ln]

    def archive_lines(data):
        n, hits = 0, 0
        for f in sorted((Path(data) / "archive").glob("archive_*.jsonl")):
            for ln in f.read_text(encoding="utf-8").splitlines():
                n += 1
                hits += "PINNEDNONCE please read" in ln
        return n, hits

    def t14_run(name, tree):
        px = tp.start_proxy(root, name, BLOCK14, rec14.port, PROCS, tree=tree, trigger=TRIG, target=TARG,
                            extra_env=ENV14)
        cycles = []
        hist = list(H1)
        rc, oid = queue(tree, px.data, "pin", "--grep", "PINNEDNONCE")
        tails = [
            # cycle 1 lands on a plain ack; the run continues (no plain user turn yet)
            (None, run_pairs(1, "x1")),
            # cycle 2: the run grows, curation must CARRY a tool_use in the ack; then the run closes
            (run_pairs(20, "r2"), [{"role": "assistant", "content": [{"type": "text", "text": "done"}]},
                                   {"role": "user", "content": "next task"}]),
            # cycles 3 and 4: plain turns, clean cuts
            ([{"role": "assistant", "content": [{"type": "text", "text": "ok"}]}] + plain(24, "c3")
             + [{"role": "user", "content": "event c3"}],
             [{"role": "assistant", "content": [{"type": "text", "text": "r"}]}, {"role": "user", "content": "e c3"}]),
            ([{"role": "assistant", "content": [{"type": "text", "text": "ok"}]}] + plain(24, "c4")
             + [{"role": "user", "content": "event c4"}],
             [{"role": "assistant", "content": [{"type": "text", "text": "r"}]}, {"role": "user", "content": "e c4"}]),
        ]
        for c, (grow, land) in enumerate(tails, start=1):
            if grow:
                hist += grow
            FLAG["over"] = True
            tp.send(px.port, payload(hist), session="sess-t14")
            ok = tp.wait_until(lambda: len([r for r in tp.rows_of(px.data) if r["event"] == "archive_write"]) >= c,
                               timeout=60)
            FLAG["over"] = False
            hist += land
            tp.send(px.port, payload(hist), session="sess-t14")
            wire = rec14.last["messages"]
            cycles.append({"curated": ok, "wire": wire, "raw_n": len(hist), "last": hist[-1],
                           "archive": archive_lines(px.data)})
        st_ = cli(tree, px.data, "status", oid)
        side = json.loads((px.data / "tags.json").read_text(encoding="utf-8"))
        alarms = [a["note"] for a in alarm_rows(px.data)]
        rows = [r["note"] for r in tag_rows(px.data)]
        out = {"cycles": cycles, "status": st_, "side": side, "alarms": alarms, "rows": rows, "data": px.data}
        px.stop()
        return out

    def find_run(wire, group):
        for i in range(len(wire) - len(group) + 1):
            if wire[i:i + len(group)] == group:
                return i
        return None

    def legal_first(wire):
        """First index > 1 where compressor's legal() holds."""
        def has(m, t):
            c = m.get("content")
            return isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == t for b in c)
        for i in range(2, len(wire)):
            if wire[i].get("role") == "user" and not has(wire[i], "tool_result") and not has(wire[i - 1], "tool_use"):
                return i
        return None

    def ack_carries(wire):
        c = wire[1].get("content") if len(wire) > 1 else None
        return isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_use" for b in c)

    r14 = t14_run("t14", REPO)
    cy = r14["cycles"]
    check("T14 setup: four curations ran (an archive_write row each) and the pin was applied (status 0)",
          all(c["curated"] for c in cy) and r14["status"][0] == 0, ([c["curated"] for c in cy], r14["status"]))
    check("T14 setup: curation 2's ack CARRIES a tool_use (the orphan-repair cut); 1, 3, 4 are plain acks",
          [ack_carries(c["wire"]) for c in cy] == [False, True, False, False], [ack_carries(c["wire"]) for c in cy])
    for n, c in enumerate(cy, start=1):
        w = c["wire"]
        at = find_run(w, PINNED)
        tail_legal = legal_first([m for m in w if m not in PINNED])
        check(f"T14 cycle {n}: the pinned group is on the wire VERBATIM (4 pages, json-equal) at the first legal "
              f"index after the ack ({'past the group closing the carried tool_use' if n == 2 else 'right after the ack'})",
              at is not None and at == tail_legal and at >= 2, (at, tail_legal, len(w)))
        check(f"T14 cycle {n}: _validate_tool_pairs drops 0 from the shipped body, every tool_result answers the "
              f"message right before it, roles alternate, the final turn is the client's",
              validate_drops(w) == 0 and adjacent_ok(w) and alternating(w) and w[-1] == c["last"],
              (validate_drops(w), adjacent_ok(w), alternating(w)))
        s = summary_of(w)
        neigh_in = [i for i, m in enumerate(w) if "NEIGHBOURNONCE" in json.dumps(m)]
        check(f"T14 cycle {n}: the unpinned neighbour is absent from the wire but for its slug line (a pointer)",
              neigh_in == [0] and any("NEIGHBOURNONCE" in ln and "→ archive_" in ln for ln in slugs(s)),
              (neigh_in, [ln for ln in slugs(s) if "NEIGHBOUR" in ln]))
    check("T14 cycle 2: the pinned group sits just before the client's final turn (no legal index earlier: "
          "the carried tool_use's run had to close first)",
          find_run(cy[1]["wire"], PINNED) == len(cy[1]["wire"]) - 1 - len(PINNED), find_run(cy[1]["wire"], PINNED))
    pk = r14["side"]["pins"]
    gid = next(iter(pk)) if pk else None
    ptrs = [r14["side"]["bindings"][k].get("pointer") for k in (pk[gid]["keys"] if gid else [])]
    fetched = []
    for p in ptrs:
        r = subprocess.run([sys.executable, str(REPO / "bin" / "ferry-fetch"), "--json", str(p)],
                           capture_output=True, text=True, env=dict(os.environ, FERRY_DATA=str(r14["data"])))
        try:
            fetched.append(json.loads(r.stdout)[0])
        except Exception:
            fetched.append(None)
    check("T14: bindings[key].pointer for each pinned page resolves via bin/ferry-fetch to the SAME content",
          len(ptrs) == 4 and all(ptrs)
          and [{"role": f["role"], "content": f["content"]} for f in fetched if f] == PINNED, (ptrs, fetched[:1]))
    lines_hits = [c["archive"] for c in cy]
    check("T14: the pinned pages are archived ONCE across four curations (its user page: 1 archive record)",
          all(h == 1 for (_n, h) in lines_hits), lines_hits)
    sl = [slugs(summary_of(c["wire"])) for c in cy]
    check("T14: the prefix carries exactly one slug line per archived record at every cycle (no pin lines added)",
          [len(x) for x in sl] == [n for (n, _h) in lines_hits], ([len(x) for x in sl], lines_hits))
    new_lines = [ln for ln in sl[3] if ln not in sl[1]]
    s2, s4 = summary_of(cy[1]["wire"]), summary_of(cy[3]["wire"])
    check("T14: len(prefix) at cycle 4 <= cycle 2 + the new index lines (the prefix does not grow from the pin)",
          len(s4) <= len(s2) + sum(len(x) + 1 for x in new_lines), (len(s2), len(s4), len(new_lines)))
    check("T14: one `pin-reinsert` tag row per curated prefix (four), landed=after-ack",
          len([x for x in r14["rows"] if x.startswith("op=pin-reinsert") and "landed=after-ack" in x]) == 4,
          [x for x in r14["rows"] if "pin-reinsert" in x])
    check("T14: no overlay was refused on the branch", not any("overlay refused" in a for a in r14["alarms"]),
          r14["alarms"])

    tree_ack, prob = tp.plant_tree(root, "plant-afterack", {"proxy/ferry_tags.py": [(
        "        at = next((i for i in range(max(k0, 1), len(base)) if self._legal_at(base, i)), None)",
        "        at = k0  # PLANTED: insert directly after the ack")]})
    rec14.got.clear()
    r14p = t14_run("t14-plant", tree_ack)
    w2 = r14p["cycles"][1]["wire"]
    check("CONTROL (must FAIL the claim): inserting directly after a carrying ack orphans its tool_result -- "
          "the re-insertion is refused (alarm) and the pinned group is ABSENT at cycle 2",
          not prob and find_run(w2, PINNED) is None
          and any("pin re-insertion: orphaned tool_result" in a for a in r14p["alarms"]),
          (prob, find_run(w2, PINNED), r14p["alarms"]))

    # =========================================================================================
    print("M1 the curation plan counts the pins (trigger 80,000, target 60,000, a ~19,200-est pin)")
    # =========================================================================================
    # Review M1 (2026-12-17): curation was handed the pinned group as evictable and nothing
    # put its size into planned_landing, so the first curation after a pin near the cap
    # landed the pin's size above plan (79,376 on a 75,000 ceiling) and the plan row lied.
    M1_TRIG, M1_TARG = 80000, 60000
    M1_SYS = "You are a mind. " * 200
    M1_FLAG = {"over": False}

    def m1_toks(msgs):
        n = (len(json.dumps(msgs)) + len(M1_SYS)) // 4
        return max(M1_TRIG + 500, n) if M1_FLAG["over"] else n

    rec_m1 = tp.Recorder(tokens_for_body=m1_toks)
    M1_PIN = [{"role": "user", "content": "PINM1NONCE identity guide " + "p" * (int(M1_TRIG * 0.24 * 4) - 200)},
              {"role": "assistant", "content": [{"type": "text", "text": "noted"}]}]

    def m1_pair(n):
        return [{"role": "user", "content": f"m1turn{n} " + "lorem ipsum " * 330},
                {"role": "assistant", "content": [{"type": "text", "text": f"ok {n}"}]}]

    def m1_run(name, tree):
        px = tp.start_proxy(root, name, {"enabled": True, "kill_switch": KS, "capacity_margin_tokens": 1000},
                            rec_m1.port, PROCS, tree=tree, trigger=M1_TRIG, target=M1_TARG,
                            extra_env={"ROLLING_CONTEXT_MIN_INTERVAL": "0", "ROLLING_CONTEXT_MAX_CYCLES": "50"})
        k = [0]

        def pair():
            k[0] += 1
            return m1_pair(k[0])
        hist = pair() + M1_PIN
        for _ in range(4):
            hist += pair()
        pl = lambda h: payload(h, system=M1_SYS)  # noqa: E731
        tp.send(px.port, pl(hist + [{"role": "user", "content": "go"}]), session="sess-m1")
        rc, oid = queue(tree, px.data, "pin", "--grep", "PINM1NONCE")
        hist += [{"role": "user", "content": "go"}, {"role": "assistant", "content": [{"type": "text", "text": "p"}]}]
        tp.send(px.port, pl(hist + [{"role": "user", "content": "go2"}]), session="sess-m1")
        st_ = cli(tree, px.data, "status", oid)
        while True:                                          # grow until the shipped body crosses the trigger
            hist += pair()
            tp.send(px.port, pl(hist + [{"role": "user", "content": "e1"}]), session="sess-m1")
            if m1_toks(rec_m1.last["messages"]) > M1_TRIG or k[0] > 200:
                break
        hist += [{"role": "user", "content": "e1"}]
        cur = tp.wait_until(lambda: any(r["event"] == "archive_write" for r in tp.rows_of(px.data)), timeout=60)
        hist += [{"role": "assistant", "content": [{"type": "text", "text": "r"}]}, {"role": "user", "content": "after"}]
        tp.send(px.port, pl(hist), session="sess-m1")
        wire = rec_m1.last["messages"]
        plans = [r["note"] for r in tp.rows_of(px.data) if r["event"] == "plan"]
        px.stop()
        planned = None
        if plans:
            try:
                planned = int(plans[-1].split("planned_landing=")[1].split(";")[0])
            except (IndexError, ValueError):
                planned = None
        return {"status": st_, "curated": cur, "landing": m1_toks(wire), "planned": planned, "plans": plans,
                "pin_on_wire": any(m.get("content") == M1_PIN[0]["content"] for m in wire)}

    def m1_claim(r):
        return (r["landing"] <= int(M1_TARG * 1.25) and r["planned"] is not None
                and abs(r["planned"] - r["landing"]) <= 0.10 * r["landing"])

    rm1 = m1_run("m1", REPO)
    check(f"M1 setup: the ~{est(M1_PIN)}-est pin applied (status 0), one curation ran, the pin rides the wire after it",
          rm1["status"][0] == 0 and rm1["curated"] and rm1["pin_on_wire"], (rm1["status"], rm1["curated"]))
    check(f"M1: the first curation after the pin lands at or below target x 1.25 ({int(M1_TARG * 1.25)}): "
          f"landed {rm1['landing']}", rm1["landing"] <= int(M1_TARG * 1.25), rm1["landing"])
    check("M1: the plan row tells the truth: planned_landing within 10% of the measured landing, pinned_est named",
          m1_claim(rm1) and "pinned_est=" in rm1["plans"][-1], (rm1["planned"], rm1["landing"], rm1["plans"]))
    tree_m1, prob = tp.plant_tree(root, "plant-m1", {"proxy/server.py": [(
        "                        _pinned_arg = _tagger.curation_pins(_tdec, current_messages,",
        "                        _pinned_arg = None and _tagger.curation_pins(_tdec, current_messages,  # PLANTED")]})
    rm1p = m1_run("m1-plant", tree_m1)
    check("CONTROL (must FAIL M1): the pins not passed to the plan -> the landing overshoots the ceiling "
          "by the pin's size and the plan row lies",
          not prob and rm1p["curated"] and not m1_claim(rm1p) and rm1p["landing"] > int(M1_TARG * 1.25),
          (prob, rm1p["planned"], rm1p["landing"]))
finally:
    teardown()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
