#!/usr/bin/env python3
"""The worst alarm that stands has the slot, and none that stands is hidden (server.py _ALARM_RANKS; docs/ALARMS.md, 2026-12-27).

The slot was the last speaker's. raw-size, said again every 300 s, stood over a lockout. A refused pin took the slot from
`curation-failing`, went with the next good turn, and nothing was shown any more while curation went on failing.

  TABLE   the ranks in docs/ALARMS.md are those of the code
  PAIRS   every kind after every other, in both orders: the worse has the slot, the other is in it (`others`, `also`, `tags_off`), in
          /health's object and in status.json; when either ends, the other has the slot, and nothing is left of the first
  TURN    a good turn ends what is not persistent, wherever it stands, and nothing that was raised during it
  ALL     every kind at once, in 40 random orders: the same order; ended one by one, in 40 random orders: always the worst of the rest
  REAL    the code that raises and ends them, not the slot alone: raw-size over a lockout; a refused pin while curation fails; curation of the
          mind and of a subagent; the raw-size guard of the forced re-curation while a worse one has the slot
  SEEN    ferry-canary prints a line for each that stands; ferry-watchdog finds raw-size below a worse one
  Control: the tree before, from history

Run: python3 tests/test_alarm_ranks.py      (stdlib only)
"""
import json
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))


