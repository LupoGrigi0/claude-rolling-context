#!/usr/bin/env python3
"""Every tag-driven change of the main chain is ATTRIBUTABLE from metrics.csv alone (card U2, Zara
G2), and the cache break of a set op starts at its first hidden page (card T16, Lupo e).

One mind, one real proxy, no kill switch, an honest upstream (input = chars/4 of what it received)
with a longest-common-prefix prompt cache, so nothing moves but the conversation and the tags
layer. The run: turns, a ka-thunk, a yeet, an in-place re-thunk, a curation crossing the trigger
by honest growth (a pin rides after the ack), a budgeted map-in re-thunk, turns.

  A  attribute(rows), written here from the CSV alone: for every pair of consecutive main
     request rows, the move of context_tokens beyond the client's own growth (raw_chars / 4) must
     have a `tag` row whose applied_ts IS that request row's ts_iso, or be the landing of a
     curation (a curation row, then the first `injected` row). ZERO moves are unexplained over
     the whole run; the ka-thunk's shrink reads `ka-thunk`, the yeet's reads `yeet`, the
     re-thunks' jumps read `re-thunk`.
  O  applied_at_ord on the LIVE rows: the ka-thunk's, the yeet's and the re-thunks' tag rows name
     the page count of the request they took effect on, and applied_ts names that very row.
  E  withheld_est / mapped_in_est are the measured move, within 10% (ka-thunk, yeet, map-in).
     An IN-PLACE re-thunk's row carries the est of its jump too (mapped_in_est: all that came back).
  K  the kill switch's lift and return move the main chain too: one `kill-switch-on` and one
     `kill-switch-off` row, each naming the main request that moved, whatever side call came between.
     control: the tree before, from history: no such rows, and an in-place re-thunk's row without an est.
  P  FINDING (printed, not counted): ts_iso has one-second resolution, so two requests inside one
     second share it and applied_ts names both. The run above is paced: every request in its own second.
  C  T16's cache clause: the wire before and after the ka-thunk agree up to the first hidden
     member's position, where the re-bill starts; the request row's cache_read= falls to it. Every
     set op's receipt carries both numbers, cache_read_before / cache_read_after, on a follow-up line
     written when the usage is known; null, and no such line, when the upstream reports none.
     control: the tree before, from history, has neither field.
  CONTROLS (must fail A): the same rows with the yeet row's applied_ts dropped leave exactly one
     unexplained move; a real proxy whose request rows carry their own time instead of the
     decision's ts leaves every tag-driven move unexplained.

Private temp root, removed at exit unless a check failed. Hark, 2026-12-24.
"""
import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
from _tags_s3 import Mind, Checker, work, table_group, user, asst, honest, find_run, payload  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-attr-"))
PROCS = []
KS = root / "fleet" / "tags-kill-switch"
KS.parent.mkdir(parents=True)
BLOCK = {"enabled": True, "kill_switch": str(KS), "capacity_margin_tokens": 1000, "set_op_max_per_window": 50}
TRIG, TARG = 60000, 42000
LAST = {"body": ""}


def lcp(x, y):
    lo, hi = 0, min(len(x), len(y))
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if x[:mid] == y[:mid]:
            lo = mid
        else:
            hi = mid - 1
    return lo


def events(parsed, _path):
    """An honest upstream with a prefix cache: total = chars/4; the part shared with the previous
    request's body is cache_read, the rest input."""
    msgs = parsed.get("messages") or []
    body = json.dumps(parsed.get("tools")) + json.dumps(parsed.get("system")) + json.dumps(msgs)
    total = honest(msgs)
    read = min(total, int(total * lcp(body, LAST["body"]) / max(len(body), 1)))
    LAST["body"] = body
    return [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "m",
             "content": [], "usage": {"input_tokens": total - read, "output_tokens": 1, "cache_read_input_tokens": read}}},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
            {"type": "message_stop"}]


rec = tp.Recorder(events_for=events)
SETG = [table_group(100 + i, beacon=f"ATTRSET{i:02d}X", chars=600) for i in range(24)]
YEETG = [table_group(200 + i, beacon=f"ATTRYEET{i}X", chars=3000) for i in range(4)]
PIN = table_group(300, beacon="ATTRPIN", chars=2400)
AGENT = [user("a subagent"), asst("ok")] + work(4, "ag", 200) + [user("go")]      # its own small history


def field(note, k):
    m = re.search(r"(?:^|; |, )" + re.escape(k) + r"=([^;,]*)", note or "")
    return m.group(1).strip() if m else None


