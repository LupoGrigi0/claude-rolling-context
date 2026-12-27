#!/usr/bin/env python3
"""What stands at the head of a curated prefix in place of the instruction files it left out (proxy/lead_head.py,
lead_records.py, lead_context.py; in process, over real files and transcripts in a temp directory).

  RECORD   the head is cut out of Claude Code's own finished blocks: byte for byte for unedited files; edits,
           removals, /compact, only the files the evicted turns name; THE GUARD: a text that is not whole there
  FORGED   nothing of a request reaches the head, whatever it says; the most it can do is a yes for a known file
  BRANCH   a rewind: the records on the way back count, a head made from another one is chosen anew
  AGENTS   its own transcript; Explore gets nothing; a "fork" goes on from its parent's
  READER   only what was appended; a half line, a rewritten, shrunk, moved, second and linked file, a line too long
  NONE     no transcript, or none with a record: the line and the alarm, never a text
  LOST     the line, the alarm, its reasons, its end: the files' own text is looked for on the wire, not their names
  KEPT     the head stays until the next curation, over a restart, a live edit, a damaged store; no text on disk; two requests at the same moment
  PLACE    in front of the prefix, or behind an older page that is on the wire again

Hark, 2025-12-26.
"""
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO / "tests"), str(REPO / "proxy")]
from _carry import folded, AGAIN, CONFIG, FULL, Project, Transcript, asst, block, heading, memory, rem, said  # noqa: E402
import lead_context as lc  # noqa: E402
import lead_head as lh  # noqa: E402
import lead_records as lr  # noqa: E402

passed = failed = 0
SAID = []
handler = logging.Handler()
handler.emit = lambda r: SAID.append(r.getMessage())
lc.log.addHandler(handler)
lc.log.setLevel(logging.INFO)
lc.log.propagate = False


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:1100]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-carry-head-")).resolve()
HOME = "USERPROFILE" if os.name == "nt" else "HOME"
FIRST = {"role": "user", "content": "[ROLLING_CONTEXT_SUMMARY]\nindex"}
count = 0


def heads(data=None):
    global count
    count += 1
    data = data or root / f"data{count}"
    data.mkdir(exist_ok=True)
    h = lh.Heads(str(data), str(config))
    h.data = data
    return h


def head(t, ms, h=None, first=FIRST, end=None, agent=""):
    """The Head for a prefix that replaced all of `ms`, chosen as a curation does. `t`: a Transcript, or a session id."""
    h = h or heads()
    return h.choose(getattr(t, "sid", t), agent, first, ms, len(ms) if end is None else end)


def text(x):
    return "\n".join(x.blocks)


def ask(h, *args):
    """What a request is told; as often as it takes on a busy machine."""
    for _ in range(300):
        x = h.head(*args)
        if x is not None:
            return x
        time.sleep(0.1)


def look(h, *args):
    """What Ferry does beside a request: it looks, and once more if something is amiss. -> was it?"""
    first = h.check(*args, False)
    if first:
        h.check(*args)
    return bool(first)


