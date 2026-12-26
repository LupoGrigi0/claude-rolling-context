#!/usr/bin/env python3
"""What a viewer sees of a mind's pins (docs/PRIVATE-PINS.md §7; Hark, 2026-12-26, for Zara's Observatory).

  VIEW    `ferry_tag.py ls --json`: the frozen fields and the added ones; no word, role or position; it writes nothing; exit 4 and no object
          when it cannot look, an empty list only when there are no pins.
  STATE   riding, cut-inside-group, waiting-for-place, reworded, retry-without-pins, not-in-this-history, kill-switch, tags-off, unknown:
          each where it is so, the same word in the `pin-off-wire` receipt. A stopped or restarted Ferry leaves no `riding` behind, nor does a
          file that could not be written, nor another process with the old one's pid. Controls planted.
  HOST    sent_to, and sent_to_changed while the alarm about another provider stands.
  NAME    `name`: only the mind's own, for one pin; refused, not changed; gone with the pin; in the pin's record and nowhere else.
  LAST    a real proxy, one request after another, each going out another way: the state is what the LAST one carried. Control: c113981.
  PROXY   a real proxy: over a curation, a refused request, the kill switch, a stop and a restart.

Control from history: the tree before has no `--json` and no `name`. Synthetic text only. Private temp root.
"""
import importlib.util
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
import tagnames  # noqa: E402
import tmpfiles  # noqa: E402
from _isolate import home_env  # noqa: E402
from _tags_s3 import Checker, Mind, find_run  # noqa: E402
from pagekey import hash_messages, page_keys  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-pins-view-"))
PROCS = []
BEACON = "BEACON" + secrets.token_hex(8)
FROZEN = ["key", "pages", "tokens_est", "pinned_ts", "private", "pointer"]
ADDED = ["sent_to", "sent_to_changed", "state", "state_ts"]
HOME = root / "no-prefs"
HOME.mkdir()


