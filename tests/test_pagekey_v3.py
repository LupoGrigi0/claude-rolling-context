#!/usr/bin/env python3
"""Page key version 3: a page keeps its name when only the FORM of its message changes.

1. MEASURED, the reason for version 3: Claude Code sends the newest message as a list of one text
   block and the same message as a string on the next request. Version 2 hashed the two
   differently, so the page of the message just typed was renamed.
2. A PRECAUTION: a block that is only a reminder is ignored. Claude Code dropping such a block from
   an old message is UNOBSERVED (as of 2026-12-25: 10 sessions, about 640 request pairs, 2.1.353
   and 2.1.285). Version 2 left an empty block in the hash; if a block ever went, no stored chain
   would match and pins, hidden sets and private marks would lose their page.

drop() plays case 2 as it would look: without the block, and what is left as a plain string when it
is one text (the form of case 1). It is an assumption, not a recording.

Stores of versions 1 and 2 stay supported, and section 2 says so by name.

Played here on real proxies, from what the stub upstream received: the drop; upgrades
from version 2 and from version 1 (stores the older trees wrote themselves); rollbacks to both;
and, in process, whose keys move when several conversations share one store. CONTROLS are the
same stories on the trees from history: version 2 (the parent of the commit that brought
`v3_hashes`) and version 1 (the parent of the one that brought `_legacy_hashes`).

Run: python3 tests/test_pagekey_v3.py      (stdlib only)
"""
import importlib.util
import json
import os
import shutil
import signal
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import _tags_proxy as tp  # noqa: E402
from _tags_s3 import Mind, Checker, payload, pairs_ok, contains, summary_of, find_run  # noqa: E402
import pagekey  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-pagekey-v3-"))
os.environ.setdefault("ROLLING_CONTEXT_HOME", str(root / "rch"))
os.environ.setdefault("ROLLING_CONTEXT_LOG", str(root / "debug.log"))
PROCS = []
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))   # interrupted: the `finally` below stops the proxies
TRIG, TARG = 10000, 6000
FLAG = {"over": 0}
rec = tp.Recorder(tokens_for_body=lambda ms: max(FLAG["over"], len(json.dumps(ms)) // 4))


def th(n):
    return {"type": "thinking", "thinking": "", "signature": f"c2lnbmF0dXJl{n}" * 6}


def text(t):
    return {"type": "text", "text": t}


def rem(t="todo: 3 open"):
    return text(f"<system-reminder>\n{t}\n</system-reminder>")


def user(t, *blocks):
    return {"role": "user", "content": [*blocks, text(t)] if blocks else t}


def asst(*blocks):
    return {"role": "assistant", "content": list(blocks)}


def turns(n, tag, k0):
    """n closed groups with thinking; every third user turn has a reminder block beside the words."""
    out = []
    for i in range(n):
        out.append(user(f"{tag}-{i} " + "lorem ipsum " * 40, *([rem(f"note {i}")] if i % 3 == 0 else [])))
        out.append(asst(th(k0 + i), text(f"ok {tag}-{i}")))
    return out


def drop(hist):
    """What Claude Code would send if it left the reminder blocks out (unobserved, see above)."""
    out = []
    for m in hist:
        c = m["content"]
        if m["role"] == "user" and isinstance(c, list):
            left = [b for b in c if not (b["type"] == "text" and b["text"].startswith("<system-reminder>"))]
            if left and len(left) < len(c):
                m = dict(m, content=left[0]["text"] if len(left) == 1 and left[0]["type"] == "text" else left)
        out.append(m)
    return out


def strip(hist):
    return [dict(m, content=[b for b in m["content"] if b["type"] != "thinking"])
            if m["role"] == "assistant" else m for m in hist]


def more(hist, n):
    return hist + [asst(th(9000 + n), text(f"answer {n}")), user(f"next {n}")]


class Rig(Mind):
    def __init__(self, name, tree=REPO, block=None):
        super().__init__(root, name, block, rec, PROCS, tree=tree, trigger=TRIG, target=TARG)

    def ask(self, hist, over=False):
        """-> (the wire the stub received, injected?)."""
        n = len(self.rows("request"))
        FLAG["over"] = TRIG + 500 if over else 0
        tp.send(self.px.port, payload(hist), session="sess-v3")
        FLAG["over"] = 0
        tp.wait_until(lambda: len(self.rows("request")) > n)
        return rec.last["messages"], "injected" in tp.marks(self.rows("request")[-1])

    def curate(self, hist):
        ready = lambda: (self.root / self.name / "debug.log").read_text(encoding="utf-8").count("[BG] Compression ready")  # noqa: E731
        n = ready()
        out = self.ask(hist, over=True)
        return out + (tp.wait_until(lambda: ready() > n, timeout=60),)

    def move_to(self, tree):
        self.tree = Path(tree)
        self.restart()

    def entry(self):
        p = self.data / "proxy-state.json"
        return json.loads(p.read_text(encoding="utf-8"))[0] if p.exists() else {}


def landed(got, hist, n):
    """Injected, and the wire is the prefix pair and then EXACTLY the raw messages after the n matched."""
    wire, inj = got
    return inj and bool(summary_of(wire)) and wire[2:] == hist[n:] and pairs_ok(wire)


def load(tree, tag):
    """`tree`'s ferry_tags with ITS pagekey, beside the one under test."""
    def one(path, name):
        spec = importlib.util.spec_from_file_location(name, path)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m
    keep, pk = sys.modules["pagekey"], one(Path(tree) / "proxy" / "pagekey.py", f"pagekey_{tag}")
    sys.modules["pagekey"] = pk
    try:
        return one(Path(tree) / "proxy" / "ferry_tags.py", f"ferry_tags_{tag}"), pk
    finally:
        sys.modules["pagekey"] = keep


try:
    v2, sha2 = tp.history_tree_before(root, "v2", "v3_hashes", "proxy/server.py")
    v1, sha1 = tp.history_tree_before(root, "v1", "_legacy_hashes", "proxy/server.py")
    check(f"control trees from history: version 2 ({str(sha2)[:10]}), version 1 ({str(sha1)[:10]})",
          v2 is not None and v1 is not None, (sha2, sha1))
    H = turns(30, "t", 100) + [user("event")]

    # =============================================================================================
    print("\n1. a precaution: if the reminder blocks went")
    # =============================================================================================
    for name, tree in (("v2", v2), ("new", REPO)):
        m = Rig(f"drop-{name}", tree)
        ran = m.curate(H)[2]
        same = m.ask(more(H, 1))
        n = len(m.entry()["original_hashes"])
        h = drop(more(more(H, 1), 2))
        got = m.ask(h)
        if tree is REPO:
            check(f"injected as before, the tail exact (chain of {n})", ran and landed(same, more(H, 1), n) and landed(got, h, n))
            both = strip(more(h, 3))
            check("... and with the thinking gone as well (another model)", landed(m.ask(both), both, n))
        else:
            check("CONTROL (version 2 tree): the full raw history goes out", ran and same[1] and not got[1] and got[0] == h)
        m.stop()

    # The very next request after a curation: nothing has matched the entry yet, so what the landing and the
    # promotion stored is all there is. A chain of keepalives also needs its lineage, of the right version.
    HB = "[keepalive] nothing to do: reply ok " + "standing instructions " * 25
    idle = [x for i in range(30) for x in (user(HB, *([rem(f"n{i}")] if i % 3 == 0 else [])), asst(th(800 + i), text("ok")))]
    for name, hist, what in (("next", H, "distinct turns: version 3 hashes"),
                             ("next-idle", idle + [user("event")], "keepalives only: version 3 hashes and lineage")):
        m = Rig(name)
        ran = m.curate(hist)[2]
        h = drop(more(hist, 1))
        got = m.ask(h)
        n = len(m.entry()["original_hashes"])
        check(f"curated, and the blocks gone by the very next request ({what}): injected", ran and landed(got, h, n), n)
        if name == "next-idle":
            check("... and it is a chain only its lineage can prove", len(set(m.entry()["v3_hashes"])) == 2 and n > 6)
        m.stop()

    # =============================================================================================
    print("\n2. upgrades from stores the older trees wrote, and rollbacks to them")
    # =============================================================================================
    for ver, tree in ((2, v2), (1, v1)):
        def by_old(name):
            m = Rig(f"{name}-{ver}", tree)
            ran = m.curate(H)[2]
            return m, ran and m.ask(more(H, 1))[1], len(m.entry()["original_hashes"])

        m, ok, n = by_old("up")
        before = m.entry()
        check(f"from version {ver}: setup, the entry has no version 3 list" + (" but a version 2 one" if ver == 2 else ""),
              ok and "v3_hashes" not in before and ("match_hashes" in before) == (ver == 2), sorted(before))
        m.move_to(REPO)
        h = more(more(H, 1), 2)
        check(f"OLDER STORES STAY SUPPORTED: a version {ver} store still matches after the upgrade, no raw request",
              landed(m.ask(h), h, n))
        e, now = m.entry(), pagekey.hash_messages(h[:n])
        check("... the entry has all three lists, each under its own name",
              e["original_hashes"] == before["original_hashes"] == pagekey.legacy_hashes(h[:n], now)
              and e.get("match_hashes") == pagekey.v2_hashes(h[:n], now) and e.get("v3_hashes") == now
              and len({json.dumps(e[k]) for k in ("original_hashes", "match_hashes", "v3_hashes")}) == 3)
        check("... then the blocks go: injected", landed(m.ask(drop(h)), drop(h), n))
        m.move_to(tree)
        check(f"... ROLLBACK to version {ver}, the history as it was made: injected", landed(m.ask(h), h, n))
        m.stop()

        m, ok, n = by_old("up-and-drop")
        m.move_to(REPO)
        h = drop(more(more(H, 1), 2))
        check(f"from version {ver}, the blocks gone by the first request after the upgrade: injected (from the archive)",
              ok and landed(m.ask(h), h, n))
        m.stop()

    m = Rig("back")
    ran = m.curate(H)[2]
    h = more(H, 1)
    first = m.ask(h)
    n = len(m.entry()["original_hashes"])
    gone = drop(more(h, 2))
    ok = ran and landed(first, h, n) and landed(m.ask(gone), gone, n)
    m.move_to(v2)
    check("made by this version, the blocks dropped, ROLLBACK to version 2: injected", ok and landed(m.ask(gone), gone, n))
    m.move_to(v1)
    check("... to version 1, the history as it was made: injected", landed(m.ask(h), h, n))
    m.stop()

    # =============================================================================================
    print("\n3. what must not match: a message that is nothing but reminders")
    # =============================================================================================
    spec = importlib.util.spec_from_file_location("srv_v3", REPO / "proxy" / "server.py")
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)

    def stored(chain, before=()):
        s = srv.CompressionStore()
        e = s.add()
        hs, full = pagekey.hash_messages(chain), pagekey.hash_messages([*before, *chain])
        e.update(original_hashes=pagekey.legacy_hashes(chain, hs), match_hashes=pagekey.v2_hashes(chain, hs), v3_hashes=hs,
                 lineage=srv._lineage(pagekey.v2_hashes([*before, *chain], full), len(full)),
                 v3_lineage=srv._lineage(full, len(full)), prefix=[user("P")])
        return s

    def found(s, msgs):
        return s.find_match(pagekey.hash_messages(msgs), msgs)[1]

    only = {"role": "user", "content": [rem("standing orders")]}
    beat = [user("keepalive?"), asst(text("ok"))]
    chain = beat * 2 + [only, asst(text("read")), user("one more"), asst(text("ok"))]      # once: only, `read`, `one more`
    check("it is not counted as a turn that tells conversations apart",
          pagekey.hash_message(only) in pagekey.BLANK_HASHES and not srv._anchored(pagekey.hash_messages(chain)))
    s = stored(chain, before=[user("the first conversation"), asst(text("hello"))])
    check("... so such a chain is refused in another conversation and matched in its own",
          found(s, [user("another"), asst(text("hi"))] + chain + [user("go")]) == -1
          and found(s, [user("the first conversation"), asst(text("hello"))] + chain + [user("go")]) == 10)
    said, real, own = [], srv._lineage, [user("the first conversation"), asst(text("hello"))] + chain + [user("go")]
    srv.log.info, info = (lambda msg, *a: said.append(msg)), srv.log.info
    try:
        found(s, own)
        quick = [x for x in said if "[MATCH] slow" in x]
        srv._lineage = lambda *a: srv.time.sleep(0.06) or real(*a)
        found(s, own)
    finally:
        srv.log.info, srv._lineage = info, real
    check("a slow lineage check is one log line, a quick one none",
          not quick and sum("[MATCH] slow" in x for x in said) == 1, said)
    ks = pagekey.page_keys([only, asst(text("a")), {"role": "user", "content": [rem("other orders"), rem("b")]}])
    check("two of them stay two pages (the ordinal)", ks[0] != ks[2] and ks[0].split(".")[0] == ks[2].split(".")[0], ks)

    # The archive scan at load: every line some version hashes differently is read, whatever it starts with.
    def tr(k, *extra):
        return {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"toolu_{k}", "content": f"r{k}"}, *extra]}

    odd = [("a lone text as a list", {"role": "user", "content": [text("typed last")]}),
           ("a system message as a list", {"role": "system", "content": [text("a system note")]}),
           ("a reminder block behind a tool_result", tr(1, rem())),
           ("a local-command block behind a tool_result", tr(2, text("<local-command-stdout>x</local-command-stdout>"))),
           ("a deferred-tools block behind a tool_result", tr(3, text("<available-deferred-tools>x</available-deferred-tools>"))),
           ("a thinking block", asst(th(1), text("a reply")))]
    msgs = [m_ for _w, m_ in odd]
    now = pagekey.hash_messages(msgs)
    v1h, v2h = pagekey.legacy_hashes(msgs, now), pagekey.v2_hashes(msgs, now)

    def scanned(name, **entry):
        d = root / name
        (d / "archive").mkdir(parents=True)
        (d / "archive" / "archive_20261201.jsonl").write_text(
            "".join(json.dumps(dict(m_, archived_ts="t"), ensure_ascii=False) + "\n" for m_ in msgs), encoding="utf-8")
        (d / "proxy-state.json").write_text(json.dumps([dict(entry, original_hashes=v1h, prefix=[user("P")])]), encoding="utf-8")
        return srv.CompressionStore(persist_path=str(d / "proxy-state.json")).compressions[0]

    got = scanned("scan")
    for i, (what, _m) in enumerate(odd):
        check(f"archive scan: {what} is converted", v1h[i] != now[i] and got["v3_hashes"][i] == now[i]
              and got["match_hashes"][i] == v2h[i], (v1h[i], got["v3_hashes"][i], now[i]))
    got = scanned("scan-v2", match_hashes=v1h, rehash={"done": ["archive_20261201.jsonl"], "at": None})
    check("an unfinished scan of version 2 is not trusted: the files it had done are read for version 3",
          got["v3_hashes"] == now and got["match_hashes"] == v2h, got.get("rehash"))

    # =============================================================================================
    print("\n4. tags: a private group, a pin and a yeeted group whose reminder blocks go")
    # =============================================================================================
    BLOCK = {"enabled": True, "kill_switch": str(root / "no-switch"), "capacity_margin_tokens": 1000}

    def group(tag, k):
        return [user(f"{tag}-ASK please " + "q" * 200, rem(f"note for {tag}")), asst(th(k), text(f"{tag}-REPLY"))]

    PIN, PRIV, YEET, LATE = group("PIN", 11), group("PRIV", 12), group("YEET", 13), group("LATE", 14)
    TH = turns(2, "x", 200) + PIN + PRIV + YEET + LATE + turns(4, "y", 300) + [user("event")]
    BIG = TH + [asst(th(7), text("go on"))] + turns(24, "z", 400) + [user("event 2")]

    def story(name, first, then, view, late=False):
        m = Rig(name, first, BLOCK)
        m.ask(TH)
        ops = [m.queue(*a)[0] for a in (("pin", "--grep", "PIN-ASK"), ("add", "private", "--grep", "PRIV-ASK"),
                                        ("yeet", "--grep", "YEET-ASK"))]
        m.ask(TH)
        o = {"applied": [m.status(x)[1].get("outcome") for x in ops] == ["applied"] * 3}
        if then is not first:
            m.move_to(then)
        o["hidden"] = not contains(m.ask(view(BIG))[0], "YEET-REPLY")
        o["ran"] = m.curate(view(BIG))[2]
        h = more(BIG, 6)
        w, o["inj"] = m.ask(view(h))
        o["pin"] = find_run(w, view(PIN)) is not None
        o["shown"] = [x for x in ("PRIV-ASK", "PRIV-REPLY") if x in summary_of(w)]
        o["private_rows"] = summary_of(w).count("- [private, ")
        o["late"] = [x for x in ("LATE-ASK", "LATE-REPLY") if x in summary_of(w)]
        if late:                                          # archived with the block, made private without it
            m.queue("add", "private", "--now", "--grep", "LATE-ASK")
            m.ask(drop(more(h, 7)))
            o["after"] = [x for x in ("LATE-ASK", "LATE-REPLY") if x in summary_of(m.ask(drop(more(h, 7)))[0])]
        m.stop()
        return o

    def fine(o, late=("LATE-ASK", "LATE-REPLY")):
        return o["applied"] and o["ran"] and o["inj"] and o["late"] == list(late)

    o = story("t-drop", REPO, REPO, drop)
    check("the blocks go: still no gist of the private group, the pin rides, the yeeted group is hidden",
          fine(o) and not o["shown"] and o["pin"] and o["hidden"], o)
    o = story("t-drop-v2", v2, v2, drop)
    check("CONTROL (version 2 tree): the private words are in the index, the pin and the hiding are gone",
          fine(o) and "PRIV-ASK" in o["shown"] and not o["pin"] and not o["hidden"], o)
    for ver, tree in ((2, v2), (1, v1)):
        o = story(f"t-up-{ver}", tree, REPO, list)
        check(f"tagged under version {ver}, upgraded: all three keep their pages",
              fine(o) and not o["shown"] and o["pin"] and o["hidden"], o)
        o = story(f"t-back-{ver}", REPO, tree, list)
        # The version 1 tree predates the gist fix for reminder blocks: it writes a BLANK gist for every user
        # page that starts with one. So no LATE-ASK there, and a missing PRIV-ASK alone would prove nothing:
        # the two private pages must be there as `[private, N tokens]` rows.
        late = ("LATE-REPLY",) if ver == 1 else ("LATE-ASK", "LATE-REPLY")
        check(f"tagged under this version, ROLLED BACK to version {ver}: no gist of the private group, two `[private,` rows",
              fine(o, late) and not o["shown"] and o["private_rows"] == 2, o)
    o = story("t-up-drop", v2, REPO, drop)
    check("tagged under version 2, upgraded with the blocks already gone: the private group stays private, whole",
          fine(o) and not o["shown"], o)
    o = story("t-late", REPO, REPO, list, late=True)
    check("made private after its archived record lost the block: every gist line of it goes", fine(o) and o["after"] == [], o)

    # =============================================================================================
    print("\n5. one store, several conversations: whose keys move")
    # =============================================================================================
    from _tags_fixtures import make, ring_group
    # `ok` with thinking and `ok` without were two hashes in version 1 and are one now: the plain
    # replies are renumbered, and by how much depends on the conversation.
    A = [user("a0"), asst(th(1), text("ok")), user("a1"), asst(th(2), text("ok")),
         user("PINME my identity"), asst(text("ok")), user("PRIVME secret"), asst(text("ok")), user("go")]
    B = [user("b0"), asst(th(3), text("ok")), user("b1"), asst(text("ok")), user("go")]

    def spoken(mod, pk, name, order, frm):
        """A's pin and private mark in a store version `frm` wrote; then a request each, in `order`."""
        t, _d, _r, _a = make(root, name, cls=mod.Tags)
        ks = pagekey.legacy_page_keys(A) if frm == 1 else pagekey.page_keys_v2(A)
        st = t.state
        st["pins"] = {ks[4]: {"keys": ks[4:6], "tokens_est": 1}}
        st["bindings"] = {k: {"tags": ["pinned"], "pin": ks[4], "private": False} for k in ks[4:6]}
        st["bindings"].update({k: {"tags": ["private"], "private": True, "pointer": None} for k in ks[6:8]})
        if frm == 1:
            st.pop("page_keys", None)
        else:
            st["page_keys"] = frm
        if hasattr(t, "_note_older_keys"):
            t._note_older_keys(st)                        # what loading such a store does
        for who, msgs in order:
            hs = pk.hash_messages(msgs)
            d = t.classify(msgs, hs, "/v1/messages", {"x-claude-code-session-id": who}, payload(msgs))
            d.shape = "FULL"
            t.consume(d, payload(msgs))
        hs = pk.hash_messages(A)
        now = mod.Tags.page_keys_of(hs)
        dec = mod.private_decision(t.state["bindings"], A, hs, A)
        return t, now, [p["keys"] for p in t.state["pins"].values()] == [now[4:6]], (dec or {}).get("idx")

    import ferry_tags as ft
    for order, what in (((("sB", B), ("sA", A)), "another conversation first"), ((("sA", A), ("sB", B)), "its own first"),
                        ((("sB", B), ("sA", A), ("sF", A)), "then a fork of it under another session id")):
        t, now, pin, idx = spoken(ft, pagekey, f"who-{what[:9]}", order, 1)
        check(f"after an upgrade, {what}: the pin and the private mark are on their own pages",
              pin and idx == [6, 7] and all(k in t.state["bindings"] for k in now[4:8]), (pin, idx))
    o2, pk2 = load(v2, "v2")
    # The measured case: the newest message, then the same message on the next request.
    typed = [user("hello"), asst(text("hi")), {"role": "user", "content": [
        {"type": "text", "text": "a new message", "cache_control": {"type": "ephemeral"}}]}]
    later = typed[:2] + [user("a new message"), asst(text("answer")), user("go")]
    check("MEASURED: the newest message, a list, is the same page when it comes back as a string",
          pagekey.page_keys(typed)[2] == pagekey.page_keys(later)[2])
    check("CONTROL (version 2): it was renamed", pk2.page_keys(typed)[2] != pk2.page_keys(later)[2])
    _t, _now, pin, _idx = spoken(o2, pk2, "who-v2", (("sB", B), ("sA", A)), 1)
    check("CONTROL (version 2 tree): with the other conversation first the pin is lost", not pin)
    t, now, pin, idx = spoken(ft, pagekey, "who-wait", (("sB", B),), 1)
    check("... and until its conversation speaks nothing is moved for it", not pin and "unkeyed" in t.state
          and pagekey.legacy_page_keys(A)[4] in t.state["pins"])
    writes, keep = [], t.persist
    t.persist = lambda force=False: writes.append(force) or keep(force)
    d = t.classify(A, pagekey.hash_messages(A), "/v1/messages", {"x-claude-code-session-id": "sA"}, payload(A))
    t._rekey(d)
    one = len(writes)
    t._rekey(d)
    t.persist = keep
    check("moved once, written once", one == 1 and len(writes) == 1 and "unkeyed" not in t.state, (one, len(writes)))
    # With the kill switch on nothing is re-keyed: privacy is read straight from the older keys. A group with no
    # key in common with today's, so that no other page of it can give it away.
    P_ = [user("p0"), asst(text("x")), {"role": "user", "content": [text("PRIV ask")]}, asst(th(24), rem(), text("PRIV reply")),
          user("other"), asst(text("y")), user("go")]
    hs = pagekey.hash_messages(P_)
    for ver, ks in ((2, pagekey.page_keys_v2(P_)), (1, pagekey.legacy_page_keys(P_))):
        t, _d, _r, _a = make(root, f"switch-{ver}")
        t.state["bindings"] = {k: {"tags": ["private"], "private": True, "pointer": None} for k in ks[2:4]}
        dec = t.curation_private(P_, hs, P_)
        check(f"private marks of version {ver}, never re-keyed (kill switch on): exactly their pages are private",
              set(ks[2:4]).isdisjoint(pagekey.page_keys(P_)) and dec and not dec["all"] and dec["idx"] == [2, 3], dec)
    # An open set's start and a kind's instances have only their own key to go by.
    K = ring_group("n1") + ring_group("n2") + [user("start here", rem()), asst(text("begun")), user("more"), asst(text("done")), user("go")]
    k3, k2 = pagekey.page_keys(K), pagekey.page_keys_v2(K)

    def seen_by(t):
        d = t.classify(K, pagekey.hash_messages(K), "/v1/messages?beta=true", {"x-claude-code-session-id": "sK"}, payload(K))
        t._rekey(d)
        t.mark_seen(d, 200)
        return t.state["kinds"].get("doorbell-ring") or {}

    t, _d, _r, _a = make(root, "kinds-now")
    want = json.loads(json.dumps(seen_by(t)))
    as_v2 = json.dumps(t.state["kinds"])
    for a, b in zip(k3, k2):
        as_v2 = as_v2.replace(f'"{a}"', f'"{b}"')
    t, _d, _r, _a = make(root, "kinds-v2")
    t.state.update(kinds=json.loads(as_v2), page_keys=2,
                   sets={"s": dict(ft.Tags._new_set(), state="open", open_from=k2[4])})
    t._note_older_keys(t.state)
    listed = set((t.state.get("unkeyed") or {}).get("keys", []))
    got = seen_by(t)
    check("setup: two rings, counted under keys that version 2 made differently",
          want.get("count") == 2 and set(want["counted"]) == {k3[0], k3[2]} and {k2[0], k2[2], k2[4]} <= listed
          and {k2[0], k2[2], k2[4]}.isdisjoint(k3), (want, listed))
    check("a kind's instances of version 2 are the same instances: not counted, not fired again",
          got.get("count") == 2 and got["counted"] == want["counted"] and len(got["fired"]) == len(want["fired"]), (got, want))
    check("an open set of version 2 still starts at its page", t.state["sets"]["s"]["open_from"] == k3[4],
          t.state["sets"]["s"]["open_from"])
    # A rollback to version 1, a pin and a hidden set made there, and the upgrade: that Ferry left `page_keys: 3`.
    lone = {"role": "user", "content": [text("PINME")]}
    D = [user("d0"), asst(th(21), text("ok")), lone, asst(th(22), text("PIN reply")),
         user("SETME", rem()), asst(text("SET reply")), user("go")]
    lk, now = pagekey.legacy_page_keys(D), pagekey.page_keys(D)
    t, _d, _r, _a = make(root, "rolled-back")
    t.state["pins"] = {lk[2]: {"keys": lk[2:4], "tokens_est": 1}}
    t.state["bindings"] = {k: {"tags": ["pinned"], "pin": lk[2], "private": False} for k in lk[2:4]}
    t.state["sets"] = {"s": {"state": "thunked", "groups": {lk[4]: {"keys": lk[4:6], "hidden": True}},
                             "members": {k: "withheld" for k in lk[4:6]}}}
    for who, msgs in (("sB", B), ("sD", D)):
        d = t.classify(msgs, pagekey.hash_messages(msgs), "/v1/messages", {"x-claude-code-session-id": who}, payload(msgs))
        t._rekey(d)
    st = t.state
    check("made under version 1 after a rollback, then upgraded: the pin and the set are on their pages",
          "unkeyed" not in st and lk[2] != now[2] and lk[4] != now[4]
          and {k: p["keys"] for k, p in st["pins"].items()} == {now[2]: now[2:4]}
          and set(st["bindings"]) == set(now[2:4]) and all(b["pin"] == now[2] for b in st["bindings"].values())
          and {k: g["keys"] for k, g in st["sets"]["s"]["groups"].items()} == {now[4]: now[4:6]}
          and set(st["sets"]["s"]["members"]) == set(now[4:6]), (st["pins"], st["bindings"], st["sets"]))
    # `ok` with no thinking is .1 in version 1 and .2 today; today's .1 is another page, and that one is private.
    E = [user("e0"), asst(th(23), text("ok")), lone, asst(text("ok")), user("go")]
    lk, now = pagekey.legacy_page_keys(E), pagekey.page_keys(E)
    t, _d, _r, _a = make(root, "rolled-back-2")
    t.state["pins"] = {lk[2]: {"keys": lk[2:4], "tokens_est": 1}}
    t.state["bindings"] = {k: {"tags": ["private"], "private": True, "pointer": None} for k in now[0:2]}
    d = t.classify(E, pagekey.hash_messages(E), "/v1/messages", {"x-claude-code-session-id": "sE"}, payload(E))
    t._rekey(d)
    dec = ft.private_decision(t.state["bindings"], E, pagekey.hash_messages(E), E)
    check("... but never by renaming a key that names another page today: its private mark stays where it is",
          lk[3] == now[1] and all(t.state["bindings"].get(k, {}).get("private") for k in now[0:2])
          and dec and {0, 1} <= set(dec["idx"]) and t.state["pins"][lk[2]]["keys"] == lk[2:4], (t.state["bindings"], dec))
    # The first page of a conversation has reminder blocks: its older hash is still the same head.
    t, _d, _r, _a = make(root, "head")
    C = [user("hello", rem("instructions"))] + turns(4, "c", 700) + [user("go")]
    hd = {"x-claude-code-session-id": "sC"}
    d = t.classify(C, pagekey.hash_messages(C), "/v1/messages", hd, payload(C))
    old_h = pagekey.v2_hashes(C, pagekey.hash_messages(C))
    t.state["ledger"][d.owner] = {"head": old_h[0], "last_full_n": len(C), "next_ord": 1, "counts": {x: 9 for x in old_h}}
    d = t.classify(C, pagekey.hash_messages(C), "/v1/messages", hd, payload(C))
    check("the seen ledger of version 2: same head, no history-rewrite, no page new", old_h[0] != d.head
          and not d.rewrite and not d.reset and not d.new_idx, (d.rewrite, d.reset, d.new_idx))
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
