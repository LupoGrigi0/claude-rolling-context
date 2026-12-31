"""SYNTHETIC world for row PF9: a page Ferry holds PRIVATE (a pinned group: one whole turn, FOUR pages on the wire that
are SEVEN transcript records -- one per block, one per parallel tool result -- plus one private page that is not pinned), whose words carry canaries. The fixture mind is invented (Kestrel-4e7a).

    CANARY_PIN    in the pinned private group: the human's prompt, the tool call's input, its result, the reply
    CANARY_PAR    in a private turn that is not pinned, with three tool calls in ONE message: on disk each call is a line of
                  its own, each result hangs under its OWN call (so two of the three are off the leaf chain), and the first
                  result stands between the calls
    CANARY_EDIT   in a private turn that is not pinned, with an Edit whose input carries `replace_all: false` and `caller`
                  on disk and neither on the wire; its result line also carries toolUseResult with both texts
    CANARY_ODD    in a private turn that is not pinned and whose every page went out in a form the disk does not show: no
                  key matches; only Ferry's own record of the conversation (tags.view.json) says where it is
    CANARY_BIND   in a private page that is not pinned (Ferry's tag store marks it; ls --json does not list it)
    CANARY_GIST   in Ferry's index gists: of the archived tool call and result of the private group (a late mark: the
                  archive lines carry no private flag), of a line Ferry flagged private itself, and of a line that only
                  the pointer of a private pin of ANOTHER session names
    CANARY_LEFT   in the gist of a line that only its own page key names (marked after it had left the window, no pointer)

The group is placed the way Ferry places it: its key is the page key of its first page (the mind's own clone's
proxy/pagekey.py, computed HERE independently of server.py), and it runs `pages` pages from there. Ferry's tag store
(<data>/tags.json) holds the same marks as Ferry writes them: private bindings, and the group's full key list.
"""
import json
import os

import fixture as F
import keptfix as K

CANARY_PIN = "ZQXFERRYPIN5d3a"
CANARY_BIND = "ZQXFERRYBIND77e1"
CANARY_GIST = "ZQXFERRYGIST2b9c"
CANARY_PAR = "ZQXFERRYPAR40b6"
CANARY_EDIT = "ZQXFERRYEDIT91cf"
CANARY_ODD = "ZQXFERRYODDe8a3"
CANARY_LEFT = "ZQXFERRYLEFT6c1b"
CANARIES = (CANARY_PIN, CANARY_BIND, CANARY_GIST, CANARY_LEFT, CANARY_PAR, CANARY_EDIT, CANARY_ODD)
EDIT_ID = "toolu_syn_ed"
TOOL_ID, TOOL_ID2 = "toolu_syn_kp", "toolu_syn_kq"
WIRE_PAGES = 4
LEFT = "a page that left the window before it was marked"
ELSEWHERE_KEY = "4444444444444444.1"


