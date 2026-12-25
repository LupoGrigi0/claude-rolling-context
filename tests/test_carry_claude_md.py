#!/usr/bin/env python3
"""CLAUDE.md survives curation (proxy/lead_context.py; Crossing's spec, 2026-12-24/25).

Claude Code sends CLAUDE.md as <system-reminder> text blocks at the head of USER messages, not in
the system prompt: every file in messages[0], and the changed ones again at the head of a later
turn, messages[0] keeping the old text. Curation evicted them for good. Now the latest evicted
copy of each file is read from each request's own history and placed before the injected prefix.

A REAL proxy (python3 server.py) against a recording stub: the evidence is what the stub
RECEIVED. The histories have the shapes measured from Claude Code 2.1.353 (synthetic text).

  FILES     in process: the latest copy per file as verbatim spans; edits, reverts, removals; a file
            quoting a delimiter never costs another file; an uncertain block stays whole
  HUMAN     in process: a queued message, hook output, a quoted instructions sentence in a human's
            text or a tool_result are never carried; a reworded opening is logged
  COST      milliseconds for a 3,000-message history
  A         tags off, over two curations: one copy on every request, verbatim, before the prefix;
            the index still chains; a subagent on the same proxy carries its own; nothing persisted
  CONTROL   the same run on the tree before the fix (git log -S, never a branch) loses it
  IDENTICAL no CLAUDE.md block -> every body byte-identical to the old tree over two curations;
            with one, every body before the first curation is byte-identical too
  LATER     the edit announced in a later turn; both /compact shapes; the block on the newest turn
            of a resumed older history: all on the wire once those turns are evicted
            CONTROL: reading messages[0] only (planted) sends the OLD text alone
  F13       the 400 retry carries it: emergency curation, a stored prefix promoted in the retry, a
            body with a re-inserted pin
  PLAN      a 6,000-token block with a 12,000 target still lands under target x 1.25, in messages[0]
            or in a later turn (control: the plan not told of it -> every landing over it, thrash
            lockout); a block ABOVE target ends in the thrash alarm, still carried
  TAGS      pins keep their wire index and the index keeps chaining (control: planning on the
            carried wire hides the prefix); a pinned FIRST group -> one copy, and an edit is read
            AFTER it; private pages, first or later -> the block, none of the words; the forced
            private re-curation; a minimal body unchanged, its raw retry carries
  STRIP     cache_control leaves the carried block for a non-Claude model, stays for a Claude one

Private temp root, removed unless a check failed. Hark, 2026-12-25.
"""
import json
import logging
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


