#!/usr/bin/env python3
"""CLAUDE.md survives curation (proxy/lead_context.py; Crossing's spec, 2026-12-24).

Claude Code sends CLAUDE.md as a <system-reminder> text block at the head of messages[0],
not in the system prompt, so the first curation evicted it for good. Now the block is read
from each request's own messages[0] and placed in front of the injected prefix.

A REAL proxy (python3 server.py) against a recording stub: the evidence is what the stub
RECEIVED. The histories have the shapes measured from Claude Code 2.1.353 (synthetic text).

  RULE      what is carried and what is not (hook output, date, the user's words), in process
  A         tags off, over two curations: one copy on every request, verbatim, in front of the
            prefix; the index still chains; a subagent on the same proxy carries its own block;
            nothing carried is persisted
  CONTROL   the same run on the tree before the fix (git log -S, never a branch) loses it
  EDIT      a changed block is on the wire at the next request, the old one is not
  IDENTICAL no leading block -> every body byte-identical to the old tree over two curations;
            with a block, every body before the first curation is byte-identical too
  BOUNDARY  after /compact, both measured shapes: reminders + summary in messages[0] -> carried, the
            summary is not; a bare summary at messages[0] and the block in a LATER message -> NOT
            carried, byte-identical to the old tree. A KNOWN GAP of reading messages[0] only, pinned.
            Likewise an edit announced in a later turn (what Claude Code does on resume)
  F13       the 400 retry carries it: emergency curation, and a stored prefix promoted in the retry;
            tags: the retry after a 400 on a body with a re-inserted pin
  PLAN      a 6,000-token block with a 12,000 target still lands under target x 1.25 (control: the
            plan not told of it -> every landing over it, thrash lockout); a block ABOVE target ends
            in the thrash alarm, still carried
  TAGS      pins keep their wire index and the index keeps chaining (control: planning on the
            carried wire hides the prefix); a pinned FIRST group -> one copy; a private first group
            -> the block, none of its words; the forced private re-curation; a minimal body is
            unchanged and its raw retry carries the block
  STRIP     cache_control leaves the carried block for a non-Claude model, stays for a Claude one

Private temp root, removed unless a check failed. Hark, 2026-12-24.
"""
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_min as T  # noqa: E402
from _tags_min import tp, fx, Mind, Checker, honest  # noqa: E402
import lead_context as lc  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-carry-"))
PROCS = []
KS = root / "fleet" / "tags-kill-switch"
rec = tp.Recorder(tokens_for_body=honest)
TRIGGER, TARGET = 20000, 12000


# ---- Claude Code's shapes (measured 2.1.353, synthetic text) ------------------------------------
def rem(text):
    return {"type": "text", "text": f"<system-reminder>\n{text}\n</system-reminder>"}


def instr(beacon, pad=0):
    return rem("Codebase and user instructions are shown below. Be sure to adhere to these instructions.\n\n"
               "Contents of /srv/p/CLAUDE.md (project instructions, checked into the codebase):\n\n"
               f"You are TESTMIND. {beacon}" + "\n" + "i" * pad)


ENV = rem("# Environment\nYou have been invoked in the following environment: \n - Platform: linux")
HOOK = rem("UserPromptSubmit hook success: HOOKWORDS a hook quoted")
DATE = rem("Today's date is 2026-12-24.")


def first(beacon="BEACON-A", words="FIRSTWORDS turn 0", pad=0):
    """messages[0]: reminders, the instructions among them, then the user's own block."""
    return {"role": "user", "content": [dict(ENV), dict(HOOK), instr(beacon, pad), dict(DATE),
                                        {"type": "text", "text": words}]}


def asst(text):
    return {"role": "assistant", "content": [{"type": "text", "text": text}]}


def user(tag, chars=6000):
    return {"role": "user", "content": f"{tag} " + "w" * chars}


# ---- driving ------------------------------------------------------------------------------------
def log_of(m):
    p = m.root / m.name / "debug.log"
    return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""