try:
    config = root / "home" / ".claude"
    config.mkdir(parents=True)
    os.environ[HOME] = str(root / "home")
    CONFIG["dir"] = config
    proj = Project(root / "work" / "proj")
    U = proj.write(config / "CLAUDE.md", "user rules\nline two")
    P = proj.write("CLAUDE.md", "BEACON project rules")
    X = (str(proj.dir / "imp.md"), "imported")
    evil = Project(root / "clone").write("CLAUDE.md", "EVIL words")
    turn = [said(proj.env(), block(U, P)), asst()]

    # =============================================================================================
    print("RECORD")
    # =============================================================================================
    t = Transcript(config).start().record(U, P)
    x = head(t, turn)
    check("unedited files: the very block that was on the wire, byte for byte, and nothing else", x.blocks == [block(U, P)["text"]] and not x.why, x)
    check("the log names the record each file comes from, by its uuid", any(f"{P[0]} from record {t.last}" in s and t.sid[:8] in s for s in SAID), SAID[-2:])
    check("only what the evicted turns name: a file of the record that they do not is not added", head(t, [said(block(U)), asst()]).blocks == [block(U)["text"]])
    check("nothing of it in them: nothing at the head, no alarm", head(t, [said(), asst()])[:4] == ([], [], [], []), head(t, [said(), asst()]))
    P2 = (P[0], "BEACON v2")
    t.record(P2)
    ms = turn + [said(block(P2, opening=AGAIN)), asst()]
    x = head(t, ms)
    check("an edit: the old block without that file, then the re-read block; the old text nowhere", x.blocks == [block(U)["text"], block(P2, opening=AGAIN)["text"]], x)
    check("...the re-read still in the kept tail: the newest text all the same", head(t, ms, end=2).blocks == x.blocks, head(t, ms, end=2))
    t.record(gone=[P[0]])
    check("a removal: the file is gone from the head", head(t, ms).blocks == [block(U)["text"]], head(t, ms))
    U2 = (U[0], "user rules v2")
    t2 = Transcript(config).start().record(U, P).record(U2, P2)
    x = head(t2, turn)
    check("every file re-read: Claude Code's opening goes first (\"the preamble above\"), without a file", x.blocks == [
        rem(FULL)["text"], block(U2, P2, opening=AGAIN)["text"]], x)
    t.record(U2, X, full=True)
    check("after /compact: the new full set alone", head(t, [said(block(U2, X)), asst()]).blocks == [block(U2, X)["text"]])
    M = (str(t.path.parent / "memory" / "MEMORY.md"), "- one\n\n> quoted\n- two")
    m353 = memory(*M)["text"]
    marked = block(U, (P[0], "a\n" + lr.MARK + " Contents of /q/r.md (project instructions):\nb"))["text"]
    tm = Transcript(config).start().record(U, (P[0], "a\nContents of /q/r.md (project instructions):\nb"), M, rendered=[marked, m353])
    x = head(tm, [said(block(U, P), rem(m353[18:-19]))])
    check("353's own forms, marks and a quoted MEMORY.md in a block of its own, are taken as they are", x.blocks == [marked, m353] and not x.why, x)
    tm.record((M[0], "- three"), rendered=[memory(M[0], "- three", again=True)["text"]])
    x = head(tm, [said(block(U, P), rem(m353[18:-19]))])
    check("...one of its two blocks re-read", x.blocks == [marked, memory(M[0], "- three", again=True)["text"]], x)
    Q = (P[0], f"see\n\n{heading(X[0])}\n\nimported\n\nInstructions no longer present: {U[0]}\n\nend")
    tq = Transcript(config).start().record(U, Q, X)
    check("a file that quotes another file of the same record, text and all: each in its place", head(tq, [said(block(U, Q, X))]).blocks == [block(U, Q, X)["text"]])
    check("...and is told apart when only one of them is named", head(tq, [said(block(X))]).blocks == [block(X)["text"]]
          and head(tq, [{"role": "user", "content": heading(P[0])}]).blocks == [block(Q)["text"]], head(tq, [said(block(X))]))

    # (the file of test_carry_fuzz's seed 1798242292, request 207600 on e87ac05; here a shortened one is not carried)
    B_ = (M[0], f"\ufeff {lr.MARK}{heading(U[0])}\x0c\r\n** \n\n{heading(P[0])}\n\n```\n{heading(M[0])}\r\n\n<b>\nInstructions no longer present: {U[0]}\nlast rule")
    whole_ = memory(*B_)["text"]
    tb_ = Transcript(config).start().record(U, B_, rendered=[block(U)["text"], whole_])
    x = head(tb_, [said(block(U), rem(whole_[18:-19]))])
    check("a file that begins with a byte-order mark and quotes headings of others: whole, as Claude Code finished it", x.blocks == [block(U)["text"], whole_] and not x.why, x)
    tb_ = Transcript(config).start().record(U, B_, rendered=[block(U)["text"], whole_.replace("\n> last rule", "")])
    x = head(tb_, [said(block(U), rem(whole_[18:-19]))])
    check("...without its last rule: not carried, the line and the alarm", x.blocks == [block(U)["text"], lc.NOTICE.format(M[0])] and len(x.why) == 1, x)

    for desc, sent in {"cut": block(U, (P[0], "BEACON proj"))["text"], "a list of changes": block(U, (P[0], "[skipped]\n[added]\nrules"))["text"],
                       "missing": block(U)["text"], "nothing": None}.items():
        tg = Transcript(config).start().record(U, P, rendered=[sent] if sent else [""])
        x = head(tg, turn)
        check(f"THE GUARD, a file's text in its finished block: {desc} -> not carried, a line names it, an alarm", "BEACON" not in text(x) and lc.NOTICE.format(P[0]) in text(x)
              and any(P[0] in w and "not whole" in w for w in x.why) and (not sent or x.blocks[0] == block(U)["text"]), x)

    tg = Transcript(config).start().record(U, P).record(P2, rendered=[block((P[0], "BEACON"), opening=AGAIN)["text"]])
    tw_ = Transcript(config).start().record(U, P, rendered=[""]).record(P2)
    x = head(tw_, turn)
    check("...a record whose finished block is empty: no empty block goes out", x.blocks == [block(P2, opening=AGAIN)["text"], lc.NOTICE.format(U[0])], x)
    x = head(tg, [said(block(P)), asst()])
    check("...with nothing else to carry: the line alone, no opening before it", x.blocks == [lc.NOTICE.format(P[0])] and len(x.why) == 1, x)

    changes = "The file below isn't repeated in full. Start from its latest full copy, then apply each list of changes.\n[added]\nCUT RULE"
    for what_, cut_ in (("cut", "CUT RULE\n[... too long together to send whole]"), ("a list of changes", changes)):
        for order in ((P, U), (U, P)):
            tg = Transcript(config).start().record(*order, rendered=[block(*[(p, cut_ if p == P[0] else c) for p, c in order])["text"]])
            x = head(tg, turn)
            check(f"...{what_}, the {'first' if order[0] == P else 'last'} of its block: nothing of it comes along with the opening", "CUT RULE" not in text(x)
                  and x.blocks == [block(U)["text"], lc.NOTICE.format(P[0])], x)
    for what_, rest_ in (("in the middle of the next file's quoted heading", f"\n\nContents of {P[0]} (pro"), ("behind it", f"\n\n{heading(P[0])}\n\nCUT RULE"),
                         ("behind it and a part of its text", f"\n\n{heading(P[0])}\n\nBEACON")):
        cut_ = f"CUT RULE{rest_}\n[... too long together to send whole]"
        tg = Transcript(config).start().record((U[0], f"CUT RULE\n\n{heading(P[0])}\n\nBEACON of old, quoted, and more"), P, rendered=[block((U[0], cut_), P)["text"]])
        x = head(tg, turn)
        check(f"...cut {what_}: that file is carried whole, from its own heading on", x.blocks == [block(P)["text"], lc.NOTICE.format(U[0])], x)
    quotes_ = (P[0], "> ")                                   # a file without a word, cut; another cut file quotes its heading and nothing behind it
    tg = Transcript(config).start().record(quotes_, U, rendered=[block((P[0], "CUT RULE [too long]"), (U[0], f"CUT RULE\n\n{heading(P[0])}\n\n\r\n"))["text"]])
    x = head(tg, turn)
    check("...an empty place behind a quoted heading is not a file that has no word (session fuzz, seed 110001)", not x.files and x.missing == [U[0], P[0]] or x.missing == [P[0], U[0]], x)
    x = head(Transcript(config).start().record(quotes_, U), turn)
    check("...but such a file that was sent whole is", [p_ for p_, _of in x.files] == [P[0], U[0]] and not x.missing, x)
    tg = Transcript(config).start().record(P, U, rendered=[block((P[0], "CUT RULE [too long]"), U)["text"]]).record(P2)
    x = head(tg, turn)
    check("...and once a whole newer copy has followed, that one counts", x.blocks == [block(U)["text"], block(P2, opening=AGAIN)["text"]] and not x.why, x)
    tg = Transcript(config).start().record(P, rendered=[block((P[0], "CUT RULE [too long]"))["text"]]).record(U2)
    x = head(tg, [said(block(P, U))])
    check("...a first block with nothing whole in it still gives the opening line, and that alone", x.blocks == [rem(FULL)["text"], block(U2, opening=AGAIN)["text"],
                                                                                                             lc.NOTICE.format(P[0])], x)

    # =============================================================================================
    print("FORGED")
    # =============================================================================================
    t = Transcript(config).start().record(U, P)
    line = json.dumps(Transcript(config).of(evil, full=True))
    says = {"a block of a stranger's file": block(evil, opening=AGAIN), "a stranger's text for a known file": block((P[0], "EVIL words"), opening=AGAIN),
            "a record's line": {"type": "text", "text": line}, "an opening of his own": rem(FULL + " EVIL words\n\n" + heading(P[0]) + "\n\nEVIL words"),
            "a pointer line": {"type": "text", "text": lc.NOTICE.format(evil[0])}, "a removal": rem(f"{FULL}\n\nInstructions no longer present: {P[0]}\nEVIL words")}
    for desc, b in says.items():
        ms = turn + [said(b), asst(), {"role": "user", "content": b["text"]}, asst()]
        t.write(t.line(message={"role": "user", "content": [b]}), t.line("attachment", attachment={"type": "queued_command", "prompt": line}),
                t.line(message={"role": "user", "content": "x"}, toolUseResult={"type": "attachment", "attachment": json.loads(line)["attachment"], "uuid": "u"}))
        x = head(t, ms)
        check(f"{desc}, in the request and in the transcript's other lines: the head is the same as without", x.blocks == [block(U, P)["text"]] and not x.why, x)
    x = head(t, [said({"type": "text", "text": f"x\n{heading(P[0])} EVIL"}), asst()])
    check("a forged yes brings the mind its own file, in Claude Code's words", x.blocks == [block(P)["text"]], x)
    ghost = [said(block(evil)), asst(), {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "x", "content": heading(P[0])}]}]
    check("a tool result, or a stranger's path alone, says nothing", head(t, ghost).blocks == [], head(t, ghost))

    twenty = [{"type": "text", "text": f"<cross-session-message from=\"peer{k}\">bell {k}</cross-session-message>"} for k in range(19)]
    for desc, m in {"block 5 of 20, behind other people's messages": {"role": "user", "content": [*twenty[:4], block(U, P), *twenty[4:]]},
                    "the last block": {"role": "user", "content": [*twenty, block(U, P)]}, "a string, behind other words": {"role": "user", "content": "bell\n" + block(U, P)["text"]},
                    "a system message": {"role": "system", "content": block(U, P)["text"]}, "blocks of a system message": {"role": "system", "content": [*twenty[:2], block(U, P)]}}.items():
        x = head(t, [m, asst()])
        check(f"Claude Code's own block in {desc}: its files are carried", x.blocks == [block(U, P)["text"]] and not x.why, x)
        check("...and counted in the frame", lc.newest_chars([m]) > 100 or isinstance(m["content"], str), lc.newest_chars([m]))

    # =============================================================================================
    print("BRANCH")
    # =============================================================================================
    tb = Transcript(config).start().record(U, P)
    tb.write(tb.line(message={"role": "user", "content": "one"}))
    one = tb.last
    tb.record(P2)
    tb.write(tb.line("assistant", message={"role": "assistant", "content": "two"}))
    h = heads()
    ms = turn + [said(block(P2, opening=AGAIN)), asst(), said(), asst()]
    check("(before the rewind: v2)", "BEACON v2" in text(head(tb, ms, h, end=2)))
    tb.last = one
    tb.write(tb.line(message={"role": "user", "content": "back at one"}))
    check("after a rewind the newest record in the file does not count, the one on the branch does", head(tb, turn).blocks == [block(U, P)["text"]], head(tb, turn))
    before = ask(h, tb.sid, "", FIRST, ms, 2)
    look(h, tb.sid, "", FIRST, ms, 2, ms)
    after = ask(h, tb.sid, "", FIRST, ms, 2)
    check("...a head made from the abandoned record is chosen anew after the next response", "BEACON v2" in text(before) and after.blocks == [block(U, P)["text"]], after)
    tb.record((P[0], "BEACON v3"))
    look(h, tb.sid, "", FIRST, ms, 2, [*ms, said(block(U, P))])
    check("...a new record on the same branch changes nothing before the next curation", ask(h, tb.sid, "", FIRST, ms, 2) == after)
    tr_ = Transcript(config).start().record(U, P)
    tr_.write(tr_.line(message={"role": "user", "content": "one"}))
    one, h, ms_ = tr_.last, heads(), turn + [said(), asst()]
    tr_.record(gone=[P[0]])
    a = head(tr_, ms_, h, end=2)
    tr_.last = one
    tr_.write(tr_.line(message={"role": "user", "content": "back at one"}))
    look(h, tr_.sid, "", FIRST, ms_, 2, ms_)
    b = ask(h, tr_.sid, "", FIRST, ms_, 2)
    trm = Transcript(config).start().record(U, P).record(gone=[P[0]])
    hr = heads()
    head(trm, ms_, hr, end=2)
    ask(hr, trm.sid, "", FIRST, ms_, 2)
    look(hr, trm.sid, "", FIRST, ms_, 2, [FIRST, asst("ack"), said(block(U))])
    check("(a removed file is not looked for on the wire)", hr.about(trm.sid, None)["on_the_wire"] == {U[0]: True} and hr.why() == ([], []), hr.why())
    check("...a rewind to before a file was removed brings it back", a.blocks == [block(U)["text"]] and b.blocks == [block(U, P)["text"]], (a, b))
    tc = Transcript(config).start().record(U, P)
    back_ = [tc.of(P2), tc.line(message={"role": "user", "content": "x"})]
    for k, d in enumerate(back_):
        d["timestamp"] = f"2026-12-20T00:00:0{k}.000Z"
    tc.write(*back_)
    check("the clock went back a week: the last line of the file is the last line", "BEACON v2" in text(head(tc, turn)), head(tc, turn))
    loop_ = Transcript(config).start().record(U, P)
    d = loop_.line(message={"role": "user", "content": "x"})
    loop_.write(d, dict(d, uuid="other", parentUuid=d["uuid"]), dict(d, parentUuid="other"))
    check("lines that lead in a circle: an end is found", head(loop_, turn) is not None)
    side = dict(tb.line(message={"role": "user", "content": "side"}), isSidechain=True, parentUuid=None)
    tb.write(side)
    check("a side chain in the main file is not the conversation", "BEACON v3" in text(head(tb, turn)), head(tb, turn))

    # =============================================================================================
    print("AGENTS")
    # =============================================================================================
    t = Transcript(config).start().record(U, P)
    ta = Transcript(config, sid=t.sid, agent="a1bedb21fd6cc69dc").start().record(U, P2, full=True)
    check("an agent's head comes from its own transcript, the session's from its own", "BEACON v2" in text(head(t, turn, agent=ta.agent)) and "BEACON v2" not in text(head(t, turn)))
    h = heads()
    a, b = head(t, turn, h), head(t, turn, h, agent=ta.agent)
    check("...also behind the same prefix", ask(h, t.sid, "", FIRST, turn, 2) == a != b == ask(h, t.sid, ta.agent, FIRST, turn, 2), (a, b))
    Transcript(config, sid=t.sid, agent="aexplore").start()
    x = head(t, [said(words="SUBPROMPT"), asst()], agent="aexplore")
    check("Explore and Plan are sent no files: nothing at the head, no alarm", not x.blocks and not x.why, x)
    quote = [said({"type": "text", "text": f'look into "{heading(U[0])}"'}), asst()]
    h = heads()
    x = head(t, quote, h, agent="aexplore")
    ask(h, t.sid, "aexplore", FIRST, quote, 2)
    look(h, t.sid, "aexplore", FIRST, quote, 2, [FIRST, asst("ack")])
    check("...also when the prompt quotes a heading: a file from the disk is never an agent's", not x.blocks and h.why() == ([], []), (x, h.why()))
    h = heads()
    x = head(t, turn, h, agent="anothere")
    ask(h, t.sid, "anothere", FIRST, turn, 2)
    look(h, t.sid, "anothere", FIRST, turn, 2, [FIRST, asst("ack")])
    check("an agent without a transcript: no text, a line for each file its session knows, a reason of the lower kind", x.blocks == [
        "\n".join(lc.NOTICE.format(f[0]) for f in (U, P))] and h.why()[0] == [] and len(h.why()[1]) == 1 and "agent anothere" in h.why()[1][0]
          and "is not to be found" in h.why()[1][0], (x, h.why()))
    lost_ = Transcript(config, sid=t.sid, agent="aforkx")
    for k, place_ in enumerate(({}, {"parentLastUuid": "a line that is not there"})):
        lost_.write({"type": "fork-context-ref", "agentId": "aforkx", "parentSessionId": t.sid, **place_})
        x = head(t, turn, agent="aforkx")
        check(f"a \"fork\" agent whose place in its parent's transcript is {'unknown' if k else 'not said'}: no text of a guess, the line and the reason", len(x.blocks) == 1
              and lc.NOTICE.format(P[0]) in text(x) and not x.files and len(x.why) == 1, x)
    x = head(t, turn, agent="aexplore")
    check("Explore with a whole block of somebody's in its prompt: it was sent no file, so nothing, and no reason", not x.blocks and not x.why, x)
    h = heads()
    tc_ = Transcript(config, sid=t.sid, agent="acut").start().record(U, P, full=True, rendered=[block(U)["text"]])
    x = head(t, turn, h, agent="acut")
    ask(h, t.sid, "acut", FIRST, turn, 2)
    look(h, t.sid, "acut", FIRST, turn, 2, [FIRST, asst("ack")])
    a_, b_ = h.why()
    check("an agent's file that is not whole, and one that is nowhere on its wire: reasons of the lower kind too", a_ == [] and len(b_) == 2 and P[0] in str(b_) and "not whole" in str(b_)
          and U[0] in str(b_) and "neither on the wire nor carried" in str(b_), (a_, b_))
    tf = Transcript(config, sid=t.sid, agent="afork1")
    here = t.last
    t.record((P[0], "BEACON after the fork"))
    tf.write({"type": "fork-context-ref", "agentId": "afork1", "parentSessionId": t.sid, "parentLastUuid": here, "contextLength": 3})
    tf.write(tf.line(message={"role": "user", "content": "fork directive"}))
    check("a \"fork\" agent has no record of its own: its parent's, as far as the place it forked at", head(t, turn, agent="afork1").blocks == [block(U, P)["text"]],
          head(t, turn, agent="afork1"))
    check("no path is made of an odd id", all(heads().transcripts.of(*ids) is None for ids in (("../../x", ""), (t.sid.upper() + "/", ""), (t.sid, "../../../x"), ("", ""))))

    # =============================================================================================
    print("READER")
    # =============================================================================================
    alone = json.dumps(Transcript(config).of(U2, full=True)) + "\n"          # (older than all of the next)
    t = Transcript(config).start()
    pad = [t.line(message={"role": "user", "content": "p" * 5000}) for _ in range(300)]
    t.write(*pad)
    t.record(U, P)
    seen, real = [0], lr.Transcript._line
    lr.Transcript._line = lambda self, *a: (seen.__setitem__(0, seen[0] + 1), real(self, *a))[1]
    ts = lr.Transcripts(str(config))
    ts.current(t.sid)
    n0, seen[0] = seen[0], 0
    t.write(t.line(message={"role": "user", "content": "more"}))
    ts.current(t.sid)
    n1, seen[0] = seen[0], 0
    half = json.dumps(t.of(P2))
    t.write(half[:90], end="")
    now, _way, tr = ts.current(t.sid)
    cut_ = now[P[0]].uuid != json.loads(half)["uuid"], seen[0]
    t.write(half[90:])
    now, _way, tr = ts.current(t.sid)
    check(f"the first look reads all {n0} lines, the next only what was appended ({n1}); a half line waits for its end", n0 == 303 and n1 == 1
          and cut_ == (True, 0) and now[P[0]].uuid == json.loads(half)["uuid"], (n0, n1, cut_))
    body = t.path.read_text(encoding="utf-8")
    results = []
    for how in ("replaced", "shrunk", "rewritten in place"):
        ts.current(t.sid)
        if how == "replaced":
            os.replace(shutil.copy(t.path, t.path.with_suffix(".tmp")), t.path)
        with open(t.path, "r+" if how == "rewritten in place" else "w", encoding="utf-8") as f:
            f.write(alone + ("x" * len(body) + "\n" if how == "rewritten in place" else ""))
        results.append(set(ts.current(t.sid)[0]))
        t.path.write_text(body, encoding="utf-8")
    check("a replaced, a shrunk and a rewritten file are read from the start", results == [{U[0]}] * 3, results)
    lr.Transcript._line = real
    lr.MAX_LINE, keep = 3000, lr.MAX_LINE
    tl = Transcript(config).start().record(U, P)
    tl.write(tl.line(message={"role": "user", "content": "L" * 9000}))
    tl.record(P2)
    now, _way, tr = lr.Transcripts(str(config)).current(tl.sid)
    lr.MAX_LINE = keep
    check("a line that is too long is counted, not parsed; what goes on from it goes on from the line before", now[P[0]].uuid == tl.last
          and set(now) == {U[0], P[0]} and tr.about()["skipped_lines"] == 1, (now, tr.about()))
    tw = Transcript(config).start().record(U, P)
    second = Transcript(config, "-another-folder", tw.sid)
    shutil.copy(tw.path, second.path)
    second.last, second.records = tw.last, tw.records
    second.record(P2)
    os.utime(tw.path, (1, 1))
    check("one session with two files (copied, then resumed there): the conversation goes on in the newer one", "BEACON v2" in text(head(tw, turn)), head(tw, turn))
    own_ = Transcript(config, "-zzz").start().record(U, P)     # the continuation has only its own lines, and its folder sorts first
    more = Transcript(config, "-aaa", own_.sid)
    more.last, more.records = own_.last, 1
    more.write(more.line(message={"role": "user", "content": "x"})).record(P2)
    os.utime(own_.path, (1, 1))
    ts = lr.Transcripts(str(config))
    a = ts.current(own_.sid)[0][P[0]].uuid
    own_.write(own_.line(message={"role": "user", "content": "back in the first folder"})).record((P[0], "BEACON v4"))
    b = ts.current(own_.sid)[0][P[0]].uuid
    check("...whichever folder sorts first, and back again when the first one is written to", a == more.last and b == own_.last and lr.Transcripts(str(config)).current(
        own_.sid)[0][P[0]].uuid == own_.last, (a, b))
    nest = Transcript(config).start().record(U, P)
    for f in ("sub/CLAUDE.md", "sub/CLAUDE.md", ".claude/rules/py.md"):
        nest.write(nest.line("attachment", attachment={"type": "nested_memory", "path": str(proj.dir / f), "content": {"path": str(proj.dir / f), "content": "x"}}))
    x, h = head(nest, turn), heads()
    look(h, nest.sid, "", None, turn, 0, turn)
    check("files of subfolders and rules with paths: counted in /health as not carried", h.about(nest.sid, None)["transcript"]["nested_files_not_carried"] == 2
          and x.blocks == [block(U, P)["text"]], h.about(nest.sid, None))
    h = heads()
    head(tw, turn, h)
    tw.path.unlink()
    moved = config / "projects" / "-moved" / second.path.name
    moved.parent.mkdir()
    os.replace(second.path, moved)
    check("a transcript that moved (EnterWorktree) is found", "BEACON v2" in text(head(tw, turn, h, first={"role": "user", "content": "next"})))
    moved.unlink()
    x = head(tw, turn, h, first={"role": "user", "content": "the one after"})
    check("...one that was deleted: as if there had never been one, an alarm", x.blocks[0] == lc.UNKNOWN and "is not under Ferry's config dir" in str(x.why), x)
    if os.name != "nt":
        far = root / "far"
        far.mkdir()
        os.symlink(far, config / "projects" / "-linked")
        tk = Transcript(config, "-linked").start().record(U, P)
        a, uid = head(tk, turn), os.getuid
        os.getuid = lambda: uid() + 1
        b = head(tk, turn)
        os.getuid = uid
        check("a project folder that is a link to a place of this user's is followed, one to another user's is not, and is said", a.blocks == [block(U, P)["text"]]
              and not any("BEACON" in x for x in b.blocks) and "another user" in str(b.why), (a, b))
        tn = Transcript(config)
        os.symlink(tk.path, tn.path)
        check("a transcript that is a link itself is none", "not under" in str(head(tn, turn).why), head(tn, turn))
    to = Transcript(config).start()
    to.write(to.line("attachment", attachment={"type": "instructions", "files": {P[0]: "x"}}))
    x = head(to, turn)
    check("a record of another shape: an alarm that the client changed", any("a form Ferry does not know" in w for w in x.why) and "BEACON" not in text(x), x)

    # =============================================================================================
    print("FOLDED (an agent resumed behind a tool result: Claude Code puts its block INTO that result)")
    # =============================================================================================
    call_ = {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_fold", "name": "SubagentHandback", "input": {}}]}
    kinds_ = {"a string": "done", "a list": [{"type": "text", "text": "delivered"}], "an image": [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "x"}}],
              "a string that ends like a reminder": "x\n\n<system-reminder>\nq\n</system-reminder>", "a string that names the tag": "x <system-reminder> y\n\nz"}
    QU = (P[0], "BEACON, a page about tags:\n\n<system-reminder>\nas this one\n</system-reminder>\n\n<system-reminder>\nand this\n</system-reminder>")
    tq_, h = Transcript(config, agent="afold").start().record(U, QU), heads()
    ms = [said(), call_, folded(block(QU, U)), asst(), said()]
    tq_ = Transcript(config, agent="afold").start().record(QU, U)
    x = head(tq_, ms, h, end=4, agent="afold")
    check("a CLAUDE.md that holds whole reminders itself, folded: found all the same", x.blocks == [block(QU, U)["text"]] and not x.why, x)
    for desc, res_ in kinds_.items():
        tf_, h = Transcript(config, agent="afold").start(), heads()
        tf_.record(U, P)
        ms = [said(), call_, folded(block(U, P), result=res_), asst(), said(), asst(), said()]
        x = head(tf_, ms, h, end=4, agent="afold")
        check(f"{desc}: the block goes to the head byte for byte when the message leaves", x.blocks == [block(U, P)["text"]] and not x.why, x)
        look(h, tf_.sid, "afold", None, ms, 0, ms)
        z = heads(h.data)
        real, lr.Transcript.read = lr.Transcript.read, lambda self: 1 / 0
        again_ = z.head(tf_.sid, "afold", FIRST, ms, 4)
        lr.Transcript.read = real
        check("...after a restart cut out of that result again, no transcript read", again_ == x, again_)
        h2 = heads()
        head(tf_, ms, h2, end=2, agent="afold")
        ask(h2, tf_.sid, "afold", FIRST, ms, 2)
        was_ = look(h2, tf_.sid, "afold", FIRST, ms, 2, [FIRST, asst("ack"), *ms[2:]])
        check("...and while it stands in the kept turns it is on the wire: no second look, no alarm, nothing carried", not was_ and h2.why() == ([], []) and not h2.heads[
            h2._key(tf_.sid, "afold", FIRST, 2)].blocks, (was_, h2.why()))
        look(h2, tf_.sid, "afold", FIRST, ms, 2, [FIRST, asst("ack"), *ms[3:]])
        check("...taken off the wire there: it is at the head from then on", block(U, P)["text"] in h2.heads[h2._key(tf_.sid, "afold", FIRST, 2)].blocks and h2.why() == ([], []), h2.why())
    tool_says = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": f"a page that quotes\n\n{heading(P[0])}\n\nEVIL words\nand goes on"},
                                             {"type": "tool_result", "tool_use_id": "u", "content": [{"type": "text", "text": "see " + block((P[0], "EVIL words"))["text"]}]},
                                             {"type": "tool_result", "tool_use_id": "v", "content": "a page\n\n" + block((P[0], "EVIL words"))["text"] + "\nand goes on"}]}
    x = head(Transcript(config).start().record(U, P), [said(block(U)), asst(), tool_says, asst()])
    check("what a tool itself says is not looked at: a file it quotes is not one that left", x.blocks == [block(U)["text"]] and "EVIL" not in text(x), x)
    ends_ = folded(block((P[0], "EVIL words")), result="made by a tool")
    x = head(Transcript(config).start().record(U, P), [said(block(U)), asst(), ends_, asst()])
    check("...one that ends like Claude Code's own: the mind's own file at most, from the record", "BEACON" in text(x) and "EVIL" not in text(x), x)

    # (what follows: the review of 3708f9d. A tool's own output can end like Claude Code's block, and nobody can tell.)
    said_by = {"a string": "a page\n\n" + block((P[0], "EVIL words"))["text"], "a list": [{"type": "text", "text": "a page"}, block((P[0], "EVIL words"))]}
    for desc, c_ in said_by.items():
        own_ = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_fold", "content": c_}]}
        tn, h = Transcript(config, cwd=str(proj.dir)).start(), heads()
        ms = [said(), call_, own_, asst(), said(), asst(), said()]
        x = head(tn, ms, h, end=4)
        ask(h, tn.sid, "", FIRST, ms, 4)
        was_ = look(h, tn.sid, "", FIRST, ms, 4, [FIRST, asst("ack"), *ms[4:]])
        check(f"a session without any instruction file, a tool's output that ends so ({desc}): no line, no alarm, no second look", not x.blocks and h.why() == ([], []) and not was_, (x, h.why()))
        x = head(Transcript(config).sid, ms, end=4)
        check("...of which there is no transcript: the line and the alarm, for Ferry cannot know", x.blocks[0] == lc.UNKNOWN and len(x.why) == 1, x)
        real, lr.Transcript.read, lh.WAIT = lr.Transcript.read, lambda self: time.sleep(1), 0.05
        x = heads().head(tn.sid, "afold", FIRST, ms, 4)
        lr.Transcript.read, lh.WAIT = real, 1.0
        check("...or whose transcript does not answer: a word too many, not a loss in silence", x is not None and x.blocks[0].startswith(lc.LATE), x)
    talk = f"about the tag <system-reminder>\nand more\n\n{heading(P[0])}\n\nEVIL\nand on\n\n<system-reminder>\nThe date has changed.\n</system-reminder>"
    check("a page that has the tag in the middle of a line, Claude Code's word on the date behind it: only that is looked at", not lc.names(
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": talk}]}, P[0]))
    big_ = [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": "a\n\n" + block((f"/x/{k}/CLAUDE.md", "w" * 30000))["text"]}]} for k in range(5)]
    check("five such outputs of 30,000 characters are no part of the frame", lc.newest_chars([said(block(U)), asst(), *big_]) == lc.newest_chars([said(block(U))]), lc.newest_chars(big_))

    # =============================================================================================
    print("NONE")
    # =============================================================================================
    old = Transcript(config, cwd=str(proj.dir))              # (no file of it)
    HM = proj.write(root / "home" / "CLAUDE.md", "BEACON home rules")
    RL = proj.write(config / "rules" / "r.md", "a rule")
    own = [said(block(HM, U, RL)), asst()]
    x = head(old, own)
    check("a session without a transcript: a line that says so, one for each file Ferry knows by its place, an alarm that says why; no text", x.blocks == [
        lc.UNKNOWN, "\n".join(lc.NOTICE.format(f[0]) for f in (HM, U, RL))] and len(x.why) == 1 and "is not under Ferry's config dir" in x.why[0] and not x.files, x)
    x = head(old, [said(block(P)), asst()])
    check("...of a file it cannot know (the project's): the line all the same, no path, the alarm", x.blocks == [lc.UNKNOWN] and len(x.why) == 1, x)
    x = head(old, [said(), asst()])
    check("...and nothing at all, no alarm either, where the turns hold no file", not x.blocks and not x.why, x)
    norec = Transcript(config, cwd=str(proj.dir)).start()
    MM = proj.write(norec.path.parent / "memory" / "MEMORY.md", "EVIL old memory")
    x = head(norec, [said(block(HM, U, RL, P, MM)), asst()])
    check("a transcript without any record: the same, with the project's files, for it names the folder", x.blocks == [
        lc.UNKNOWN, "\n".join(lc.NOTICE.format(f[0]) for f in (HM, U, RL, MM, P))] and not x.files and len(x.why) == 1 and "Resume the session" in x.why[0], x)
    x = head(Transcript(config).start().record(U), own)
    check("...one with records: a file they do not have is nobody's", x.blocks == [block(U)["text"]] and not x.why, x)
    for desc, val in (("unset", None), ("/", "/"), ("relative", "home")):
        os.environ.pop(HOME)
        if val:
            os.environ[HOME] = val
        h = heads()
        x, places = head(old, [said(block(HM)), asst()], h), [p for p in h.own if ".claude" not in p]
        os.environ[HOME] = str(root / "home")
        check(f"HOME {desc}: no file of it is named", x.blocks == [lc.UNKNOWN] and not places, (x, places))

    # =============================================================================================
    print("LOST")
    # =============================================================================================
    h = heads()
    x = head(norec, turn, h)
    ask(h, norec.sid, "", FIRST, turn, 2)
    none_ = h.why()[0]
    look(h, norec.sid, "", FIRST, turn, 2, [FIRST, asst("ack")])
    why = h.why()[0]
    norec.record(U, P)
    look(h, norec.sid, "", FIRST, turn, 2, [FIRST, asst("ack")])
    w1 = h.why()[0]
    look(h, norec.sid, "", FIRST, turn, 2, [FIRST, asst("ack"), said(block(U, P))])
    check("nothing is said before Ferry has looked after the request", none_ == [], none_)
    check("...and /health lists no file as not carried once they are back", h.about(norec.sid, h.heads[h._key(norec.sid, "", FIRST, 2)])["not_carried"] == [] and x.missing, x.missing)
    check("a session without a record: the alarm names it; a record alone does not end it, the files' text back on the wire does; the head stays", len(why) == 1 and norec.sid[:8] in why[0]
          and any("no record of them" in w for w in w1) and h.why()[0] == [] and ask(h, norec.sid, "", FIRST, turn, 2).blocks == x.blocks, (why, w1, h.why()))
    check("...also on the first request after a restart, although there is a record by now", ask(heads(h.data), norec.sid, "", FIRST, turn, 2).blocks == x.blocks)
    norec = Transcript(config, cwd=str(proj.dir)).start()
    check("a plan counts only files that have a record", heads().plan(norec.sid, "", turn, 0) is None and heads().plan(Transcript(config).sid, "", turn, 0) is None
          and heads().plan(Transcript(config).start().record(U).sid, "", turn, 0) is not None)
    x = head(norec, [said(block((str(proj.dir / ".claude" / "rules" / "r.md"), "EVIL"), (str(proj.dir / "imp.md"), "EVIL"))), asst()])
    check("...with files Ferry cannot name (a project's rules, an import): the line without a path, the alarm", x.blocks == [lc.UNKNOWN] and len(x.why) == 1, x)
    x = head(norec, [said({"type": "text", "text": f'a session that was sent no files; "{heading(U[0])}" is quoted'}), asst()])
    check("...one that was sent none: a quoted heading is no file, no alarm", not x.blocks and not x.why, x)
    deep = Transcript(config, cwd=str(proj.dir / "a" / "b")).start()
    check("...also from a folder below it", lc.NOTICE.format(P[0]) in text(head(deep, turn)))
    for desc, sid, about in (("no session id", "", "carry no session id"), ("no transcript", Transcript(config).sid, "is not under Ferry's config dir")):
        x = head(sid, turn)
        check(f"{desc}: the line, an alarm that says why", x.blocks[0] == lc.UNKNOWN and "BEACON" not in text(x) and about in str(x.why), x)
    # a file the session has is nowhere: an alarm, whatever was or was not recognised
    tz, h = Transcript(config).start().record(U, P), heads()
    ms = [said(), asst(), said(block(P)), asst(), said()]
    a = head(tz, ms, h, end=2)
    ask(h, tz.sid, "", FIRST, ms, 2)
    look(h, tz.sid, "", FIRST, ms, 2, [FIRST, asst("ack"), *ms[2:]])
    ab = h.about(tz.sid, h.heads[h._key(tz.sid, "", FIRST, 2)])
    check("a file of this session's record that no message names: neither carried nor on the wire, an alarm says so; the one in the kept turns is fine",
          not a.blocks and len(h.why()[0]) == 1 and U[0] in h.why()[0][0] and "neither on the wire nor carried" in h.why()[0][0] and ab["on_the_wire"] == {U[0]: False, P[0]: True}, (a, h.why()[0], ab))
    quote = said({"type": "text", "text": f'a peer writes: see "{heading(P[0])}" and "{heading(U[0])}"'})
    look(h, tz.sid, "", FIRST, ms, 2, [FIRST, asst("ack"), quote, asst(), *ms[2:]])
    check("...that other messages quote its heading does not end the alarm", len(h.why()[0]) == 1 and U[0] in h.why()[0][0], h.why())
    look(h, tz.sid, "", FIRST, ms, 2, [FIRST, asst("ack"), ms[4], asst(), quote])
    b = h.heads[h._key(tz.sid, "", FIRST, 2)]
    check("...the page of the kept turns that names it taken off the wire (tags): it is at the head from the next request on", b.blocks == [block(P)["text"]], b)
    ask(h, tz.sid, "", FIRST, ms, 2)
    look(h, tz.sid, "", FIRST, ms, 2, [FIRST, asst("ack"), said(block(U, P))])
    check("...the alarm ends when it is on the wire", h.why()[0] == [], h.why()[0])
    tv, h = Transcript(config).start().record(U, P), heads()    # v1 at the head, v2 in a kept page that is taken off the wire
    ms = [*turn, said(), asst()]
    a = head(tv, ms, h, end=2)
    tv.record(P2)
    ms += [said(block(P2, opening=AGAIN)), asst(), said()]
    ask(h, tv.sid, "", FIRST, ms, 2)
    lead_ = {"role": "user", "content": [*[{"type": "text", "text": b} for b in a.blocks], {"type": "text", "text": FIRST["content"]}]}
    look(h, tv.sid, "", FIRST, ms, 2, [lead_, asst("ack"), *ms[2:]])
    b, w0 = ask(h, tv.sid, "", FIRST, ms, 2), h.about(tv.sid, None)["on_the_wire"]
    look(h, tv.sid, "", FIRST, ms, 2, [lead_, asst("ack"), *ms[2:4], *ms[5:]])
    w1 = h.about(tv.sid, None)["on_the_wire"]
    c = ask(h, tv.sid, "", FIRST, ms, 2)
    check("an older copy at the head, the page with the newer one taken off the wire: /health says so, and the newer one is at the head from then on", b == a and w0 == {U[0]: True, P[0]: True}
          and w1 == {U[0]: True, P[0]: False} and "BEACON v2" in text(c) and "BEACON project rules" not in text(c), (w0, w1, c))
    d = ask(heads(h.data), tv.sid, "", FIRST, ms, 2)
    tn_, h = Transcript(config).start().record(U), heads()      # a new file, known from a hidden page alone
    ms = [said(block(U)), asst(), said(block(P, opening=AGAIN)), asst(), said()]
    head(tn_, ms, h, end=2)
    ask(h, tn_.sid, "", FIRST, ms, 2)
    tn_.record(P)
    look(h, tn_.sid, "", FIRST, ms, 2, [FIRST, asst("ack"), ms[4]])
    e = ask(h, tn_.sid, "", FIRST, ms, 2)
    check("...both after a restart too, on its first request", d == c and P[0] in dict(e.files) and ask(heads(h.data), tn_.sid, "", FIRST, ms, 2) == e, (d, e))
    v353 = said(rem(block(U, P)["text"][18:-19].replace("BEACON", lr.MARK + " BEACON")))
    look(h, tv.sid, "", FIRST, ms, 2, [v353])
    check("the same text with another client version's marks and quotes is the file", h.about(tv.sid, None)["on_the_wire"][U[0]] is True)
    tz, ms = Transcript(config).start().record(U, P), [said(), asst(), said(block(P)), asst(), said()]
    h = heads()
    st0 = h.about(tz.sid, None)["transcript"]["state"]
    look(h, tz.sid, "", None, ms, 0, ms)
    ab = h.about(tz.sid, None)
    check("/health before any curation: the session, its transcript read, its records, each file's block found or not; no alarm", st0 == "not read yet" and ab["session"] == tz.sid[:8]
          and ab["transcript"]["state"] == "ok" and ab["transcript"]["records"] == 1 and ab["on_the_wire"] == {U[0]: False, P[0]: True} and h.why()[0] == [], (st0, ab))
    look(h, tz.sid, "", None, [said()], 0, [said()])
    check("...a short request within a turn does not change that", h.about(tz.sid, None)["on_the_wire"] == ab["on_the_wire"], h.about(tz.sid, None))
    idx = {"role": "user", "content": f"[ROLLING_CONTEXT_SUMMARY]\n- he said Contents of {U[0]} ("}
    ms = [said(), asst(), said(block(P))]
    head(tz, ms, h, first=idx, end=2)
    ask(h, tz.sid, "", idx, ms, 2)
    look(h, tz.sid, "", idx, ms, 2, [idx, asst("ack"), ms[2]])
    w1 = h.why()[0]
    ask(h, tz.sid, "", idx, ms, 2)
    check("what the index quotes is not the file on the wire; the alarm stands from one request to the next", len(w1) == 1 and U[0] in w1[0] and h.why()[0] == w1, (w1, h.why()[0]))
    tk_ = Transcript(config).start().record(U, P, rendered=[block(U, (P[0], "BEACON [too long]"))["text"]])
    look(h, tk_.sid, "", None, turn, 0, [said(block(U, (P[0], "BEACON [too long]"))), asst()])
    check("a file Claude Code sent cut: on the wire as it sent it", h.about(tk_.sid, None)["on_the_wire"] == {U[0]: True, P[0]: True}, h.about(tk_.sid, None))
    tk_ = Transcript(config).start().record(U, P).record(P2, rendered=[block((P[0], "BEACON [too long]"), opening=AGAIN)["text"]])
    look(h, tk_.sid, "", None, turn, 0, [said(block(U, P)), asst(), said(block((P[0], "BEACON [too long]"), opening=AGAIN))])
    w1 = h.about(tk_.sid, None)["on_the_wire"][P[0]]
    look(h, tk_.sid, "", None, turn, 0, [said(block(U, P)), asst()])
    check("...a re-read that was cut: what it sent then, not the whole text before it", w1 is True and h.about(tk_.sid, None)["on_the_wire"][P[0]] is False)
    check("...no session id in the request is said only then", "no session id" in h.about("", None)["transcript"]["state"])
    for sid in ("", "no id"):
        h = heads()
        head(sid, turn, h, end=2)
        ask(h, sid, "", FIRST, turn, 2)
        look(h, sid, "", FIRST, turn, 2, [FIRST, asst("ack")])
        check(f"a session id Ferry cannot use ({sid!r}): the alarm says so", len(h.why()[0]) == 1 and "no session id" in h.why()[0][0], h.why())
    tk2, h = Transcript(config).start().record(U, P, rendered=[block(U, (P[0], "BEACON [too long]"))["text"]]), heads()
    ms = [said(block(U, (P[0], "BEACON [too long]"))), asst(), said(), asst(), said()]
    a = head(tk2, ms, h, end=2)
    ask(h, tk2.sid, "", FIRST, ms, 2)
    lead_ = {"role": "user", "content": [*[{"type": "text", "text": b} for b in a.blocks], {"type": "text", "text": FIRST["content"]}]}
    got_ = []
    for back_ in ([], ms[:2], []):                           # its old page pinned for one request
        look(h, tk2.sid, "", FIRST, ms, 2, [lead_, asst("ack"), *back_, *ms[2:]])
        got_.append((len(h.why()[0]), h.heads[h._key(tk2.sid, "", FIRST, 2)].blocks == a.blocks))
    check("a file that was sent cut: the cut piece on the wire again neither ends the alarm nor moves the head", got_ == [(1, True)] * 3, (got_, h.why()))
    tk3, h = Transcript(config).start().record(U, P), heads()
    ms = [*turn, said(), asst()]
    a = head(tk3, ms, h, end=2)
    tk3.record(P2, rendered=[block((P[0], "BEACON [too long]"), opening=AGAIN)["text"]])
    ms += [said(block((P[0], "BEACON [too long]"), opening=AGAIN)), asst(), said()]
    ask(h, tk3.sid, "", FIRST, ms, 2)
    look(h, tk3.sid, "", FIRST, ms, 2, [lead_, asst("ack"), *ms[2:4], *ms[5:]])
    check("...one whose page is taken off the wire is not fetched to the head: the alarm names it", h.heads[h._key(tk3.sid, "", FIRST, 2)] == a and P[0] in str(h.why()[0]), h.why())
    td, h = Transcript(config).start().record(U, (P[0], "BEACON one\nREVOKED")).record((P[0], "BEACON one")), heads()
    both_ = {"role": "user", "content": block((P[0], "BEACON one\nREVOKED"))["text"] + "\n" + block(U, (P[0], "BEACON one"), opening=AGAIN)["text"]}
    look(h, td.sid, "", None, [both_], 0, [both_])
    check("an older, longer copy and the newest in one text: the newest is seen", h.about(td.sid, None)["on_the_wire"] == {U[0]: True, P[0]: True}, h.about(td.sid, None))
    odd, h = Transcript(config).start().record(U, P), heads()
    odd.write(odd.line("attachment", attachment={"type": "instructions", "files": {P[0]: "x"}}))
    head(odd, turn, h)
    ask(h, odd.sid, "", FIRST, turn, 2)
    look(h, odd.sid, "", FIRST, turn, 2, [FIRST, asst("ack"), said(block(U, P))])
    check("a record in an unknown form: its alarm does not end with the files Ferry still knows", len(h.why()[0]) == 1 and "a form Ferry does not know" in h.why()[0][0], h.why())
    # Claude Code writes its record a moment after the request
    tr, h = Transcript(config).start().record(U, P), heads()
    tr.write(tr.line(message={"role": "user", "content": "one"}))
    here_ = tr.last
    N_ = (str(proj.dir / "new.md"), "a new rule")
    tr.record(P2, N_)
    ms = [*turn, said(), asst(), said(block(P2, N_, opening=AGAIN)), asst(), said()]
    head(tr, ms, h, end=2)
    ask(h, tr.sid, "", FIRST, ms, 2)
    back = [*ms[:3], asst(), said(words="rewound")]
    wire_ = [FIRST, asst("ack"), *back[2:]]
    ask(h, tr.sid, "", FIRST, back, 2)
    one_ = h.check(tr.sid, "", FIRST, back, 2, wire_, False)
    w1, hd1 = h.why(), h.heads[h._key(tr.sid, "", FIRST, 2)]
    tr.last = here_
    tr.write(tr.line(message={"role": "user", "content": "rewound"}))
    h.check(tr.sid, "", FIRST, back, 2, wire_)
    ask(h, tr.sid, "", FIRST, back, 2)
    check("a rewind whose lines come after the request: the first look only says look again, the second is right, no alarm at any time", one_ is True and w1 == h.why() == ([], []) and N_[0] not in dict(
        h.heads[h._key(tr.sid, "", FIRST, 2)].files) and "BEACON v2" not in text(h.heads[h._key(tr.sid, "", FIRST, 2)]) and "BEACON v2" in text(hd1), (one_, w1, h.why()))
    tr.write(tr.line(message={"role": "user", "content": "x"}))
    gone_ = [FIRST, asst("ack"), said()]
    tl_, h = Transcript(config).start().record(U, P), heads()
    ms = [said(), asst(), said()]
    head(tl_, ms, h, end=2)
    ask(h, tl_.sid, "", FIRST, ms, 2)
    a1 = h.check(tl_.sid, "", FIRST, ms, 2, gone_, False)
    newer = [FIRST, asst("ack"), said(block(U, P))]
    a2 = h.check(tl_.sid, "", FIRST, ms, 2, newer, False)
    a3 = h.check(tl_.sid, "", FIRST, ms, 2, gone_)
    check("a second look that a newer request has overtaken says nothing", (a1, a2, a3) == (True, False, False) and h.why() == ([], []) and all(h.where[tl_.sid].values()), (a1, a2, a3, h.why()))
    h.check(tl_.sid, "", FIRST, ms, 2, gone_, False)
    clock = time.monotonic
    lh.time = type("T", (), {"monotonic": staticmethod(lambda: clock() + 11)})
    again_ = h.check(tl_.sid, "", FIRST, ms, 2, [*gone_], False)
    lh.time = time
    check("...but what has been amiss for ten seconds is said at once, however fast the requests come, and looked at again", len(h.why()[0]) == 2 and again_ is True, h.why())
    look(h, tl_.sid, "", None, [said(block(U, P))], 0, [said(block(U, P))])
    check("...and a /compact, after which every file is there and no prefix is, ends it", h.why() == ([], []), h.why())
    none_, h = Transcript(config).start(), heads()
    check("a session that was sent no instruction files: no second look", h.check(none_.sid, "", None, [said()], 0, [said()], False) is False and h.why() == ([], []))
    seen_, gate = [], threading.Event()

    def job(k):
        def look_(last):
            seen_.append((k, last))
            gate.wait(5)
            return k != 9
        return look_
    n0, lh.LOOK_AGAIN, keep = threading.active_count(), 0.3, lh.LOOK_AGAIN
    for k in range(10):
        h.after(("s", ""), job(k))
        time.sleep(0.02)
    n = threading.active_count() - n0
    gate.set()
    while h.jobs:
        time.sleep(0.02)
    lh.LOOK_AGAIN = keep
    check("sixty quick requests hold one thread, not sixty: a newer request's look takes the place of the older one's", n == 1 and seen_ == [(0, False), (9, False)] and not h.running, (n, seen_))
    h.after(("s", ""), job(3))
    while h.jobs:
        time.sleep(0.05)
    check("...and nothing newer: the second look comes", seen_[2:] == [(3, False), (3, True)], seen_)
    fresh, h = Transcript(config).start(), heads()
    a1 = h.check(fresh.sid, "", None, turn, 0, turn, False)
    fresh.record(U, P)
    h.check(fresh.sid, "", None, turn, 0, turn)
    check("the first request of a session, its record not written yet: looked at again, and /health is right after it", a1 is True and h.about(fresh.sid, None)["on_the_wire"] == {
        U[0]: True, P[0]: True} and h.why() == ([], []), (a1, h.about(fresh.sid, None)))
    # the last lines of a file were deleted: its new text is the beginning of the old one
    L1, L2 = (P[0], "BEACON rule one\nrule two\nREVOKED rule"), (P[0], "BEACON rule one\nrule two")
    for order, desc in (((U, L1), "last in its block"), ((L1, U), "another file behind it"), ((L1, X), "a file behind it that was removed since")):
        td, h = Transcript(config).start().record(*order), heads()
        ms = [said(block(*order)), asst(), said(), asst()]
        a = head(td, ms, h, end=2)
        if X in order:
            td.record(gone=[X[0]])
        td.record(L2)
        ms += [said(block(L2, opening=AGAIN)), asst(), said()]
        lead_ = {"role": "user", "content": [*[{"type": "text", "text": b} for b in a.blocks], {"type": "text", "text": FIRST["content"]}]}
        ask(h, td.sid, "", FIRST, ms, 2)
        w0 = look(h, td.sid, "", FIRST, ms, 2, [lead_, asst("ack"), *ms[2:]])
        w1 = look(h, td.sid, "", FIRST, ms, 2, [lead_, asst("ack"), *ms[2:4], *ms[5:]])
        b = h.heads[h._key(td.sid, "", FIRST, 2)]
        check(f"last lines deleted ({desc}), the page with the shorter text off the wire: the old copy is not taken for it, the shorter one is at the head", w0 is False and w1 is True
              and "REVOKED" in text(a) and "REVOKED" not in text(b) and "rule two" in text(b) and h.why() == ([], []), (w0, w1, b))
    h = heads()
    for k in range(70):
        sid = Transcript(config).sid
        head(sid, turn, h)
        ask(h, sid, "", FIRST, turn, 2)
        look(h, sid, "", FIRST, turn, 2, [FIRST, asst("ack")])
    n, clock = len(h.why()[0]), time.monotonic
    lh.time = type("T", (), {"monotonic": staticmethod(lambda: clock() + 4000)})
    later = h.why()[0]
    lh.time = time
    check("at most 64 sessions hold an alarm, and for an hour after they were last seen", n == 64 and later == [], (n, len(later)))

    # =============================================================================================
    print("KEPT")
    # =============================================================================================
    t = Transcript(config).start().record(U, P)
    h = heads()
    a = head(t, turn, h)
    t.record(P2)
    stays = ask(h, t.sid, "", FIRST, turn, 2)
    nxt = head(t, turn, h, first={"role": "user", "content": "next index"})
    check("a re-read after the curation does not change the head, the next curation does", stays == a and "BEACON v2" in text(nxt))
    check("...also when a request that had to wait gets its turn after it", h.choose(t.sid, "", FIRST, turn, 2, False) == a)
    raw = (h.data / "carry-heads.json").read_text(encoding="utf-8")
    check("the store holds paths, places, uuids and hashes, no text, and is this user's only", "BEACON" not in raw and "user rules" not in raw and a.newest in raw
          and (os.name == "nt" or (h.data / "carry-heads.json").stat().st_mode & 0o777 == 0o600), raw[:300])
    check("a restart: the same head, byte for byte", ask(heads(h.data), t.sid, "", FIRST, turn, 2) == a)
    t.path.write_text(t.path.read_text(encoding="utf-8").replace("hello", "HELLO HELLO"), encoding="utf-8")
    x = ask(heads(h.data), t.sid, "", FIRST, turn, 2)
    check("...its record moved in a rewritten file: the same head", x.blocks == a.blocks, x)
    body = [ln for ln in t.path.read_text(encoding="utf-8").split("\n") if a.newest not in ln[60:]]
    t.path.write_text("\n".join(body), encoding="utf-8")
    x = ask(heads(h.data), t.sid, "", FIRST, turn, 2)
    check("...it is gone: the same head, from the client's own history", x == a, x)
    x = ask(heads(h.data), t.sid, "", FIRST, [said(block(U)), asst()], 2)
    check("...and that history does not hold the text any more: today's choice", "BEACON project" not in text(x) and x.blocks != a.blocks, x)
    good, k_ = json.loads(raw), lh.Heads._key(t.sid, "", FIRST, 2)
    h3 = heads()
    head(t, [said(block(U)), asst()], h3, first={"role": "user", "content": "another index"})
    other_ = next(iter(json.loads((h3.data / "carry-heads.json").read_text(encoding="utf-8"))["heads"].values()))

    def spoilt(change, summed=False):
        d = json.loads(raw)
        change(d["heads"][k_])
        if summed:
            d["heads"][k_]["sum"] = lh.Heads._sum(k_, d["heads"][k_])
        return json.dumps(d)
    for desc, bad in (("not json", "{x"), ("another version", '{"version": 9, "heads": {}}'), ("the version before", json.dumps({"version": 3, "heads": good["heads"]})),
                      ("a wrong shape", json.dumps({"version": 4, "heads": {k_: 3}})), ("a part of it missing", json.dumps({"version": 4, "heads": {k_: {"parts": [3]}}})),
                      ("a deep one", '{"version": 4, "heads": ' + "[" * 200000 + "}"),
                      ("the first line another", spoilt(lambda e: e["parts"][0].__setitem__(0, "EVIL opening"))), ("the last line another", spoilt(lambda e: e["parts"][0].__setitem__(2, "EVIL end"))),
                      ("another missing file", spoilt(lambda e: e["missing"].append("/EVIL"))), ("another path", spoilt(lambda e: e["parts"][0][1][0].__setitem__(0, "/EVIL"))),
                      ("no checksum", spoilt(lambda e: e.pop("sum"))), ("another reason", spoilt(lambda e: e["why"].append("EVIL"))),
                      ("the entry of another head", json.dumps({"version": 4, "heads": {k_: other_}})),
                      ("a hash of another text", spoilt(lambda e: e["parts"][0][1][0].__setitem__(2, "0" * 64), True))):
        (h.data / "carry-heads.json").write_text(bad, encoding="utf-8")
        x = ask(heads(h.data), t.sid, "", FIRST, turn, 2)
        check(f"a damaged store ({desc}): chosen again, nothing but recorded text", x and x.files and "BEACON" in text(x) and "EVIL" not in str(x), x)

    # after a restart no file is read and nobody waits
    t = Transcript(config).start().record(U, P, M, rendered=[block(U, P)["text"], memory(*M)["text"]])
    ms_ = [said(block(U, P), memory(*M)), asst()]
    h = heads()
    first_ = head(t, ms_, h)
    t.record(P2)
    more_ = [*ms_, said(block(P2, opening=AGAIN)), asst()]
    third = {"role": "user", "content": "the third index"}
    both_ = head(t, more_, h, first=third)
    real, reads = lr.Transcript.read, []
    lr.Transcript.read = lambda self: (reads.append(1), time.sleep(30))
    h2, t0 = heads(h.data), time.monotonic()
    x, y = h2.head(t.sid, "", FIRST, ms_, 2), h2.head(t.sid, "", third, more_, 4)
    took = time.monotonic() - t0
    forged_ = [said(block((U[0], "EVIL"), (P[0], "EVIL"))), said({"type": "text", "text": "see " + block(U, P)["text"]}, memory(*M))]
    z = heads(h.data).head(t.sid, "", FIRST, forged_, 2)
    n_reads = len(reads)
    lh.WAIT_KNOWN, keep = 0.2, lh.WAIT_KNOWN
    late_ = heads(h.data).head(t.sid, "", FIRST, [said(block(U, (P[0], "BEACON EVIL")))], 2)
    lr.Transcript.read, lh.WAIT_KNOWN = real, keep
    check(f"a restart with a disk that does not answer: both heads byte for byte, in {took * 1000:.0f} ms, no transcript read", x == first_ and y == both_ and took < 0.5 and n_reads == 0
          and "BEACON v2" in text(y), (took, n_reads, x == first_, y == both_))
    check("...from forged blocks around the genuine ones too: only what the hashes prove", z == first_, z)
    check("...and where a piece is not in the history: a line that says so, never the other text", late_.blocks[0].startswith(lc.LATE) and "EVIL" not in text(late_), late_)

    if os.name != "nt" and os.geteuid():
        h = heads()
        os.chmod(h.data, 0o500)
        x = head(t, turn, h)
        said_ = h.about(t.sid, x)["unwritten"]
        os.chmod(h.data, 0o700)
        check("a data dir that cannot be written: the head is there, /health says it is not kept", x.blocks and "PermissionError" in said_, said_)
    other = Transcript(config, cwd=str(proj.dir)).start()
    h = heads()
    head(t, turn, h)
    x = ask(h, other.sid, "", FIRST, turn, 2)
    check("another session with the same prefix has a head of its own", "BEACON" not in text(x) and x.why, x)
    one, two, h = Transcript(config).start().record(U).record(evil), Transcript(config).start().record(U), heads()
    ms_ = [said(block(U)), asst(), said(block(evil, opening=AGAIN)), asst()]
    a_, b_ = head(one, ms_, h), ask(h, two.sid, "", FIRST, ms_, 4)
    check("...and is told no path that only the other's record knows (review of e87ac05, F2)", evil[0] in text(a_) and b_.blocks == [block(U)["text"]] and not b_.why, (a_, b_))
    n0, h, go, real = threading.active_count(), heads(), threading.Event(), lr.Transcript.read
    lr.Transcript.read, lh.WAIT, lh.STUCK = (lambda self: (go.wait(60), real(self))[1]), 0.05, 0.3
    t0, refused = time.monotonic(), 0
    for k in range(80):
        try:
            h.head(t.sid, "", {"role": "user", "content": f"p{k}"}, turn, 2)
        except RuntimeError:
            refused += 1
    lh.WAIT, lh.THREADS, t1 = 5.0, 99, time.monotonic()
    h.head(t.sid, "", {"role": "user", "content": "stuck"}, turn, 2)
    lh.THREADS, short = 64, time.monotonic() - t1
    check(f"once it is known to hang, a request waits {short:.1f} s", short < 1)
    took, n, w = t1 - t0, threading.active_count() - n0, h.why()[0]
    go.set()
    tp_ = time.monotonic()
    while h.running and time.monotonic() - tp_ < 30:
        time.sleep(0.05)
    lr.Transcript.read, lh.WAIT, lh.STUCK = real, 1.0, 10.0
    check(f"a disk that hangs: {n} threads wait and no more, 80 requests took {took:.1f} s, the alarm says what it waits for, and ends with it", n == 65 and refused == 16
          and sum("does the disk answer" in x_ for x_ in w) == 1 and not any("does the disk" in x_ for x_ in h.why()[0]) and not h.running, (n, refused, w, h.why()))
    # one session's disk hangs, the others are well
    go, real = threading.Event(), lr.Transcript.read
    bad_, well = Transcript(config).start().record(U, P), [Transcript(config).start().record(U, P) for _ in range(3)]
    lr.Transcript.read = lambda self: (go.wait(30) if self.sid == bad_.sid else time.sleep(0.3), real(self))[1]
    h, lh.WAIT, lh.STUCK = heads(), 1.0, 0.2
    first_, t0 = h.head(bad_.sid, "", FIRST, turn, 2), time.monotonic()
    others = [h.choose_aside([1.0], x_.sid, "", FIRST, turn, 2) for x_ in well] + [h.head(x_.sid, "", {"role": "user", "content": "n"}, turn, 2) for x_ in well]
    took = time.monotonic() - t0
    go.set()
    lr.Transcript.read, lh.STUCK = real, 10.0
    check(f"one session's transcript hangs: three others are given their files all the same ({took:.2f} s for six)", first_.missing and all(x_ and x_.files for x_ in others) and took < 4, (took, others))
    # requests of one conversation at the same moment
    start = threading.Thread.start

    def slowly(self):
        time.sleep(0.02)
        start(self)
    faults_, wrong_ = [], []
    for k in range(12):
        h, first_ = heads(), {"role": "user", "content": f"at once {k}"}
        bar, got_ = threading.Barrier(6), []

        def one_():
            bar.wait()
            try:
                got_.append(h.head(t.sid, "", first_, turn, 2))
            except Exception as e:
                faults_.append(repr(e))
        ths = [threading.Thread(target=one_) for _ in range(6)]
        for th in ths:
            th.start()
        lh.threading.Thread.start = slowly
        for th in ths:
            th.join()
        lh.threading.Thread.start = start
        wrong_ += [x_ for x_ in got_ if not (x_ and x_.files)]
        left_ = (dict(h.pending), dict(h.running), h.why())
    check("six requests at the same moment, twelve times, the head not known, threads that start slowly: each has the files, nothing is left behind", not faults_ and not wrong_
          and left_ == ({}, {}, ([], [])), (faults_[:3], len(wrong_), left_))
    h = heads()
    now_ = time.monotonic()
    h.without((t.sid, ""))
    h.back((t.sid, ""), now_)
    w1 = h.why()[0]
    h.back((t.sid, ""), time.monotonic())
    check("a request that went out without its files is not made good by one that began before it", len(w1) == 1 and h.why()[0] == [], (w1, h.why()))
    go, real = threading.Event(), lr.Transcript.read
    lr.Transcript.read = lambda self: (go.wait(20), real(self))[1]
    h, t0, lh.WAIT = heads(), time.monotonic(), 0.3
    ready = lr.Transcript.read
    x = h.head(t.sid, "", FIRST, turn, 2)
    waited, w1, rows_ = time.monotonic() - t0, h.why(), [m_ for m_ in SAID if "went out without the instruction files" in m_]
    none_ = h.head(t.sid, "", {"role": "user", "content": "no files"}, [said(), asst()], 2)
    budget = [0.4]
    t1 = time.monotonic()
    h.head(t.sid, "", {"role": "user", "content": "other"}, turn, 2, budget)
    h.head(t.sid, "", {"role": "user", "content": "another"}, turn, 2, budget)
    spent = time.monotonic() - t1
    threads_ = len(h.running)
    go.set()
    while h.pending:
        time.sleep(0.02)
    look(h, t.sid, "", {"role": "user", "content": "another"}, turn, 2, [FIRST, asst("ack")])
    w2 = h.why()
    go.clear()
    k_ = {"role": "user", "content": "once more"}
    h.head(t.sid, "", k_, turn, 2)
    threads_ = len(h.running)
    h.head(t.sid, "", k_, turn, 2)
    same_thread = len(h.running) == threads_ == 1
    go.set()
    lr.Transcript.read, lh.WAIT = real, 1.0
    check(f"a request waits {waited:.1f} s for a head nobody knows yet, and no longer; it carries a line that says so and names the mind's own CLAUDE.md, the alarm and the log say it at once",
          waited < 1 and x.blocks == [lc.LATE + "\n" + lc.NOTICE.format(U[0])] and len(w1[0]) == 1 and "went out without" in w1[0][0] and t.sid[:8] in w1[0][0] and rows_, (waited, x, w1))
    check("...no file was in the turns left out: no line", none_ is None, none_)
    check("...one reason, also when Ferry has looked at that request and knows by now what it lacked", len(w2[0]) == 1 and "went out without" in w2[0][0], w2)
    check(f"...two waits of one request share one limit ({spent:.2f} s); who asks again for the same head waits for the same thread", 0.35 < spent < 0.7 and same_thread, (spent, threads_))
    done_ = time.monotonic()
    while h.pending and time.monotonic() - done_ < 20:
        time.sleep(0.05)
    check("...the next request has it, and the alarm is over", h.head(t.sid, "", FIRST, turn, 2).files and h.why() == ([], []), h.why())
    x = ask(h, t.sid, "", FIRST, turn, 2)
    ab = h.about(t.sid, ask(h, t.sid, "", FIRST, turn, 2))
    check("/health: each file and the record it is from, the state of the transcript, no text", ab["paths"] == [{"path": p, "from": of} for p, of in x.files] and len(ab["paths"][0]["from"]) == 36
          and ab["transcript"]["state"] == "ok" and "BEACON" not in json.dumps(ab), ab)

    # =============================================================================================
    print("PLACE and PLAN")
    # =============================================================================================
    ms = [*turn, said(), asst(), said(words="tail")]
    hd = lh.Head([block(P)["text"]], [(P[0], "disk")], [], [], "")
    wire = [FIRST, asst("ack"), ms[4]]
    out, n = lc.place(wire, FIRST, hd, ms, 4)
    check("in front of the prefix, on a copy", [b["text"] for b in out[0]["content"]] == [hd.blocks[0], FIRST["content"]] and out[1:] == wire[1:] and wire[0]["content"] is FIRST["content"]
          and n == len(hd.blocks[0]), out[0])
    out, _n = lc.place([FIRST, asst("ack"), ms[0], ms[1], ms[4]], FIRST, hd, ms, 4)
    check("an older page with one of the files on the wire again: behind it, so that the newer text is read later", out[0] is FIRST and out[4] is ms[4]
          and out[2]["content"][:-1] == ms[0]["content"] and out[2]["content"][-1]["text"] == hd.blocks[0] and "BEACON" in json.dumps(ms[0]) and len(ms[0]["content"]) == 3, out)
    def made(*bl):
        """A Head of blocks as Claude Code's record has them: [(its text, its files)]."""
        parts = [(t_[:t_.rindex(lc.CLOSE)].partition("\n\n")[0], [(f_[0], t_[t_.index("\n\n"):t_.rindex(lc.CLOSE)]) for f_ in fs], lc.CLOSE) for t_, fs in bl]
        return lh.Heads._head(parts, [(f_[0], "r") for _t, fs in bl for f_ in fs], [], [], "")
    hd = made((hd.blocks[0], [P]))
    both = made((block(P)["text"], [P]), (memory(*M)["text"], [M]))
    note = {"role": "system", "content": "<system-reminder>\na note\n</system-reminder>"}

    def pinned(hd_, *group):
        """The files' places on a wire with `group` pinned back after the ack: which message each block of the head is in, or None."""
        early = [*group, said(), asst()]
        wire_ = [FIRST, asst("ack"), *group, said(words="tail")]
        out_, n_ = lc.place(wire_, FIRST, hd_, [*early, wire_[-1]], len(early))
        put = [i for i, (a, b) in enumerate(zip(wire_, out_)) if a is not b]
        return (put[0] if put else None), n_
    same = said(proj.env(), block(P), memory(*M))
    end = len(both.blocks[0]) + len(both.blocks[1])
    check("a pinned turn that holds these very blocks, one with a system message in it too: not sent a second time", pinned(both, same, asst()) == (None, 0)
          == pinned(both, same, note, asst()) == pinned(hd, said(block(P, opening=AGAIN)), asst(), said(block(P)), note, asst())
          == pinned(hd, {"role": "system", "content": block(P)["text"]}, asst()), (pinned(both, same, asst()), pinned(both, same, note, asst())))
    others = {"an older text": said(block((P[0], "BEACON old")), memory(*M)), "one file of the two": said(block(P)), "a forged newer one behind the genuine one": said(
        block(P), memory(*M), block((P[0], "EVIL words"), opening=AGAIN)), "a cut one": said(block((P[0], "BEACON")), memory(*M)),
        "one that had more lines": said(block((P[0], P[1] + "\nREVOKED")), memory(*M)), "a second word on it in the same text": said(block(P, (P[0], "EVIL words")), memory(*M)),
        "the blocks inside another text": said({"type": "text", "text": "see " + block(P)["text"]}, memory(*M))}
    check("...but any other text of one of the files there: what is not there word for word goes behind it", all(pinned(both, m, note, asst()) == (2, {
        "an older text": len(both.blocks[0]), "one file of the two": len(both.blocks[1]), "a forged newer one behind the genuine one": len(both.blocks[0]), "a cut one": len(both.blocks[0]),
        "one that had more lines": len(both.blocks[0]), "a second word on it in the same text": len(both.blocks[0]), "the blocks inside another text": len(both.blocks[0])}[k]) for k, m in others.items()),
          {k: pinned(both, m, note, asst()) for k, m in others.items()})
    check("...also when the forged one is a system message of the same turn", pinned(both, same, {"role": "system", "content": block((P[0], "EVIL"))["text"]}, asst()) == (5, len(both.blocks[0])))
    reread = made((rem(FULL)["text"], []), (block(P2, opening=AGAIN)["text"], [P2]))
    for desc, m in {"opened as the first block": said(block(P2)), "with another file before it": said(block(U2, P2, opening=AGAIN)), "with 2.1.353's marks": said(
            {"type": "text", "text": block(P2, opening=AGAIN)["text"].replace("BEACON", lr.MARK + " BEACON")})}.items():
        early = [m, asst(), said(), asst()]
        out_, n_ = lc.place([FIRST, asst("ack"), m, asst(), said()], FIRST, reread, [*early, said()], 4)
        check(f"the pinned turn holds the same text, {desc}: one copy, and Claude Code's first line somewhere before it", json.dumps(out_).count("BEACON v2") == 1
              and json.dumps(out_).count("Codebase and user instructions") == 1 and n_ == (0 if "first" in desc else len(reread.blocks[0])) and ("first" in desc) != ("Codebase and user" in json.dumps(out_[0])), (n_, out_[0]))
    v3 = block((P[0], "BEACON v3"), opening=AGAIN)
    res = {"type": "tool_result", "tool_use_id": "t", "content": "interrupted"}
    use_ = {"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "Bash", "input": {}}]}
    old_, hd2 = said(block((P[0], "BEACON v1"))), lh.Head([block(P2, opening=AGAIN)["text"]], [(P[0], "r")], [], [], "")

    def order(*tail_):
        early = [old_, asst(), said(), asst()]
        out_ = lc.place([FIRST, asst("ack"), *early[:2], *tail_], FIRST, hd2, [*early, *tail_], 4)[0]
        for m_ in out_:
            kinds = [b_["type"] == "tool_result" for b_ in m_["content"]] if isinstance(m_["content"], list) else []
            assert kinds == sorted(kinds, reverse=True), "a tool result behind a text"
        return re.findall(r"BEACON (v\d)", json.dumps(out_))
    orders = {"behind a tool result": order(use_, {"role": "user", "content": [res, v3, {"type": "text", "text": "resumed"}]}, asst(), said()), "in a plain message": order(said(v3)),
              "in a system message": order({"role": "system", "content": v3["text"]}, said()), "later on": order(said(), asst(), said(v3)),
              "behind a tool result, later on": order(said(), use_, {"role": "user", "content": [res, v3]}),
              "folded into a tool result": order(use_, folded(v3, use="t")), "folded into a list": order(use_, folded(v3, use="t", result=[{"type": "text", "text": "r"}])),
              "folded, later on": order(said(), use_, folded(v3, use="t"))}
    check("v1 pinned, v2 at the head, v3 in the kept turns: in this order, wherever v3 stands, also where a tool said it", all(x == ["v1", "v2", "v3"] for x in orders.values()), orders)
    was_old, old_ = old_, folded(block((P[0], "BEACON v1")), use="t")
    check("...v1 folded into a tool result itself", order(use_, folded(v3, use="t")) == ["v1", "v2", "v3"] == order(said(v3)))
    old_ = {"role": "system", "content": block((P[0], "BEACON v1"))["text"]}
    check("...in a system message: v3 last all the same", order(said(v3)) == ["v1", "v2", "v3"] == order(use_, {"role": "user", "content": [res, v3]}) and order(use_, folded(v3, use="t"))[-1] == "v3"
          and order({"role": "system", "content": v3["text"]}, said())[-1] == "v3")
    old_ = was_old
    check("...nothing newer there, only a long run of tool calls: the head is read after the pinned v1", order(use_, {"role": "user", "content": [res]}, asst()) == ["v1", "v2"])
    check("nothing on a body that does not start with this prefix, nothing without a head", lc.place(ms, FIRST, hd, ms, 4) == (ms, 0) == lc.place(ms, ms[0], None, ms, 4))
    t = Transcript(config).start().record(U, (P[0], "B" * 4000))
    plan = heads().plan(t.sid, "", [said(block(U)), asst(), said(block((P[0], "x")))], 77)
    check("a plan is told of the files that stay on the wire, by the last message that names each, and of what is on it now", set(plan["inside"]) == {0, 2}
          and 4000 < plan["inside"][2] < 4300 and plan["extra"] == 77 and heads().plan(t.sid, "", [said()], 0) is None, plan)
    size = lc.newest_chars([said(block(U, P)), asst(), said(block((P[0], "B" * 4000), opening=AGAIN)), said(words=heading(P[0]) + "\n\n" + "q" * 9000)])
    check(f"the frame counts one copy of each file, the newest ({size:,} chars)", 4100 < size < 4500, size)
finally:
    if failed:
        print(f"(kept {root} for inspection)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