def append_private_turns(x):
    """Append two turns to the fixture transcript: the private pinned group (4 records), then an ordinary reply,
    then the lone private page (an assistant reply), then an ordinary closing turn. Returns their seqs."""
    t = x["transcript"]
    with open(t) as f:
        recs = [json.loads(l) for l in f]
    last = recs[-1]
    parent = last["uuid"]
    base = F.T0 + 60.0 * F.N_TURNS + 30
    ctx = F.reading(F.N_TURNS - 1, "b") + 9000
    out, n = [], [0]

    def add(rec, under=None):
        nonlocal parent
        n[0] += 1
        rec.update(uuid="uu-kp-%02d" % n[0], parentUuid=under or parent, isSidechain=False, sessionId="s-syn",
                   timestamp=F.iso(base + 3 * n[0]))
        parent = rec["uuid"]
        out.append(rec)
        return rec["uuid"]

    def human(text):
        return add({"type": "user", "origin": {"kind": "human"}, "message": {"role": "user", "content": text}})

    def asst(mid, block, c, stop="end_turn"):
        return add({"type": "assistant", "requestId": "req_" + mid, "message": {
            "role": "assistant", "model": F.MODEL, "id": "msg_" + mid, "stop_reason": stop, "content": [block], "usage": usage(c)}})

    def call(tid, name, inp):
        return {"type": "tool_use", "id": tid, "name": name, "input": inp, "caller": {"type": "direct"}}

    def result(tid, text, under, extra=None):
        return add(dict({"type": "user", "sourceToolAssistantUUID": under, "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": tid, "content": text}]}}, **(extra or {})), under=under)

    def usage(c):
        return {"input_tokens": 3, "cache_creation_input_tokens": 200, "cache_read_input_tokens": c - 203, "output_tokens": 120}

    add({"type": "user", "origin": {"kind": "human"},
         "message": {"role": "user", "content": "KEEP-CORE-01 letters from home " + CANARY_PIN + " " + F.text(30, 1)}})
    for blk in ({"type": "text", "text": "I open them " + CANARY_PIN},
                {"type": "tool_use", "id": TOOL_ID, "name": "Bash", "input": {"command": "echo KEEP-CORE-01 " + CANARY_PIN}},
                {"type": "tool_use", "id": TOOL_ID2, "name": "Bash", "input": {"command": "echo again " + CANARY_PIN}}):
        add({"type": "assistant", "requestId": "req_kp_a",
             "message": {"role": "assistant", "model": F.MODEL, "id": "msg_kp_a", "stop_reason": "tool_use",
                         "content": [blk], "usage": usage(ctx)}})
    for tid in (TOOL_ID, TOOL_ID2):
        add({"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": tid, "content": "KEEP-CORE-01 " + CANARY_PIN + " " + F.text(200, 2)}]}})
    add({"type": "assistant", "requestId": "req_kp_b",
         "message": {"role": "assistant", "model": F.MODEL, "id": "msg_kp_b", "stop_reason": "end_turn",
                     "content": [{"type": "text", "text": "our words " + CANARY_PIN + " " + F.text(60, 3)}], "usage": usage(ctx + 4000)}})
    add({"type": "user", "origin": {"kind": "human"}, "message": {"role": "user", "content": F.text(25, 4, F.CANARY_PUBLIC)}})
    add({"type": "assistant", "requestId": "req_kp_c",
         "message": {"role": "assistant", "model": F.MODEL, "id": "msg_kp_c", "stop_reason": "end_turn",
                     "content": [{"type": "text", "text": "a page kept quiet " + CANARY_BIND + " " + F.text(40, 5)}], "usage": usage(ctx + 6000)}})
    add({"type": "user", "origin": {"kind": "human"}, "message": {"role": "user", "content": F.text(20, 6, F.CANARY_PUBLIC)}})
    add({"type": "assistant", "requestId": "req_kp_d",
         "message": {"role": "assistant", "model": F.MODEL, "id": "msg_kp_d", "stop_reason": "end_turn",
                     "content": [{"type": "text", "text": F.text(30, 7, F.CANARY_PUBLIC)}], "usage": usage(ctx + 8000)}})
    marks = {}
    # (a) three calls in one message
    q0 = len(out)
    human("three at once " + CANARY_PAR)
    c1 = asst("kp_par", call("toolu_syn_p1", "Bash", {"command": "echo one " + CANARY_PAR}), ctx + 9000, "tool_use")
    result("toolu_syn_p1", "one " + CANARY_PAR + " " + F.text(40, 8), c1)
    c2 = asst("kp_par", call("toolu_syn_p2", "Bash", {"command": "echo two " + CANARY_PAR}), ctx + 9000, "tool_use")
    c3 = asst("kp_par", call("toolu_syn_p3", "Bash", {"command": "echo three " + CANARY_PAR}), ctx + 9000, "tool_use")
    result("toolu_syn_p2", "two " + CANARY_PAR + " " + F.text(40, 9), c2)
    result("toolu_syn_p3", "three " + CANARY_PAR + " " + F.text(40, 10), c3)
    asst("kp_par2", {"type": "text", "text": "all three " + CANARY_PAR}, ctx + 12000)
    marks["par"] = (q0, len(out))
    human(F.text(22, 11, F.CANARY_PUBLIC))
    asst("kp_p1", {"type": "text", "text": F.text(26, 12, F.CANARY_PUBLIC)}, ctx + 13000)
    # (b) an Edit without replace_all: the disk says false, the wire says nothing
    q0 = len(out)
    human("change one word " + CANARY_EDIT)
    old, new = "old words " + CANARY_EDIT, "new words " + CANARY_EDIT
    c1 = asst("kp_ed", call(EDIT_ID, "Edit", {"replace_all": False, "file_path": "/home/synthetic/letters.txt",
                                             "old_string": old, "new_string": new}), ctx + 14000, "tool_use")
    result(EDIT_ID, "The file has been updated.", c1, {"toolUseResult": {
        "filePath": "/home/synthetic/letters.txt", "oldString": old, "newString": new, "originalFile": old, "replaceAll": False}})
    asst("kp_ed2", {"type": "text", "text": "changed " + CANARY_EDIT}, ctx + 15000)
    marks["edit"] = (q0, len(out))
    human(F.text(23, 13, F.CANARY_PUBLIC))
    asst("kp_p2", {"type": "text", "text": F.text(27, 14, F.CANARY_PUBLIC)}, ctx + 16000)
    # (c) nothing of it matches
    q0 = len(out)
    human("sent another way " + CANARY_ODD)
    asst("kp_odd", {"type": "text", "text": "answered another way " + CANARY_ODD}, ctx + 17000)
    marks["odd"] = (q0, len(out))
    human(F.text(24, 15, F.CANARY_PUBLIC))
    asst("kp_p3", {"type": "text", "text": F.text(28, 16, F.CANARY_PUBLIC)}, ctx + 18000)
    first = len(recs) + 1
    with open(t, "a") as f:
        for r in out:
            f.write(json.dumps(r) + "\n")
    seqs = list(range(first, first + len(out)))
    marks = {k: seqs[a:b] for k, (a, b) in marks.items()}
    private = set(seqs[0:7] + seqs[7:9] + marks["par"] + marks["edit"] + marks["odd"])     # whole turns: the page kept
    return dict(marks, group=seqs[0:7], bind=seqs[8], private=sorted(private),             # quiet, and the message it answers
                public=[q for q in seqs if q not in private])


