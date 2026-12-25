"""CLAUDE.md on the wire after curation (Crossing's spec; Hark, 2026-12-24/25).

Claude Code does NOT put CLAUDE.md in the system prompt. It sends it as <system-reminder>
text blocks at the head of USER messages: all files once, in messages[0]; then, when files
changed, a block with only the changed ones at the head of a later turn. messages[0] keeps the
OLD text. Ferry evicts these messages like any turn. So on every request the LATEST copy of
each instruction file is read from the evicted part of the CURRENT raw history and placed,
verbatim, at the head of the injected prefix. Wire only: nothing is stored.

MEASURED (Claude Code 2.1.285 and 2.1.353 against a stub, synthetic files):
  * Every reminder is a text block of its own, ahead of the user's own block; a message queued
    mid-turn and a tool_result are never ahead of an instructions block.
  * A block is: <system-reminder> \\n one opening line, then per file
        \\n\\nContents of <absolute path> (<label>):\\n\\n<text, blank ends trimmed>
    then, for files that went away, \\n\\nInstructions no longer present: <absolute path>
    then \\n</system-reminder>. An empty file is not listed. Nothing in a file is escaped.
  * A re-read lists only files that DIFFER from their last copy; an unchanged resume adds none.
  * After /compact everything is sent afresh: in messages[0] with the summary, or (when an
    assistant reply is kept) at the head of the first new user turn.

THE RULE. In each user message walk the blocks from the first and stop at the first that is not
a <system-reminder> text block. Of that run take only blocks that open with INSTRUCTIONS or
REREAD: other reminders can hold a human's words (a hook's output, a queued message). Cut
each into file sections and keep, per path, the latest; a file whose latest copy is still on
the wire is not carried. The first block's opening line stays even with no file left: re-reads
say "the instructions preamble above still applies".

DOUBT KEEPS. A file may quote a delimiter line. Only a block's FIRST delimiter is certain (its
place is fixed). A later one replaces an older copy only if at least half of that older copy's
lines are in it; else both stay, newest last. A block with a delimiter this module does not know
(an unlisted label), or the same path twice, is not cut: it stays whole, and is logged.

HOW IT FAILS
  * Claude Code rewords an opening: that block is not carried. Logged when such a reminder still
    names a CLAUDE.md (_near_miss); server.py also logs when nothing at all is carried.
  * A human pastes a complete instructions reminder, tags included, as the first thing in a
    message: it is indistinguishable and is carried.
  * One text block "<reminder>…</> words <reminder>…</>" opening with INSTRUCTIONS or REREAD
    (never seen) reads as one reminder: the words between would be carried. A STRING message is
    always cut at the first closing tag, so there a file quoting that tag is cut short.
  * A file wholly rewritten together with an earlier-listed one keeps its old copy too, ahead of
    the new, until it is re-read first in a block. Never the reverse.

No side effects but the log; never mutates a message.
"""
import functools
import logging
import re

__all__ = ["OPEN", "CLOSE", "INSTRUCTIONS", "REREAD", "select", "chars", "place"]

log = logging.getLogger("rolling-context")

OPEN = "<system-reminder>"
CLOSE = "</system-reminder>"
# The openings, matched by the words common to every variant.
# 2.1.285, 2.1.353: "Codebase and user instructions are shown below. Be sure to adhere to these
#   instructions. IMPORTANT: These instructions OVERRIDE any default behavior and you MUST follow
#   them exactly as written."
INSTRUCTIONS = "Codebase and user instructions are shown below"
# 2.1.285, 2.1.353, seen on the wire: "Instruction files were re-read when this session started;
#   these differ from their earlier copies — each replaces its earlier copy, and the instructions
#   preamble above still applies:" and, only removals, "Instruction files were re-read when this
#   session started."
# 2.1.353, reasons read from the package's strings, NOT seen on the wire: "after settings were
#   synced onto this machine", "after a working directory was added" / "was removed", "after the
#   organization's managed settings changed", "after the organization's policy arrived", "after
#   memory was paused / resumed for this session", "after auto-memory was turned off / back on for
#   this session", "after the memory folder went out of use", "after notes came back to the memory
#   folder", "after a plugin had the context re-read", "after the choice on instruction files from
#   outside the project changed", "after a check of this machine's managed folder", "after this
#   chat's claude.ai Project changed", "after an earlier read of the attached claude.ai Project
#   failed", "after this chat was moved out of its claude.ai Project, which no longer applies".
REREAD = "Instruction files were re-read"
# The labels in 2.1.353's strings. Any other label on an absolute path is a doubt, not a cut.
LABELS = ("project instructions, checked into the codebase",
          "user's private project instructions, not checked in",
          "user's private global instructions for all projects",
          "user's auto-memory, persists across conversations",
          "organization-managed policy instructions")