def outside_index(msgs, needle):
    """Copies of `needle` anywhere but in the index text (an evicted turn's gist may quote it there)."""
    return copies([msgs[0]["content"][:-1]] if isinstance(msgs[0]["content"], list) else [], needle) + copies(msgs[1:], needle)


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
    print("FILES the latest copy of each file (in process)")
    # =============================================================================================
    LOGGED = []
    H = logging.Handler()
    H.emit = lambda rec_: LOGGED.append(rec_.getMessage())
    logging.getLogger("rolling-context").addHandler(H)
    LBL = {"/h/.claude/CLAUDE.md": "user's private global instructions for all projects",
           "/p/CLAUDE.md": "project instructions, checked into the codebase",
           "/p/x.md": "project instructions, checked into the codebase"}
    U, P, X = LBL
    FULL = "Codebase and user instructions are shown below. Be sure to adhere to these instructions."
    AGAIN = ("Instruction files were re-read when this session started; these differ from their earlier copies — "
             "each replaces its earlier copy, and the instructions preamble above still applies:")

    def sec(path, text):
        return f"\n\nContents of {path} ({LBL.get(path, 'an unlisted label')}):\n\n{text}"

    def files(*pairs, opening=FULL, gone=()):
        return {"type": "text", "text": "<system-reminder>\n" + opening + "".join(sec(p_, t) for p_, t in pairs)
                + "".join(f"\n\nInstructions no longer present: {g}" for g in gone) + "\n</system-reminder>\n"}

    def said(block_, words="words"):
        return {"role": "user", "content": [block_, {"type": "text", "text": words}]}

    def sel(*blocks, end=None, wire=()):
        ms = [x for b_ in blocks for x in (said(b_), asst("ok"))]
        got = lc.select(ms, len(ms) if end is None else 2 * end, {id(ms[2 * i]) for i in wire})
        return [(i // 2, b_["text"]) for i, b_ in got], [b_ for _i, b_ in got]

    def body(*pairs):
        return "".join(sec(p_, t) for p_, t in pairs)

    I0 = files((U, "user v1\nline"), (P, "proj v1\nshared one\nshared two"), (X, "extra v1\nkeep a\nkeep b"))
    R_P2 = files((P, "proj v2\nshared one\nshared two"), opening=AGAIN)
    R_P3 = files((P, "proj v3\nshared one\nshared two"), opening=AGAIN)
    cut_u_x = files((U, "user v1\nline"), (X, "extra v1\nkeep a\nkeep b"))["text"]
    t, o = sel(I0)
    check("nothing newer: the block itself, by identity", o == [I0] and o[0] is I0)
    t, o = sel(I0, R_P2)
    check("one of the files edited: its old copy leaves the first block, every other file and the opening stay byte "
          "for byte; the re-read block is carried whole, by identity", t == [(0, cut_u_x), (1, R_P2["text"])] and o[1] is R_P2, t)
    check("the same file edited twice: only the newest copy", sel(I0, R_P2, R_P3)[0] == [(0, cut_u_x), (2, R_P3["text"])])
    check("edited and put back: the LAST copy counts, not the first of two equal ones",
          sel(I0, R_P2, R_P3, R_P2)[0] == [(0, cut_u_x), (3, R_P2["text"])])
    both = files((P, "proj v2\nshared one\nshared two"), (X, "extra v2\nkeep a\nkeep b"), opening=AGAIN)
    check("two files edited together: both old copies leave",
          sel(I0, both)[0] == [(0, files((U, "user v1\nline"))["text"]), (1, both["text"])])
    gone = files(opening="Instruction files were re-read when this session started.", gone=[X])
    check("a file removed (Claude Code says so): its copies leave, the removal line is carried",
          sel(I0, gone)[0] == [(0, files((U, "user v1\nline"), (P, "proj v1\nshared one\nshared two"))["text"]), (1, gone["text"])])
    egone = files((P, "proj v2\nshared one\nshared two"), opening=AGAIN, gone=[X])
    check("a removal line behind an edited file could be that file's own last line: the old copy stays, the line after it",
          sel(I0, egone)[0] == [(0, cut_u_x), (1, egone["text"])])
    t, _o = sel(I0, R_P2, end=1, wire=(1,))
    check("the newest copy is in the kept tail: nothing is carried for that file, the rest is", t == [(0, cut_u_x)], t)
    solo = files((P, "proj v1\nshared one"))
    check("the only file's newest copy is in the tail: just the opening, which that copy refers to",
          sel(solo, R_P2, end=1, wire=(1,))[0] == [(0, files()["text"])])
    check("a later copy that is NOT on the wire (withheld by an overlay) replaces nothing",
          sel(I0, R_P2, end=1)[0] == [(0, I0["text"])])
    I1 = files((U, "user v2\nline"), (P, "proj v9\nshared one\nshared two"), (X, "extra v9\nkeep a\nkeep b"))
    check("everything sent afresh: only the fresh block", sel(I0, R_P2, I1)[0] == [(2, I1["text"])])
    for why in ("after settings were synced onto this machine; these differ", "after a working directory was added.", "for a "
                "reason nobody has seen"):
        v = files((P, "proj v2\nshared one\nshared two"), opening="Instruction files were re-read " + why)
        check(f"any reason for a re-read is a re-read ({why[:38]}...)", sel(I0, v)[0] == [(0, cut_u_x), (1, v["text"])])

    quote = "proj v2 documents the format:" + sec(X, "this is still the project file's own text\nand so is this")
    R_Q = files((P, quote), opening=AGAIN)
    t, _o = sel(I0, R_Q)
    check("a CLAUDE.md quoting another file's delimiter line: that file's real copy is NOT lost, and the quoting file is "
          "whole", t == [(0, cut_u_x), (1, R_Q["text"])], t)
    del LOGGED[:]
    I_Q = files((P, quote), (X, "extra v1\nkeep a\nkeep b"))
    t, _o = sel(I_Q, R_P3)
    check("the same path twice in one block: not cut, carried whole beside the newer copy, and logged",
          t == [(0, I_Q["text"]), (1, R_P3["text"])] and any("cannot be cut" in x for x in LOGGED), (t, LOGGED))
    del LOGGED[:]
    odd = files((P, "proj v1\nshared one\nshared two"), ("/p/managed.md", "managed text"))
    check("a label this module does not know: not cut (its file would be lost with the one before it), and logged",
          sel(odd, R_P3)[0] == [(0, odd["text"]), (1, R_P3["text"])] and any("cannot be cut" in x for x in LOGGED))
    prose = files((P, "proj v1\n\nContents of the box (three things):\n\nshared one\nshared two"))
    check("prose that only resembles a delimiter (no absolute path) is text", sel(prose, R_P3)[0] == [(0, files()["text"]), (1, R_P3["text"])])
    quoting = files((P, "quotes <system-reminder>x</system-reminder> and a lone </system-reminder> tag"))
    check("a CLAUDE.md quoting reminder tags (Claude Code does not escape them) is carried whole", sel(quoting)[1] == [quoting])

    head = {"role": "user", "content": "[ROLLING_CONTEXT_SUMMARY]\nindex"}
    raw = [said(I0), asst("ok"), said(R_P2), asst("ok"), user("tail", 5)]
    frozen = json.dumps([head, raw])
    wire = [head, asst("ack"), raw[4]]
    w2, n = lc.place(wire, head, raw, 4)
    check("place: copies (the shared stored prefix, the wire and the raw messages are never mutated), no message added, "
          "the blocks in original order before the index",
          json.dumps([head, raw]) == frozen and wire[0] is head and len(w2) == 3 and w2[1:] == wire[1:]
          and [x["text"] for x in w2[0]["content"]] == [cut_u_x, R_P2["text"], head["content"]]
          and n == len(cut_u_x) + len(R_P2["text"]))
    check("place: not on a body that does not start with the prefix", lc.place(wire[1:], head, raw, 4)[1] == 0)
    w3, n = lc.place([head, asst("ack"), raw[0], raw[1], raw[4]], head, raw, 4)
    check("place: messages[0] itself back on the wire (pinned): the newer copy is read AFTER it, not before, one copy each",
          w3[0] is head and w3[2] is raw[0] and w3[4]["content"][0] is R_P2 and n == len(R_P2["text"]))

    # =============================================================================================
    print("HUMAN words are never carried (in process)")
    # =============================================================================================
    SENT = FULL + sec(P, "HUMANWORDS")
    def none(desc, m_, **kw):
        ms = [said(I0), asst("ok"), m_, asst("ok")]
        got = [b_["text"] for _i, b_ in lc.select(ms, 4)]
        check(desc, got == [I0["text"]], got)
    none("a queued human message as a leading reminder, quoting a whole instructions block",
         said(rem("The user sent a new message while you were working:\n" + SENT)))
    none("hook output as a leading reminder, quoting one", said(rem("UserPromptSubmit hook success: " + SENT)))
    none("the sentence and a file section in the human's own block", said({"type": "text", "text": SENT}))
    none("in a human's plain string message", {"role": "user", "content": SENT})
    none("a complete instructions reminder BEHIND the human's own block",
         {"role": "user", "content": [{"type": "text", "text": "look at this:"}, files((P, "HUMANWORDS"))]})
    none("in a tool_result, and in a block behind one", {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t", "content": [files((P, "HUMANWORDS"))]}, files((P, "HUMANWORDS"))]})
    none("in an assistant message", {"role": "assistant", "content": [files((P, "HUMANWORDS"))]})
    one = files((P, "x"))["text"].strip()
    for label, c in (("a string", one + "\nHUMANWORDS"), ("one block", [{"type": "text", "text": one + "\nHUMANWORDS"}]),
                     ("a string of two reminders", ENV["text"] + "\n" + one + "\nHUMANWORDS\n" + DATE["text"])):
        got = [b_["text"] for _i, b_ in lc.select([{"role": "user", "content": c}], 1)]
        check(f"{label} holding the reminder AND the human's words: the span up to the closing tag only", got == [one], got)
    del LOGGED[:]
    new_words = rem("Your instruction files follow." + sec(P, "SECRETTEXT"))
    lc.select([said(new_words), said(HOOK), said(DATE)], 3)
    lc.select([said(new_words)], 1)
    check("a leading reminder naming a CLAUDE.md under an unknown opening is logged once, without its text",
          len(LOGGED) == 1 and "NOT carried" in LOGGED[0] and "SECRETTEXT" not in LOGGED[0], LOGGED)

    # =============================================================================================
    print("COST per request, 3,000 messages")
    # =============================================================================================
    TOK = rem("<total_tokens>15000000 tokens left</total_tokens>")
    big = [said(files((U, "u" * 9000), (P, "p" * 30000)))]
    for i in range(1500):
        big += [asst(f"reply {i} " + "y" * 1500), said(TOK, f"turn {i} " + "x" * 1500)]
        if i % 150 == 0:
            big[-1] = said(files((P, f"v{i}\n" + "p" * 30000), opening=AGAIN))
    bh = {"role": "user", "content": "[ROLLING_CONTEXT_SUMMARY]\nindex"}
    bw = [bh, asst("ack"), *big[-200:]]
    lc._cut.cache_clear()
    t0 = time.perf_counter()
    lc.place(bw, bh, big, len(big) - 200)
    cold = (time.perf_counter() - t0) * 1000
    runs = []
    for _ in range(20):
        t0 = time.perf_counter()
        lc.place(bw, bh, big, len(big) - 200)
        runs.append((time.perf_counter() - t0) * 1000)
    warm = sorted(runs)[10]
    from pagekey import hash_messages
    t0 = time.perf_counter()
    hash_messages(big)
    hashing = (time.perf_counter() - t0) * 1000
    check(f"one scan-and-place of {len(big)} messages with 11 instructions blocks: {cold:.1f} ms cold, {warm:.1f} ms after "
          f"(two per request; the proxy already spends {hashing:.0f} ms hashing the same history): under 25 ms", warm < 25)
    logging.getLogger("rolling-context").removeHandler(H)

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
              and outside_index(w, "FIRSTWORDS") == 0 for w in inj))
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
    # The identity claims are about the wire, not about how a gist reads: the old tree takes THIS
    # tree's curation.py (the index's text), so a change to gists cannot fail or hide them.
    shutil.copy(REPO / "proxy" / "curation.py", old / "proxy" / "curation.py")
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
          inj and all(carried_first(w, one0["content"][2]) and copies(w, "BEACON-A") == 1 and outside_index(w, "SUMMARYWORDS") == 0
                      for w in inj))
    P0 = "/srv/p/CLAUDE.md"
    LBL[P0] = LBL[P]
    reread = said(files((P0, "You are TESTMIND. BEACON-NEWTEXT"), opening=AGAIN), "go on")
    hist = [first("BEACON-OLDTEXT"), asst("ok"), user("early"), asst("ok"), reread]
    x = [b["messages"] for b in on(new, "reread", hist)]
    inj = [w for w in x if prefixed(w)]
    check("an edit announced in a later turn (what a resume does): once that turn is evicted the NEW text is on every "
          "request once, the OLD text on none",
          len({slugs(w) for w in inj}) >= 2 and all(copies(w, "BEACON-NEWTEXT") == 1 for w in x)
          and all(copies(w, "BEACON-OLDTEXT") == 0 for w in inj if slugs(w) > 3) and copies(inj[-1], "BEACON-OLDTEXT") == 0,
          [(slugs(w), copies(w, "BEACON-OLDTEXT"), copies(w, "BEACON-NEWTEXT")) for w in inj])
    c0 = inj[-1][0]["content"]
    check("...the opening line stands before it, then the re-read block byte for byte, then the index",
          c0[0]["text"].startswith("<system-reminder>\nCodebase and user instructions") and "Contents of" not in c0[0]["text"]
          and c0[1] == reread["content"][0] and c0[2]["text"].startswith("[ROLLING_CONTEXT_SUMMARY]"))
    only0, prob = tp.plant_tree(root, "only-first", {"proxy/lead_context.py": [
        ("enumerate(messages or [])", "enumerate((messages or [])[:1])")]})
    x = [b["messages"] for b in on(only0, "reread-ctl", hist)]
    check("CONTROL: reading messages[0] only (planted) sends the OLD text alone on every later request",
          not prob and copies(x[-1], "BEACON-OLDTEXT") == 1 and copies(x[-1], "BEACON-NEWTEXT") == 0, prob)
    comp = [{"role": "user", "content": "This session is being continued from a previous conversation that ran out of "
                                        "context. The summary below covers the earlier portion of the conversation."},
            asst("ok"), first("BEACON-A", words="AFTERCOMPACT")]
    x, y = on(old, "cmp-old", comp), on(new, "cmp-new", comp)
    yi = [b["messages"] for b in y if prefixed(b["messages"])]
    check("/compact with a kept reply: the block is in a LATER message; one copy on every request, before the prefix once "
          "evicted (the old tree loses it)",
          copies(x[-1]["messages"], "BEACON-A") == 0 and yi and all(copies(b["messages"], "BEACON-A") == 1 for b in y)
          and carried_first(yi[-1], comp[2]["content"][2]))
    older = [user("old turn 0", 900), asst("ok"), user("old turn 1", 900), asst("ok"), user("old turn 2", 900), asst("ok"),
             first("BEACON-A", words="RESUMED")]
    y = on(new, "older", older)
    yi = [b["messages"] for b in y if prefixed(b["messages"])]
    check("a resumed older history (no block in messages[0], one on the newest turn): one copy on every request, before "
          "the prefix once evicted",
          yi and all(copies(b["messages"], "BEACON-A") == 1 for b in y) and carried_first(yi[-1], older[6]["content"][2]))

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
    m = mind("plan-later")
    late = said(files(("/srv/p/CLAUDE.md", "You are TESTMIND. BEACON-A\n" + "i" * BIG), opening=AGAIN))
    hist = [first("BEACON-OLD"), asst("ok"), user("early", 3000), asst("ok"), late]
    out = []
    for i in range(28):
        out.append((list(hist), ship(m, hist)[-1]))
        hist += [asst(f"ok l{i}"), user(f"l{i}", 3000)]
    LL = landings(m, out)
    check(f"the same block in a later, evicted turn: under target x 1.25 too, no alarm {LL}",
          len(LL) >= 2 and all(a <= TARGET * 1.25 for _p, a in LL) and alarm(m) is None)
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

    m = mind("pin0-edit", BLK)
    hist = [first("BEACON-OLD"), asst("ok first"), user("early", 300), asst("ok"), user("go", 300)]
    ship(m, hist)
    oid = m.queue("pin", "--grep", "FIRSTWORDS")[0]
    hist += [asst("ok"), said(files(("/srv/p/CLAUDE.md", "You are TESTMIND. BEACON-NEW"), opening=AGAIN), "LATERWORDS")]
    out = []
    for i in range(20):
        hist += [asst(f"ok e{i}"), user(f"e{i}")]
        out.append(ship(m, hist)[-1]["messages"])
    inj = [w for w in out if prefixed(w) and outside_index(w, "LATERWORDS") == 0]
    where = [[k for k, mm in enumerate(w) if needle in json.dumps(mm)] for w in inj for needle in ("BEACON-OLD", "BEACON-NEW")]
    check("the FIRST group pinned and CLAUDE.md edited since: the pinned page keeps its old text, the new one is read "
          "after it, one copy",
          m.status(oid)[0] == 0 and inj and all(len(a) == len(b) == 1 and a[0] < b[0] for a, b in zip(where[::2], where[1::2])),
          (m.status(oid), where))
    m.stop()

    m = mind("priv-later", BLK)
    hist = [first("BEACON-OLD"), asst("ok first"), user("early", 300), asst("ok"),
            said(files(("/srv/p/CLAUDE.md", "You are TESTMIND. BEACON-NEW"), opening=AGAIN), "LATERSECRET"), asst("ok"), user("go", 300)]
    ship(m, hist)
    oid = m.queue("add", "private", "--grep", "LATERSECRET")[0]
    out = []
    for i in range(20):
        hist += [asst(f"ok v{i}"), user(f"v{i}")]
        out.append(ship(m, hist)[-1]["messages"])
    inj = [w for w in out if prefixed(w)]
    check("a LATER page private, its block the newest copy: the block is carried, none of the page's words",
          m.status(oid)[0] == 0 and inj and all(copies(w, "BEACON-NEW") == 1 for w in out)
          and copies(inj[-1], "LATERSECRET") == 0 and copies(inj[-1], "BEACON-OLD") == 0 and in_state(m, "LATERSECRET") == 0,
          m.status(oid))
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
