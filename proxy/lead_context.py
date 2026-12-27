"""CLAUDE.md, rules, imports and MEMORY.md survive a curation (Crossing and Hark, 2025-12-25).

Claude Code sends them once, at the head of a user message, and a curation evicts that message.
What stands at the head of the injected prefix instead is composed by lead_head.py from Claude
Code's own records (lead_records.py), and of nothing else. NO WORD OF A REQUEST DECIDES WHAT IT IS:
that is asked whether it names a file Ferry already knows (names()), and after a restart for a piece whose
hash Ferry has written down (found()). A block somebody else puts into a prompt is not read for anything
else, so its words cannot matter.

This module is the wire side: that question, where the blocks go, and the size of the frame.
"""
import hashlib
import logging
import re
from hashlib import sha256

log = logging.getLogger("rolling-context")
CARRYING = False              # server.py says so when the carry is on: only then are these files part of the frame

NOTICE = "[Ferry: instructions from {} were in the turns left out here; that text is not carried. Read the file if you need it.]"
LATE = ("[Ferry: the instruction files of this session (CLAUDE.md and the like) were in the turns left out here, and are missing from this request. "
        "They come back with one of the next.]")
UNKNOWN = ("[Ferry: the instruction files of this session (CLAUDE.md and the like) were in the turns left out here, and are not carried: Ferry finds no "
           "record of them. Read those you need.]")
CLOSE = "\n</system-reminder>"
AGAIN = "This replaces any earlier copy of the file.\n"
# What Claude Code 2.1.353 adds inside a file's text on the wire; left out of account when a text is looked for in its block.
MARK = "[text of this file, not a heading from Claude Code]"
EACH_LINE = "Each line's leading \"> \" was added here: leave it out of edits to the file."
_SECTION = re.compile(r"\n\n(?:This replaces any earlier copy of the file\.\n)?Contents of (.+?) \([^()\n]*\):\n")


def sha(text):
    return hashlib.blake2b(text.encode("utf-8", "surrogatepass"), digest_size=16).hexdigest()


def same(text):
    """A text without what may differ between a file's record, its finished block and the wire: marks, quotes, blanks."""
    return re.sub(r"[>\s]", "", text.replace(EACH_LINE, "").replace(MARK, ""))


def proof(text):
    """What Ferry writes down of a piece of a head, to know it again: its length and hash, never a word."""
    return [len(text), sha256(text.encode("utf-8", "surrogatepass")).hexdigest()]


def found(messages, path, size, digest):
    """The piece of a head that is this file's, cut out of the client's own history, or None. Whoever wrote it there: it is the very text
    Ferry chose from Claude Code's record, or its hash would be another."""
    for m in messages:
        for t in _texts(m):
            for k, x in enumerate(re.finditer(r"\n\n(?:" + re.escape(AGAIN) + ")?" + re.escape(f"Contents of {path} ("), t)):
                if k < 50 and proof(t[x.start():x.start() + size]) == [size, digest]:
                    return t[x.start():x.start() + size]


def shown(path):
    """A path as Ferry prints it: one line of printable characters, at most 160."""
    path = "".join(c if c.isprintable() else "?" for c in path)
    return path if len(path) <= 160 else path[:159] + "…"


_BEHIND = re.compile(r"(?:\A|\n\n)(?=<system-reminder>\n)")


def _folded(result):
    """The end of a tool's result, if it is as Claude Code makes it. MEASURED on 2.1.285 and 2.1.353: where the history ends with a tool result
    (an agent that handed in its report, or came to its maxTurns) and is gone on with, its blocks go INTO that result: behind a string and an
    empty line, or as further texts of a list. A tool's own output can end just so, and nobody can tell. So this may make Ferry look for a
    file, from the record; it is no sign that there is one, and none of its words are used. (From the FIRST such place on, not the last
    reminder only: a CLAUDE.md may hold a whole one itself.)"""
    c = result.get("content")
    if isinstance(c, str):
        m = _BEHIND.search(c) if c.endswith((CLOSE, CLOSE + "\n")) else None
        return [c[m.end():]] if m else []
    return [x["text"] for x in c if isinstance(x, dict) and isinstance(x.get("text"), str) and x["text"].startswith("<system-reminder>\n")] if isinstance(c, list) else []