_ABS = r"(?:/|[A-Za-z]:[\\/]|\\\\)"
_FILE = re.compile(r"\n\nContents of (" + _ABS + r"[^\n]*) \((?:" + "|".join(map(re.escape, LABELS)) + r")\):(?=\n)")
_FILE_LIKE = re.compile(r"\n\nContents of " + _ABS + r"[^\n]*:(?=\n)")
_GONE = re.compile(r"\n\nInstructions no longer present: (" + _ABS + r"[^\n]*)")
_GONE_RUN = re.compile(r"(?:\n\nInstructions no longer present: " + _ABS + r"[^\n]*)+\Z")


def _opening(text):
    """INSTRUCTIONS, REREAD, or None (`text` starts with OPEN)."""
    t = text[len(OPEN):len(OPEN) + 200].lstrip()
    return INSTRUCTIONS if t.startswith(INSTRUCTIONS) else REREAD if t.startswith(REREAD) else None


@functools.lru_cache(maxsize=64)
def _near_miss(text):
    """Log (once per text) a leading reminder that looks like an instructions block but opens in
    words this module does not know. No content in the log: it may be a human's."""
    if "\nContents of " in text and "CLAUDE.md" in text:
        log.warning(f"[FERRY] a leading reminder ({len(text):,} chars) names a CLAUDE.md under "
                    f"\"Contents of\" but opens in no known way: NOT carried. If Claude Code reworded "
                    f"its instructions block, add the opening to proxy/lead_context.py")


def _leading(message):
    """The instruction blocks in one message's leading reminder run: its own block dicts by
    identity (a new one only for a span cut out of text that also holds other words)."""
    if not isinstance(message, dict) or message.get("role") != "user":
        return []
    content = message.get("content")
    is_str = isinstance(content, str)
    out = []
    for b in [{"type": "text", "text": content}] if is_str else content if isinstance(content, list) else []:
        text = b.get("text") if isinstance(b, dict) and b.get("type") == "text" else None
        text = text.lstrip() if isinstance(text, str) else ""
        if not text.startswith(OPEN):
            break                                 # the first real user content
        whole = not is_str and text.rstrip().endswith(CLOSE)
        if whole and _opening(text):
            out.append(b)
            continue
        while text.startswith(OPEN) and CLOSE in text:
            end = text.index(CLOSE) + len(CLOSE)
            if _opening(text):
                out.append({"type": "text", "text": text[:end]})
            else:
                _near_miss(text[:end])
            text = text[end:].lstrip()
        if text.strip() and not whole:
            break                                 # this block goes on into the user's words
    return out


@functools.lru_cache(maxsize=64)
def _cut(text):
    """One block -> (end of the opening, ((path, certain, start, end), ...), start of the close),
    or None when it cannot be cut with certainty (logged once)."""
    close = text.rstrip().rfind(CLOSE)
    close -= text[:close].endswith("\n")
    body = text[:close]
    gone_at = m.start() if (m := _GONE_RUN.search(body)) else close
    marks = [(f.start(), f.group(1)) for f in _FILE.finditer(body, 0, gone_at)]
    like = len(_FILE_LIKE.findall(body[:gone_at]))
    marks += [(g.start(), g.group(1)) for g in _GONE.finditer(body, gone_at)]
    head = body[:marks[0][0]].strip() if marks else ""
    if (not marks or like != sum(1 for s, _p in marks if s < gone_at)
            or "\n" in head[len(OPEN):].strip() or len({p for _s, p in marks}) != len(marks)):
        log.warning(f"[FERRY] an instructions block ({len(text):,} chars, {len(marks)} known file line(s), "
                    f"{like} look-alike(s)) cannot be cut into files with certainty: carried whole")
        return None
    ends = [s for s, _p in marks[1:]] + [close]
    first_gone = marks[0][0] >= gone_at           # a block of removals only: every line's place is fixed
    return marks[0][0], tuple((p, k == 0 or first_gone, s, e)
                              for k, ((s, p), e) in enumerate(zip(marks, ends))), close