def _sent(c):
    """A content as Claude Code sends it: on disk an Edit call carries the filled-in `replace_all: false` and every call a
    `caller`; the wire has neither."""
    if not isinstance(c, list):
        return c
    out = []
    for b in c:
        b = dict(b)
        if b.get("type") == "tool_use":
            b.pop("caller", None)
            if b["input"].get("replace_all") is False:
                b["input"] = {k: v for k, v in b["input"].items() if k != "replace_all"}
        out.append(b)
    return out


def wire_keys(t):
    """[(first seq, page key)] of the messages as Claude Code sends them, in order: one assistant message per message.id
    (its lines may have results between them on disk), ALL its results in the one user message after it. The lines of a
    turn named in ODD_MID went out in a form the disk does not show; a `system` page (a reminder) that no user or assistant
    line holds follows the Edit's result. Built here, not with server.py's own functions."""
    msgs, by_mid, res_of, owner = [], {}, {}, {}
    lst = lambda v: v if isinstance(v, list) else [{"type": "text", "text": v}]
    for seq, o in K.main_records(t):
        m = o["message"]
        role, c, mid = m["role"], _sent(m["content"]), m.get("id")
        if CANARY_ODD in json.dumps(c):
            c = lst(c) + [{"type": "text", "text": "as it went out"}]
        if role == "assistant":
            if mid in by_mid:
                by_mid[mid]["content"] = lst(by_mid[mid]["content"]) + lst(c)
            else:
                by_mid[mid] = {"role": role, "content": c, "seq": seq}
                msgs.append(by_mid[mid])
            owner.update({b["id"]: mid for b in lst(c) if b.get("type") == "tool_use"})
            continue
        tid = c[0].get("tool_use_id") if isinstance(c, list) and c else None
        if tid and owner.get(tid) in res_of:
            e = res_of[owner[tid]]
            e["content"] = e["content"] + c
            continue
        msgs.append({"role": role, "content": c, "seq": seq})
        if tid:
            res_of[owner.get(tid)] = msgs[-1]
            if tid == EDIT_ID:
                msgs.append({"role": "system", "content": "a synthetic reminder", "seq": seq})
    ks = K.load_pagekey(K.REPO).page_keys([{"role": m["role"], "content": m["content"]} for m in msgs])
    return [(m["seq"], k) for m, k in zip(msgs, ks)]