def _texts(message, folded=True):
    """The texts of a user or system message, wherever they stand in it; `folded`: what may be Claude Code's at the end of a tool result too."""
    content = message.get("content") if isinstance(message, dict) and message.get("role") in ("user", "system") else None
    if isinstance(content, str):
        return [content]
    out = []
    for b in content if isinstance(content, list) else ():
        if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str):
            out.append(b["text"])
        elif folded and isinstance(b, dict) and b.get("type") == "tool_result":
            out += _folded(b)
    return out


def names(message, path):
    """THE question to a request: does this message name this file as Claude Code does? In any text of it: messages that were queued
    are merged into one, and Claude Code's block may stand behind them."""
    return any(f"Contents of {path} (" in t for t in _texts(message))


def shows_files(messages, folded=False):
    """Do these messages hold a file as Claude Code sends one, whichever? `folded`: or may they, at the end of a tool result?"""
    return any(_SECTION.search(t) for m in messages for t in _texts(m, folded))


def newest_chars(messages):
    """About the size of one copy of every instruction file in `messages`: for the plan and the frame, nothing else."""
    size = {}
    for m in messages or []:
        for t in _texts(m, False):
            if t.lstrip().startswith("<system-reminder>") and "Contents of " in t:
                found = list(_SECTION.finditer(t))
                for f, end in zip(found, [*(x.start() for x in found[1:]), len(t)]):
                    size[f[1]] = end - f.start()
    return sum(size.values())


def _there(said, files, path, piece):
    """Is this very text the last word of these messages on the file, in a block as Claude Code sends one? `said`: [(index, text)] of all that name one of `files`."""
    text = next((t for _i, t in reversed(said) if f"Contents of {path} (" in t), "").lstrip()
    x, w = same(text), same(piece.lstrip("\n").removeprefix(AGAIN))
    at = x.rfind(same(f"Contents of {path} ("))
    ends = tuple(same(e) for e in [CLOSE, "Instructions no longer present: ", *(f"{a}Contents of {p} (" for p in files for a in ("", AGAIN))])
    return text.startswith("<system-reminder>") and x.startswith(w, at) and x.startswith(ends, at + len(w))


def place(wire, first, head, messages, end):
    """-> (wire, chars added). `first`: the injected prefix's own first message, which replaced messages[:end]; only a wire
    that starts with that very object is touched, and what changes is COPIED (stored prefixes are shared between threads).
    The blocks go in front of it. Where an older message that names one of these files is on the wire again (a pinned page,
    re-inserted after the ack), they go right behind the last such: later than the older text, before anything newer. A file of which the last word there is this very text, however Claude Code opened that block, is not sent twice."""
    if first is None or not wire or wire[0] is not first or not head or not head.blocks:
        return wire, 0
    early, files = {id(m) for m in messages[:end]}, [p for p, _of in head.files]
    said = [(i, t) for i, m in enumerate(wire) if id(m) in early for t in _texts(m) if any(f"Contents of {p} (" in t for p in files)]
    blocks, at = head.blocks, 0
    if said and any(_there(said, files, p, t) for _o, ps, _c in head.parts for p, t in ps):
        left = [(o, [t for p, t in ps if not _there(said, files, p, t)], c) for o, ps, c in head.parts]
        opening, first_left, close = left[0]
        blocks = [o + "".join(ts) + c for o, ts, c in left if ts] + head.blocks[len(head.parts):]
        said = said if blocks else []
        if not first_left and not any(t.lstrip().startswith(opening) for i, m in enumerate(wire) if id(m) in early for t in _texts(m)):
            blocks = [opening + close, *blocks]              # (Claude Code's first line: a re-read refers to it)
        if not blocks:
            return wire, 0
    behind = 0
    if said and wire[said[-1][0]].get("role") == "user":
        at, behind = said[-1][0], None                       # (its end)
    elif said:                                               # a system message: into the next user message, behind its tool results
        at = next((i for i in range(said[-1][0] + 1, len(wire)) if wire[i].get("role") == "user" or any(names(wire[i], p) for p in files)), 0)
        if wire[at].get("role") != "user" or any(names(wire[at], p) and not any(f"Contents of {p} (" in t for t in _texts(wire[at], False)) for p in files):
            at = 0                                           # (what is newer comes first there: in front of all)
        behind = sum(isinstance(b, dict) and b.get("type") == "tool_result" for b in wire[at].get("content") or [])
    content = wire[at].get("content")
    content = content if isinstance(content, list) else [{"type": "text", "text": content}]
    behind = len(content) if behind is None else behind
    out = list(wire)
    out[at] = dict(wire[at], content=[*content[:behind], *({"type": "text", "text": t} for t in blocks), *content[behind:]])
    return out, sum(map(len, blocks))