def settle(m):
    """The curation thread this request may have started is finished (every start has an end line)."""
    time.sleep(0.15)

    def done():
        t = log_of(m)
        return t.count("[BG] Starting compression") <= (t.count("[BG] Compression ready")
                                                        + t.count("Not enough old messages")
                                                        + t.count("[BG] Compression failed"))
    return tp.wait_until(done, timeout=30)


def ship(m, hist, headers=None, model="claude-opus-5-5"):
    """-> the bodies the stub received for this one request."""
    n = len(rec.got)
    T.send(m, pl=fx.payload(hist, model=model), headers=headers)
    settle(m)
    return rec.got[n:]


def mind(name, block=None, tree=REPO, **kw):
    return Mind(root, name, block, rec, PROCS, tree=tree, trigger=kw.pop("trigger", TRIGGER),
                target=kw.pop("target", TARGET), **kw)


def drive(m, first_msg, turns=26, chars=6000, tag="t", headers=None):
    """A conversation growing one turn at a time. -> [(history sent, body received)]."""
    hist, out = [first_msg], []
    for i in range(turns):
        out.append((list(hist), ship(m, hist, headers)[-1]))
        hist += [asst(f"ok {tag}{i}"), user(f"{tag}{i}", chars)]
    m.hist = hist
    return out


def copies(msgs, needle):
    return json.dumps(msgs, ensure_ascii=False).count(needle)


def prefixed(msgs):
    """The body starts with an injected prefix (whatever stands in front of the marker)."""
    return "[ROLLING_CONTEXT_SUMMARY]" in json.dumps(msgs[0]) if msgs else False


def slugs(msgs):
    return json.dumps(msgs[0], ensure_ascii=False).count("→ archive_")


def carried_first(msgs, block):
    c = msgs[0].get("content")
    return isinstance(c, list) and c[0] == block and c[1]["text"].startswith("[ROLLING_CONTEXT_SUMMARY]")


def in_state(m, needle):
    p = Path(m.data) / "proxy-state.json"
    return p.read_text(encoding="utf-8").count(needle) if p.exists() else -1


def alarm(m):
    return (tp.health(m.px.port).get("alarm") or {}).get("kind")


def teardown():
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