def world(tree, d, STAND):
    """STAND: which of the alarms about tags that are off plays (one at a time stands): one of rank 5 and one of rank 1.
    In a process of its own: the stories, on one tree. -> one JSON object on the last line."""
    import importlib.util
    os.environ.update(FERRY_DATA=d + "/data", ROLLING_CONTEXT_CURATION="ferry", ROLLING_CONTEXT_HOME=d + "/rch", ROLLING_CONTEXT_LOG=d + "/log",
                      ROLLING_CONTEXT_TRIGGER="30000", ROLLING_CONTEXT_TARGET="16000", ROLLING_CONTEXT_UPSTREAM="https://example.invalid",
                      FERRY_TAGS_JSON=json.dumps({"enabled": True, "kill_switch": d + "/switch", "raw_size_alarm_chars": 1000}))
    os.makedirs(d + "/data")
    sys.path.insert(0, tree + "/proxy")
    spec = importlib.util.spec_from_file_location("srv", tree + "/proxy/server.py")
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    ranked = hasattr(srv, "_ALARM_RANKS")

    def reset():
        srv._alarm = srv._standing = srv._standing_who = srv._tags_fault = None
        srv._convergence.update(locked_out=False, strikes=0)
        srv._conversations.clear()
        for k in srv._carry_why:
            srv._carry_why[k] = []
        for lane in (srv._hysteresis, srv._helpers):
            lane.update(failures=0, failed_at=0.0)

    def shown(a):
        """The kinds that a reader of the slot sees, the one in the slot first."""
        if a is None:
            return []
        below = [name(x) for x in a.get("others") or ()]
        off = [k for k in srv.TAGS_STANDING if a.get("tags_off") == "alarm " + k]
        if ranked and off != [k for k in below if k in srv.TAGS_STANDING]:
            off = ["tags_off IS WRONG"]
        return [name(a)] + below + ([a["also"]] if a.get("also") else []) + [k for k in off if k not in below]

    def name(a):
        return (a.get("kind") or "400") + (":agent" if a.get("agent") or a.get("lane") == "helper" else "")

    def on_disk():
        with open(d + "/data/status.json", encoding="utf-8") as f:
            st = json.load(f)
        return [] if st.get("ok") else shown(st)

    def up(k):
        kind, _, agent = k.partition(":")
        if kind == srv.NOT_LANDING:
            srv._raise_not_landing("s", tokens=1)
        elif kind in srv.TAGS_STANDING:
            srv._tags_fault = ("alarm " + k, {"kind": kind})
            srv._tags_watch()
        else:
            srv._raise_alarm("alarm " + k, **({} if kind == "400" else {"kind": kind}), **(
                {} if kind not in ("thrash", "curation-failing") else {"agent": "a1" if agent else ""} if kind == "thrash" else {"lane": "helper" if agent else "main"}))

    def down(k):
        kind, _, agent = k.partition(":")
        if kind == srv.NOT_LANDING:
            srv._clear_not_landing()
        elif kind in srv.TAGS_STANDING:
            srv._tags_fault = None
            srv._tags_watch()
        elif ranked:
            srv._clear_alarm(next(x for x in srv._alarms(srv._alarm) if x["alarm"] == "alarm " + k))
        elif srv._alarm and srv._alarm["alarm"] == "alarm " + k:
            srv._clear_alarm(srv._alarm)
        srv._tags_watch()

    ONE = ["400", "key-file", "tags-private-undone", "tags-store", "private-discard-starvation", "off-over-trigger", "curation-failing", "thrash", "raw-size",
           "pin-starvation", "curation-failing:agent", "tags-op-undone", "model-leak", "carry", srv.NOT_LANDING, "carry-agent", STAND]
    if ranked:
        rank = {k: srv._alarm_rank({"kind": None if k == "400" else k.partition(":")[0], "lane": "helper" if ":" in k else "main"}) for k in ONE}
    else:
        rank = dict(zip(ONE, (9, 9, 8, 8, 8, 7, 7, 7, 6, 6, 6, 5, 4, 3, 2, 1.5, 5 if STAND == "tags-config" else 1)))
    out = {"rank": rank, "ranks": [[n, [k for k in ks]] for n, ks in getattr(srv, "_ALARM_RANKS", ())], "pairs": 0, "slot": [], "hidden": [], "disk": [], "left": []}
    for a in ONE:
        for b in ONE:
            if a == b:
                continue
            reset()
            up(a), up(b)
            out["pairs"] += 1
            seen = shown(srv._alarm)
            if seen[0] != (b if rank[b] >= rank[a] else a):
                out["slot"].append([a, b, seen])
            if sorted(seen) != sorted([a, b]):
                out["hidden"].append([a, b, seen])
            if on_disk() != seen:
                out["disk"].append([a, b, seen, on_disk()])
            down(a)
            if shown(srv._alarm) != [b] or on_disk() != [b]:
                out["left"].append([a, b, "ends", a, shown(srv._alarm), on_disk()])
            reset()
            up(a), up(b), down(b)
            if shown(srv._alarm) != [a] or on_disk() != [a]:
                out["left"].append([a, b, "ends", b, shown(srv._alarm), on_disk()])
    if ranked:
        # ---- ALL
        R, orders, wrong = random.Random(7), set(), []
        for _ in range(40):
            reset()
            for k in R.sample(ONE, len(ONE)):
                up(k)
            standing = list(ONE)
            seen = shown(srv._alarm)
            orders.add(tuple(rank[k] for k in seen if k != srv.NOT_LANDING))
            if sorted(seen) != sorted(ONE):
                wrong.append(["all", seen])
            for k in R.sample(ONE, len(ONE) - 1):
                down(k)
                standing.remove(k)
                seen = shown(srv._alarm)
                if sorted(seen) != sorted(standing) or rank[seen[0]] != max(rank[x] for x in standing) or on_disk() != seen:
                    wrong.append([k, seen, standing])
        out["all"] = {"orders": sorted(orders), "wrong": wrong[:5]}
        # ---- TURN
        reset()
        for k in ("thrash", "tags-op-undone", "400", "raw-size", "tags-overlay", STAND):
            up(k)
        srv._convergence["locked_out"] = True
        at_entry = srv._alarms(srv._alarm)
        up("tags-store")                                  # during the request
        srv._good_turn(at_entry)
        out["turn"] = shown(srv._alarm)
    # ---- REAL
    reset()
    real = {}
    srv._convergence["locked_out"] = True
    srv._show_lockout(True)
    srv._check_raw_size(5000)
    real["raw-size over a lockout"] = shown(srv._alarm)
    up("400")
    real["guard"] = srv._tagger.recurate_guard(10)
    reset()

    def curate(lane, fail):
        def compress(messages, *a, **kw):
            if fail:
                raise RuntimeError("planted")
            return [{"role": "user", "content": "P"}, {"role": "assistant", "content": "k"}] + messages[4:]
        srv.compressor.compress = compress
        srv._do_background_compression(srv.store.add(lane), [{"role": "user", "content": "x"}] * 8, {})
    curate("main", True), curate("main", True)
    turn = lambda: [srv._clear_alarm(a) for a in ([srv._alarm] if srv._alarm and not ranked else srv._alarms(srv._alarm) if ranked else [])  # noqa: E731
                    if a.get("kind") not in srv._PERSISTENT_ALARMS]
    srv._tagger._say_undone([{"op": "pin", "op_id": "op-1", "outcome": "refused:private"}]) if hasattr(srv._tagger, "_say_undone") else up("tags-op-undone")
    a = shown(srv._alarm)
    if ranked:                                            # in one batch: a page that is not private, and two pins
        srv._tagger._say_undone([{"op": v, "tag": t, "op_id": f"op-{n}", "outcome": "failed:no-match"} for n, (v, t) in enumerate((("pin", None), ("add", "private"), ("pin", None)))])
        srv._tagger.state["private_undone"] = {"op-1": {"why": "failed:no-match"}}      # (that one stands by what is written down)
        srv._tagger._undone_alarm()
        real["a private that failed, beside pins"] = [shown(srv._alarm), srv._alarm.get("ops")]
        srv._tagger._say_undone([{"op": "pin", "op_id": "op-9", "outcome": "refused:private"}])
        real["... and a later pin"] = shown(srv._alarm)
        turn()
        real["... and a good turn"] = shown(srv._alarm)
        srv._tagger.state["private_undone"] = {}
        srv._tagger._undone_alarm()
    turn()
    real["a refused pin while curation fails, and a good turn"] = [a, shown(srv._alarm)]
    curate("helper", True), curate("helper", True)
    a = shown(srv._alarm)
    curate("main", False)
    b = shown(srv._alarm)
    curate("helper", False)
    real["two lanes fail, the mind's own ends first"] = [a, b, shown(srv._alarm)]
    out["real"] = real
    print(json.dumps(out))


