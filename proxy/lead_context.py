"""CLAUDE.md on the wire after curation (Crossing's spec; Hark, 2026-12-24).

Claude Code does NOT put CLAUDE.md in the system prompt. It sends it as a
<system-reminder> text block at the head of messages[0]. Ferry evicts messages[0]
with the first curation, so without this module the mind's CLAUDE.md is absent from
every later request. The fix is wire-only: on each request the block is read from the
CURRENT raw messages[0] and placed, verbatim, at the head of the injected prefix's
first user message. Nothing is stored; stored prefixes never hold it.

MEASURED (Claude Code 2.1.285 and 2.1.353, a stub upstream, synthetic files):
messages[0] is a LIST. Every reminder is a text block of its own and the user's text is
the last block. claude-opus-5-5: [instructions, attribution, user text]; environment,
tool and skill lists are a `system` message at [1]. claude-haiku-4-5: nine or more
reminders (hook output, environment, model, deferred tools, agents, skills, tokens
left, INSTRUCTIONS, session context, date, attribution), then the user text. All
CLAUDE.md files (user, project, local, @imports) share the ONE instructions block.
Claude Code does not escape reminder tags quoted inside a CLAUDE.md.

THE RULE. Walk the blocks of messages[0] from the first; stop at the first one that is
not a <system-reminder> text block (the user's own content). Of that leading run carry
only the block(s) that open with INSTRUCTIONS, the sentence Claude Code writes above the
CLAUDE.md files. Every other reminder is passed over, because a reminder can hold a
human's words (a UserPromptSubmit hook's output, a queued message) or a value a later,
evicted reminder replaced (date, tokens left).

HOW IT FAILS
  * Claude Code rewords that sentence: nothing is recognised, nothing is carried
    (CLAUDE.md is lost after the first curation, as before). server.py logs it on every
    injection.
  * messages[0] is not where the current text is; this module reads messages[0] only.
    An edited CLAUDE.md: messages[0] keeps the OLD text for the life of the history, and on
    resume a later turn announces the new one ("Instruction files were re-read when this
    session started; ..."). Once that turn is evicted, the OLD text alone is on the wire.
    After /compact: two shapes. The reminders, then the summary, in messages[0]: carried.
    Or, when an assistant reply is kept across the boundary, messages[0] is the bare summary
    and the reminders lead the first NEW user turn: not carried.
  * One text block holding the reminder AND the user's words (never seen): only the text
    up to the FIRST closing tag is carried; a CLAUDE.md quoting that tag is then cut there.
  * One text block "<reminder>…</> words <reminder>…</>" opening with INSTRUCTIONS (never
    seen) reads as one whole reminder: the words between would be carried.

Stdlib only; no side effects; never mutates a message.
"""

__all__ = ["OPEN", "CLOSE", "INSTRUCTIONS", "leading_context", "chars", "place"]

OPEN = "<system-reminder>"
CLOSE = "</system-reminder>"
INSTRUCTIONS = "Codebase and user instructions are shown below."


def _is_instructions(text):
    return text.startswith(OPEN) and text[len(OPEN):].lstrip().startswith(INSTRUCTIONS)


def leading_context(messages):
    """The instructions block(s) in the leading reminder run of messages[0], in order: the
    request's own block dicts by identity (a new block only when a span is split out of a
    string or of a block that also holds other text). [] when there is none."""
    m = messages[0] if isinstance(messages, list) and messages else None
    if not isinstance(m, dict) or m.get("role") != "user":
        return []
    content = m.get("content")
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
    out = []
    for b in blocks if isinstance(blocks, list) else []:
        text = b.get("text") if isinstance(b, dict) and b.get("type") == "text" else None
        text = text.strip() if isinstance(text, str) else ""
        if not text.startswith(OPEN):
            break                                 # the first real user content
        whole = text.endswith(CLOSE)
        if whole and _is_instructions(text):
            out.append(b)
            continue
        while text.startswith(OPEN) and CLOSE in text:
            end = text.index(CLOSE) + len(CLOSE)
            if _is_instructions(text):
                out.append({"type": "text", "text": text[:end]})
            text = text[end:].lstrip()
        if not whole:
            break                                 # this block goes on into the user's words
    return out


def chars(blocks):
    return sum(len(b["text"]) for b in blocks)


def place(wire, head, blocks, raw_first):
    """-> (wire, chars added). `head` is the injected prefix's own first message: only a wire
    that starts with that very object is touched, and it is COPIED, never mutated (stored
    prefixes are shared between request threads). No message is added, so no index moves.
    Never a second copy: nothing is placed while `raw_first` (the raw messages[0]) is on the
    wire itself (a pinned first group), nor a block whose text a message already carries."""
    if not blocks or not wire or head is None or wire[0] is not head:
        return wire, 0
    if any(m is raw_first for m in wire):
        return wire, 0
    there = {b["text"].strip() for m in wire if isinstance(m.get("content"), list)
             for b in m["content"]
             if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)
             and b["text"].lstrip().startswith(OPEN)}
    add = [b for b in blocks if b["text"].strip() not in there]
    if not add:
        return wire, 0
    content = head.get("content")
    rest = content if isinstance(content, list) else [{"type": "text", "text": content}]
    return [dict(head, content=[*add, *rest]), *wire[1:]], chars(add)
