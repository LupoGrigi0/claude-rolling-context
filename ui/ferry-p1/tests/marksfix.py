"""SYNTHETIC world for row PF9: a page Ferry holds PRIVATE (a pinned group: one whole turn, FOUR pages on the wire that
are SEVEN transcript records -- one per block, one per parallel tool result -- plus one private page that is not pinned), whose words carry canaries. The fixture mind is invented (Kestrel-4e7a).

    CANARY_PIN    in the pinned private group: the human's prompt, the tool call's input, its result, the reply
    CANARY_BIND   in a private page that is not pinned (Ferry's tag store marks it; ls --json does not list it)
    CANARY_GIST   in Ferry's index gists: of the archived tool call and result of the private group (a late mark: the
                  archive lines carry no private flag), of a line Ferry flagged private itself, and of a line that only
                  the pointer of a private pin of ANOTHER session names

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
CANARIES = (CANARY_PIN, CANARY_BIND, CANARY_GIST)
TOOL_ID, TOOL_ID2 = "toolu_syn_kp", "toolu_syn_kq"
WIRE_PAGES = 4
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

    def add(rec):
        nonlocal parent
        n[0] += 1
        rec.update(uuid="uu-kp-%02d" % n[0], parentUuid=parent, isSidechain=False, sessionId="s-syn",
                   timestamp=F.iso(base + 3 * n[0]))
        parent = rec["uuid"]
        out.append(rec)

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
    first = len(recs) + 1
    with open(t, "a") as f:
        for r in out:
            f.write(json.dumps(r) + "\n")
    seqs = list(range(first, first + len(out)))
    return {"group": seqs[0:7], "bind": seqs[8], "public": [seqs[7], seqs[9], seqs[10]]}


def wire_keys(t):
    """[(first seq, page key)] of the messages as Claude Code sends them: one assistant message per message.id, and
    neighbouring user records as one message. Built here, not with server.py's own function."""
    msgs = []
    for seq, o in K.main_records(t):
        m = o["message"]
        role, c, mid = m["role"], m["content"], m.get("id")
        prev = msgs[-1] if msgs else None
        lst = lambda v: v if isinstance(v, list) else [{"type": "text", "text": v}]
        if prev and prev["role"] == role and (role == "user" or (mid and prev["id"] == mid)):
            prev["content"] = lst(prev["content"]) + lst(c)
        else:
            msgs.append({"role": role, "content": c, "id": mid, "seq": seq})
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
        f.write(json.dumps({"role": "assistant", "archived_ts": F.iso(F.T0 + 900), "private": True, "content": "flagged by Ferry"}) + "\n")
        f.write(json.dumps({"role": "assistant", "archived_ts": F.iso(F.T0 + 900), "content": "of another session"}) + "\n")
    ps = os.path.join(x["data"], "proxy-state.json")
    with open(ps) as f:
        st = json.load(f)
    idx = st[-1]["prefix"][0]["content"].split("\n")
    end = idx.index("=== END ===")
    idx[end:end] = ["- [assistant] keep core %s → %s#L%d" % (CANARY_GIST, F.ARCHIVE_NAME, n + 1),
                    "- [user] the letters %s → %s#L%d" % (CANARY_GIST, F.ARCHIVE_NAME, n + 2),
                    "- [assistant] flagged %s → %s#L%d" % (CANARY_GIST, F.ARCHIVE_NAME, n + 3),
                    "- [assistant] pointed at %s → %s#L%d" % (CANARY_GIST, F.ARCHIVE_NAME, n + 4)]
    st[-1]["prefix"][0]["content"] = "\n".join(idx)
    with open(ps, "w") as f:
        json.dump(st, f)
    return "%s#L%d" % (F.ARCHIVE_NAME, n + 4)


def make(private=True, store=True, extra_pins=(), tags=None):
    """A K.World make(): the turns appended, the archive's late mark, Ferry's view (one public pin, the private
    group pin), and Ferry's tag store. private=False: Ferry marks NOTHING private (the control that leaks)."""
    def mk(x):
        s = append_private_turns(x)
        ptr = archive_late_mark(x)
        wk = wire_keys(x["transcript"])
        ks = dict(wk)
        gkeys = [k for q, k in wk if s["group"][0] <= q <= s["group"][-1]]
        assert len(gkeys) == WIRE_PAGES, gkeys
        L = K.lines(x["transcript"])
        pins = [K.pin(ks[L["user0"]], 3, 42000, role="user", gist="the opening question", name="first question"),
                K.pin(gkeys[0], None, 2356, private=private, pages=WIRE_PAGES, name="letters from home",
                      state="riding", gist="g " + CANARY_GIST),
                K.pin(ELSEWHERE_KEY, None, 700, private=private, state="not-in-this-history", ptr=ptr)] + list(extra_pins)
        if store:
            b = {k: {"tags": ["pinned"] + (["private"] if private else []), "private": private, "pin": gkeys[0]} for k in gkeys}
            if private:
                b[ks[s["bind"]]] = {"tags": ["private"], "private": True}
            with open(os.path.join(x["data"], "tags.json"), "w") as f:
                json.dump({"schema": "ferry-tags/1", "bindings": b, "pins": {gkeys[0]: {"keys": gkeys, "tokens_est": 2356}}}, f)
        x["marks"] = dict(s, gkeys=gkeys, bind_key=ks[s["bind"]])
        return {"view": K.view(pins), "health": K.health(tags)}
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