def _lines(section):
    """A file section's own lines (without its delimiter line; a removal line is its own text)."""
    rows = [r.strip() for r in section.strip().split("\n") if r.strip()]
    return rows[1:] if section.startswith("\n\nContents of ") else rows


def _holds(new, old):
    olds = _lines(old)
    news = {r.strip() for r in new.split("\n")}
    return 2 * sum(r in news for r in olds) >= len(olds)


def select(messages, end, wire_ids=None):
    """What must be carried for a wire whose prefix replaces messages[:end] -> [(index, block)],
    in original order: the latest copy of every instruction file, unless a message after `end`
    that is on the wire (id() in wire_ids) holds a later one. An untouched block is returned by
    identity, a partly superseded one as a new block of its verbatim spans."""
    parts, opens = [], []            # parts: [index, block, path or None, certain, start, end]
    for i, m in enumerate(messages or []):
        if i >= end and (wire_ids is None or id(m) not in wire_ids):
            continue
        for b in _leading(m):
            cut = _cut(b["text"])
            if _opening(b["text"].lstrip()) == INSTRUCTIONS:
                opens.append((i, id(b)))
            if cut is None:
                parts.append((i, b, None, False, 0, len(b["text"])))
            else:
                parts.extend((i, b, p, sure, s, e) for p, sure, s, e in cut[1])
    if not parts:
        return []

    def replaced(k):
        i, b, path, _sure, s, e = parts[k]
        old = b["text"][s:e]
        for _i, nb, npath, sure, ns, ne in parts[k + 1:]:
            new = nb["text"][ns:ne]
            if path is None:                      # a whole block: only by the same text again
                if npath is None and new.strip() == old.strip():
                    return True
            elif path == npath:
                if sure or _holds(new, old):
                    return True
            elif npath is None and path in _FILE.findall(new) and _holds(new, old):
                return True
        return False

    keep = [p for k, p in enumerate(parts) if p[0] < end and not replaced(k)]
    out = []
    for i, b in {id(p[1]): p[:2] for p in parts if p[0] < end}.values():
        mine = [p for p in keep if p[1] is b]
        cut = _cut(b["text"])
        if cut is None or len(mine) == len(cut[1]):
            if mine:
                out.append((i, b))
        elif mine or (opens and opens[-1] == (i, id(b))):
            t = b["text"]
            out.append((i, dict(b, text=t[:cut[0]] + "".join(t[s:e] for *_x, s, e in mine) + t[cut[2]:])))
    return out


def chars(found):
    return sum(len(b["text"]) for _i, b in found)


def _plain_user(message):
    c = message.get("content")
    return message.get("role") == "user" and not any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in (c if isinstance(c, list) else []))


def _with(message, blocks):
    content = message.get("content")
    rest = content if isinstance(content, list) else [{"type": "text", "text": content}]
    return dict(message, content=[*blocks, *rest])


def place(wire, head, messages, end):
    """-> (wire, chars added). `head` is the injected prefix's own first message (it replaced
    messages[:end]): only a wire that starts with that very object is touched, and what changes is
    COPIED, never mutated (stored prefixes are shared between request threads). No message is
    added, so no index moves.

    An evicted message can itself be back on the wire (a pinned group, re-inserted after the ack).
    What it holds is not carried a second time; and what is NEWER than it must be read after it,
    so that goes to the head of the first plain user message behind the re-inserted ones."""
    if head is None or not wire or wire[0] is not head:
        return wire, 0
    found = select(messages, end, {id(m) for m in wire})
    if not found:
        return wire, 0
    at = {id(m): i for i, m in enumerate(messages[:end])}
    back = [(p, at[id(m)]) for p, m in enumerate(wire) if id(m) in at]
    holds = [i for _p, i in back if _leading(messages[i])]
    first = min(holds, default=end)
    out = list(wire)
    ahead, later = [b for i, b in found if i < first], []
    for i, b in found:
        if i > first and (later or i not in holds):   # a held one again only to follow a newer-placed one
            later.append(b)
    added = sum(len(b["text"]) for b in ahead + later)
    if later:
        p = next((p for p in range(back[-1][0] + 1, len(out)) if _plain_user(out[p])), None)
        if p is None:
            ahead += later                        # nowhere behind them: ahead, never lost
        else:
            out[p] = _with(out[p], later)
    if ahead:
        out[0] = _with(head, ahead)
    return out, added
