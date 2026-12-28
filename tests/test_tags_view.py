#!/usr/bin/env python3
"""tags.view.json: what changes on every request leaves tags.json, one record per OWNER, and nothing
that was decided is lost to a kill -9 (card T26's flush clause; ship-card fixes 8 and 11, 2026-12-25).

  S  a SUBAGENT between two of main's requests. A set is ka-thunked and a curation sweeps it behind the
     prefix; a subagent (its own history, the same session) sends one full request; then main re-thunks
     the set. Its groups are mapped back in after the ack. There used to be ONE overlay record for the
     whole proxy: the subagent's request overwrote it with `evicted: 0`, main's re-thunk took every
     group for a resident one, answered `applied`, and brought nothing back.
     control: the tree before the view file, from history, driven the same way: 0 groups mapped in.
  K  KILL -9 while the request is being FORWARDED (the stub kills the proxy the moment the request
     reaches it, before a byte of the answer), inside the 30 s in which ledger-only changes wait:
     add, pin, private, set open, set close, ka-thunk, and a discarded ring. After each: the decision
     is in tags.json, the receipt is written, `status` exits 0, and the recorded view is that request's.
     controls: the consume step's write planted to wait -> the pin is lost; the tree from history ->
     the discard's receipt and its example pointer are lost, and the example is archived twice.
  F  the file: 0600, no *.tmp* left, no page text in it; tags.json carries none of the moved keys.
  R  readers. The CLI from before the file (history) on a new data dir: `--ord` exits 2 saying no
     history is recorded, queues nothing, and `--grep` still works. This CLI with the file missing
     (exit 2, names it) or broken (exit 4, COULD-NOT-LOOK); on a data dir an OLD proxy wrote (its
     views are read from tags.json) and across the update to this proxy (the op applies, the keys move).

Every claim on a real proxy (python3 server.py) and the real CLI; private temp root, removed at exit
unless a check failed. Hark, 2026-12-25.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
from _tags_s3 import Mind, Checker, work, table_group, user, asst, honest, payload, summary_of  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-view-"))
PROCS = []
TRIG, TARG = 200000, 60000
OVER, KILL = {"on": False}, {"pid": None}


def events(parsed, _path):
    """An honest upstream (chars/4 of what it received). KILL["pid"]: kill -9 that proxy first, so
    what is on disk is what was there when the request was forwarded."""
    if KILL["pid"]:
        os.kill(KILL["pid"], getattr(signal, "SIGKILL", signal.SIGTERM))
        KILL["pid"] = None
    n = honest(parsed.get("messages") or [])
    n = max(TRIG + 500, n) if OVER["on"] else n
    return [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "m",
             "content": [], "usage": {"input_tokens": n, "output_tokens": 1}}},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
            {"type": "message_stop"}]


rec = tp.Recorder(events_for=events)
rec.server.handle_error = lambda *a: None                 # the killed proxy's socket: expected, not news
BLOCK = {"enabled": True, "kill_switch": str(root / "fleet" / "tags-kill-switch"),
         "capacity_margin_tokens": 1000, "set_op_max_per_window": 50}
MOVED = ("views", "view", "overlay_view")


def load(p):
    return json.loads(Path(p).read_text(encoding="utf-8")) if Path(p).exists() else {}


def old_cli(tree, data, *args, session="sess-s3"):
    r = subprocess.run([sys.executable, str(Path(tree) / "proxy" / "ferry_tag.py"), "--data", str(data), *args],
                       capture_output=True, text=True, encoding="utf-8", timeout=60,
                       env=dict(os.environ, CLAUDE_CODE_SESSION_ID=session))
    return tp.unasked(args, r.returncode, r.stdout + r.stderr)


def spool(data):
    p = Path(data) / "tags.ops.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


try:
    htree, hparent, _intro = tp.history_tree(root, "before-view-file", "VIEW_NAME", "proxy/ferry_tags.py")
    check(f"control setup: the tree before the view file, from history (git log -S VIEW_NAME, its parent {hparent[:10]})",
          htree is not None and "VIEW_NAME" not in (htree / "proxy" / "ferry_tags.py").read_text(encoding="utf-8"), hparent)

    # =====================================================================================
    print("S a subagent's request between two of main's does not cost main its re-thunk")
    # =====================================================================================
    LORE = [table_group(500 + i, beacon=f"SUBAG{i:02d}X", chars=200) for i in range(20)]
    AGENT = [user("you are a subagent"), asst("ok")] + work(4, "agent", 300) + [user("go on")]

    def s_run(name, tree, agent):
        m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=TRIG, target=TARG)
        m.hist = work(5, "s0") + [pg for g in LORE for pg in g] + work(3, "s1") + [user("go")]
        m.send()
        o_add = m.queue("add", "lore", "--grep", "SUBAG")[0]
        m.send()
        o_kt = m.queue("ka-thunk", "lore")[0]
        m.send()
        m.hist += [asst("ok")] + work(220, "night") + [user("long night")]
        OVER["on"] = True
        m.send()
        cur = tp.wait_until(lambda: m.curations() >= 1, timeout=90)
        OVER["on"] = False
        m.hist += [asst("r"), user("landed")]
        landed = tp.wait_until(lambda: bool(summary_of(m.send())), timeout=30)
        if agent:
            tp.send(m.px.port, payload(AGENT), session="sess-s3", extra_headers={"x-claude-code-agent-id": "agent-v"})
        o_rt = m.queue("re-thunk", "lore", "--budget", "50k")[0]
        w = m.send()
        rc, r = m.status(o_rt)
        o = {"setup": (m.status(o_add)[0], m.status(o_kt)[0], cur, landed), "rc": rc, "mapped": r.get("mapped_in"),
             "in_place": r.get("in_place"), "on_wire": sum(1 for i in range(20) if f"SUBAG{i:02d}X" in json.dumps(w[1:])),
             "agent_seen": sum(1 for g in rec.got if g["n"] == len(AGENT))}
        m.stop()
        return o

    o = s_run("s", REPO, True)
    check("S setup: the set added and ka-thunked (0, 0), one curation swept it behind the prefix and landed; the "
          "subagent's request reached the upstream", o["setup"] == (0, 0, True, True) and o["agent_seen"] >= 1, o)
    check("S: after the subagent's request main's `re-thunk lore` maps all 20 groups back in after the ack, and all 20 "
          "beacons are on the wire", o["rc"] == 0 and o["mapped"] == 20 and o["on_wire"] == 20, o)
    if htree is not None:
        oc = s_run("s-before", htree, True)
        check("CONTROL (must FAIL S): on the tree from history the same run answers `applied`, takes all 20 for resident "
              "ones and brings NONE back", oc["setup"] == (0, 0, True, True) and oc["rc"] == 0
              and not oc["mapped"] and oc["in_place"] == 20 and oc["on_wire"] == 0, oc)
        on = s_run("s-before-alone", htree, False)
        check("CONTROL (the cause): the same tree WITHOUT the subagent's request maps all 20 in",
              on["setup"] == (0, 0, True, True) and on["mapped"] == 20 and on["on_wire"] == 20, on)

    # =====================================================================================
    print("K kill -9 while the request is being forwarded: no decision is lost")
    # =====================================================================================
    def tagged(st, t):
        return any(t in (b.get("tags") or []) for b in (st.get("bindings") or {}).values())

    KSET = [table_group(700 + i, beacon=f"KNOTE{i}X", chars=300) for i in range(3)]
    STEPS = [
        ("add", ("add", "notes", "--grep", "KNOTE"), lambda st: tagged(st, "notes")
         and len(((st.get("sets") or {}).get("notes") or {}).get("groups") or {}) == 3),
        ("pin", ("pin", "--grep", "KPIN"), lambda st: len(st.get("pins") or {}) == 1),
        ("private", ("add", "private", "--grep", "KPRIV"), lambda st: any(b.get("private") for b in st["bindings"].values())),
        ("set open", ("set", "open", "kopen"), lambda st: ((st.get("sets") or {}).get("kopen") or {}).get("state") == "open"),
        ("set close", ("set", "close", "kopen"), lambda st: ((st.get("sets") or {}).get("kopen") or {}).get("state") == "closed"),
        ("ka-thunk", ("ka-thunk", "notes"), lambda st: st["sets"]["notes"].get("state") == "thunked"
         and all(g.get("hidden") and all(g.get("pointers") or [None]) for g in st["sets"]["notes"]["groups"].values())),
    ]

    def killed_send(m):
        """One request; the stub kills the proxy when it arrives. -> True when the proxy died there."""
        KILL["pid"] = m.px.proc.pid
        try:
            m.send()
        except Exception:
            pass
        KILL["pid"] = None
        try:
            m.px.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            return False
        return True

    def k_mind(name, tree):
        m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=800000, target=600000)
        m.hist = work(3, "k0", 400) + [pg for g in KSET for pg in g] + table_group(710, beacon="KPIN", chars=900) \
            + table_group(711, beacon="KPRIV", chars=300) + work(2, "k1", 400) + [user("go")]
        m.send()
        return m

    def step(m, args):
        """A plain turn first, so this process has just written tags.json and a ledger-only change would
        wait 30 s; then the op, on the request during which the proxy is killed."""
        m.hist += [asst("ok"), user(f"turn {len(m.hist)}")]
        m.send()
        m.send()
        oid = m.queue(*args)[0] if args else None
        dead = killed_send(m)
        st, view = load(m.data / "tags.json"), tp.views_of(m.data)
        rcs = [r for r in m.receipts(oid)] if oid else []
        m.restart()
        return {"dead": dead, "oid": oid, "st": st, "view": view, "receipts": rcs, "status": m.status(oid)[0] if oid else None}

    m = k_mind("k", REPO)
    for what, args, holds in STEPS:
        k = step(m, args)
        check(f"K {what}: the proxy died with the request forwarded and unanswered; tags.json on disk already holds the "
              "decision, exactly one receipt line is `applied`, and after the restart `status` exits 0",
              k["dead"] and holds(k["st"]) and [r.get("outcome") for r in k["receipts"]] == ["applied"] and k["status"] == 0,
              (k["dead"], [r.get("outcome") for r in k["receipts"]], k["status"]))
        last = list(k["view"].values())[-1] if k["view"] else {}
        check(f"K {what}: the recorded view is that very request's ({len(m.hist)} pages)", last.get("n") == len(m.hist),
              (last.get("n"), len(m.hist)))
    w = m.send()
    h = tp.health(m.px.port).get("tags") or {}
    check("K: after six kills the next request ships without the thunked set, the pin and the private mark are there "
          "(/health: 1 pin, 1 private group's 4 pages, state on)", "KNOTE" not in json.dumps(w) and h.get("pins") == 1
          and h.get("private") == 4 and h.get("state") == "on", (h.get("pins"), h.get("private"), h.get("state")))

    def ring_run(name, tree):
        """Two rings arrive closed: the first leaves the wire, on the request the proxy is killed in."""
        mr = k_mind(name, tree)
        mr.hist += [asst("ok"), user("before the rings")]
        mr.send()
        mr.send()
        mr.hist += [asst("ok")] + fx.ring_group("KRING-one") + fx.ring_group("KRING-two") + [user("after the rings")]
        dead = killed_send(mr)
        st = load(mr.data / "tags.json")
        one = len(mr.archive_lines())
        mr.restart()
        w_ = mr.send()
        o_ = {"dead": dead, "receipts": [r for r in st.get("receipts") or [] if r.get("op") == "discard"],
              "example": ((st.get("kinds") or {}).get("doorbell-ring") or {}).get("example"),
              "lines": (one, len(mr.archive_lines())), "gone": "KRING-one" not in json.dumps(w_)}
        mr.stop()
        return o_

    def ring_claim(r):
        return bool(r["dead"] and len(r["receipts"]) == 1 and r["example"] and r["lines"][0] == r["lines"][1] > 0)

    r1 = ring_run("k-ring", REPO)
    check("K discard: the ring's receipt and its example's archive pointer are on disk at the kill; after the restart the "
          f"ring is off the wire again and the example is NOT archived a second time ({r1['lines']} archive lines)",
          ring_claim(r1) and r1["gone"], r1)
    if htree is not None:
        rh = ring_run("k-ring-before", htree)
        check("CONTROL (must FAIL K discard): on the tree from history the receipt and the pointer are not on disk at the "
              f"kill and the example is archived twice ({rh['lines']})", rh["dead"] and not ring_claim(rh)
              and not rh["receipts"] and rh["lines"][1] > rh["lines"][0] > 0, rh)
    tree, prob = tp.plant_tree(root, "plant-wait", {"proxy/ferry_tags.py": [(
        "            self._quota()\n            if not self.persist(force=True):\n",
        "            self._quota()\n            if not (self.persist() or True):  # PLANTED: an applied op waits like the ledger\n")]})
    mp = k_mind("k-plant", tree)
    kp = step(mp, ("pin", "--grep", "KPIN"))
    mp.stop()
    check("CONTROL (must FAIL K): with the consume step's write left to wait like the ledger, the pin is NOT in tags.json "
          "at the kill", not prob and kp["dead"] and not (kp["st"].get("pins") or {}), (prob, kp["dead"], kp["st"].get("pins")))

    # =====================================================================================
    print("F the file")
    # =====================================================================================
    vf = m.data / "tags.view.json"
    v = load(vf)
    check("F: tags.view.json: schema ferry-tags-view/1, one view and one overlay of this session's main owner, the quota",
          v.get("schema") == "ferry-tags-view/1" and list(v.get("views") or {}) == list(v.get("overlays") or {})
          and len(v["views"]) == 1 and (v.get("quota") or {}).get("pinned_est", 0) > 0,
          (v.get("schema"), list(v.get("views") or {}), list(v.get("overlays") or {}), v.get("quota")))
    if os.name != "nt":
        check("F: mode 0600", (os.stat(vf).st_mode & 0o777) == 0o600, oct(os.stat(vf).st_mode & 0o777))
    check("F: no *.tmp* left beside it; no page text in it (0 of three beacons); tags.json carries none of "
          f"{', '.join(MOVED)}", not [p.name for p in m.data.iterdir() if ".tmp" in p.name]
          and not any(b in vf.read_text(encoding="utf-8") for b in ("KNOTE", "KPIN", "lorem"))
          and not [k for k in MOVED if k in load(m.data / "tags.json")], sorted(p.name for p in m.data.iterdir()))

    # =====================================================================================
    print("R the readers: an older CLI, a missing file, a broken one, an update")
    # =====================================================================================
    if htree is not None:
        n0 = len(spool(m.data))
        rc, out = old_cli(htree, m.data, "pin", "--ord", "1-2")
        check("R: the CLI from before the file, on this data dir: `pin --ord 1-2` exits 2, says Ferry has recorded no "
              "history and what to use instead, and queues nothing", rc == 2 and "has not recorded yet" in out
              and "--grep" in out and len(spool(m.data)) == n0, (rc, out[:300]))
        rc, out = old_cli(htree, m.data, "add", "oldcli", "--grep", "KPIN")
        check("R: ... and its `--grep` ops still queue (exit 0)", rc == 0 and len(spool(m.data)) == n0 + 1, (rc, out[:200]))
    keep = vf.read_bytes()
    vf.unlink()
    rc, out = old_cli(REPO, m.data, "pin", "--last", "1")
    check("R: this CLI with no view file: exit 2, naming tags.view.json", rc == 2 and "tags.view.json" in out, (rc, out[:300]))
    vf.write_text("{ not json", encoding="utf-8")
    rc, out = old_cli(REPO, m.data, "pin", "--last", "1")
    rc2, out2 = old_cli(REPO, m.data, "add", "newcli", "--grep", "KPIN")
    check("R: with a broken one: exit 4 COULD-NOT-LOOK, never a guess; `--grep` still queues", rc == 4
          and "COULD-NOT-LOOK" in out and rc2 == 0, (rc, out[:300], rc2, out2[:200]))
    vf.write_bytes(keep)
    m.stop()
    if htree is not None:
        mo = Mind(root, "update", BLOCK, rec, PROCS, tree=htree, trigger=800000, target=600000)
        mo.hist = work(6, "up", 300) + [user("go")]
        mo.send()
        mo.queue("add", "upset", "--grep", "up-1 ")
        mo.send()
        rc, out = old_cli(REPO, mo.data, "pin", "--last", "1")
        line = (spool(mo.data) or [{}])[-1]
        check("R: this CLI beside an OLD proxy (its views are in tags.json, no view file): `pin --last 1` queues, counted in "
              f"that history ({len(mo.hist)} pages)", rc == 0 and (line.get("expect") or {}).get("n") == len(mo.hist)
              and not (mo.data / "tags.view.json").exists(), (rc, out[:200], line.get("expect")))
        mo.tree = REPO
        mo.restart()
        mo.hist += tp.ran(out, ("pin", "--last", "1"))
        mo.send()
        st, vs = load(mo.data / "tags.json"), tp.views_of(mo.data)
        check("R: the update: this proxy on that data dir applies the op at its first request (status 0, one pin); the views "
              "moved to tags.view.json and left tags.json; the set is kept", mo.status(line.get("op_id") or "none")[0] == 0
              and len(st.get("pins") or {}) == 1 and (mo.data / "tags.view.json").exists() and vs
              and not [k for k in MOVED if k in st] and "upset" in (st.get("sets") or {}),
              (mo.status(line.get("op_id") or "none"), [k for k in MOVED if k in st], list(st.get("sets") or {})))
        mo.stop()
finally:
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