if len(sys.argv) > 1 and sys.argv[1] == "--world":
    world(*sys.argv[2:5])
    sys.stdout.flush()
    os._exit(0)

import _tags_proxy as tp  # noqa: E402
from _tags_s3 import Checker  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-alarm-ranks-")).resolve()
RUNS = []
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))    # interrupted: the `finally` below stops the worlds


def run(name, tree, stand="tags-config"):
    (root / name).mkdir()
    p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--world", str(tree), str(root / name), stand], stdout=open(root / name / "out", "w"),
                         stderr=open(root / name / "err", "w"), cwd=str(root / name))
    RUNS.append(p)
    p.wait(timeout=300)
    lines = (root / name / "out").read_text(encoding="utf-8").strip().splitlines()
    if p.returncode or not lines:
        check(f"the world `{name}` ran", False, (root / name / "err").read_text(encoding="utf-8")[-1200:])
        return None
    return json.loads(lines[-1])


def table():
    """docs/ALARMS.md, "Who has the slot": {kind: rank}."""
    text = (REPO / "docs" / "ALARMS.md").read_text(encoding="utf-8")
    text = text[text.index("## Who has the slot"):]
    out = {}
    for ln in text.splitlines():
        m = re.match(r"\| ([0-9.]+) \| (.*?) \|", ln)
        if m:
            own = "".join(x for x in m[2].split(";") if "subagent" not in x and "every other" not in x)
            out.update({k: float(m[1]) for k in re.findall(r"`([a-z][a-z-]+)`", own)})
    return out