def num(v):
    return int(v) if v is not None and re.fullmatch(r"-?\d+", v) else None


def attribute(rows):
    """From the CSV rows alone: [(row index, move beyond the client's growth, label or None)] for
    every consecutive pair of main request rows that moved by more than the tolerance."""
    out, prev, curated = [], None, False
    for i, r in enumerate(rows):
        if r["event"] == "curation":
            curated = True
        if r["event"] != "request" or r.get("stream") != "main" or not r["context_tokens"]:
            continue
        ctx, raw = int(r["context_tokens"]), num(field(r["note"], "raw_chars")) or 0
        if prev is not None:
            growth = (raw - prev[1]) / 4
            move = ctx - prev[0] - growth
            if abs(move) > 150 + 0.1 * abs(growth):
                ops = [field(t["note"], "op") for t in rows if t["event"] == "tag"
                       and field(t["note"], "applied_ts") == r["ts_iso"] and "outcome=applied" in t["note"]]
                label = next((o for o in ("ka-thunk", "yeet", "re-thunk") if o in ops), None)
                if label is None and curated and "injected" in tp.marks(r):
                    label = "curation"                    # its landing (a pin-reinsert row rides with it)
                label = label or (ops[0] if ops else None)
                out.append((i, int(move), label))
        if "injected" in tp.marks(r):
            curated = False
        prev = (ctx, raw)
    return out


def run(name, tree=REPO):
    m = Mind(root, name, BLOCK, rec, PROCS, tree=tree, trigger=TRIG, target=TARG)
    LAST["body"] = ""
    o = {"ops": {}, "m": m}

    def turn(tag, n=1):
        m.hist += [asst(f"ok {tag}")] + work(n, tag, 600) + [user(f"go {tag}")]
        w = m.send()
        tp.wait_until(lambda: len(m.rows("request")) == len([g for g in rec.got[base:] if "count_tokens" not in g["path"]]))
        return w
    base = len(rec.got)
    # A row's ts_iso has ONE-SECOND resolution, so it names one request row only if the rows' seconds
    # differ (a mind's requests are seconds apart; this suite's would not be): each request waits for a
    # second no earlier request had. P below drives the other case.
    clock, raw_send = {"last": None}, m.send

    def paced():
        now = lambda: time.strftime("%H:%M:%S", time.gmtime())                          # noqa: E731
        tp.wait_until(lambda: now() != clock["last"], timeout=3)
        clock["last"] = now()
        return raw_send()
    m.send = paced

    def op(key, *args):
        """Queue it, then the request it takes effect on (identical history: the move is the op's alone)."""
        w0 = rec.last["messages"]
        oid, (qrc, qout) = m.queue(*args)
        if oid is None:                                   # say which op and what the CLI answered
            raise tp.CouldNotLook(f"op {key!r} {args} did not queue: exit {qrc}: {qout.strip()[:300]}")
        w = m.send()
        rc, r = m.status(oid)
        o["ops"][key] = {"rc": rc, "r": r, "n": len(m.hist), "w0": w0, "w": w}
        return r
    m.hist = work(12, "at0", 600)
    for g in SETG + YEETG:
        m.hist += g
    m.hist += PIN + work(4, "at1", 600) + [user("start")]
    m.send()
    turn("a")
    op("add", "add", "lore", "--grep", "ATTRSET")
    op("pin", "pin", "--grep", "ATTRPIN")
    op("ka-thunk", "ka-thunk", "lore")
    turn("b")
    r = op("yeet", "yeet", "--grep", "ATTRYEET")
    turn("c")
    op("in-place", "re-thunk", r.get("set") or "none")
    turn("d")
    for i in range(60):                                   # honest growth over the trigger
        if m.curations():
            break
        turn(f"e{i}", 24)
        tp.wait_until(lambda: m.curations() >= 1, timeout=1.5 if honest(rec.last["messages"]) > TRIG else 0)
    turn("f")
    turn("g")
    op("map-in", "re-thunk", "lore", "--budget", "3k")
    turn("h")
    o["rows"] = m.rows()
    n0 = len(o["rows"])
    KS.touch()
    tp.send(m.px.port, payload(AGENT), session="sess-s3", extra_headers={"x-claude-code-agent-id": "agent-k"})
    m.send()
    m.send()                                              # still on: no second row
    KS.unlink()
    m.send()
    m.send()
    tp.wait_until(lambda: len(m.rows("request")) >= sum(1 for r_ in o["rows"] if r_["event"] == "request") + 5)
    o["rows_ks"], o["n0"] = m.rows(), n0
    o["same"] = None
    for i in range(5):                                    # two requests inside one second, the op on the second
        oid, _ = m.queue("add", f"p{i}", "--grep", "ATTRPIN")
        tp.wait_until(lambda: time.time() % 1 < 0.15, timeout=3)
        n1 = len(m.rows("request"))
        raw_send()
        raw_send()
        tp.wait_until(lambda: len(m.rows("request")) >= n1 + 2)
        t = applied_row(m.rows(), oid)
        o["same"] = sum(1 for r_ in m.rows("request") if r_["ts_iso"] == field(t.get("note"), "applied_ts"))
        if o["same"] != 1:
            break
    m.stop()
    return o


