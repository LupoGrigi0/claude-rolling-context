#!/usr/bin/env python3
"""`role: system` pages inside a turn (2026-12-26). Claude Code puts them there itself: task reminders, hooks that add text,
notes. Until now Ferry took roles to alternate strictly, so a turn with one was never "closed": every op on it failed, and
only `status` said so. A mind could believe a page private that was not.

  SHAPES   tests/fixtures/tags/system_turns.json: the shapes of real turns (counted in one mind's archive, no text) and of
           recorded requests. Each is made private and pinned, evicted, and stands on the wire again whole, every system page
           where it stood, in a body the API takes (api_fault: the published placement rules). CONTROL: bb795cf fails all.
  PLACES   positions nobody has seen: two in a row, after the last reply (empty content), between tool_use and result.
  SELECT   --last, --ord, --grep, open sets, hidden sets, a ring with a system page, a heartbeat followed by one.
  PRIVATE  the system pages of a private turn are private; a note that Claude Code repeats does not make another turn
           private, take another turn's index line, or count as another conversation's pin. Controls planted.
  TAIL     an interrupted turn in the kept tail does not keep the pins off the wire.
  MOVED    an earlier copy of a repeated note is gone, or a page of the turn itself: found by its other pages, or a receipt.
  NAMES    `add Private`, `add privat`, ...: refused by the CLI and by the proxy, with the right word.
  SAID     a failed `add private` or pin is an alarm that names the op; the CLI says that queued is not applied.
  PROXY    a real proxy: the recipe of docs/PRIVATE-PINS.md over two curations, a restart and a refused request.

Synthetic text only. Private temp root. Hark, 2026-12-26.
"""
import importlib.util
import json
import os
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
import _tags_min as mn  # noqa: E402
from _tags_s3 import Checker, Mind, find_run  # noqa: E402
from pagekey import hash_messages, page_keys  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-system-"))
PROCS = []
REAL = json.loads((REPO / "tests" / "fixtures" / "tags" / "system_turns.json").read_text(encoding="utf-8"))
NOTE = "Only you see that command's output; the user does not."          # the kind Claude Code repeats word for word
BEACON = "BEACON" + secrets.token_hex(8)


def system(text=NOTE):
    return {"role": "system", "content": text}


def turn(shape, mark="MARKSEL", note=NOTE):
    """A turn of this shape (the fixture's letters). -> its pages."""
    out, n = [], 0
    for t in shape.split():
        k = int(t[1:] or 1) if t[0] in "TR" else 0
        if t == "U":
            out.append(fx.user(f"{mark} ask"))
        elif t in ("S", "s"):
            out.append(system(note if t == "S" else []))
        elif t[0] == "T":
            n += 1
            out.append({"role": "assistant", "content": [fx.tool_use(f"toolu_{mark}_{n}_{i}", "Bash", command=f"step {n}") for i in range(k)]})
        elif t[0] == "R":
            out.append({"role": "user", "content": [fx.tool_result(f"toolu_{mark}_{n}_{i}", f"out {n}") for i in range(k)]})
        else:
            out.append(fx.assistant(f"{mark} done"))
    return out


def api_fault(ms):
    """What the API would refuse this body for, or None. A system page with content stands right behind a user message
    (others between them) and in front of an assistant's, or ends the request; one without content anywhere."""
    prev = None
    for i, m in enumerate(ms):
        c = m.get("content")
        if m["role"] == "system":
            if i == 0:
                return "a system message first"
            if c:
                after = next((x["role"] for x in ms[i + 1:] if x["role"] != "system"), None)
                if prev is None or prev["role"] != "user" or after == "user":
                    return f"a system message at {i} between {prev and prev['role']} and {after}"
            continue
        kinds = {b.get("type") for b in c} if isinstance(c, list) else set()
        if "tool_result" in kinds:
            uses = {b["id"] for b in ms[i - 1]["content"] if isinstance(b, dict) and b.get("type") == "tool_use"} if i else set()
            if {b["tool_use_id"] for b in c if b.get("type") == "tool_result"} != uses:
                return f"the results at {i} do not answer the message before"
        elif prev is not None and any(b.get("type") == "tool_use" for b in (prev["content"] if isinstance(prev["content"], list) else [])):
            return f"a tool_use without its result before {i}"
        if m["role"] == (prev or {}).get("role", "assistant"):
            return f"two {m['role']} messages in a row at {i}"
        prev = m
    return None