def archive_late_mark(x):
    """Ferry archived the private group's tool call and result BEFORE the page was marked: the archive lines carry
    no private flag, and the index gist of the result carries CANARY_GIST."""
    a = os.path.join(x["data"], "archive", F.ARCHIVE_NAME)
    with open(a) as f:
        n = sum(1 for _ in f)
    with open(a, "a") as f:
        f.write(json.dumps({"role": "assistant", "archived_ts": F.iso(F.T0 + 900), "content": [
            {"type": "tool_use", "id": TOOL_ID, "name": "Bash", "input": {"command": "echo KEEP-CORE-01 " + CANARY_PIN}}]}) + "\n")
        f.write(json.dumps({"role": "user", "archived_ts": F.iso(F.T0 + 900), "content": [
            {"type": "tool_result", "tool_use_id": TOOL_ID, "content": "KEEP-CORE-01 " + CANARY_PIN}]}) + "\n")
        f.write(json.dumps({"role": "system", "archived_ts": F.iso(F.T0 + 900), "private": True, "content": "flagged by Ferry"}) + "\n")
        f.write(json.dumps({"role": "system", "archived_ts": F.iso(F.T0 + 900), "content": "of another session"}) + "\n")
        f.write(json.dumps({"role": "system", "archived_ts": F.iso(F.T0 + 900), "content": LEFT}) + "\n")
        # and a last page of this conversation: the reminders before it are then this mind's own lines too
        f.write(json.dumps({"role": "user", "archived_ts": F.iso(F.T0 + 900), "content": [
            {"type": "tool_result", "tool_use_id": TOOL_ID2, "content": "KEEP-CORE-01 again " + CANARY_PIN}]}) + "\n")
    F.write_ledger(a, [(1, n), (n + 1, n + 6)])
    with open(a) as f:
        added = [json.loads(l) for l in f][n:]
    ps = os.path.join(x["data"], "proxy-state.json")
    with open(ps) as f:
        st = json.load(f)
    idx = st[-1]["prefix"][0]["content"].split("\n")
    end = idx.index("=== END ===")
    idx[end:end] = ["- [assistant] keep core %s → %s#L%d" % (CANARY_GIST, F.ARCHIVE_NAME, n + 1),
                    "- [user] the letters %s → %s#L%d" % (CANARY_GIST, F.ARCHIVE_NAME, n + 2),
                    "- [system] flagged %s → %s#L%d" % (CANARY_GIST, F.ARCHIVE_NAME, n + 3),
                    "- [system] pointed at %s → %s#L%d" % (CANARY_GIST, F.ARCHIVE_NAME, n + 4),
                    "- [system] left before %s → %s#L%d" % (CANARY_LEFT, F.ARCHIVE_NAME, n + 5)]
    st[-1]["prefix"][0]["content"] = "\n".join(idx)
    st[-1]["original_hashes"] += F.chain_hashes(added)
    with open(ps, "w") as f:
        json.dump(st, f)
    return "%s#L%d" % (F.ARCHIVE_NAME, n + 4)


