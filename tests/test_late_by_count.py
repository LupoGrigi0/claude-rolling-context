#!/usr/bin/env python3
"""What arrived during a curation, by the provider's own counts (server.py, _note_count and _late).

A landing is judged without the messages that arrived after its curation started. Estimated from characters,
thinking weighed nothing: near the ceiling most good landings of a mind that thinks got a strike (2026-12-27). Now
the provider's counts say it, and the estimate is for what they do not cover.

  RULE   in process: counts are used only when everything else stood still; every other case falls back to the
         estimate, and the row says why; a count can never take off more than the estimate would when something is off
  WORLD  the real handler (_landing_sim.py) on fixed seeds, 40k, 200k and 1M windows, tool loops, thinking and images of
         uneven size. Near the ceiling: a landing is judged too large by the one turn that is estimated at the most,
         and none passes as good that is over it (but by a hair). Far over it: locked out after three, as ever. Healthy: never. Also with a provider that drops the
         thinking of finished turns, where a naive difference of two counts would hide a thrash
  Control: the tree before, from history; and, for the last, the rule about finished turns planted out

Run: python3 tests/test_late_by_count.py      (stdlib only)
"""
import importlib.util
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import _tags_proxy as tp  # noqa: E402
from _tags_s3 import Checker  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-late-count-")).resolve()
os.environ.update(ROLLING_CONTEXT_HOME=str(root / "rch"), ROLLING_CONTEXT_LOG=str(root / "debug.log"), FERRY_DATA=str(root / "unit-data"))
RUNS = []
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))    # interrupted: the `finally` below stops the worlds