try:
    # =============================================================================================
    print("RULE what is carried (in process)")
    # =============================================================================================
    f = first()
    got = lc.leading_context([f])
    check("the instructions block alone, by identity: not the environment, the hook output, the date or the "
          "user's words", len(got) == 1 and got[0] is f["content"][2], got)
    check("no CLAUDE.md block / a plain string / an assistant first / an empty list -> nothing",
          [lc.leading_context(x) for x in ([{"role": "user", "content": [ENV, DATE]}],
                                           [{"role": "user", "content": "hello"}],
                                           [{"role": "assistant", "content": [instr("B")]}], [], None)] == [[]] * 5)
    check("an instructions-shaped block AFTER the user's first own block is turn content: not carried",
          lc.leading_context([{"role": "user", "content": [ENV, {"type": "text", "text": "words"}, instr("B")]}]) == [])
    quoting = instr("B quotes <system-reminder>x</system-reminder> and a lone </system-reminder> tag")
    check("a CLAUDE.md quoting reminder tags (Claude Code does not escape them) is carried whole",
          lc.leading_context([{"role": "user", "content": [quoting]}]) == [quoting])
    one = instr("B")["text"]
    for label, c in (("a string", one + "\nHUMANWORDS"), ("one block", [{"type": "text", "text": one + "\nHUMANWORDS"}]),
                     ("a string of two reminders", ENV["text"] + "\n" + one + "\nHUMANWORDS")):
        check(f"{label} holding the reminder AND the user's words: the span up to the closing tag only",
              lc.leading_context([{"role": "user", "content": c}]) == [{"type": "text", "text": one}])
    head = {"role": "user", "content": "[ROLLING_CONTEXT_SUMMARY]\nindex"}
    before = json.dumps([head, f])
    wire = [head, asst("ack"), user("tail", 5)]
    w2, n = lc.place(wire, head, got, f)
    check("place: a copy (the shared stored prefix and the wire list are never mutated), no message added, "
          "the block first, by identity",
          json.dumps([head, f]) == before and wire[0] is head and len(w2) == 3 and w2[0]["content"][0] is got[0]
          and w2[1:] == wire[1:] and n == len(got[0]["text"]))
    check("place: not on a body that does not start with the prefix; not while messages[0] itself, or the same "
          "text, is on the wire",
          lc.place(wire[1:], head, got, f)[1] == lc.place(wire + [f], head, got, f)[1]
          == lc.place(wire + [{"role": "user", "content": [dict(got[0])]}], head, got, f)[1] == 0)

    # =============================================================================================
    print("A tags off, over two curations; a subagent interleaved on the same proxy")
    # =============================================================================================
    m = mind("a")
    F, S = first("BEACON-A"), first("BEACON-SUB", words="SUBWORDS")
    main, sub = [], []
    hm, hs = [F], [S]
    for i in range(26):
        main.append((list(hm), ship(m, hm)[-1]))
        sub.append((list(hs), ship(m, hs, {"x-claude-code-agent-id": "agent-1"})[-1]))
        hm += [asst(f"ok m{i}"), user(f"m{i}")]
        hs += [asst(f"ok s{i}"), user(f"s{i}")]
    inj = [b["messages"] for _h, b in main if prefixed(b["messages"])]
    cuts = [w for i, w in enumerate(inj) if i == 0 or slugs(w) != slugs(inj[i - 1])]
    check("setup: the main history went through at least two curations, the index growing (it chains: the stored "
          "index is read back, never re-started)",
          len(cuts) >= 2 and all(slugs(x) < slugs(y) for x, y in zip(cuts, cuts[1:])), [slugs(w) for w in cuts])
    check(f"the beacon is on EVERY request ({len(main)}, {len(inj)} of them curated), exactly one copy",
          all(copies(b["messages"], "BEACON-A") == 1 for _h, b in main),
          [copies(b["messages"], "BEACON-A") for _h, b in main])
    check("on every curated request it is the raw block, byte for byte, first in the first message, before the index",
          inj and all(carried_first(w, F["content"][2]) for w in inj))
    check("nothing else of messages[0] came back: no user words outside the gist line, no hook output, no date",
          all(copies(w, "HOOKWORDS") == 0 and copies(w, "Today's date") == 0
              and copies([w[0]["content"][0]], "FIRSTWORDS") == 0 and copies(w[1:], "FIRSTWORDS") == 0 for w in inj))
    sinj = [b["messages"] for _h, b in sub if prefixed(b["messages"])]
    check("the subagent's stream carries its OWN block, one copy on every request, never the main one's",
          sinj and all(copies(b["messages"], "BEACON-SUB") == 1 and copies(b["messages"], "BEACON-A") == 0
                       for _h, b in sub), len(sinj))
    check("no stored prefix holds a carried block (proxy-state.json)",
          in_state(m, "[ROLLING_CONTEXT_SUMMARY]") > 0 and in_state(m, "BEACON") == 0, in_state(m, "BEACON"))

    print("EDIT the block changes in messages[0]")
    F2 = first("BEACON-EDITED")
    e = ship(m, [F2] + hm[1:])[-1]["messages"]
    check("the next request carries the edited text once and the old text not at all (the prefix still matched)",
          prefixed(e) and copies(e, "BEACON-EDITED") == 1 and copies(e, "BEACON-A") == 0 and carried_first(e, F2["content"][2]))
    m.stop()

    # =============================================================================================
    print("CONTROL + IDENTICAL against the tree before the fix, from history")
    # =============================================================================================
    old, sha = tp.history_tree_before(root, "old-tree", "import lead_context", "proxy/server.py")
    check(f"control setup: the parent of the commit that brought lead_context in ({str(sha)[:10]})", old is not None, sha)
    new, _p = tp.plant_tree(root, "new-tree")
    SWAP = root / "swap"                    # both trees run from ONE path: the prefix names its own bin/ferry-fetch

    def on(tree, label, hist0, turns=26):
        if SWAP.exists():
            shutil.rmtree(SWAP)
        shutil.copytree(tree, SWAP)
        mm = mind(label, tree=SWAP)
        out = drive(mm, hist0[0], turns) if len(hist0) == 1 else None
        if out is None:
            out, hist = [], list(hist0)
            for i in range(turns):
                out.append((list(hist), ship(mm, hist)[-1]))
                hist += [asst(f"ok t{i}"), user(f"t{i}")]
        mm.stop()
        return [b for _h, b in out]

    lost = on(old, "ctl", [first("BEACON-A")])
    linj = [b["messages"] for b in lost if prefixed(b["messages"])]
    check("CONTROL: on the old tree the beacon is on the wire until the first curation and on NO request after it",
          linj and all(copies(w, "BEACON-A") == 0 for w in linj)
          and all(copies(b["messages"], "BEACON-A") == 1 for b in lost if not prefixed(b["messages"])),
          (len(lost), len(linj)))
    kept = on(new, "fixed", [first("BEACON-A")])
    k = next((i for i, b in enumerate(kept) if prefixed(b["messages"])), 0)
    check(f"with a block, every body before the first curation is byte-identical to the old tree's ({k})",
          k > 5 and [b["sha"] for b in kept[:k]] == [b["sha"] for b in lost[:k]])
    bare = {"role": "user", "content": [dict(ENV), dict(DATE), {"type": "text", "text": "no CLAUDE.md here"}]}
    x, y = on(old, "bare-old", [bare]), on(new, "bare-new", [bare])
    nx = len({slugs(b["messages"]) for b in x if prefixed(b["messages"])})
    check(f"no CLAUDE.md block: {len(x)} bodies over {nx} curations byte-identical to the old tree's",
          nx >= 2 and [b["raw"] for b in x] == [b["raw"] for b in y],
          [i for i, (p, q) in enumerate(zip(x, y)) if p["raw"] != q["raw"]][:5])

    print("BOUNDARY after /compact, and an edit as Claude Code announces it")
    SUMMARY = {"type": "text", "text": "This session is being continued from a previous conversation. SUMMARYWORDS"}
    one0 = first("BEACON-A", words="AFTERCOMPACT")
    one0["content"].insert(4, SUMMARY)
    x = on(new, "cmp-one", [one0])
    inj = [b["messages"] for b in x if prefixed(b["messages"])]
    check("reminders and summary together in messages[0]: the block is carried, the summary is not",
          inj and all(carried_first(w, one0["content"][2]) and copies(w, "BEACON-A") == 1 and copies(w, "SUMMARYWORDS") == 0
                      for w in inj))
    reread = {"role": "user", "content": [rem("Instruction files were re-read when this session started; these differ "
                                              "from their earlier copies\n\nBEACON-NEWTEXT"), {"type": "text", "text": "go on"}]}
    x = [b["messages"] for b in on(new, "reread", [first("BEACON-OLDTEXT"), asst("ok"), reread])]
    check("KNOWN GAP, pinned: once the turn that announced the edit is evicted, only the OLD text is on the wire",
          copies(x[0], "BEACON-NEWTEXT") == 1 and prefixed(x[-1]) and copies(x[-1], "BEACON-OLDTEXT") == 1
          and copies(x[-1], "BEACON-NEWTEXT") == 0)
    comp = [{"role": "user", "content": "This session is being continued from a previous conversation that ran out of "
                                        "context. The summary below covers the earlier portion of the conversation."},
            asst("ok"), first("BEACON-A", words="AFTERCOMPACT")]
    x, y = on(old, "cmp-old", comp), on(new, "cmp-new", comp)
    check("KNOWN GAP, pinned: a bare summary at messages[0], the block later: nothing is carried, byte-identical to "
          "the old tree, and gone once curated",
          any(prefixed(b["messages"]) for b in y) and [b["raw"] for b in x] == [b["raw"] for b in y]
          and copies(y[-1]["messages"], "BEACON-A") == 0)

    # =============================================================================================
    print("F13 the 400 retry")
    # =============================================================================================
    m = mind("f13", trigger=60000, target=30000)
    F = first("BEACON-A")
    long = [F]
    for i in range(24):
        long += [asst(f"ok f{i}"), user(f"f{i}")]
    rec.statuses.append((400, b'{"type":"error"}'))
    g = ship(m, long)
    check("a raw 400: the emergency curation's retry starts with the block and the prefix, one copy",
          len(g) == 2 and not prefixed(g[0]["messages"]) and carried_first(g[1]["messages"], F["content"][2])
          and copies(g[1]["messages"], "BEACON-A") == 1 and len(g[1]["messages"]) < len(long), [len(b["messages"]) for b in g])
    m.stop()

    m = mind("f13b", trigger=30000, target=15000, env={"FERRY_TEST_HOOKS": "1", "FERRY_TEST_SLOW_CURATION": "3"})
    T.send(m, pl=fx.payload(long))                         # over the trigger: a 3 s curation is in flight
    rec.statuses.append((400, b'{"type":"error"}'))
    g = ship(m, long + [asst("ok"), user("next", 10)])     # 400s while it runs: waits, promotes, retries with it
    check("a 400 while a curation is in flight: the promoted prefix is retried with the block in front, one copy",
          len(g) == 2 and carried_first(g[1]["messages"], F["content"][2]) and copies(g[1]["messages"], "BEACON-A") == 1
          and "waiting for the in-flight curation" in log_of(m), [len(b["messages"]) for b in g])
    m.stop()

    # =============================================================================================
    print("PLAN the carried block is frame")
    # =============================================================================================
    def landings(mm, out):
        """[(planned landing, measured tokens of the first request on that prefix)]."""
        plans = [int(r["note"].split("planned_landing=")[1].split(";")[0]) for r in mm.rows("plan")]
        lands, last = [], 0
        for _h, b in out:
            if prefixed(b["messages"]) and slugs(b["messages"]) != last:
                last = slugs(b["messages"])
                lands.append(honest(b["messages"]))
        return list(zip(plans, lands))

    import ferry_tags
    b0 = first("BEACON-A", pad=4000)["content"][2]
    check("tags: frame_est (pin starvation, set budgets) counts the block, from the raw or the carried body alike",
          [ferry_tags.frame_est({"system": "s" * 400, "messages": [{"role": "user", "content": c}]})
           for c in ("hi", [ENV, b0, DATE, {"type": "text", "text": "hi"}], [b0, {"type": "text", "text": "index"}])]
          == [100, (400 + len(b0["text"])) // 4, (400 + len(b0["text"])) // 4])

    BIG = 24000                                            # ~6,000 tokens of a 12,000 target
    m = mind("plan")
    L = landings(m, drive(m, first("BEACON-A", pad=BIG), turns=30, chars=3000))
    check(f"a 6,000-token block: every curation lands at or under target x 1.25, no strike, no alarm {L}",
          len(L) >= 2 and all(a <= TARGET * 1.25 for _p, a in L) and alarm(m) is None
          and "-- strike " not in log_of(m), alarm(m))
    m.stop()
    blind, prob = tp.plant_tree(root, "plan-blind", {"proxy/server.py": [
        ("            _ckw[\"lead\"] = lead\n", "            pass   # PLANTED: the plan is not told\n")]})
    m = mind("plan-ctl", tree=blind)
    LB = landings(m, drive(m, first("BEACON-A", pad=BIG), turns=30, chars=3000))
    check(f"CONTROL: the plan not told of the block lands over target x 1.25 and locks itself out (thrash) {LB}",
          not prob and LB and all(a > TARGET * 1.25 for _p, a in LB) and alarm(m) == "thrash", (prob, alarm(m)))
    m.stop()
    # (landing timeout 0: here the first prefix is larger than the two small turns it replaces, so it is
    # dropped as no help and never lands; the default would wait 90 s before the next cycle)
    m = mind("plan-over", env={"ROLLING_CONTEXT_LANDING_TIMEOUT": "0"})
    over = drive(m, first("BEACON-A", pad=64000), turns=30, chars=3000)
    check("a block ABOVE the target: said honestly (TARGET UNREACHABLE, then the thrash alarm), and still carried "
          "once on every request",
          "TARGET UNREACHABLE" in log_of(m) and alarm(m) == "thrash"
          and all(copies(b["messages"], "BEACON-A") == 1 for _h, b in over), alarm(m))
    m.stop()

    # =============================================================================================
    print("TAGS the overlay, private, minimal")
    # =============================================================================================
    BLK = {"enabled": True, "kill_switch": str(KS), "pin_budget_tokens": 4000, "capacity_margin_tokens": 1000,
           "set_op_max_per_window": 50}

    def tagged(name, op, needle, tree=REPO, turns=22, f0=None):
        """A history whose first request consumes `op --grep needle`, then grows over two curations."""
        mm = mind(name, BLK, tree=tree)
        hist = [f0 or first("BEACON-A"), asst("ok first"), user("PINME", 300), asst("ok pinme"), user("go", 300)]
        ship(mm, hist)
        oid = mm.queue(*op, "--grep", needle)[0]
        out = []
        for i in range(turns):
            hist += [asst(f"ok t{i}"), user(f"t{i}")]
            out.append((list(hist), ship(mm, hist)[-1]))
        return mm, oid, out

    def wire_index(mm):
        return {r["note"].split("wire_index=")[1].split()[0].rstrip(";") for r in mm.tag_rows("pin-reinsert")}

    m, oid, out = tagged("pin", ("pin",), "PINME")
    inj = [b["messages"] for _h, b in out if prefixed(b["messages"])]
    ns = [slugs(w) for w in inj]
    check("a pinned group rides after the ack at wire index 2, as it does with no block (no index shifts); one copy "
          "of the block, and of the pin, on every curated request",
          m.status(oid)[0] == 0 and len(inj) > 3 and wire_index(m) == {"2"}
          and all(w[2]["content"].startswith("PINME") and copies(w, "BEACON-A") == 1 and carried_first(w, out[0][0][0]["content"][2])
                  for w in inj), (m.status(oid), wire_index(m), len(inj)))
    check("the index chains across curations with the overlay on", len(set(ns)) >= 2 and ns == sorted(ns), ns)
    note = [r["note"] for r in m.rows("plan")]
    h = out[-1][0] + [asst("ok"), user("last", 50)]
    rec.statuses.append((400, b'{"type":"error"}'))
    g = ship(m, h)
    how = "raw fallback" if "the overlay is dropped" in log_of(m) else "curated"
    check(f"a 400 on a curated body with a re-inserted pin: the one retry ({how}) starts with the block, one copy",
          len(g) == 2 and all(carried_first(b["messages"], h[0]["content"][2]) and copies(b["messages"], "BEACON-A") == 1
                              for b in g), [len(b["messages"]) for b in g])
    m.stop()
    mis, prob = tp.plant_tree(root, "plan-wire", {"proxy/server.py": [
        ("                                                            _plan_wire,\n",
         "                                                            payload.get(\"messages\"),  # PLANTED\n")]})
    m, _oid, _out = tagged("pin-ctl", ("pin",), "PINME", tree=mis)
    noteb = [r["note"] for r in m.rows("plan")]
    check("CONTROL: planning on the carried body (its first message is a copy) counts the prefix as hidden and "
          "changes the plan", not prob and len(noteb) >= 2 and note[1:] != noteb[1:], (prob, note[:3], noteb[:3]))
    m.stop()

    m, oid, out = tagged("pin0", ("pin",), "FIRSTWORDS")
    inj = [b["messages"] for _h, b in out if prefixed(b["messages"])]
    check("the FIRST group pinned: messages[0] rides again after the ack, so nothing is carried: one copy",
          m.status(oid)[0] == 0 and inj and all(copies(w, "BEACON-A") == 1 and w[2] == json.loads(json.dumps(out[0][0][0]))
                                                for w in inj), m.status(oid))
    m.stop()

    m, oid, out = tagged("priv", ("add", "private"), "FIRSTWORDS")
    inj = [b["messages"] for _h, b in out if prefixed(b["messages"])]
    check("the FIRST group private: the block is carried, none of the page's words are on a curated request or on disk "
          "in a stored prefix", m.status(oid)[0] == 0 and inj
          and all(copies(w, "BEACON-A") == 1 and copies(w, "FIRSTWORDS") == 0 and copies(w, "HOOKWORDS") == 0 for w in inj)
          and in_state(m, "FIRSTWORDS") == 0, m.status(oid))
    m.stop()

    # the forced private re-curation: a tool run, so the promoted ack carries a tool_use; then it is made private
    m = mind("recurate", BLK)
    hist = [first("BEACON-A"), asst("ok"), user("plain", 3000), asst("ok"), user("start the task", 200)]

    def step(i, chars=6000):
        tid = f"toolu_c_{i:03d}"
        return [{"role": "assistant", "content": [{"type": "tool_use", "id": tid, "name": "Bash",
                                                   "input": {"command": f"step {i} SECRETSEL"}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": "o" * chars}]}]
    out = []
    for i in range(30):
        hist += step(i)
        out.append(ship(m, hist)[-1]["messages"])
    acked = any(prefixed(w) and "SECRETSEL" in json.dumps(w[1]) for w in out)
    hist += [asst("task done"), user("next", 50)]
    ship(m, hist)
    oid = m.queue("add", "private", "--grep", "SECRETSEL")[0]
    after = []
    for i in range(8):
        hist += [asst(f"ok p{i}"), user(f"p{i}", 200)]
        after.append(ship(m, hist)[-1]["messages"])
    check("setup: a promoted ack carried a tool_use that was then made private, and the re-curation was forced and landed",
          acked and m.status(oid)[0] == 0 and "private-recurate: landed" in log_of(m), (acked, m.status(oid)))
    check("one copy of the block on every request: before, in the raw window, and in front of the re-curated prefix",
          all(copies(w, "BEACON-A") == 1 for w in out + after) and prefixed(after[-1])
          and carried_first(after[-1], hist[0]["content"][2]), [copies(w, "BEACON-A") for w in after])
    m.stop()

    # stage 4: the minimal body is left as it was; the raw retry after a refused one carries
    m = mind("min", T.block(KS))
    m.hist = [first("BEACON-A"), asst("ok")] + T.GUIDE + [T.u("tag please")]
    T.send(m)
    oid = m.queue("add", "for:heartbeat", "--grep", "PILOTS-GUIDE")[0]
    m.hist += [asst("queued"), T.u("carry on")]
    for i in range(16):
        ship(m, m.hist)
        m.hist += [asst(f"ok w{i}"), user(f"w{i}")]
    ship(m, m.hist)
    m.hist += [asst("ok"), T.u(T.KA)]
    rec.statuses.append((400, b'{"type":"error"}'))
    g = ship(m, m.hist)
    check("a minimal body holds no block (behaviour unchanged) and its raw retry after a 400 starts with it, one copy",
          m.status(oid)[0] == 0 and len(g) == 2 and T.is_minimal(g[0], m) and copies(g[0]["messages"], "BEACON-A") == 0
          and carried_first(g[1]["messages"], m.hist[0]["content"][2]) and copies(g[1]["messages"], "BEACON-A") == 1,
          (m.status(oid), [len(b["messages"]) for b in g]))
    m.stop()

    # =============================================================================================
    print("STRIP a non-Anthropic upstream (the stub is one)")
    # =============================================================================================
    m = mind("strip")
    F = first("BEACON-A")
    F["content"][2]["cache_control"] = {"type": "ephemeral"}
    drive(m, F, turns=16)
    g1 = ship(m, m.hist, model="z-ai/glm-5")[-1]["messages"]
    g2 = ship(m, m.hist)[-1]["messages"]
    check("the carried block loses cache_control for a non-Claude model and keeps its own for a Claude model",
          prefixed(g1) and copies(g1, "BEACON-A") == 1 and copies(g1, "cache_control") == 0
          and prefixed(g2) and g2[0]["content"][0] == F["content"][2], (copies(g1, "cache_control"), g2[0]["content"][0].keys()))
    m.stop()
finally:
    teardown()

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