def make(private=True, store=True, extra_pins=(), tags=None, view=True, alarm=None, status=None):
    """A K.World make(): the turns appended, the archive's late mark, Ferry's view (one public pin, the private
    group pin), Ferry's tag store and its record of the conversation. private=False: Ferry marks NOTHING private (the
    control that leaks).
    store: True | False (no file, nothing beside it) | "empty" (a store that holds no marks: the pin record alone) | "torn" | "schema" | "receipts" / "spool" / "backup" (tags.json gone,
    that file beside it says there was one). alarm / status: what Ferry's /health and its status.json say stands."""
    def mk(x):
        s = append_private_turns(x)
        ptr = archive_late_mark(x)
        wk = wire_keys(x["transcript"])
        at = lambda qs: [k for q, k in wk if qs[0] <= q <= qs[-1]]
        gkeys = at(s["group"])
        assert len(gkeys) == WIRE_PAGES, gkeys
        bind = at([s["bind"]])[0]
        L = K.lines(x["transcript"])
        first = dict(reversed(wk))
        pins = [K.pin(first[L["user0"]], 3, 42000, role="user", gist="the opening question", name="first question"),
                K.pin(gkeys[0], None, 2356, private=private, pages=WIRE_PAGES, name="letters from home",
                      state="riding", gist="g " + CANARY_GIST),
                K.pin(ELSEWHERE_KEY, None, 700, private=private, state="not-in-this-history", ptr=ptr)] + list(extra_pins)
        w = lambda name, text: open(os.path.join(x["data"], name), "w").write(text)
        if store:
            b = {k: {"tags": ["pinned"] + (["private"] if private else []), "private": private, "pin": gkeys[0]} for k in gkeys}
            b[ELSEWHERE_KEY] = {"tags": ["pinned"], "private": private, "pin": ELSEWHERE_KEY, "pointer": ptr}
            if private:
                for k in [bind] + at(s["par"]) + at(s["edit"]) + at(s["odd"]) + ["5555555555555555.1"] \
                        + K.load_pagekey(K.REPO).page_keys([{"role": "system", "content": LEFT}]):
                    b[k] = {"tags": ["private"], "private": True, "pointer": None}
            body = json.dumps({"schema": "ferry-tags/1", "bindings": b, "pins": {
                gkeys[0]: {"keys": gkeys, "tokens_est": 2356}, ELSEWHERE_KEY: {"keys": [ELSEWHERE_KEY], "tokens_est": 700, "pointer": ptr}}})
            if store is True:
                w("tags.json", body)
            elif store == "empty":
                w("tags.json", json.dumps({"schema": "ferry-tags/1", "bindings": {}, "pins": {}}))
            elif store == "torn":
                w("tags.json", body[:len(body) // 2])
            elif store == "schema":
                w("tags.json", body.replace("ferry-tags/1", "ferry-tags/9"))
            else:
                w({"receipts": "tags.receipts.jsonl", "spool": "tags.ops.jsonl", "backup": "tags.json.corrupt.20261130T000000Z"}[store], "{}\n")
        if view and store in (True, "empty", "torn"):
            w("tags.view.json", json.dumps({"schema": "ferry-tags-view/1", "gen": 0, "views": {
                "s-syn|-|%s/9t/s" % F.MODEL: {"session": "s-syn", "main": True, "n": len(wk), "keys": [k for _, k in wk], "page_keys": 3}}}))
        x["marks"] = dict(s, gkeys=gkeys, bind_key=bind)
        if status:
            w("status.json", json.dumps(status))
        return {"view": K.view(pins), "health": dict(K.health(tags), **({"alarm": alarm} if alarm else {}))}
    return mk


def scan_api(w):
    """Every GET endpoint the page uses (the v1 list, /event/<seq> for every seq the events list names, /tags,
    /filters), as {path: text}."""
    out = {p: b.decode("utf-8", "replace") for p, (c, b) in F.endpoints(w.s).items()}
    for p in ("/api/v1/tags", "/api/v1/filters", "/api/v1/events?fields=seq,type"):
        code, body = w.s.get(p)
        out[p] = body.decode("utf-8", "replace")
    # every seq of the transcript, listed or not (a private event is listed too; this is the belt and braces)
    with open(w.x["transcript"]) as f:
        n = sum(1 for _ in f)
    for q in range(1, n + 1):
        code, body = w.s.get("/api/v1/event/%d" % q)
        out["/api/v1/event/%d#all" % q] = body.decode("utf-8", "replace")
    return out


def hits(texts, canaries):
    """-> sorted [(canary, where)] for every canary found in any text."""
    return sorted({(c, p) for p, t in texts.items() for c in canaries if c in t})


def event_is(w, seqs):
    """The events-axis i of each seq (for #events?i=N)."""
    code, body = w.s.get("/api/v1/events")
    evs = json.loads(body).get("events", [])
    by = {e["seq"]: e["i"] for e in evs if e.get("seq") is not None}
    return [by[s] for s in seqs if s in by]
