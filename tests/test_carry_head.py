#!/usr/bin/env python3
"""What stands at the head of a curated prefix in place of the instruction files it left out (proxy/lead_head.py,
lead_records.py, lead_context.py; in process, over real files and transcripts in a temp directory).

  RECORD   the head is cut out of Claude Code's own finished blocks: byte for byte for unedited files; edits,
           removals, /compact, only the files the evicted turns name; THE GUARD: a text that is not whole there
  FORGED   nothing of a request reaches the head, whatever it says; the most it can do is a yes for a known file
  BRANCH   a rewind: the records on the way back count, a head made from another one is chosen anew
  AGENTS   its own transcript; Explore gets nothing; a "fork" goes on from its parent's
  READER   only what was appended; a half line, a rewritten, shrunk, moved, second and linked file, a line too long
  DISK     without a record four places, as Claude Code renders them (37 measured shapes), its limits for MEMORY.md
  LOST     the line, the alarm, its reasons, its end
  KEPT     the head stays until the next curation, over a restart, a live edit, a damaged store; no text on disk
  PLACE    in front of the prefix, or behind an older page that is on the wire again

Hark, 2025-12-26.
"""
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO / "tests"), str(REPO / "proxy")]
from _carry import AGAIN, CONFIG, FULL, Project, Transcript, asst, block, heading, memory, rem, said  # noqa: E402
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
    x = head(tg, [said(block(P)), asst()])
    check("...with nothing else to carry: the line alone, no opening before it", x.blocks == [lc.NOTICE.format(P[0])] and len(x.why) == 1, x)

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
    h.check(tb.sid, FIRST, ms, 2, ms)
    after = ask(h, tb.sid, "", FIRST, ms, 2)
    check("...a head made from the abandoned record is chosen anew after the next response", "BEACON v2" in text(before) and after.blocks == [block(U, P)["text"]], after)
    tb.record((P[0], "BEACON v3"))
    h.check(tb.sid, FIRST, ms, 2, [*ms, said(block(U, P))])
    check("...a new record on the same branch changes nothing before the next curation", ask(h, tb.sid, "", FIRST, ms, 2) == after)
    tr_ = Transcript(config).start().record(U, P)
    tr_.write(tr_.line(message={"role": "user", "content": "one"}))
    one, h, ms_ = tr_.last, heads(), turn + [said(), asst()]
    tr_.record(gone=[P[0]])
    a = head(tr_, ms_, h, end=2)
    tr_.last = one
    tr_.write(tr_.line(message={"role": "user", "content": "back at one"}))
    h.check(tr_.sid, FIRST, ms_, 2, ms_)
    b = ask(h, tr_.sid, "", FIRST, ms_, 2)
    check("...a rewind to before a file was removed brings it back", a.blocks == [block(U)["text"]] and b.blocks == [block(U, P)["text"]], (a, b))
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
    x = head(t, turn, agent="anothere")
    check("an agent without a transcript: nothing is added", not x.blocks and not x.why, x)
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
    (now, _b, _n), tr = ts.current(t.sid)
    cut_ = now[P[0]].uuid != json.loads(half)["uuid"], seen[0]
    t.write(half[90:])
    (now, _b, _n), tr = ts.current(t.sid)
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
        results.append(set(ts.current(t.sid)[0][0] or ()))
        t.path.write_text(body, encoding="utf-8")
    check("a replaced, a shrunk and a rewritten file are read from the start", results == [{U[0]}] * 3, results)
    lr.Transcript._line = real
    lr.MAX_LINE, keep = 3000, lr.MAX_LINE
    tl = Transcript(config).start().record(U, P)
    tl.write(tl.line(message={"role": "user", "content": "L" * 9000}))
    tl.record(P2)
    (now, _b, _n), tr = lr.Transcripts(str(config)).current(tl.sid)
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
    h = heads()
    head(tw, turn, h)
    tw.path.unlink()
    moved = config / "projects" / "-moved" / second.path.name
    moved.parent.mkdir()
    os.replace(second.path, moved)
    check("a transcript that moved (EnterWorktree) is found", "BEACON v2" in text(head(tw, turn, h, first={"role": "user", "content": "next"})))
    moved.unlink()
    x = head(tw, turn, h, first={"role": "user", "content": "the one after"})
    check("...one that was deleted: as if there had never been one, an alarm", x.blocks[0] == block(U)["text"] and "is not under Ferry's config dir" in str(x.why), x)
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
    print("DISK")
    # =============================================================================================
    data = json.loads((REPO / "tests" / "fixtures" / "carry_render.json").read_text(encoding="utf-8"))
    wrong = [n for n, (raw, shown) in data.items() if lh.render(raw) != shown]
    check(f"a file as Claude Code renders it: {len(data)} shapes measured on 2.1.285 and 2.1.353, two of them other, by a comment only", len(data) == 37
          and wrong == ["indent 3", "in a div"], wrong)
    check("...what JavaScript's trim() takes away: a second byte-order mark too", lh.render("\ufeff\ufeff\n\u00a0a \ufeff b\u3000\ufeff\n") == "a \ufeff b",
          lh.render("\ufeff\ufeff\n\u00a0a \ufeff b\u3000\ufeff\n"))
    units = {"200 lines": ("\n".join(["- x"] * 200), None), "201 lines": ("\n".join(["- x"] * 201), 200), "24,999 units": ("\n".join(["x" * 499] * 50), None),
             "25,002 units": ("\n".join(["x" * 499] * 50) + "\nyy", 50), "one line of 30,000": ("z" * 30000, 1), "emoji: 49,849 bytes, 25,000 units at most": (
                 "\n".join(["\U0001f642" * 249] * 50), None), "200 lines and a comment": ("- a\n<!-- x -->\n" + "\n".join(["- x"] * 199), None)}
    got = {n: lh.render(raw, True) for n, (raw, _k) in units.items()}
    check("MEMORY.md at Claude Code's limits: 200 lines, 25,000 UTF-16 units, counted without comments", all(
        (lh.SHORT in got[n]) == (k is not None) and (k is None or got[n].count("\n") + 1 - 2 == k) for n, (_r, k) in units.items())
        and len(got["one line of 30,000"]) == 25000 + len(lh.SHORT), {n: (len(g), g.count("\n") + 1, lh.SHORT in g) for n, g in got.items()})

    old = Transcript(config, cwd=str(proj.dir)).start()
    HM = proj.write(root / "home" / "CLAUDE.md", "BEACON home rules")
    RL = proj.write(config / "rules" / "r.md", "a rule")
    MM = proj.write(old.path.parent / "memory" / "MEMORY.md", "- mem")
    os.chmod(HM[0], 0o664)
    own = [said(block(HM, U, RL, MM)), asst()]
    x = head(old, own)
    check("a session without a record: the four places, as they are on disk now, one block, no alarm", x.blocks == [block(HM, U, RL, MM)["text"]] and not x.why, x)
    proj.write(MM[0], "- mem, edited live")
    check("...an edit since counts: the mind's own file is better than its old text", "edited live" in text(head(old, own)))
    check("...only what the evicted turns name", head(old, [said(block(U)), asst()]).blocks == [block(U)["text"]])
    check("...and never beside records: a file they do not have is not taken from the disk", "a rule" not in text(head(Transcript(config).start().record(U), own)))
    no = {"a deeper rule": proj.write(config / "rules" / "deep" / "x.md", "EVIL"), "a plugin's file": proj.write(config / "plugins" / "p" / "CLAUDE.md", "EVIL"),
          "$HOME/CLAUDE.local.md": proj.write(root / "home" / "CLAUDE.local.md", "EVIL"), "another project's MEMORY.md": proj.write(
              config / "projects" / "-x" / "memory" / "MEMORY.md", "EVIL"), "a cloned repository's": evil, "an import": proj.write(config / "imp.md", "EVIL")}
    for desc, f in no.items():
        x = head(old, [said(block(f)), asst()])
        check(f"never from the disk: {desc}", not x.blocks, x)
    if os.name != "nt":
        for f, mode in ((HM, 0o666), (U, 0o666), (RL, 0o666)):
            os.chmod(f[0], mode)
        a = head(old, own)
        for f in (HM, U, RL):
            os.chmod(f[0], 0o644)
        uid = os.getuid
        os.getuid = lambda: uid() + 1
        b = head(old, own)
        os.getuid = uid
        os.symlink(evil[0], config / "rules" / "out.md")
        lh.MAX_FILE, keep = 5, lh.MAX_FILE
        x = head(old, [said(block(U)), asst()])
        lh.MAX_FILE = keep
        check("not a file over the size limit", x.missing == [U[0]] and x.why, x)
        c = head(old, [said(block((str(config / "rules" / "out.md"), "EVIL words"))), asst()])
        check("not a file everyone may write, not another user's, not a link to elsewhere: the line and the alarm", a.blocks[0] == block((MM[0], "- mem, edited live"))["text"]
              and all(lc.NOTICE.format(f[0]) in text(a) for f in (HM, U, RL)) and a.why and "BEACON" not in text(b) and b.why and "EVIL" not in text(c) and c.why, (a, b, c))
        os.unlink(config / "rules" / "out.md")
    for desc, val in (("unset", None), ("/", "/"), ("relative", "home")):
        os.environ.pop(HOME)
        if val:
            os.environ[HOME] = val
        h = heads()
        x, places = head(old, [said(block(HM)), asst()], h), [p for p, _k in h._places(None) if ".claude" not in p]
        os.environ[HOME] = str(root / "home")
        check(f"HOME {desc}: no file of it", "BEACON" not in text(x) and not places, (x, places))

    # =============================================================================================
    print("LOST")
    # =============================================================================================
    h = heads()
    x = head(old, turn, h)
    check("a project's file in a session without a record: known by the folder the transcript names, so a line and an alarm; the user's as text",
          x.blocks == [block(U)["text"], lc.NOTICE.format(P[0])] and len(x.why) == 1 and "has no record of them" in x.why[0], x)
    ask(h, old.sid, "", FIRST, turn, 2)
    why = h.why()
    old.record(U, P)
    h.check(old.sid, FIRST, turn, 2, [said(block(U, P))])
    check("...the alarm names the session, and ends when a resume has written a record; the head stays", len(why) == 1 and old.sid[:8] in why[0] and h.why() == []
          and ask(h, old.sid, "", FIRST, turn, 2).blocks == x.blocks, (why, h.why()))
    x = head(old_ := Transcript(config, cwd=str(proj.dir)).start(), [said(block((str(proj.dir / "CLAUDE.local.md"), "EVIL"))), asst()])
    check("a project's file that is not there: nothing", not x.blocks and not x.why, x)
    h = heads()

    def bad(words=evil[1]):
        raise ValueError(words)
    r1, w1 = h.do(bad), h.why()
    h.do(h.about, old_.sid, None)
    w2 = h.why()
    bad = lambda: 7
    bad.__name__ = "bad"
    r3, w3 = h.do(bad), h.why()
    check("a failure of the carry itself: nothing is raised, an alarm without the error's text, until that very step works again", r1 is None and w1 == w2 == [
        "the carry failed: ValueError in bad"] and r3 == 7 and w3 == [] and "EVIL" not in str(SAID[-3:]), (r1, w1, w2, r3, w3))
    deep = Transcript(config, cwd=str(proj.dir / "a" / "b")).start()
    check("...also from a folder below it", lc.NOTICE.format(P[0]) in text(head(deep, turn)))
    for desc, sid, about in (("no session id", "", "carry no session id"), ("no transcript", Transcript(config).sid, "is not under Ferry's config dir")):
        x = head(sid, turn)
        check(f"{desc}: the user's file from the disk, an alarm that says why", block(U)["text"] in x.blocks and about in str(x.why), x)
    # a file the session has is nowhere: an alarm, whatever was or was not recognised
    tz, h = Transcript(config).start().record(U, P), heads()
    ms = [said(), asst(), said(block(P)), asst(), said()]
    a = head(tz, ms, h, end=2)
    ask(h, tz.sid, "", FIRST, ms, 2)
    h.check(tz.sid, FIRST, ms, 2, [FIRST, asst("ack"), *ms[2:]])
    ab = h.about(tz.sid, h.heads[h._key(tz.sid, "", FIRST, 2)])
    check("a file of this session's record that no message names: neither carried nor on the wire, an alarm says so; the one in the kept turns is fine",
          not a.blocks and len(h.why()) == 1 and U[0] in h.why()[0] and "neither on the wire nor carried" in h.why()[0] and ab["on_the_wire"] == {U[0]: False, P[0]: True}, (a, h.why(), ab))
    h.check(tz.sid, FIRST, ms, 2, [FIRST, asst("ack"), ms[4]])
    b = h.heads[h._key(tz.sid, "", FIRST, 2)]
    check("...the page of the kept turns that names it taken off the wire (tags): it is at the head from the next request on", b.blocks == [block(P)["text"]], b)
    ask(h, tz.sid, "", FIRST, ms, 2)
    h.check(tz.sid, FIRST, ms, 2, [FIRST, asst("ack"), said(block(U, P))])
    check("...the alarm ends when it is on the wire", h.why() == [], h.why())
    to_, h = Transcript(config, cwd=str(proj.dir)).start(), heads()
    head(to_, [said(), asst()], h, end=2)
    ask(h, to_.sid, "", FIRST, [said(), asst()], 2)
    h.check(to_.sid, FIRST, [said(), asst()], 2, [FIRST, asst("ack")])
    check("...without a record: the user's CLAUDE.md, which Claude Code always sends", len(h.why()) == 1 and U[0] in h.why()[0], h.why())
    if os.name != "nt":
        link = root / "cfg"
        os.symlink(config, link)
        h = lh.Heads(str(h.data), str(link))
        by = (str(config / "CLAUDE.md"), U[1])
        by_ = [said(block(by)), asst(), said()]
        for end in (2, 0):
            head(to_, by_, h, end=end)
            ask(h, to_.sid, "", FIRST, by_, end)
            h.check(to_.sid, FIRST, by_, end, [FIRST, asst("ack"), *by_[end:]])
            check(f"a config dir that is a link, its file spelled the other way, {'at the head' if end else 'in the kept turns'}: no alarm", h.why() == [], h.why())
    h = heads()
    st0 = h.about(tz.sid, None)["transcript"]["state"]
    h.check(tz.sid, None, ms, 0, ms)
    ab = h.about(tz.sid, None)
    check("/health before any curation: the session, its transcript read, its records, each file's block found or not; no alarm", st0 == "not read yet" and ab["session"] == tz.sid[:8]
          and ab["transcript"]["state"] == "ok" and ab["transcript"]["records"] == 1 and ab["on_the_wire"] == {U[0]: False, P[0]: True} and h.why() == [], (st0, ab))
    h.check(tz.sid, None, [said()], 0, [said()])
    check("...a short request within a turn does not change that", h.about(tz.sid, None)["on_the_wire"] == ab["on_the_wire"], h.about(tz.sid, None))
    idx = {"role": "user", "content": f"[ROLLING_CONTEXT_SUMMARY]\n- he said Contents of {U[0]} ("}
    ms = [said(), asst(), said(block(P))]
    head(tz, ms, h, first=idx, end=2)
    ask(h, tz.sid, "", idx, ms, 2)
    h.check(tz.sid, idx, ms, 2, [idx, asst("ack"), ms[2]])
    w1 = h.why()
    ask(h, tz.sid, "", idx, ms, 2)
    check("what the index quotes is not the file on the wire; the alarm stands from one request to the next", len(w1) == 1 and U[0] in w1[0] and h.why() == w1, (w1, h.why()))
    check("...no session id in the request is said only then", "no session id" in h.about("", None)["transcript"]["state"])
    h = heads()
    for k in range(70):
        sid = Transcript(config).sid
        head(sid, turn, h)
        ask(h, sid, "", FIRST, turn, 2)
    n, clock = len(h.why()), time.monotonic
    lh.time = type("T", (), {"monotonic": staticmethod(lambda: clock() + 4000)})
    later = h.why()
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
    check("the store holds paths, places and uuids, no text, and is this user's only", "BEACON" not in raw and "user rules" not in raw and a.newest in raw
          and (os.name == "nt" or (h.data / "carry-heads.json").stat().st_mode & 0o777 == 0o600), raw[:300])
    check("a restart: the same head, byte for byte", ask(heads(h.data), t.sid, "", FIRST, turn, 2) == a)
    t.path.write_text(t.path.read_text(encoding="utf-8").replace("hello", "HELLO HELLO"), encoding="utf-8")
    x = ask(heads(h.data), t.sid, "", FIRST, turn, 2)
    check("...its record moved in a rewritten file: the same head", x.blocks == a.blocks, x)
    body = [ln for ln in t.path.read_text(encoding="utf-8").split("\n") if a.newest not in ln[60:]]
    t.path.write_text("\n".join(body), encoding="utf-8")
    x = ask(heads(h.data), t.sid, "", FIRST, turn, 2)
    check("...it is gone: today's", "BEACON v2" in text(x), x)
    for desc, bad in (("not json", "{x"), ("another version", '{"version": 9, "heads": {}}'), ("a wrong shape", json.dumps({"version": 1, "heads": {
            lh.Heads._key(t.sid, "", FIRST, 2): {"parts": [3]}}}))):
        (h.data / "carry-heads.json").write_text(bad, encoding="utf-8")
        x = ask(heads(h.data), t.sid, "", FIRST, turn, 2)
        check(f"a damaged store ({desc}): chosen again", x and "BEACON v2" in text(x), x)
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
    go, real = threading.Event(), lr.Transcript.read
    lr.Transcript.read = lambda self: (go.wait(20), real(self))[1]
    h, t0, lh.WAIT = heads(), time.monotonic(), 0.3
    x = h.head(t.sid, "", FIRST, turn, 2)
    waited = time.monotonic() - t0
    go.set()
    lr.Transcript.read, lh.WAIT = real, 1.0
    check(f"a request waits {waited:.1f} s for a head nobody knows yet, and no longer; the next one has it", x is None and waited < 1 and ask(h, t.sid, "", FIRST, turn, 2).blocks)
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
    check("an older page with one of the files on the wire again: behind it, so that the newer text is read later", out[0] is FIRST and out[2] is ms[0]
          and out[4]["content"][0]["text"] == hd.blocks[0], out)
    both = lh.Head([block(P)["text"], memory(*M)["text"]], [(P[0], "r"), (M[0], "r")], [], [], "")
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
        "the blocks inside another text": said({"type": "text", "text": "see " + block(P)["text"]}, memory(*M))}
    check("...but any other text of one of the files there: the whole head goes behind it", all(pinned(both, m, note, asst()) == (5, end) for m in others.values()),
          {k: pinned(both, m, note, asst()) for k, m in others.items()})
    check("...also when the forged one is a system message of the same turn", pinned(both, same, {"role": "system", "content": block((P[0], "EVIL"))["text"]}, asst()) == (5, end))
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
