"""CLAUDE.md, rules, imports and MEMORY.md survive a curation (Crossing and Hark, 2025-12-25).

Claude Code sends them once, at the head of a user message, and a curation evicts that message.
What stands at the head of the injected prefix instead is composed by lead_head.py from Claude
Code's own records (lead_records.py) or the mind's own files on disk. NOTHING OF IT COMES FROM THE
REQUEST: that is asked one thing, whether it names a file Ferry already knows (names()). A block
somebody else puts into a prompt is not read, so its words cannot matter; the most it can
do is a yes for a file of the mind's own.

This module is the wire side: that question, where the blocks go, and the size of the frame.
"""
import hashlib
import logging
import re

log = logging.getLogger("rolling-context")
CARRYING = False              # server.py says so when the carry is on: only then are these files part of the frame

NOTICE = "[Ferry: instructions from {} were in the turns left out here; that text is not carried. Read the file if you need it.]"
_SECTION = re.compile(r"\n\n(?:This replaces any earlier copy of the file\.\n)?Contents of (.+?) \([^()\n]*\):\n")


def sha(text):
    return hashlib.blake2b(text.encode("utf-8", "surrogatepass"), digest_size=16).hexdigest()


def shown(path):
    """A path as Ferry prints it: one line of printable characters, at most 160."""
    path = "".join(c if c.isprintable() else "?" for c in path)
    return path if len(path) <= 160 else path[:159] + "…"


def _texts(message):
    """The texts of a user or system message, wherever they stand in it; no tool results."""
    content = message.get("content") if isinstance(message, dict) and message.get("role") in ("user", "system") else None
    if isinstance(content, str):
        return [content]
    return [b["text"] for b in content if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)
            ] if isinstance(content, list) else []


def names(message, path):
    """THE question to a request: does this message name this file as Claude Code does? In any text of it: messages that were queued
    are merged into one, and Claude Code's block may stand behind them."""
    return any(f"Contents of {path} (" in t for t in _texts(message))


def shows_files(messages):
    """Do these messages hold a file as Claude Code sends one, whichever?"""
    return any(_SECTION.search(t) for m in messages for t in _texts(m))


def newest_chars(messages):
    """About the size of one copy of every instruction file in `messages`: for the plan and the frame, nothing else."""
    size = {}
    for m in messages or []:
        for t in _texts(m):
            if t.lstrip().startswith("<system-reminder>") and "Contents of " in t:
                found = list(_SECTION.finditer(t))
                for f, end in zip(found, [*(x.start() for x in found[1:]), len(t)]):
                    size[f[1]] = end - f.start()
    return sum(size.values())


def place(wire, first, head, messages, end):
    """-> (wire, chars added). `first`: the injected prefix's own first message, which replaced messages[:end]; only a wire
    that starts with that very object is touched, and what changes is COPIED (stored prefixes are shared between threads).
    The blocks go in front of it. Where an older message that names one of these files is on the wire again (a pinned page,
    re-inserted after the ack), they go to the first user message of the kept turns, behind its tool results: later than the older
    text, before anything newer. If the last it says of them is these very blocks, they are not sent twice."""
    if first is None or not wire or wire[0] is not first or not head or not head.blocks:
        return wire, 0
    early = {id(m) for m in messages[:end]}
    said = [(i, t.strip()) for i, m in enumerate(wire) if id(m) in early for t in _texts(m) if any(f"Contents of {p} (" in t for p, _of in head.files)]
    if said and [t for _i, t in said[-len(head.blocks):]] == [t.strip() for t in head.blocks]:
        return wire, 0
    at = 0
    for i in range(said[-1][0] + 1, len(wire)) if said else ():
        if id(wire[i]) not in early and (wire[i].get("role") == "user" or any(names(wire[i], p) for p, _of in head.files)):
            at = i if wire[i].get("role") == "user" else 0          # (a newer text in a system message comes first: in front of all)
            break
    content = wire[at].get("content")
    content = content if isinstance(content, list) else [{"type": "text", "text": content}]
    behind = max((k + 1 for k, b in enumerate(content) if isinstance(b, dict) and b.get("type") == "tool_result"), default=0)
    out = list(wire)
    out[at] = dict(wire[at], content=[*content[:behind], *({"type": "text", "text": t} for t in head.blocks), *content[behind:]])
    return out, sum(map(len, head.blocks))