def request_at(rows, ts):
    return next((r for r in rows if r["event"] == "request" and r["ts_iso"] == ts), None)


def applied_row(rows, op_id):
    return next((r for r in rows if r["event"] == "tag" and field(r["note"], "op_id") == op_id
                 and "outcome=applied" in r["note"]), {})


try:
    o = run("attr")
    rows, ops = o["rows"], o["ops"]
    check("setup: every op applied (status 0); exactly one curation crossed the trigger by honest growth and landed",
          all(v["rc"] == 0 for v in ops.values()) and sum(1 for r in rows if r["event"] == "curation") == 1
          and any("injected" in tp.marks(r) for r in rows if r["event"] == "request"),
          {k: (v["rc"], v["r"].get("outcome")) for k, v in ops.items()})

    print("O applied_at_ord and applied_ts on the live tag rows")
    for k in ("ka-thunk", "yeet", "in-place", "map-in"):
        t = applied_row(rows, ops[k]["r"].get("op_id"))
        rq = request_at(rows, field(t.get("note"), "applied_ts"))
        check(f"U2 {k}: its LIVE tag row carries applied_at_ord={ops[k]['n']} (the page count of the request it took "
              f"effect on), and applied_ts is that request row's ts_iso",
              num(field(t.get("note"), "applied_at_ord")) == ops[k]["n"] and rq is not None, t.get("note", "")[:300])

    print("A every move of the main chain has a name")
    moves = attribute(rows)
    lab = [x[2] for x in moves]
    print("  moves: " + ", ".join(f"{mv:+,} {lb}" for _i, mv, lb in moves))
    check(f"U2: NOTHING is unexplained: every move of the main chain beyond the client's own growth ({len(moves)} over "
          f"{sum(1 for r in rows if r['event'] == 'request')} requests) has a tag row with that request's ts_iso, or is "
          "the curation's landing", len(moves) >= 5 and None not in lab, moves)
    by = {}
    for i, mv, lb in moves:
        by.setdefault(lb, []).append(mv)
    check("U2: the ka-thunk's shrink reads `ka-thunk`; the YEET'S SHRINK reads `yeet`; the re-thunks' jumps read "
          "`re-thunk`; the landing reads `curation`",
          len(by.get("ka-thunk") or []) == 1 and by["ka-thunk"][0] < 0 and len(by.get("yeet") or []) == 1
          and by["yeet"][0] < 0 and len(by.get("re-thunk") or []) == 2 and all(v > 0 for v in by["re-thunk"])
          and len(by.get("curation") or []) == 1 and by["curation"][0] < 0, by)

    print("E the est on the row is the measured move")
    for k, f_, sign in (("ka-thunk", "withheld_est", -1), ("yeet", "withheld_est", -1), ("map-in", "mapped_in_est", 1)):
        t = applied_row(rows, ops[k]["r"].get("op_id"))
        est = num(field(t.get("note"), f_)) or 0
        i = next((j for j, r in enumerate(rows) if r["event"] == "request"
                  and r["ts_iso"] == field(t.get("note"), "applied_ts")), None)
        mv = next((x[1] for x in moves if x[0] == i), 0)
        check(f"U2 {k}: {f_}={est} is within 10% of the measured move ({mv:+,})",
              est > 500 and abs(sign * est - mv) <= 0.10 * abs(mv), (est, mv))
    t = applied_row(rows, ops["in-place"]["r"].get("op_id"))
    ts = field(t.get("note"), "applied_ts")
    mv = next((x[1] for x in moves if rows[x[0]]["ts_iso"] == ts), None)
    est = num(field(t.get("note"), "mapped_in_est")) or 0
    check(f"U2 in-place: the IN-PLACE re-thunk's row carries the est of its jump: mapped_in_est={est} is within 10% of the "
          f"measured move ({mv:+,})", mv is not None and est > 500 and abs(est - mv) <= 0.10 * abs(mv), (est, mv))
    print("K the kill switch's own moves")

    def switch_rows(rs):
        return [(field(r["note"], "op"), field(r["note"], "applied_ts"), num(field(r["note"], "applied_at_ord")))
                for r in rs if r["event"] == "tag" and (field(r["note"], "op") or "").startswith("kill-switch")]
    rk = o["rows_ks"]
    ksm = [x for x in attribute(rk) if x[0] >= o["n0"]]
    sw = switch_rows(rk)
    check(f"U2: turned on and lifted, the kill switch leaves exactly ONE row each ({[s[0] for s in sw]}), and none before",
          [s[0] for s in sw] == ["kill-switch-on", "kill-switch-off"] and not switch_rows(rows), sw)
    check(f"U2: ... and they name the two requests that moved ({', '.join(f'{x[1]:+,} {x[2]}' for x in ksm)}), not the "
          "subagent's in between: applied_ts is that main request row's ts_iso", len(ksm) == 2
          and [x[2] for x in ksm] == ["kill-switch-on", "kill-switch-off"]
          and [rk[x[0]]["ts_iso"] for x in ksm] == [s[1] for s in sw], (ksm, sw))

    check.finding("U2 applied_ts names exactly ONE request row when two requests land in the same second",
                  o["same"] == 1, f"{o['same']} request rows share the applied_ts (ts_iso has 1 s resolution)")

    print("C the cache break starts at the first hidden member (T16)")
    w0, w = ops["ka-thunk"]["w0"], ops["ka-thunk"]["w"]
    first = find_run(w0, SETG[0])
    diff = next((i for i in range(min(len(w0), len(w))) if w0[i] != w[i]), None)
    req = [r for r in rows if r["event"] == "request"]
    t = applied_row(rows, ops["ka-thunk"]["r"].get("op_id"))
    ik = next((i for i, r in enumerate(req) if r["ts_iso"] == field(t.get("note"), "applied_ts")), 0)
    before, after = (num(field(req[i]["note"], "cache_read")) or 0 for i in (ik - 1, ik))
    ctx0 = int(req[ik - 1]["context_tokens"])
    print(f"  cache_read before {before:,} (of {ctx0:,}), after {after:,}")
    check(f"T16: the wire before and after the ka-thunk agree up to page {first}, the first hidden member's position: the "
          f"re-bill starts exactly there", first is not None and diff == first, (first, diff))
    kept = honest(w0[:first])
    check(f"T16: the request row measures it: cache_read falls from the whole body ({before:,} of {ctx0:,}) to the frame + "
          f"the {first} pages before it (~{kept:,})", before >= 0.95 * ctx0 and abs(after - kept) <= 0.10 * kept,
          (before, after, kept))
    BA = ("cache_read_before", "cache_read_after")
    bad = {}
    for k in ("ka-thunk", "yeet", "in-place", "map-in"):
        oid = ops[k]["r"].get("op_id")
        ts = field(applied_row(rows, oid).get("note"), "applied_ts")
        j = next((i for i, r in enumerate(req) if r["ts_iso"] == ts), 0)
        want = tuple(num(field(req[i]["note"], "cache_read")) for i in (j - 1, j))
        rc, now = o["m"].status(oid)                      # read again: the numbers come after the reply
        lines = o["m"].receipts(oid)
        if (rc, tuple(now.get(x, "<absent>") for x in BA), [x.get("follow_up") for x in lines]) != (0, want, [None, "cache-read"]) \
                or None in want or [lines[0].get(x, "<absent>") for x in BA] != [None, None] \
                or any(now.get(x) != v for x, v in lines[0].items() if x not in BA + ("ts",)):
            bad[k] = (rc, want, [{x: ln.get(x, "<absent>") for x in BA + ("follow_up",)} for ln in lines])
    check(f"T16: each set op's receipt carries the MEASURED cache_read_before / cache_read_after, the cache_read= of the main "
          f"rows before and at its request (the ka-thunk's: {before} / {after}): null when it is written, both on one "
          "follow-up line that repeats the rest, which is what `status` prints", not bad, bad)

    def c_run(name, upstream, tree=REPO):
        """A ka-thunk and two more requests. -> its receipt lines."""
        mc = Mind(root, name, BLOCK, upstream, PROCS, tree=tree, trigger=TRIG, target=TARG)
        LAST["body"] = ""
        mc.hist = work(4, "c0", 600) + SETG[0] + SETG[1] + work(2, "c1", 600) + [user("go")]
        mc.send()
        mc.queue("add", "lore", "--grep", "ATTRSET")
        mc.send()
        kt = mc.queue("ka-thunk", "lore")[0]
        for i in range(2):
            n0 = len(mc.rows("request"))
            mc.send()
            tp.wait_until(lambda: len(mc.rows("request")) > n0)
            mc.hist += [asst("ok"), user(f"go {i}")]
        tp.wait_until(lambda: len(mc.receipts(kt)) > 1, timeout=2)
        mc.stop()
        return mc.receipts(kt)
    ln = c_run("cache-silent", tp.Recorder(tokens_for_body=honest))
    check("T16: an upstream that reports no cache_read: the receipt keeps both fields null, one line, nothing guessed",
          len(ln) == 1 and ln[0].get("outcome") == "applied" and [ln[0].get(x, "<absent>") for x in BA] == [None, None], ln)
    htree, hsha, _i = tp.history_tree(root, "before-cache", "note_main_row", "proxy/ferry_tags.py")
    check("control setup: the tree before the fields, from history", htree is not None, hsha)
    if htree is not None:
        ln = c_run("cache-before", rec, htree)
        check(f"CONTROL (must FAIL it): on {hsha[:10]}, with an upstream that does report it, the receipt has neither field",
              len(ln) == 1 and ln[0].get("outcome") == "applied" and not any(x in ln[0] for x in BA), ln)

    utree, usha, _i = tp.history_tree(root, "before-u2", "in_place_est", "proxy/ferry_tags.py")
    check("control setup: the tree before the in-place est and the switch rows, from history", utree is not None, usha)
    if utree is not None:
        mu = Mind(root, "attr-before-u2", BLOCK, rec, PROCS, tree=utree, trigger=TRIG, target=TARG)
        mu.hist = work(4, "u0", 600) + YEETG[0] + work(2, "u1", 600) + [user("go")]
        mu.send()
        oy = mu.queue("yeet", "--grep", "ATTRYEET")[0]
        mu.send()
        ob = mu.queue("re-thunk", mu.status(oy)[1].get("set") or "none")[0]
        mu.send()
        rcb = mu.status(ob)
        KS.touch()
        mu.send()
        KS.unlink()
        mu.send()
        tp.wait_until(lambda: len(mu.rows("request")) >= 5)
        tb = applied_row(mu.rows(), ob)
        mu.stop()
        check(f"CONTROL (must FAIL U2): on {usha[:10]} an in-place re-thunk's row has no est, and the switch leaves no row",
              rcb[0] == 0 and rcb[1].get("in_place") == 1 and tb and field(tb["note"], "mapped_in_est") is None
              and not switch_rows(mu.rows()), (rcb, tb.get("note")))

    print("CONTROLS (each must FAIL A)")
    ty = applied_row(rows, ops["yeet"]["r"].get("op_id"))
    cut = [dict(r, note=re.sub(r"applied_ts=[^;]*; ", "", r["note"])) if r is ty else r for r in rows]
    bad = [x for x in attribute(cut) if x[2] is None]
    check("CONTROL (must fail the claim): the same rows with applied_ts dropped from the yeet's row leave exactly ONE "
          "unexplained shrink, the yeet's", len(bad) == 1 and bad[0][1] == by["yeet"][0], bad)
    tree, prob = tp.plant_tree(root, "plant-ts", {"proxy/server.py": [(
        '                        _tkw["ts_iso"] = _tdec.ts\n',
        '                        _tkw["ts_iso"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600))'
        '  # PLANTED: the time the request ENDED (an hour on, so no second is shared by chance)\n')]})
    oc = run("attr-plant", tree)
    cm = attribute(oc["rows"])
    check("CONTROL (must fail the claim): on a proxy whose request rows carry their own time, not the decision's, the ka-thunk's, "
          "the yeet's and the re-thunks' moves are all unexplained", not prob
          and sum(1 for x in cm if x[2] is None) >= 4 and not any(x[2] in ("ka-thunk", "yeet", "re-thunk") for x in cm),
          (prob, cm))
except tp.CouldNotLook as e:
    check("COULD-NOT-LOOK: the run did not complete", False, e)
finally:
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