class Health(BaseHTTPRequestHandler):
    body = {}

    def log_message(self, *a):
        pass

    def do_GET(self):
        out = json.dumps(self.body if self.path.startswith("/health") else {"data": []}).encode()
        self.send_response(200)
        self.send_header("X-Ferry-Data", str(root / "d"))
        self.send_header("X-Ferry-Canary", self.headers.get("X-Ferry-Canary") or "")
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def seen(before):
    print("SEEN")
    (root / "d").mkdir()
    srv = HTTPServer(("127.0.0.1", 0), Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    others = [{"kind": "curation-failing", "alarm": "curation failing repeatedly (3x)"}, {"kind": "tags-private-undone", "alarm": "tags: a page is NOT private"},
              {"kind": "raw-size", "alarm": "raw-size", "raw_chars": 77, "limit": 5}, {"kind": "pin-starvation", "alarm": "pins", "pinned_est": 1},
              {"kind": "model-leak", "alarm": "model-leak", "model": "claude-x"}, {"kind": "carry", "alarm": "carry: look", "files": ["CLAUDE.md"]}]
    Health.body = {"curation_mode": "ferry", "curation_locked_out": False, "tags": {"state": "on"}, "alarm": {
        "alarm": "upstream 400 TWICE", "others": others, "also": "curation-not-landing", "also_detail": {"session": "s9"}, "tags_off": "x"}}

    def canary(tree):
        r = subprocess.run([sys.executable, str(Path(tree) / "tools" / "ferry-canary"), "--port", str(srv.server_port), "--data", str(root / "d")],
                           capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout + r.stderr
    words = ("upstream 400 TWICE", "curation-failing", "tags-private-undone", "pin-starvation", "model-leak", "carry", "curation-not-landing")
    rc, out = canary(REPO)
    check("ferry-canary: a line for each that stands; exit 0", rc == 0 and all(w in out for w in words)
          and out.index("upstream 400 TWICE") < out.index("curation-failing") < out.index("ferry-canary: OK"), (rc, out))
    rc, out = canary(before)
    check("CONTROL (must FAIL it): the canary before speaks of the slot alone", sum(w in out for w in words) < 3, out)
    # the part of ferry-watchdog that asks for raw-size
    ask = lambda tree: re.search(r"raw=\$\(python3 - .*?<<'PY'\n(.*?)\nPY\n", (Path(tree) / "tools" / "ferry-watchdog").read_text(encoding="utf-8"), re.S)[1]  # noqa: E731
    got = [subprocess.run([sys.executable, "-c", ask(t)], env=dict(os.environ, ROLLING_CONTEXT_PORT=str(srv.server_port)), capture_output=True, text=True).stdout.split()
           for t in (REPO, before)]
    check("ferry-watchdog finds raw-size below a worse one (control: before, not)", got == [["77", "5", "3600"], []], got)
    srv.shutdown()


try:
    before, sha, _i = tp.history_tree(root, "before", "_ALARM_RANKS = ", "proxy/server.py", dirs=tp.TREE_DIRS + ("tools",))
    check(f"the control tree is the parent of the change, from history ({str(sha)[:10]})", before is not None, sha)
    new, old, low = run("new", REPO), run("old", before), run("low", REPO, "tags-kill-switch")
    if new and old and low:
        print("TABLE")
        code = {k: float(n) for n, ks in new["ranks"] for k in ks if k and not k.endswith("-suspended")}
        doc = table()
        check(f"docs/ALARMS.md has the {len(code)} ranks of the code", len(code) > 15 and doc == code, sorted(set(doc.items()) ^ set(code.items())))
        print("PAIRS")
        check(f"{new['pairs']} pairs: the worse has the slot, of two alike the newer", not new["slot"], new["slot"][:4])
        check("... the other is in it, never hidden", not new["hidden"], new["hidden"][:4])
        check("... status.json says the same", not new["disk"], new["disk"][:4])
        check("... when one ends the other has the slot, and nothing is left of the first", not new["left"], new["left"][:4])
        check(f"CONTROL (must FAIL it): before, a worse one lost the slot in {len(old['slot'])} pairs, one was hidden in {len(old['hidden'])}, and one was gone for good when the "
              f"other ended in {len(old['left'])}", len(old["slot"]) > 40 and len(old["hidden"]) > 100 and len(old["left"]) > 80, {k: len(old[k]) for k in ("slot", "hidden", "left")})
        check("the same with `tags-kill-switch`, the lowest, in the place of `tags-config`", not (low["slot"] or low["hidden"] or low["disk"] or low["left"] or low["all"]["wrong"])
              and len(low["all"]["orders"]) == 1, (low["slot"][:3], low["hidden"][:3], low["left"][:3], low["all"]))
        k = new["rank"]
        check("private above not curated; both above trouble that is coming; tags off above the carry, a kill switch below it", k["tags-private-undone"] > k["curation-failing"]
              > k["raw-size"] > k["tags-config"] == k["tags-op-undone"] > k["carry"] > low["rank"]["tags-kill-switch"], (k, low["rank"]))
        print("ALL")
        check("17 kinds at once, raised in 40 orders: one order; ended in 40 orders: always the worst of the rest, all the rest shown", len(new["all"]["orders"]) == 1
              and not new["all"]["wrong"], new["all"])
        print("TURN")
        check("a good turn ends what was not persistent, wherever it stood, and not what was raised during it", new["turn"] == ["tags-store", "thrash", "raw-size", "tags-config"], new["turn"])
        print("REAL")
        n, o = new["real"], old["real"]
        check("raw-size does not cover a lockout", n["raw-size over a lockout"] == ["thrash", "raw-size"] and o["raw-size over a lockout"] == ["raw-size"],
              (n["raw-size over a lockout"], "before:", o["raw-size over a lockout"]))
        k = "a refused pin while curation fails, and a good turn"
        check("curation fails, a pin is refused, a good turn: curation-failing stands (control: before, nothing was shown)",
              n[k] == [["curation-failing", "tags-op-undone"], ["curation-failing"]] and o[k][1] == [], (n[k], "before:", o[k]))
        k = "a private that failed, beside pins"
        check("an `add private` and two pins fail in one batch while curation fails: private has the slot with its own op, the pins stand below; a later pin does not take its place",
              n[k] == [["tags-private-undone", "curation-failing", "tags-op-undone"], "op-1 add private: failed:no-match"] and n["... and a later pin"] == n[k][0], (n[k], n["... and a later pin"]))
        check("... it stands over a good turn, which ends the pins'", n["... and a good turn"] == ["tags-private-undone", "curation-failing"], n["... and a good turn"])
        k = "two lanes fail, the mind's own ends first"
        check("the mind's curation and a subagent's both fail: the mind's first, the other below it and then alone", n[k] == [["curation-failing", "curation-failing:agent"],
              ["curation-failing:agent"], []], n[k])
        check("the guard of the forced re-curation knows of raw-size while a worse one has the slot (control: before, not)", "raw-size" in str(n["guard"]) and o["guard"] is None, (n["guard"], o["guard"]))
        seen(before)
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