def rule():
    print("RULE")
    spec = importlib.util.spec_from_file_location("srv_counts", REPO / "proxy" / "server.py")
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    log = logging.getLogger("counts")
    log.addHandler(logging.NullHandler())
    log.propagate = False
    srv.TRIGGER_TOKENS, srv.TARGET_TOKENS = 100000, 75000
    ME, OLD, TOOLS = ("s", ""), {"prefix": "old"}, [{"name": "Bash", "description": "d" * 400}]

    def user(k, n=3500):
        return {"role": "user", "content": f"u{k} " + "x" * n}

    def tool(k, n=3500):
        return {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{k}", "content": f"r{k} " + "x" * n}]}

    def reply(k, thinks=False):
        return {"role": "assistant", "content": ([{"type": "thinking", "thinking": "", "signature": "s"}] if thinks else [])
                + [{"type": "text", "text": f"a{k}"}, {"type": "tool_use", "id": f"t{k + 1}", "name": "Bash", "input": {}}]}

    base = [m for k in range(0, 60, 2) for m in (user(k), reply(k))] + [user(60)]
    new = {"prefix": "new"}
    head = [{"role": "user", "content": "[index] " + "i" * 4000}, {"role": "assistant", "content": "k"}]
    hashes = lambda ms: [json.dumps(m, sort_keys=True) for m in ms]  # noqa: E731

    def count(total, wire, model="m", tools=TOOLS, system="S" * 4000, placed=0):
        return srv._count_of(total, model, {"system": system, "tools": tools, "messages": wire}, wire, placed)

    def run(between, landing, start=100000, total=95000, wire=None, at_start=True, at_landing=True, **kw):
        """`between`: [(messages after the base, the provider's count, what is different)]. -> (late, where it is from)."""
        srv._conversations.clear()
        srv._watch_landing(new, hashes(base), ME, count(start, base) if at_start else None)
        for more, n, other in between:
            ms = other.pop("messages", base) + more
            srv._note_count(ME, count(n, other.pop("wire", ms), **other) if n else None, ms, hashes(ms), OLD)
        ms = base + landing
        out = head + ms[41:] if wire is None else wire(ms)
        marks = srv._note_injected(total, new, srv._landing_over(ME), ms, hashes(ms), ME, {"system": "S" * 4000, "tools": TOOLS, "messages": out},
                                   True, None, log, None, plan_wire=out, count=count(total, out, **kw) if at_landing else None)
        got = dict(x.split("=", 1) for x in marks)
        return int(got["late"]), got["late_from"]

    a, b = [reply(60, True), tool(61)], [reply(61, True), tool(62)]
    est = run([], a + b)[0]
    late, how = run([(a, 104000, {}), (a + b, 109000, {})], a + b)
    check(f"counted: 9,000 tokens arrived, thinking included (characters say {est:,})", (late, how) == (9000, "count") and est < 3500, (late, how, est))
    late, how = run([(a, 104000, {})], a + b)
    check("only what came after the last count is estimated", how == "count" and 4000 + est // 3 < late < 4000 + est, (late, how, est))
    late, how = run([(a, 104000, {}), (a + b, None, {})], a + b)
    check("a count that is missing is passed over, the one before it stands", how == "count" and late < 4000 + est, (late, how))
    check("nothing arrived: nothing is taken off", run([], []) == (0, "none"), run([], []))
    for why, kw in (
            ("no-count-between", dict(between=[])),
            ("no-count-at-the-start", dict(between=[(a, 104000, {})], at_start=False)),
            ("no-count-at-the-landing", dict(between=[(a, 104000, {})], at_landing=False)),
            ("model", dict(between=[(a, 104000, {"model": "other"})])),
            ("model", dict(between=[(a, 104000, {})], model="other")),
            ("tools", dict(between=[(a, 104000, {"tools": TOOLS * 2})])),
            ("tools", dict(between=[(a, 104000, {})], tools=TOOLS * 2)),
            ("frame", dict(between=[(a, 104000, {"system": "S" * 9000})])),
            ("frame", dict(between=[(a, 104000, {"placed": 5000})])),
            ("smaller", dict(between=[(a, 99000, {})])),
            ("smaller", dict(between=[(a, 104000, {}), (a + b, 103000, {})])),
            ("wire", dict(between=[(a, 104000, {"wire": base[2:] + a})])),
            ("wire", dict(between=[(a, 104000, {"wire": [user(900)] + base + a})])),
            ("wire", dict(between=[(a, 104000, {})], wire=lambda ms: head + [m for m in ms[41:] if m is not a[1]])),
            ("history", dict(between=[(a, 104000, {"messages": base[:-1] + [user(777)]})])),
            ("history", dict(between=[([], 104000, {"messages": base[:21]})])),
            ("too-large", dict(between=[([reply(60), tool(61)], 140000, {})], landing=[reply(60), tool(61), reply(61), tool(62)]))):
        kw = dict({"landing": a + b}, **kw)
        plain = run([], kw["landing"], **{k: v for k, v in kw.items() if k == "wire"})[0]
        got = run(**kw)
        check(f"falls back, and says so: {why}", got == (plain, f"estimate({why})"), (got, plain))
    late, how = run([(a, 104000, {}), (a + b, 109000, {})], a + b + [reply(62, True), user(63)])
    check("a turn finished since its thinking was counted: that count does not stand (the thinking may be gone)", how == "estimate(no-count-between)", (late, how))
    done = a + [reply(61, True), user(62)]
    late, how = run([(a, 104000, {}), (done, 106000, {}), (done + [reply(62, True), tool(63)], 111000, {})],
                    done + [reply(62, True), tool(63), reply(63), user(64)])
    check("... the last count that began a turn does", how == "count" and 6000 < late < 6000 + 2 * est, (late, how))
    srv._conversations.clear()
    srv._watch_landing(new, hashes(base), ME, count(100000, base))
    check("a watch keeps numbers, no message and no text", "xxx" not in json.dumps(srv._conv(ME)["watch"]["counts"])
          and "wire" not in srv._conv(ME)["watch"]["counts"]["start"])


def world(name, tree):
    (root / name).mkdir()
    p = subprocess.Popen([sys.executable, str(REPO / "tests" / "_landing_sim.py"), str(tree), str(root / name / "work"), "counts"],
                         stdout=open(root / name / "out", "w"), stderr=open(root / name / "err", "w"), cwd=str(root / name))
    RUNS.append(p)
    return name, p


def result(run):
    name, p = run
    p.wait(timeout=800)
    lines = (root / name / "out").read_text(encoding="utf-8").strip().splitlines()
    if p.returncode or not lines:
        check(f"the world `{name}` ran", False, (root / name / "err").read_text(encoding="utf-8")[-900:])
        return None
    return json.loads(lines[-1])


def verdicts(case):
    """-> (good ones, of them struck, over ones, of them passed, the worst that was passed, median and worst of judged - true)."""
    top, pairs = case["ceiling"], case["pairs"]
    under, over = [p for p in pairs if p[0] <= top], [p for p in pairs if p[0] > top]
    passed = [t - top for t, j in over if j <= top]
    return len(under), sum(j > top for _t, j in under), len(over), len(passed), int(max(passed, default=0)), sorted(j - t for t, j in pairs)[len(pairs) // 2], int(max(j - t for t, j in pairs))


try:
    rule()
    before, sha = tp.history_tree_before(root, "before", "def _note_count(", "proxy/server.py")
    check(f"the control tree is the parent of the change, from history ({str(sha)[:10]})", before is not None, sha)
    naive, prob = tp.plant_tree(root, "plant-naive", {"proxy/server.py": [(
        "    if last and _has_thinking(messages[n:last[\"n\"]]) and any(_is_prompt(m) for m in messages[last[\"n\"]:]):\n",
        "    if False:  # PLANTED: a count stands whatever became of its turn\n")]})
    new, old, bare = [result(x) for x in [world("new", REPO), world("old", before), world("naive", naive)]]
    if new and old and bare:
        print("WORLD")
        # `hidden`: the most that one turn can hold of what no character shows. Without tool loops only the last turn is
        # estimated. In a loop it can be all since the last count that began a turn (_late): there the middle one is held to it.
        for key, hidden, text, loops in (("small, thinking", 3000, 1500, 0), ("small, text only", 0, 1500, 0), ("200k, thinking and images", 8000, 4000, 1),
                                         ("200k, thinking that is dropped", 3000, 4000, 1), ("1M, thinking and images", 48000, 24000, 1)):
            good, struck, over, passed, worst, off, most = verdicts(new[key])
            was = verdicts(old[key])
            check(f"{key}, near the ceiling: judged {most:+,} at the most (before {was[6]:+,}), median {off:+,} (before {was[5]:+,}): within one "
                  f"turn's thinking and images; {struck} of {good} good landings struck (before {was[1]} of {was[0]}); {new[key]['by_count']} by count",
                  good >= 5 and (off if loops else most) <= hidden + text / 5 and most <= max(0, was[6]) and struck <= was[1] and new[key]["by_count"] >= 10, verdicts(new[key]))
            check(f"... and {passed} of {over} landings over it pass, the worst by {worst:,} (before {was[3]} of {was[2]}, by {was[4]:,})",
                  over >= 5 and 10 * passed <= over and worst <= text / 5, verdicts(new[key]))
        for key in ("small, thinking", "200k, thinking and images"):
            was = verdicts(old[key])
            check(f"CONTROL (before), {key}: {was[1]} of {was[0]} good landings were struck", 3 * was[1] > was[0], was)
        n, b = verdicts(new["200k, thinking that is dropped"]), verdicts(bare["200k, thinking that is dropped"])
        check(f"CONTROL (planted): without the rule about finished turns {b[3]} of {b[2]} landings over the ceiling pass, the worst by {b[4]:,}",
              not prob and (b[3], b[4]) > (n[3], n[4]), (n, b))
        for key in ("200k, far", "200k, dropped, far", "1M, far"):
            check(f"{key} over the ceiling: locked out after three curations, as before", all(x == 3 for x in new[key] + old[key]), (new[key], old[key]))
        for key in ("200k, healthy", "1M, healthy"):
            check(f"{key}: never", all(x is None for x in new[key]), new[key])
        check("no error in the log", new["errors"] == 0, new["errors"])
finally:
    for p in RUNS:
        if p.poll() is None:
            p.kill()
    if check.failed or not check.passed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed or not check.passed else 0)