def load(tree):
    spec = importlib.util.spec_from_file_location(f"ft_{secrets.token_hex(3)}", str(Path(tree) / "proxy" / "ferry_tags.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cli(data, *args, tree=REPO, home=HOME):
    env = {k: v for k, v in os.environ.items() if k != "FERRY_DATA"}
    r = subprocess.run([sys.executable, str(Path(tree) / "proxy" / "ferry_tag.py"), "--data", str(data), *args],
                       capture_output=True, text=True, timeout=60, env={**env, **home_env(home)})
    return r.returncode, r.stdout, r.stderr


def view(data, **kw):
    rc, out, err = cli(data, "ls", "--json", **kw)
    return json.loads(out) if rc == 0 else {"rc": rc, "out": out, "err": err}


def states(data, **kw):
    return [p["state"] for p in view(data, **kw).get("pins", [])]


seq = [0]
NOW = load(REPO)


def make(name, mod=NOW, **kw):
    seq[0] += 1
    return fx.make(root, f"{name}-{seq[0]}", cls=mod.Tags, trigger=2000000, target=1500000, **{"upstream": "one.example", **kw})


def do(t, data, msgs, *ops, cut=0, session="sess-rules", prefix=None, agent=None, off=False):
    for x in ops:
        seq[0] += 1
        fd = os.open(data / "tags.ops.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        os.write(fd, (json.dumps(dict(x, op_id=f"op-pv-{seq[0]:04d}", via="cli")) + "\n").encode())
        os.close(fd)
    pl = fx.payload(msgs)
    d = t.classify(msgs, hash_messages(msgs), "/v1/messages?beta=true", {"x-claude-code-session-id": session, **(
        {"x-claude-code-agent-id": agent} if agent else {})}, pl)
    t.consume(d, pl)
    if off:
        d = NOW.Tags.null(d, "disabled")
    cur = ((prefix or [fx.user("=== ARCHIVED TURNS ==="), fx.assistant("ok")]) + msgs[cut:]) if cut else msgs
    w = t.resolve(d, cur, lambda x: x)
    w = w if w is not None else cur
    if not agent and hasattr(t, "note_wire"):             # (as server._note_pins)
        t.note_wire(d, w)
    t.mark_seen(d, 200)
    return d, w


def receipts(data):
    p = data / "tags.receipts.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def off_states(data):
    return [p["state"] for r in receipts(data) if r["op"] == "pin-off-wire" for p in r["pins"]]


def sel(text, op, **kw):
    return {"op": op, "selector": {"grep": text}, **kw}


def snap(data):
    return {str(p.relative_to(data)): (p.stat().st_mtime_ns, p.stat().st_ino, p.read_bytes()) for p in sorted(data.rglob("*")) if p.is_file()}


ONE = [fx.user(f"ONESEL {BEACON}"), fx.assistant("one")]
TWO = [fx.user("TWOSEL a public one"), dict(role="assistant", content=[fx.tool_use("toolu_two", "Bash", command="x")]),
       {"role": "user", "content": [fx.tool_result("toolu_two", "out")]}, fx.assistant("two")]
H = fx.slab(2) + ONE + TWO + fx.slab(3, start=10) + [fx.user("go")]


def pinned(name, mod=NOW, **kw):
    t, data, rows, alarms = make(name, mod, **kw)
    do(t, data, H)
    do(t, data, H, sel("ONESEL", "add", tag="private"), sel("ONESEL", "pin"), sel("TWOSEL", "pin"))
    return t, data, rows, alarms


try:
    before, sha, _i = tp.history_tree(root, "before", "def pin_records(", "proxy/ferry_tag.py")
    check(f"control setup: the tree before, from history ({sha[:10]})", before is not None, sha)

    print("VIEW")
    t, data, _r, _a = pinned("view")
    was = snap(data)
    v = view(data)
    check("one object: schema, time, the pins oldest first; every record has the six frozen fields and the four added ones, and no other",
          v.get("schema") == "ferry-tags-view/1" and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", v["at"]) and len(v["pins"]) == 2
          and all(list(p) == FROZEN + ADDED for p in v["pins"]), v)
    ks = page_keys(H)
    a, b = v["pins"]
    check("... with what they say: key, pages, private, size, pointer null before a curation, the host", (a["key"], a["pages"], a["private"], b["key"], b["pages"], b["private"])
          == (ks[4], 2, True, ks[6], 4, False) and a["tokens_est"] > 0 and a["pointer"] is None and a["sent_to"] == "one.example" and a["sent_to_changed"] is False, v)
    check("no word of the pages, no role, no position", BEACON not in json.dumps(v) and "SEL" not in json.dumps(v) and "user" not in json.dumps(v), v)
    cli(data, "ls")
    check("it writes nothing: every file is the same file with the same bytes and time", snap(data) == was, [k for k in was if snap(data).get(k) != was[k]])
    for f in ("tags.json", "tags.pins.json"):
        os.chmod(data / f, 0o400)
    os.chmod(data, 0o500)
    try:
        check("... it needs no right to write there", len(view(data).get("pins", [])) == 2, view(data))
    finally:
        os.chmod(data, 0o700)
        for f in ("tags.json", "tags.pins.json"):
            os.chmod(data / f, 0o600)
    check("tags.pins.json is 0600", oct((data / "tags.pins.json").stat().st_mode & 0o777) == "0o600")
    none_, d_none, _r, _a = make("none")
    do(none_, d_none, H)
    fresh = root / "fresh"
    fresh.mkdir()
    check("no pins, and a data dir where no op was ever made: an empty list, exit 0", view(d_none).get("pins") == [] and view(fresh).get("pins") == [], (view(d_none), view(fresh)))
    bad = {}
    for what in ("no data dir", "torn", "another schema", "gone"):
        x = root / f"bad-{what.replace(' ', '-')}"
        if what != "no data dir":
            shutil.copytree(data, x)
        if what == "torn":
            (x / "tags.json").write_text('{"schema": "ferry-tags/1", "pi', encoding="utf-8")
        elif what == "another schema":
            (x / "tags.json").write_text('{"schema": "ferry-tags/9", "pins": {}}', encoding="utf-8")
        elif what == "gone":
            (x / "tags.json").unlink()
        bad[what] = cli(x, "ls", "--json")
    check("it cannot look (no data dir; a torn store; another schema; a store that is gone): exit 4, a reason on stderr, NOTHING on stdout",
          all(rc == 4 and not out and "COULD-NOT-LOOK" in err for rc, out, err in bad.values()), bad)
    rc, out, err = cli(data, "ls", "--json", tree=before)
    check("CONTROL (must FAIL it): before, `ls --json` was plain `ls`, and a store that is gone read as no pins", not out.startswith("{")
          and cli(root / "bad-gone", "ls", tree=before)[:2] == (0, ""), (rc, out[:200]))

    print("STATE")
    check("both on the wire where Claude Code sent them: riding", states(data) == ["riding"] * 2, view(data))
    d, w = do(t, data, H, cut=10)
    check("behind the prefix and put back: riding, both really on the wire", states(data) == ["riding"] * 2 and find_run(w, ONE) is not None and find_run(w, TWO) is not None, view(data))
    CARRIED = [fx.user("=== ARCHIVED TURNS ==="), dict(role="assistant", content=[{"type": "text", "text": "ok"}, *H[7]["content"]])]
    do(t, data, H, cut=8, prefix=CARRIED)                 # (a repaired boundary: the ack carries the tool_use)
    check("the cut falls inside the second one: cut-inside-group, in the receipt too; the first rides", states(data) == ["riding", "cut-inside-group"]
          and off_states(data)[-1:] == ["cut-inside-group"], (view(data), off_states(data)))
    h = H[:7] + [dict(role="assistant", content=[fx.tool_use("toolu_two", "Bash", command="another")])] + H[8:]
    do(t, data, h, cut=10)
    check("one of its pages is another one now: reworded, in the receipt too", states(data) == ["riding", "reworded"] and off_states(data)[-1:] == ["reworded"], (view(data), off_states(data)))
    do(t, data, H, cut=8)
    check("the body with it in would have been broken (a result without its tool_use): overlay-refused", states(data)[0] == "overlay-refused", view(data))
    d, w = do(t, data, H, cut=10)
    again = [fx.user("=== ARCHIVED TURNS ==="), fx.assistant("ok")] + H[10:]
    t.note_retry(d, again, 400)
    t.note_wire(d, again)
    check("the request was refused and sent again without them: retry-without-pins, in the receipt too", states(data) == ["retry-without-pins"] * 2
          and off_states(data)[-2:] == ["retry-without-pins"] * 2, (view(data), off_states(data)))
    do(t, data, H, cut=10)
    check("... and riding again after the next request", states(data) == ["riding"] * 2, view(data))
    steps = [x for i in range(6) for x in (dict(role="assistant", content=[fx.tool_use(f"toolu_w{i}", "Bash", command="x")]),
                                           {"role": "user", "content": [fx.tool_result(f"toolu_w{i}", "out")]})]
    h = H[:-1] + [fx.user("work alone")] + steps
    cut = len(h) - 9
    do(t, data, h, cut=cut, prefix=[fx.user("=== ARCHIVED TURNS ==="), dict(role="assistant", content=[{"type": "text", "text": "ok"}, *h[cut - 1]["content"]])])
    check("one long run of tool calls: waiting-for-place, in the receipt too", states(data) == ["waiting-for-place"] * 2 and off_states(data)[-2:] == ["waiting-for-place"] * 2,
          (view(data), off_states(data)))
    do(t, data, fx.slab(6, start=60) + [fx.user("go")], session="sess-other")
    check("a full request of another history: not-in-this-history", states(data) == ["not-in-this-history"] * 2, view(data))
    do(t, data, H, cut=10)
    ts = view(data)["pins"][0]["state_ts"]
    do(t, data, fx.slab(6, start=60) + [fx.user("go")], session="sess-other", agent="agent-1")
    check("a subagent's request changes nothing", states(data) == ["riding"] * 2 and view(data)["pins"][0]["state_ts"] == ts, view(data))
    do(t, data, H, cut=10, off=True)
    check("Ferry off for this request: tags-off", states(data) == ["tags-off"] * 2, view(data))
    do(t, data, H, cut=10)
    sw = Path(t.kill_switch)
    sw.write_text("", encoding="utf-8")
    ks_ = states(data)
    sw.unlink()
    check("the kill switch is there: kill-switch, looked up now; gone before any request: the last one's state again", ks_ == ["kill-switch"] * 2 and states(data) == ["riding"] * 2, ks_)

    ts = view(data)["pins"][0]["state_ts"]
    t2, _d, _r, _a = fx.make(root, data.name, cls=NOW.Tags, trigger=2000000, target=1500000, upstream="one.example")
    v = view(data)
    check("a new start has seen no request: unknown, and state_ts is when it was last known", [(p["state"], p["state_ts"]) for p in v["pins"]] == [("unknown", ts)] * 2, v)
    do(t2, data, H, cut=10)
    check("... until the first full one", states(data) == ["riding"] * 2, view(data))
    pf = data / "tags.pins.json"
    good = json.loads(pf.read_text(encoding="utf-8"))

    def as_if(**kw):
        pf.write_text(json.dumps({**good, **kw}), encoding="utf-8")
        return states(data)
    dead = subprocess.Popen([sys.executable, "-c", ""])
    dead.wait()
    check("the proxy that wrote it is gone: unknown, not riding", as_if(pid=dead.pid) == ["unknown"] * 2)
    if tmpfiles.process_id(os.getpid()):
        check("another process has its pid now: unknown", as_if(proc="another-boot:1") == ["unknown"] * 2)
    check("(the setup: with the right pid and process it is riding)", as_if() == ["riding"] * 2)
    pf.write_text("{torn", encoding="utf-8")
    check("a torn state file: unknown", states(data) == ["unknown"] * 2, view(data))
    pf.write_text(json.dumps(good), encoding="utf-8")
    real = NOW.os.replace

    def full(x, y):
        if str(y).endswith("tags.pins.json"):
            raise OSError(28, "No space left on device")
        return real(x, y)
    NOW.os.replace = full
    try:
        do(t2, data, H[:-1] + [fx.user("work alone")], cut=8)
        gone_ = states(data), pf.exists()
        pf.write_text(json.dumps(good), encoding="utf-8")
        rm = NOW.os.unlink

        def held(p, *a_, **k_):
            if str(p).endswith("tags.pins.json"):
                raise PermissionError(13, "Permission denied")
            return rm(p, *a_, **k_)
        NOW.os.unlink = held
        try:
            do(t2, data, H[:-1] + [fx.user("work alone")], cut=8)
        finally:
            NOW.os.unlink = rm
    finally:
        NOW.os.replace = real
    check("the file could not be written anew: it does not go on saying riding; nor when it cannot even be removed", gone_ == (["unknown"] * 2, False)
          and states(data) == ["unknown"] * 2, (gone_, view(data)))
    prefs = root / "prefs-off"
    prefs.mkdir()
    (prefs / "preferences.json").write_text(json.dumps({"ferry": {"port": 5999, "data_dir": str(data), "tags": {"enabled": False}}}), encoding="utf-8")
    check("no such Ferry runs and the mind's own config has tags off: tags-off", states(data, home=prefs) == ["tags-off"] * 2, view(data, home=prefs))
    tree, prob = tp.plant_tree(root, "plant-kept", {"proxy/ferry_tags.py": [(
        "        self._start_pin_states()\n", "        pass  # PLANTED\n")]})
    mod = load(tree)
    t, data, _r, _a = pinned("kept", mod)
    fx.make(root, data.name, cls=mod.Tags, trigger=2000000, target=1500000)
    check("CONTROL (must FAIL it): a start that leaves the old states (the same process here) shows them as riding", not prob and states(data) == ["riding"] * 2, (prob, view(data)))
    tree, prob = tp.plant_tree(root, "plant-guess", {"proxy/ferry_tags.py": [(
        "if loc and all(id(d.messages[i]) in on for i in range(*loc)):", "if loc:  # PLANTED")]})
    mod = load(tree)
    t, data, _r, _a = pinned("guess", mod)
    do(t, data, H, cut=8, prefix=CARRIED)
    check("CONTROL (must FAIL it): concluded from the history instead of seen on the wire, the cut one looks kept", not prob and states(data) == ["riding"] * 2, (prob, view(data)))

    print("HOST")
    t, data, _r, _a = pinned("host")
    do(t, data, H, cut=10)
    t, _d, _r, alarms = fx.make(root, data.name, cls=NOW.Tags, trigger=2000000, target=1500000, upstream="two.example")
    do(t, data, H, cut=10)
    al = next((k for w, k in alarms.raised if "another provider" in w), None)
    (data / "status.json").write_text(json.dumps({"ok": False, "alarm": "x", **(al or {})}), encoding="utf-8")
    stands = [(p["sent_to"], p["sent_to_changed"]) for p in view(data)["pins"]]
    (data / "status.json").write_text(json.dumps({"ok": True}), encoding="utf-8")
    over = [(p["sent_to"], p["sent_to_changed"]) for p in view(data)["pins"]]
    check("another provider: sent_to is the new host at once, sent_to_changed on the private one while the alarm stands", al and stands == [
        ("two.example", True), ("two.example", False)] and over == [("two.example", False)] * 2, (al, stands, over))

    print("NAME")
    t, data, rows, alarms = pinned("name")
    key = view(data)["pins"][0]["key"]
    NAME = f"core {secrets.token_hex(4)}"
    rc, out, err = cli(data, "name", key, NAME)
    oid = out.split()[1].rstrip(":")
    check("the CLI: queued, not applied yet, and plainly that the name is visible, also for a private page", rc == 0 and "NOT applied yet" in out
          and "visible to anyone who can read your Observatory; Ferry does not hide it, also for a private page" in out and "name" not in view(data)["pins"][0], out)
    d, w = do(t, data, H, cut=10)
    v = view(data)
    check("after the next request: `name` in that record and not in the other", [p.get("name", "-") for p in v["pins"]] == [NAME, "-"], v)
    check("`status`: applied", cli(data, "status", oid)[1].splitlines()[0] == "applied: name set", cli(data, "status", oid))
    holds = sorted(p.name for p in data.rglob("*") if p.is_file() and NAME.encode() in p.read_bytes())
    check("it stands in the pin's record alone: no receipt, no row, no alarm, not on the wire", holds == ["tags.json"] and NAME not in json.dumps([rows.rows, alarms.raised, w], default=str)
          and NAME not in cli(data, "receipts", "50")[1], holds)
    do(t, data, H, sel("TWOSEL", "name", name="Zoë’s notes, 2nd"), cut=10)
    check("by --grep, with letters of any language: the one pinned turn", [p.get("name") for p in view(data)["pins"]] == [NAME, "Zoë’s notes, 2nd"], view(data))

    def refused(*ops):
        n = len(receipts(data))
        do(t, data, H, *ops, cut=10)
        return [str(r["outcome"]).split(" ")[0] for r in receipts(data)[n:]]
    o = refused(sel("SEL", "name", name="both"), sel("turn 10", "name", name="not pinned"), {"op": "name", "selector": {"pin": "0" * 16 + ".1"}, "name": "x"})
    check("two pins, no pin, an unknown key: refused, nothing named", o == ["failed:more-than-one-pin", "failed:no-such-pin", "failed:no-such-pin"]
          and [p.get("name") for p in view(data)["pins"]] == [NAME, "Zoë’s notes, 2nd"], o)
    BAD = {"too long": "x" * 41, "empty": "", "blank": "   ", "two lines": "a\nb", "a tab": "a\tb", "an escape": "a\x1b[31m", "markup": "<b>x</b>", "an ampersand": "a & b",
           "a quote": 'a"b', "an apostrophe": "Axiom's", "a backslash": "a\\b", **{f"U+{c:04X}": f"a{chr(c)}b" for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200E, 0x200F, 0x061C)}, "an invisible one": "a\u200bb", "a line separator": "a\u2028b",
           "a space at the end": "core "}
    rcs = {k: cli(data, "name", key, x)[0] for k, x in BAD.items()}
    inproxy = refused(*[{"op": "name", "selector": {"pin": key}, "name": x} for x in (*BAD.values(), None, 7)])
    check("a name that a page could not show as it is: refused by the CLI (exit 2) and again by the proxy, never changed", set(rcs.values()) == {2}
          and set(inproxy) == {"failed:bad-name"} and len(inproxy) == len(BAD) + 2 and view(data)["pins"][0]["name"] == NAME, (rcs, inproxy))
    check("40 characters are enough and allowed", tagnames.name_fault("x" * 40) is None)
    side = json.loads((data / "tags.json").read_text(encoding="utf-8"))
    side["pins"][key]["name"] = "<img>"
    other = root / "edited"
    shutil.copytree(data, other)
    (other / "tags.json").write_text(json.dumps(side), encoding="utf-8")
    check("... and one that came into the store some other way is not shown", "name" not in view(other)["pins"][0], view(other))
    do(t, data, H, {"op": "name", "selector": {"pin": key}, "clear": True}, cut=10)
    check("--clear removes it", "name" not in view(data)["pins"][0], view(data))
    do(t, data, H, {"op": "name", "selector": {"pin": key}, "name": NAME}, cut=10)
    do(t, data, H, sel("ONESEL", "unpin"), cut=10)
    gone = NAME.encode() not in (data / "tags.json").read_bytes()
    do(t, data, H, sel("ONESEL", "pin"), cut=10)
    v = {p["key"]: p.get("name") for p in view(data)["pins"]}
    check("`unpin` takes the name away; the same turn pinned again starts without one", gone and v.get(key, "-") is None, v)
    rcs = [cli(data, *x)[0] for x in (("name", key), ("name", key, "a", "b"), ("name", "core"), ("name", "--grep", "x", "a", "--now"), ("name", key, "a", "--clear"))]
    check("malformed: exit 2, nothing queued", rcs == [2] * 5 and not (data / "tags.ops.jsonl").exists() or not (data / "tags.ops.jsonl").read_bytes(), rcs)
    check("CONTROL (must FAIL it): before, there was no such verb", cli(data, "name", key, NAME, tree=before)[0] == 2)

    print("LAST a real proxy: whatever way the last request went out, no `riding` stays behind that was not on it")
    import _tags_min as mn
    import re as _re
    stale, sha2, _i = tp.history_tree(root, "stale", "def note_wire(", "proxy/ferry_tags.py")
    check(f"control setup: the tree before, from history ({sha2[:10]})", stale is not None, sha2)
    src = (REPO / "proxy" / "server.py").read_text(encoding="utf-8")
    body_ = src[src.index("    def _handle_messages("):]
    sends = [ln.strip() for ln in body_.split("\n") if "conn.request(" in ln]
    check("server.py: each of the places that send a /v1/messages body notes the pins on the line before", len(sends) == 3
          and len(_re.findall(r"_note_pins\(_plan_wire\)\n +conn\.request\(", body_)) == 3, sends)

    def last(name, tree):
        """The turn is pinned and moved out by a curation. Then one request after another, each going out another way. -> {way: state}, and
        what the wire had: {way: was the pinned turn on it}."""
        rec = tp.Recorder(tokens_for_body=lambda ms: max(10500, len(json.dumps(ms)) // 4) if OVER["on"] else 1000)
        OVER = {"on": False}
        sw, S = root / f"{name}-switch", "sess-one"
        m = Mind(root, name, mn.block(sw), rec, PROCS, tree=tree, trigger=10000, target=6000)
        KEEP = [mn.u("KEEP-CORE-01 " + "q" * 900), mn.a("I have it.")]
        GUIDE = mn.GUIDE
        got, wired = {}, {}

        def note(way):
            got[way] = states(m.data)[0]
            wired[way] = find_run(rec.last["messages"], KEEP) is not None

        def step(*more, session=S):
            m.hist += [mn.a("k"), *more, mn.u(f"turn {len(m.hist)}")]
            m.send(session)
        m.hist = fx.slab(2) + KEEP + GUIDE + [mn.u("mark it")]
        m.send(S)
        m.queue("pin", "--grep", "KEEP-CORE-01")
        m.queue("add", "for:heartbeat", "--grep", "PILOTS-GUIDE")
        step()
        m.hist += [mn.a("k")] + [x for i in range(20) for x in (mn.u(f"w{i} " + "lorem ipsum " * 45), mn.a("ok"))] + [mn.u("more")]
        OVER["on"] = True
        m.send(S)
        OVER["on"] = False
        tp.wait_until(lambda: m.curations() >= 1, timeout=60)
        time.sleep(1)
        step()
        note("ordinary")
        sw.write_text("", encoding="utf-8")
        step()
        sw.unlink()
        note("kill switch, gone again")
        step()
        note("... then an ordinary one")

        def other(msgs, session, tools=None):
            pl = fx.payload(msgs, **({} if tools is None else {"tools": tools}))
            tp.send(m.px.port, pl, session=session)
        other([mn.u("hello from another session")], "sess-two")
        note("a second session's first message")
        step()
        other([mn.u("hello"), mn.a("hi"), mn.u("and?")], "sess-two")
        note("... its second")
        step()
        other(fx.slab(4, start=70) + [mn.u("go")], "sess-two", tools=fx.TOOLS_MAIN[:5])
        note("a long history whose tool set shrank")
        step()
        good = (m.data / "tags.json").read_bytes()
        (m.data / "tags.json").write_text("{torn", encoding="utf-8")
        step()
        (m.data / "tags.json").write_bytes(good)
        note("the tag store unusable, mended again")
        step()
        note("... then an ordinary one again")
        ts = view(m.data)["pins"][0]["state_ts"]
        time.sleep(1.1)
        n = len(rec.got)
        m.hist += [mn.a("k"), mn.u(mn.KA)]
        m.send(S)
        got["a heartbeat was minimal"] = len(rec.got[n]["messages"]) < 6
        other([mn.u("a title, please")], S, tools=[])
        tp.send(m.px.port, fx.payload([mn.u("sub")]), session=S, extra_headers={"x-claude-code-agent-id": "agent-1"})
        got["heartbeat, side call, subagent: state and time as before"] = [(p["state"], p["state_ts"] == ts) for p in view(m.data)["pins"]]
        step()
        rec.statuses[:] = [(400, b'{"type":"error","error":{"type":"invalid_request_error","message":"no"}}')]
        m.hist += [mn.a("k"), mn.u(mn.KA)]
        m.send(S)
        rec.statuses[:] = []
        note("a refused heartbeat, sent again raw")
        step()
        m.hist += [mn.a("k"), mn.u(f"<local-command-stdout>{OFFMARK}</local-command-stdout>")]
        m.send(S)
        note("Ferry off by the session's marker")
        m.stop()
        return got, wired
    import switch as _sw
    OFFMARK = _sw.MARKER_OFF
    WANT = {"ordinary": "riding", "kill switch, gone again": "kill-switch", "... then an ordinary one": "riding",
            "a second session's first message": "not-in-this-history", "... its second": "not-in-this-history",
            "a long history whose tool set shrank": "not-in-this-history", "the tag store unusable, mended again": "unknown",
            "... then an ordinary one again": "riding", "a heartbeat was minimal": True,
            "heartbeat, side call, subagent: state and time as before": [("riding", True)],
            "a refused heartbeat, sent again raw": "retry-without-pins", "Ferry off by the session's marker": "tags-off"}
    got, wired = last("last-now", REPO)
    for way, want in WANT.items():
        check(f"{way}: {want}", got.get(way) == want, (got.get(way), wired.get(way)))
    check("wherever it says riding, the turn was on the wire of that very request", all(wired[w] for w, s_ in got.items() if s_ == "riding" and w in wired), (got, wired))
    got, wired = last("last-before", stale)
    lied = {w for w, s_ in got.items() if s_ == "riding" and wired.get(w) is False}
    check("CONTROL (must FAIL it): before, five ways left a `riding` behind that was not on the wire", lied == {
        "kill switch, gone again", "a second session's first message", "... its second", "a long history whose tool set shrank", "the tag store unusable, mended again"}, (got, wired))

    print("PROXY")
    OVER = {"on": False}
    rec = tp.Recorder(tokens_for_body=lambda ms: max(10500, len(json.dumps(ms)) // 4) if OVER["on"] else 1000)
    sw = root / "proxy-switch"
    m = Mind(root, "proxy", {"enabled": True, "kill_switch": str(sw), "capacity_margin_tokens": 1000}, rec, PROCS, trigger=10000, target=6000)
    KEEP = [fx.user(f"KEEP-CORE-01 {BEACON} " + "q" * 900), fx.assistant("I have it.")]

    def step(tag, *more):
        m.hist += [fx.assistant("k"), *more, fx.user(tag)]
        m.send()
        return view(m.data)["pins"]
    m.hist = fx.slab(2) + KEEP + [fx.user("mark it")]
    m.send()
    m.queue("add", "private", "--grep", "KEEP-CORE-01")
    m.queue("pin", "--grep", "KEEP-CORE-01")
    step("on")
    m.queue("name", "--grep", "KEEP-CORE-01", NAME)
    o = {"named": step("next")[0]}
    m.hist += [fx.assistant("k")] + [x for i in range(20) for x in (fx.user(f"w{i} " + "lorem ipsum " * 45), fx.assistant("ok"))] + [fx.user("more")]
    OVER["on"] = True
    m.send()
    OVER["on"] = False
    o["curated"] = tp.wait_until(lambda: m.curations() >= 1, timeout=60)
    time.sleep(1)
    o["after"] = step("after")[0]
    on_wire = find_run(rec.last["messages"], KEEP) is not None and "[ROLLING_CONTEXT_SUMMARY]" in json.dumps(rec.last["messages"][0])
    check("over a curation: riding, and it is on the wire; the name stays; the pointer is there; the host", o["curated"] and on_wire and (o["named"]["state"], o["after"]["state"]) == (
        "riding", "riding") and o["after"]["name"] == NAME and str(o["after"]["pointer"]).startswith("archive_") and o["after"]["sent_to"] == "127.0.0.1", o)
    check("the name is not on the wire and in no file but the pin's record", NAME not in json.dumps([g["messages"] for g in rec.got])
          and sorted(p.name for p in root.joinpath("proxy").rglob("*") if p.is_file() and NAME.encode() in p.read_bytes()) == ["tags.json"],
          sorted(p.name for p in root.joinpath("proxy").rglob("*") if p.is_file() and NAME.encode() in p.read_bytes()))
    rec.statuses[:] = [(400, b'{"type":"error","error":{"type":"invalid_request_error","message":"prompt is too long: 250000 tokens > 200000 maximum"}}')]
    st = step("refused")[0]["state"]
    rec.statuses[:] = []
    check("a refused request: retry-without-pins; the next one: riding", (st, step("again")[0]["state"]) == ("retry-without-pins", "riding"), st)
    sw.write_text("", encoding="utf-8")
    st = step("switch")[0]["state"]
    sw.unlink()
    check("the kill switch: kill-switch; lifted: riding", (st, step("lifted")[0]["state"]) == ("kill-switch", "riding"), st)
    ts = view(m.data)["pins"][0]["state_ts"]
    m.px.stop()
    v0 = view(m.data)["pins"][0]
    m.restart()
    v1 = view(m.data)["pins"][0]
    check("stopped, and started again without a request: unknown, last known then; and riding after one", (v0["state"], v0["state_ts"], v1["state"], v1["state_ts"])
          == ("unknown", ts, "unknown", ts) and step("back")[0]["state"] == "riding", (v0, v1))
    m.stop()
except tp.CouldNotLook as e:
    print(f"COULD-NOT-LOOK: {e}")
    check("the proxies came up", False, e)
finally:
    tp.stop_all(PROCS)
    if check.failed or not check.passed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed or not check.passed else 0)