def load(tree):
    spec = importlib.util.spec_from_file_location(f"ft_{secrets.token_hex(3)}", str(Path(tree) / "proxy" / "ferry_tags.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


seq = [0]


def make(name, mod, **kw):
    seq[0] += 1
    return fx.make(root, f"{name}-{seq[0]}", cls=mod.Tags, trigger=2000000, target=1500000, **kw)


def do(t, data, msgs, *ops, cut=0, session="sess-rules"):
    """One request with `ops` in the spool; `cut` > 0: a curated prefix stands for msgs[:cut]. -> (decision, wire)."""
    for x in ops:
        seq[0] += 1
        ks = page_keys(msgs)
        if "last" in x["selector"] or "ord" in x["selector"]:
            a = int(str(x["selector"].get("ord", "1")).split("-")[0])
            b = int(str(x["selector"].get("ord", len(ks))).split("-")[-1])
            x = dict(x, expect={"n": len(ks), "key": ks[a - 1], "end_key": ks[b - 1]})
        fd = os.open(data / "tags.ops.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        os.write(fd, (json.dumps(dict(x, op_id=f"op-sy-{seq[0]:04d}", via="cli")) + "\n").encode())
        os.close(fd)
    pl = fx.payload(msgs)
    d = t.classify(msgs, hash_messages(msgs), "/v1/messages?beta=true", {"x-claude-code-session-id": session}, pl)
    t.consume(d, pl)
    cur = ([fx.user("=== ARCHIVED TURNS ==="), fx.assistant("ok")] + msgs[cut:]) if cut else msgs
    w = t.resolve(d, cur, lambda x: x)
    t.mark_seen(d, 200)
    return d, (w if w is not None else cur)


def receipts(data):
    p = data / "tags.receipts.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def op(verb, tag=None, **sel):
    return {"op": verb, **({"tag": tag} if tag else {}), "selector": sel}


try:
    before, sha, _i = tp.history_tree(root, "before", "SYSTEM PAGES INSIDE A TURN", "proxy/ferry_tags.py")
    check(f"control setup: the tree before, from history ({sha[:10]})", before is not None, sha)
    NOW, OLD = load(REPO), load(before)

    print("SHAPES")

    def shapes(mod, which):
        """-> {what went wrong: [shape, ...]}."""
        bad = {}
        for shape in which:
            t, data, _r, _a = make("shape", mod)
            g = turn(shape)
            h = fx.slab(2) + g + fx.slab(2, start=10) + [fx.user("go")]
            do(t, data, h)
            do(t, data, h, op("add", "private", grep="MARKSEL ask"), op("pin", grep="MARKSEL ask"))
            said = [x["outcome"] for x in receipts(data)]
            d, w = do(t, data, h, cut=4 + len(g))
            dec = t.curation_private(h, hash_messages(h), h) or {}
            for what, fault in (("not applied", said != ["applied"] * 2), ("not back whole", find_run(w, g) is None),
                                ("a body the API refuses", api_fault(w)), ("not wholly private", dec.get("idx") != list(range(4, 4 + len(g))))):
                if fault:
                    bad.setdefault(what, []).append((shape[:40], fault if isinstance(fault, str) else said))
        return bad
    n_real = sum(REAL["shapes"].values())
    bad = shapes(NOW, REAL["shapes"])
    check(f"{len(REAL['shapes'])} real shapes ({n_real} of {REAL['with_system']} counted turns with a system page): private and pinned, evicted, "
          "back whole with every system page where it stood, in a body the API takes", not bad, {k: v[:2] for k, v in bad.items()})
    bad = shapes(OLD, REAL["shapes"])
    check("CONTROL (must FAIL it): before, no op was applied to any of them", len(bad.get("not applied", ())) == len(REAL["shapes"]), {k: len(v) for k, v in bad.items()})
    ends = {}
    for name, roles in REAL["requests"].items():
        ms = [fx.user(f"w{i}") if r == "U" else system(f"note {i}") if r == "S" else fx.assistant(f"r{i}") for i, r in enumerate(roles)]
        h = fx.slab(2) + turn("U T1 R1 S A") + ms + ([fx.user("go")] if roles[-1] == "A" else [])
        t, data, _r, _a = make("request", NOW)
        do(t, data, h)
        do(t, data, h, op("pin", grep="MARKSEL ask"))
        _d, w = do(t, data, h, cut=9)
        ends[name] = (receipts(data)[-1]["outcome"], find_run(w, turn("U T1 R1 S A")) is not None, w[-1] is h[-1])
    check("the recorded requests, one ending in a system page and one with two user messages, as the kept tail: the pin rides, the end is untouched",
          all(x == ("applied", True, True) for x in ends.values()), ends)

    print("PLACES")
    for desc, shape, strict in (("two in a row", "U S S T1 R1 S S A", True), ("after the last reply, without content", "U T1 R1 S A s", True),
                                ("after the last reply, with content (the API refuses it)", "U A S", False),
                                ("between a tool_use and its result (the API refuses it)", "U T1 S R1 A", False)):
        g = turn(shape)
        h = fx.slab(2) + g + fx.slab(2, start=10) + [fx.user("go")]
        t, data, _r, alarms = make("place", NOW)
        do(t, data, h)
        do(t, data, h, op("pin", grep="MARKSEL ask"))
        _d, w = do(t, data, h, cut=4 + len(g))
        check(f"{desc}: it is part of its turn, and comes back where it stood", receipts(data)[-1]["outcome"] == "applied" and find_run(w, g) is not None
              and (api_fault(w) is None or not strict) and not alarms.raised, (receipts(data)[-1], alarms.raised))
    check("what is no closed turn stays none: two assistant pages in a row, a tool_use without its result, a turn without a reply",
          not any(NOW.is_closed(g, 0, len(g)) for g in (turn("U S A") + [fx.assistant("more")], turn("U S T1"), turn("U S"), turn("U S T1 R1 S"))))

    print("SELECT")
    TWO = fx.slab(2) + turn("U T1 R1 S A", "FIRST") + turn("U S T1 R1 S A", "SECOND") + [fx.user("go")]

    def fp(mod, x, h=TWO, **kw):
        t, data, _r, _a = make("select", mod, **kw)
        do(t, data, h)
        do(t, data, h, x)
        r = receipts(data)[-1]
        return str(r["outcome"]).split(" ")[0], [(f["key"], f["pages"]) for f in r.get("fp") or []]
    kk = page_keys(TWO)
    first, second = (kk[4], 5), (kk[9], 6)
    o = [fp(NOW, op("pin", last="1")), fp(NOW, op("pin", last="2")), fp(NOW, op("pin", ord="12-12")), fp(NOW, op("pin", grep="FIRST done")), fp(NOW, op("pin", grep=NOTE))]
    check("--last 1, --last 2, --ord on a page in the middle, --grep: whole turns, their system pages counted in; --grep finds words of a system page too",
          o == [("applied", x) for x in ([second], [first, second], [second], [first], [first, second])], o)
    oc = fp(OLD, op("pin", last="1"))
    check("CONTROL (must FAIL it): before, --last 1 took an older turn without one", oc[1] != [second], oc)
    ALL = turn("U S A", "ONLY1") + turn("U T1 R1 S A", "ONLY2") + [fx.user("go")]
    oc = fp(OLD, op("pin", last="1"), ALL)
    check("CONTROL: ... and in a history where each turn has one, there was no turn at all", oc[0].startswith("failed:no-such-last") and
          fp(NOW, op("pin", last="1"), ALL)[0] == "applied", oc)

    ring = fx.ring_group("1797138855841001")
    noted = [ring[0], system(), *ring[1:]]
    h = fx.slab(2) + turn("U T1 R1 S A", "WORK") + noted + fx.ring_group("1797138855841002") + [fx.user("go")]
    t, data, rows, _a = make("ring", NOW)
    d, w = do(t, data, h)
    check("a doorbell ring with a system page is not removed (that page can say something), and a row says why", find_run(w, noted) is not None
          and any(NOW.SYSTEM_IN_KIND in json.dumps(r) for r in rows.tags("kept")), [r["note"] for r in rows.tags("kept")])
    o = fp(NOW, op("pin", last="1"), h)
    check("... but it is no work of the mind's: --last 1 is the turn before it", o[1] == [(page_keys(h)[4], 5)], o)

    def hidden(mod):
        t, data, _r, _a = make("set", mod)
        g = turn("U S T1 R1 S A", "SETSEL")
        h = fx.slab(2) + g + fx.slab(2, start=10) + [fx.user("go")]
        do(t, data, h)
        do(t, data, h, op("add", "lore", grep="SETSEL ask"))
        _d, off = do(t, data, h, {"op": "ka-thunk", "set": "lore", "selector": {"grep": "x"}})
        lines = [json.loads(x) for f in (data / "archive").glob("*.jsonl") for x in f.read_text(encoding="utf-8").splitlines()] if (data / "archive").exists() else []
        _d, back = do(t, data, h, {"op": "re-thunk", "set": "lore", "selector": {"grep": "x"}})
        _d, mapped = do(t, data, h, cut=10)
        return any(m in off for m in g if m["role"] != "system"), api_fault(off), [(x["role"], x["content"]) for x in lines] == [
            (m["role"], m["content"]) for m in g], find_run(back, g) is not None
    o = hidden(NOW)
    check("a named set: hidden whole, the rest a body the API takes, every page archived in order, and back whole", o == (False, None, True, True), o)

    def beat(tail):
        rows_ = make("beat", NOW, block=fx.block_for(root, rules=[dict(mn.HB, prompt=mn.KA)]))
        t, data, rows, _a = rows_
        h = fx.slab(2) + turn("U S A", "GUIDE") + fx.slab(8, start=10) + [fx.user("go")]
        do(t, data, h)
        do(t, data, h, op("add", "for:heartbeat", grep="GUIDE ask"))
        h = h[:-1] + [fx.user("go"), fx.assistant("k"), fx.user(mn.KA)] + tail
        d, w = do(t, data, h)
        return w, h, [r["note"] for r in rows.of("tag") if "minimal" in r["note"]]
    w, h, _n = beat([])
    check("a heartbeat on a working set with a system page: minimal, the turn whole, in a body the API takes", len(w) == 4 and api_fault(w) is None, len(w))
    w, h, notes = beat([system()])
    check("a heartbeat that Claude Code put a system message after: FULL (it can say anything), and a row says why", len(w) == len(h)
          and any("a system message after the event" in x for x in notes), (len(w), notes))

    print("PRIVATE")
    mine, other = turn("U T1 R1 S A", "MINE"), turn("U T1 R1 S A", "OTHER")
    ha = fx.slab(1) + mine + [fx.user("go")]
    hb = fx.slab(1, start=30) + other + turn("U A", "PLAIN") + [fx.user("go")]       # the same note, the first of its kind here too

    def spread(mod):
        t, data, _r, _a = make("spread", mod)
        do(t, data, ha)
        do(t, data, ha, op("add", "private", grep="MINE ask"), op("pin", grep="MINE ask"))
        own = (t.curation_private(ha, hash_messages(ha), ha) or {}).get("idx")
        do(t, data, hb, session="sess-b")
        there = (t.curation_private(hb, hash_messages(hb), hb) or {}).get("idx")
        do(t, data, hb, op("add", "b", grep="OTHER ask"), session="sess-b")
        _d, w = do(t, data, hb, {"op": "ka-thunk", "set": "b", "selector": {"grep": "x"}}, session="sess-b")
        fp_ = receipts(data)[-2]["fp"][0]
        return own, there, "key" in fp_, "OTHER ask" not in json.dumps(w)
    o = spread(NOW)
    check("the private turn is private whole; the same note in another conversation is a line by size there, and nothing else: its turn "
          "is public, and a set with it can be hidden although a pin elsewhere has the note", o == ([2, 3, 4, 5, 6], [5], True, True), o)
    tree, prob = tp.plant_tree(root, "plant-alone", {"proxy/ferry_tags.py": [(
        "    return {i for (s, e) in segs for here in [hit.intersection(range(s, e))]\n", "    return {i for (s, e) in [] for here in [hit]  # PLANTED\n")]})
    oc = spread(load(tree))
    check("CONTROL (must FAIL it): without the rule the note makes the other turn private", not prob and oc[1] != [5], (prob, oc))
    tree, prob = tp.plant_tree(root, "plant-sys", {"proxy/ferry_tags.py": [(
        "if loc else set(keys) - set(notes))", "if loc else set(keys))  # PLANTED")]})
    oc = spread(load(tree))
    check("CONTROL (must FAIL it): counting the note as pinned keeps the set on the wire", not prob and oc[3] is False, (prob, oc))

    def late(mod):
        """Three turns with the same note are archived and indexed; then the middle one is made private. -> whose lines lose their words."""
        import curation as cur
        data_ = root / f"late-{secrets.token_hex(3)}"
        data_.mkdir()
        h = fx.slab(1) + turn("U T1 R1 S A", "ONE") + turn("U T1 R1 S A", "TWO") + turn("U T1 R1 S A", "THREE") + fx.slab(2, start=10) + [fx.user("go")]
        prefix = cur.FerryCurationProducer(data_dir=str(data_)).produce(h, 0, 17, "")
        t, data, _r, _a = fx.make(root, data_.name, cls=mod.Tags, trigger=2000000, target=1500000, prefix_text=lambda: prefix)
        do(t, data, h)
        do(t, data, h, op("add", "private", grep="TWO ask"))
        return sorted(int(p.split("#L")[1]) for p in t.private_pointers())
    o = late(NOW)
    check("made private after a curation: the lines of its own five pages, not the same note's in the turns beside it", o == [8, 9, 10, 11, 12], o)
    tree, prob = tp.plant_tree(root, "plant-lines", {"proxy/ferry_tags.py": [(
        "            out[i] = [p for p in out[i] if p in beside] or out[i]\n", "            pass  # PLANTED\n")]})
    oc = late(load(tree))
    check("CONTROL (must FAIL it): every turn with that note loses the note's line", not prob and oc == [6, 8, 9, 10, 11, 12, 16], (prob, oc))

    print("MOVED")
    LONG = turn("U T1 R1 S T1 R1 S A", "PINME")

    def moved(mod, how):
        """A turn with two notes is pinned and private; then one EARLIER copy of the note is gone (`one gone`), or a page of the turn
        itself (`a page gone`). -> (outcomes, is it on the wire whole, private pages, receipts pin-off-wire: off / key said, what
        `pinned_est` counts)."""
        t, data, _r, _a = make("moved", mod)
        first_ = turn("U T1 R1 S T1 R1 S A", "FIRST")
        h = first_ + LONG + turn("U T1 R1 S A", "LATER") + [fx.user("go")]
        do(t, data, h)
        do(t, data, h, op("pin", grep="PINME ask"), op("add", "private", grep="PINME ask"))
        kept = LONG
        if how == "one gone":
            first_ = first_[:3] + first_[4:]
        elif how == "own note gone":
            kept = LONG[:3] + LONG[4:]
        elif how == "a page gone":
            kept = LONG[:-1] + [fx.assistant("another end")]
        h = first_ + kept + turn("U T1 R1 S A", "LATER") + [fx.user("go")]
        n = len(first_)
        _d, w = do(t, data, h, cut=n + len(kept))
        dec = t.curation_private(h, hash_messages(h), h) or {}
        off = [(p["off"], "key" in p) for r in receipts(data) if r["op"] == "pin-off-wire" for p in r["pins"]]
        return ([r["outcome"] for r in receipts(data)[:2]], find_run(w, kept) is not None, set(range(n, n + len(kept))) <= set(dec.get("idx") or ()), off,
                t._pinned_est() > 0)
    OK2 = ["applied"] * 2
    for how, what in (("one gone", "an earlier copy of the note is gone, so its own have other numbers"), ("own note gone", "one of its own notes is gone")):
        o = moved(NOW, how)
        check(f"{what}: the pinned turn is found by its user and assistant pages: on the wire as it is now, private, counted", o == (OK2, True, True, [], True), o)
    o = moved(NOW, "a page gone")
    check("one of its assistant pages is another: not on the wire, still private, and a receipt says so (size only)", o[:4] == (OK2, False, True, [("wholly", False)]), o)
    tree, prob = tp.plant_tree(root, "plant-numbers", {"proxy/ferry_tags.py": [(
        "            return pos.find(keys, notes) if s is not None and isinstance(pos, Pos) else None\n", "            return None  # PLANTED\n")]})
    oc = moved(load(tree), "one gone")
    check("CONTROL (must FAIL it): found by the numbered keys alone it is off the wire", not prob and oc[1] is False, (prob, oc))
    numbers = tp.history_tree(root, "before-moved", "class Pos(dict)", "proxy/ferry_tags.py")[0]
    oc = moved(load(numbers), "one gone")
    check("CONTROL (must FAIL it): the tree before took it off the wire without a word", oc[1] is False and not oc[3], oc)

    def set_moved(own):
        """A hidden turn; then an earlier copy of the note is gone, or a note of its own. -> (is it off the wire, `returned` receipts)."""
        t, data, _r, _a = make("set-moved", NOW)
        first_ = turn("U T1 R1 S T1 R1 S A", "FIRST")
        h = first_ + LONG + turn("U T1 R1 S A", "LATER") + [fx.user("go")]
        do(t, data, h)
        do(t, data, h, op("add", "lore", grep="PINME ask"))
        do(t, data, h, {"op": "ka-thunk", "set": "lore", "selector": {"grep": "x"}})
        h = (first_ + LONG[:3] + LONG[4:] if own else first_[:3] + first_[4:] + LONG) + h[16:]
        _d, w = do(t, data, h)
        return "PINME ask" not in json.dumps(w), sum(r["op"] == "returned" for r in receipts(data))
    o = (set_moved(False), set_moved(True))
    check("a hidden turn stays hidden when only the notes' numbers move; with another note in it than was archived it is back on the wire, with a receipt",
          o == ((True, 0), (False, 1)), o)
    t, data, _r, _a = make("stranger", NOW)
    do(t, data, fx.slab(2) + LONG + [fx.user("go")])
    do(t, data, fx.slab(2) + LONG + [fx.user("go")], op("pin", grep="PINME ask"))
    hx = fx.slab(1, start=40) + LONG[:1] + turn("U T1 R1 S A", "OTHER")[1:-1] + [LONG[-1]] + fx.slab(2, start=50) + [fx.user("go")]
    do(t, data, hx, cut=7, session="sess-x")
    check("another conversation's turn that shares only its first and last page with the pin: no receipt there", not [r for r in receipts(data) if r["op"] == "pin-off-wire"],
          receipts(data)[-1])

    print("NAMES")
    import tagnames
    LIKE = {"private": ("Private", "PRIVATE", "privat", "private:", "privates", "pirvate", "pri-vate", "private:diary", "unprivate"),
            "pinned": ("Pinned", "pin", "pined", "pinend", "pinned."), "priority": ("Priority", "prioritty"), "synopsis-of:NAME": ("synopsis", "Synopsis-of:lore", "synopsys-of:lore")}
    OWN = ("lore", "for:heartbeat", "dnd-night", "planned", "notes", "private-notes", "synopsis-of:lore", "private", "pinned", "priority")
    check("names much like a reserved word are recognised, each as the right one; names of one's own are not", all(tagnames.meant(x) == w for w, xs in LIKE.items() for x in xs)
          and not any(tagnames.meant(x) for x in OWN), {x: tagnames.meant(x) for xs in (*LIKE.values(), OWN) for x in xs})

    def named(mod, *ops):
        t, data, _r, alarms = make("named", mod)
        h = fx.slab(2) + turn("U A", "MARKSEL") + [fx.user("go")]
        do(t, data, h)
        do(t, data, h, *ops)
        return [str(r["outcome"]).split(" ")[0] for r in receipts(data)], sorted(t.state["sets"]), [a[0] for a in alarms.raised], str(receipts(data)[-1]["outcome"])
    o = named(NOW, op("add", "Private", grep="MARKSEL ask"), op("add", "privat", grep="MARKSEL ask"), {"op": "set-open", "set": "private:", "selector": {"grep": "x"}})
    check("the proxy refuses them too, makes no set of that name, names the right word, and raises the alarm that the page is NOT private", o[0] == ["failed:near-reserved-tag"] * 3
          and not o[1] and len(o[2]) == 1 and "NOT private" in o[2][0] and "`private`" in o[3], o)
    o = named(NOW, op("add", "synopsis-of:nothing", grep="MARKSEL ask"), {"op": "frobnicate", "selector": {"grep": "x"}})
    check("a synopsis of an unknown set, and an op that Ferry does not know: an alarm", len(o[2]) == 1 and o[2][0] == "tags: an op was NOT applied", o)
    oc = named(load(numbers), op("add", "Private", grep="MARKSEL ask"))
    check("CONTROL (must FAIL it): before, `add Private` was applied: a set of that name", oc[0] == ["applied"] and oc[1] == ["Private"] and not oc[2], oc)
    t, data, _r, _a = make("old-set", NOW)
    h = fx.slab(2) + turn("U A", "MARKSEL") + [fx.user("go")]
    do(t, data, h)
    do(t, data, h, op("add", "lore", grep="MARKSEL ask"))
    t.state["sets"]["Private"] = t.state["sets"].pop("lore")   # made by an older Ferry
    do(t, data, h, op("rm", "Private", grep="MARKSEL ask"))
    check("a set of such a name from before can still be emptied", receipts(data)[-1]["outcome"] == "applied", receipts(data)[-1])

    print("TAIL")

    def tail(mod, stop):
        t, data, _r, alarms = make("tail", mod)
        g = fx.slab(1, tag="PINNED")
        h = fx.slab(2) + g + fx.slab(1, start=10) + stop + [fx.user("instead, do this")]
        do(t, data, h)
        do(t, data, h, op("pin", grep="PINNED 0"))
        _d, w = do(t, data, h, cut=6)
        return receipts(data)[-1]["outcome"], find_run(w, g) is not None, len(alarms.raised)
    for desc, stop in (("a message that was interrupted", [fx.user("do that")]), ("the same with a system page behind it", [fx.user("do that"), system([])])):
        o = tail(NOW, stop)
        check(f"{desc} and then another, in the kept tail: the pin rides, no alarm", o == ("applied", True, 0), o)
    oc = tail(OLD, [fx.user("do that")])
    check("CONTROL (must FAIL it): before, every pin stayed off the wire, with an alarm, as long as that pair stood there", oc == ("applied", False, 1), oc)

    print("SAID")

    def undone(mod, *ops, block=None):
        t, data, _r, alarms = make("undone", mod, **({"block": block} if block else {}))
        h = fx.slab(2) + turn("U A", "MARKSEL") + [fx.user("go")]
        do(t, data, h)
        do(t, data, h, *ops)
        return alarms.raised, receipts(data), data
    al, rr, data = undone(NOW, op("add", "private", grep=BEACON), op("pin", grep=BEACON))
    said_ = {a[1]["kind"]: a for a in al}
    check("an `add private` and a pin that failed: an alarm each, of kinds of their own, NOT private and NOT pinned, with the op and why, and none of the words",
          len(al) == 2 and sorted(said_) == ["tags-op-undone", "tags-private-undone"] and said_["tags-private-undone"][0].startswith("tags: a page is NOT private")
          and said_["tags-op-undone"][0].startswith("tags: a page is NOT pinned") and all("failed:no-match" in a[1]["ops"] for a in al)
          and all(sum(r["op_id"] in a[1]["ops"] for a in al) == 1 for r in rr) and BEACON not in json.dumps(al, default=str), al)
    al2, _rr, _d = undone(NOW, op("pin", grep=BEACON))
    check("a pin alone: NOT pinned", len(al2) == 1 and al2[0][0].startswith("tags: a page is NOT pinned"), al2)
    al3, _rr, _d = undone(NOW, op("add", "private", grep="MARKSEL ask"), op("pin", grep="MARKSEL ask"))
    check("applied ones: no alarm", not al3, al3)
    al4, rr4, _d = undone(NOW, op("pin", grep="MARKSEL ask"), block=fx.block_for(root, pin_budget_tokens=1))
    check("a pin refused for the budget has the budget's alarm, not two", rr4[-1]["outcome"] == "refused:budget" and len(al4) == 1 and "budget" in al4[0][0], al4)
    oc, _rr, _d = undone(OLD, op("add", "private", grep=BEACON))
    check("CONTROL (must FAIL it): before, only the receipt knew", not oc, oc)

    def cli(tree, *args, d=data):
        r = subprocess.run([sys.executable, str(Path(tree) / "proxy" / "ferry_tag.py"), "--data", str(d), *args], capture_output=True, text=True, timeout=60)
        return tp.unasked(args, r.returncode, r.stdout)
    rc, out = cli(REPO, "add", "private", "--grep", "MARKSEL ask")
    lines = out.splitlines()
    oid = out.split()[1].rstrip(":")
    check("the CLI's answer: queued, NOT applied, NOT private until then, and the exact command to ask", rc == 0 and lines[0].startswith(f"queued {oid}: NOT applied yet")
          and lines[1].strip() == f"python3 {REPO / 'proxy' / 'ferry_tag.py'} --data {data} status {oid}" and "NOT private" in lines[2], out)
    r = subprocess.run([sys.executable, *lines[1].split()[1:]], capture_output=True, text=True, timeout=60)
    rcs = {x: cli(REPO, *x) for x in (("add", "Private", "--grep", "x"), ("add", "privat", "--grep", "x"), ("set", "open", "pinnde"))}
    check("the CLI refuses a name much like a reserved word before it queues anything (exit 2)", all(rc_ == 2 for rc_, _o in rcs.values()), rcs)
    check("... and that command works as printed", r.returncode == 6 and "queued" in r.stdout, r.stdout + r.stderr)
    check("a pin's answer does not speak of private", "NOT private" not in cli(REPO, "pin", "--grep", "MARKSEL ask")[1])
    rc, out = cli(REPO, "status", rr[0]["op_id"])
    check("`status` of a failed one: exit 2, the receipt, and in plain words that the page is NOT private", rc == 2 and json.loads(next(x for x in out.splitlines() if x.startswith("{")))["op_id"] == rr[0]["op_id"]
          and out.startswith("NOT applied: the page is NOT private. The reason: failed:no-match."), out)
    oc = cli(before, "add", "private", "--grep", "MARKSEL ask")
    check("CONTROL (must FAIL it): before, one line that says it applies", "NOT" not in oc[1], oc)

    print("PROXY")
    OVER = {"on": False}
    rec = tp.Recorder(tokens_for_body=lambda ms: max(10500, len(json.dumps(ms)) // 4) if OVER["on"] else 1000)
    FILE = "\n".join(f"{BEACON} line {i} of my core file" for i in range(60))
    KEEP = [fx.user("keep the core file in view"),
            {"role": "assistant", "content": [fx.tool_use("toolu_keep", "Bash", command="echo KEEP-CORE-1; cat /core/CLAUDE.md")]},
            {"role": "user", "content": [fx.tool_result("toolu_keep", "KEEP-CORE-1\n" + FILE)]}, system(f"{NOTE} {BEACON} quoted by a hook"), fx.assistant("I have it.")]

    def work(n, tag):
        return [m for i in range(n) for m in (fx.user(f"{tag}{i} " + "lorem ipsum " * 45), {"role": "assistant", "content": [
            fx.tool_use(f"toolu_{tag}{i}", "Bash", command="x")]}, {"role": "user", "content": [fx.tool_result(f"toolu_{tag}{i}", "out")]}, system(), fx.assistant("ok"))]

    def recipe(name, tree):
        m = Mind(root, name, {"enabled": True, "kill_switch": str(root / "no-switch"), "capacity_margin_tokens": 1000}, rec, PROCS, tree=tree, trigger=10000, target=6000)
        bodies, o = [], {}

        def send():
            n = len(rec.got)
            m.send()
            bodies.extend(g["messages"] for g in rec.got[n:] if "count_tokens" not in g["path"])
            return bodies[-1]
        m.hist = work(2, "a") + KEEP + [fx.user("now mark it")]
        send()
        ids = [m.queue("add", "private", "--grep", "KEEP-CORE-1")[0], m.queue("pin", "--grep", "KEEP-CORE-1")[0]]
        m.hist += [fx.assistant("asked"), fx.user("on")]
        send()
        o["status"] = [m.status(i)[0] for i in ids]
        o["chars"] = (m.status(ids[1])[1].get("fp") or [{}])[0].get("chars")
        o["plain"] = [m.cli("status", i)[1].splitlines()[0] for i in ids]
        o["curated"], on = [], []
        for k in range(2):
            m.hist += [fx.assistant("k")] + work(16, f"w{k}") + [fx.user("more")]
            n = m.curations()
            OVER["on"] = True
            send()
            OVER["on"] = False
            o["curated"].append(tp.wait_until(lambda: m.curations() > n, timeout=60))
            time.sleep(1)                                 # (the row is written a moment before the prefix is ready)
            m.hist += [fx.assistant("k"), fx.user("after")]
            on.append(find_run(send(), KEEP) is not None)
            if k == 0:
                m.restart()
        rec.statuses[:] = [(400, b'{"type":"error","error":{"type":"invalid_request_error","message":"prompt is too long: 250000 tokens > 200000 maximum"}}')]
        m.hist += [fx.assistant("k")] + work(6, "z") + [fx.user("last")]
        try:
            send()
        except Exception as e:                            # (a 400 relayed to the client is no fault of the body)
            o["client"] = type(e).__name__
        rec.statuses[:] = []
        m.hist += [fx.assistant("k"), fx.user("end")]
        on.append(find_run(send(), KEEP) is not None)
        m.stop()
        leaks = []
        for p in m.data.rglob("*"):
            if p.is_file() and BEACON.encode() in p.read_bytes():
                rs = [json.loads(x) for x in p.read_text(encoding="utf-8").split("\n") if BEACON in x] if p.parent.name == "archive" else [{}]
                if not all(r.get("private") for r in rs):
                    leaks.append(p.name)
        o.update(on=on, faults=sorted({x for x in map(api_fault, bodies) if x}), more=max(json.dumps(b).count("KEEP-CORE-1\\n") for b in bodies), leaks=leaks)
        return o
    o = recipe("recipe", REPO)
    check("the recipe: applied; the size is the file's and a little more", o["status"] == [0, 0] and len(FILE) < (o["chars"] or 0) < len(FILE) + 900, (o, len(FILE)))
    check("`status` says it in one plain line first", o["plain"] == [f"applied: 1 turn, {o['chars']:,} characters, private; no index line has a word of them", f"applied: 1 turn, {o['chars']:,} characters, private and pinned"], o["plain"])
    check("over two curations, a restart and a refused request the page is there, whole and once, and every body is one the API takes",
          o["curated"] == [True, True] and o["on"] == [True] * 3 and not o["faults"] and o["more"] == 1, o)
    check("its words, the hook's quote of them in the system page included, are in no file but private archive records", not o["leaks"], o["leaks"])
    oc = recipe("recipe-before", before)
    check("CONTROL (must FAIL it): before, both ops failed, the page left the wire at the first curation, and its words were in the index",
          oc["status"] == [2, 2] and oc["on"][0] is False and "proxy-state.json" in oc["leaks"], oc)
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
