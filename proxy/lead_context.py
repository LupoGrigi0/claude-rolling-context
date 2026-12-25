"""CLAUDE.md on the wire after curation (Crossing's spec; Hark, 2026-12-24/25).

Claude Code does NOT put CLAUDE.md in the system prompt. It sends it as <system-reminder>
blocks at the head of USER messages: every file in messages[0]; then, when files changed, a
block with only those at the head of a later turn, messages[0] keeping the OLD text. Ferry
evicts these messages like any turn. So on each request the current copy of each file is taken
from the turns that left the wire, if it is proven to be Claude Code's (lead_gate.py), and placed
at the head of the injected prefix. Wire only: no text is stored.

NOTHING BUT A FILE'S PROVEN TEXT IS COPIED from a request. What stands around it, the opening line,
the heading with its label, the memory line, a removal line, may be anybody's: Ferry writes those
itself (compose, build), in the words it knows of Claude Code. For a genuine block that is the same
text byte for byte. Words Ferry does not know are replaced by the nearest it knows, and counted
(lead_gate.py, /health "carry" other_words): then the client is a new one.

MEASURED (Claude Code 2.1.285, 2.1.353; a stub upstream, synthetic files). A block is
    <system-reminder> \\n one opening line
    \\n\\nContents of <absolute path> (<label>):\\n\\n<text>          per file
    \\n\\nInstructions no longer present: <absolute path>           per file that went away
    \\n</system-reminder>
2.1.353 sends MEMORY.md in a block of its own ("Auto-memory is shown below."), each line behind
"> ", and marks a heading quoted inside a file ("[text of this file, not a heading from Claude
Code] Contents of ..."). 2.1.285 does neither, so there a file can contain what looks like the
next file's heading: lead_gate.py joins such a cut again when the proof says it was one file.

A BLOCK COUNTS (reminders, _blocks) only if the message is a LIST, the block is one whole
reminder with a known opening, nothing but reminders stands before it, and it is NOT THE LAST
block: the last one is the prompt, whoever wrote it. The rest is a human's, a hook's, a tool's.

CHOICE (select), per path, among the copies that are not on the wire: the proven one of the highest
rank. If the newest copy in the request is not proven or not that one, its text is not sent; and
if what is sent is not the file either, one fixed line names the file (NOTICE), but only a file that
is proven to be one of the mind's own; any others are only counted (OTHERS). The choice is made
once per curated prefix, so message 0 changes only when a curation does.
"""
import hashlib
import logging
import os
import re
import unicodedata
from collections import namedtuple

log = logging.getLogger("rolling-context")

OPEN, CLOSE = "<system-reminder>", "</system-reminder>"
CARRYING = False          # server.py says so once the gate has started: only then are these files part of the frame
# CLAUDE CODE'S WORDS AROUND A FILE'S TEXT. What is carried is composed of these, never copied.
INSTRUCTIONS, REREAD, MEMORY = ("Codebase and user instructions are shown below", "Instruction files were re-read",
                                "Auto-memory is shown below")
OPENINGS = (INSTRUCTIONS, REREAD, MEMORY)          # what every variant of an opening line begins with
FULL = INSTRUCTIONS + (". Be sure to adhere to these instructions. IMPORTANT: These instructions OVERRIDE any default behavior "
                       "and you MUST follow them exactly as written.")
# Seen on the wire (285, 353): the first. The others are read from 353's strings.
REASONS = ("when this session started", "after a working directory was added", "after a working directory was removed",
           "after the organization's managed settings changed", "after the organization's policy arrived",
           "after memory was paused for this session", "after memory was resumed for this session",
           "after auto-memory was turned off for this session", "after auto-memory was turned back on for this session",
           "after a plugin had the context re-read", "after settings were synced onto this machine",
           "after the choice on instruction files from outside the project changed", "after a check of this machine's managed folder",
           "after this chat was moved out of its claude.ai Project, which no longer applies", "after this chat's claude.ai Project changed",
           "after an earlier read of the attached claude.ai Project failed", "after the memory folder went out of use",
           "after notes came back to the memory folder")
REPLACES = ("; these differ from their earlier copies \u2014 each replaces its earlier copy, and the instructions preamble above still "
            "applies:")
LINES = {FULL, MEMORY + ".", *(f"{REREAD} {r}{end}" for r in REASONS for end in (REPLACES, "."))}
AGAIN = "This replaces any earlier copy of the file.\n"
GONE = "Instructions no longer present: "
LABELS = {"User": "user's private global instructions for all projects", "Project": "project instructions, checked into the codebase",
          "Local": "user's private project instructions, not checked in", "AutoMem": "user's auto-memory, persists across conversations",
          "Managed": "organization-managed policy instructions"}          # by the record's `type`; any other: "instructions"
QUOTED = "[text of this file, not a heading from Claude Code] "
BREAKS = "\n\r\x0b\x0c\x85\u2028\u2029"
_HEADING = re.compile(r"[\W\d_]*(?:contents[\W\d_]*of|instructions[\W\d_]*no[\W\d_]*longer[\W\d_]*present)", re.I)
EACH_LINE = "Each line's leading \"> \" was added here: leave it out of edits to the file."
CUT_SHORT = re.compile(r"(?:> )?WARNING: .* Only part of it was loaded: ")
SHORT = "> WARNING: only the first part of this file was loaded."

NOTICE = "[Ferry: instructions from {} were in the turns left out here; that text is not carried. Read the file if you need it.]"
OTHERS = ("[Ferry: instructions from {} other file(s) were in the turns left out here; they are not carried, because nothing "
          "shows that Claude Code sent them. Ferry's /health lists them.]")
MAX_NOTICES = 10
_ABS = r"(?:/|[A-Za-z]:[\\/]|\\\\)"
_CUT = re.compile(r"\n\n(?P<again>This replaces any earlier copy of the file\.\n)?"
                  r"(?:Contents of (?P<file>" + _ABS + r"[^\n]*) \([^\n]*\):(?=\r?\n)"
                  r"|Instructions no longer present: (?P<gone>" + _ABS + r"[^\n]*))")
_NAMES_A_FILE = re.compile(r"(?:^|\n)Contents of " + _ABS)

# One file's part of one block: block["text"][start:end]. `sha` identifies that text. `rank`: of
# two proven copies the current one has the higher (1, 2, ...); 0: proven, but a cut where a whole one is, so it is not
# chosen any more (one that was chosen before stays: message 0 changes only with a curation); or one of these. `tell` (looked at only
# for a stale path): "name" it in a NOTICE, "count" it among the OTHERS, or "": the copy that is sent
# is the file, or there is no file. `kind`: a key of LABELS. `disk`: proven by the disk, not by a record.
# `nth`: which of its message's instructions blocks it is in.
# `exact`: the record has this text with these marks, but for those Claude Code puts there. `mine`: a file of this mind's (lead_gate.judge).
Section = namedtuple("Section", "index block path gone start end sha rank kind disk exact mine tell nth",
                     defaults=("", False, False, False, "", 0))
UNPROVEN, UNREAD = -1, -2                 # not Claude Code's as far as Ferry can tell; cannot tell yet

_cuts = {}          # sha of a block's text -> its cuts. Offsets and paths only, no text.


def sha(text):
    return hashlib.blake2b(text.encode("utf-8", "surrogatepass"), digest_size=16).hexdigest()


def shown(path):
    """A path as Ferry prints it on the wire, in /health and in an alarm: somebody may have chosen
    the name. One line of printable characters, at most 160."""
    path = "".join(c if c.isprintable() else "?" for c in path)
    return path if len(path) <= 160 else path[:159] + "…"


def tellable(path):
    """May this path stand in the NOTICE? The file is the mind's own, but its name may still read like a sentence, and message 0
    is read as instructions: no more than a few spaces, nothing unprintable."""
    return path.isprintable() and len(path) <= 160 and path.count(" ") <= 3


def reminders(message):
    """[(block, stripped text)]: the reminders Claude Code put at the head of one message."""
    content = message.get("content") if isinstance(message, dict) and message.get("role") == "user" else None
    out = []
    for b in content[:-1] if isinstance(content, list) else []:
        text = b.get("text") if isinstance(b, dict) and b.get("type") == "text" else None
        text = text.strip() if isinstance(text, str) else ""
        if not (text.startswith(OPEN) and text.endswith(CLOSE)):
            break
        out.append((b, text))
    return out


def _blocks(message):
    """The instruction blocks of one message, by identity."""
    out = []
    for b, text in reminders(message):
        if text[len(OPEN):].lstrip().startswith(OPENINGS):
            out.append(b)
        elif _NAMES_A_FILE.search(text) and sha(text) not in _cuts:
            _cuts[sha(text)] = ()           # said once; no content in the log, it may be a human's
            log.warning(f"[CARRY] a reminder ({len(text):,} chars) holds \"Contents of <path>\" under an opening "
                        f"Ferry does not know: not carried. If Claude Code reworded it, see lead_context.OPENINGS")
    return out


def body(section_text):
    """A section without its heading line."""
    return section_text[_CUT.match(section_text + "\n").end():]          # (it may end with its heading)


def cuts(text):
    """[(path, is a removal, start, end)] of one block's text."""
    key = sha(text)
    if key not in _cuts:
        if len(_cuts) > 4096:
            _cuts.clear()
        inner = text[:text.rfind(CLOSE)].rstrip("\n")
        found = list(_CUT.finditer(inner))
        ends = [m.start() for m in found[1:]] + [len(inner)]
        _cuts[key] = tuple((m["file"] or m["gone"].strip(), not m["file"], m.start(), e) for m, e in zip(found, ends))
        if not found:
            log.warning(f"[CARRY] an instructions block ({len(text):,} chars) names no file Ferry can read out of it")
    return _cuts[key]


def read(messages):
    """[(index, block, its cuts)] for every instructions block of a request, in order."""
    return [(i, b, cuts(b["text"])) for i, m in enumerate(messages or []) for b in _blocks(m)]


def newest_chars(messages):
    """The size of one copy of every file named in `messages` (an estimate: nothing is checked)."""
    return sum({p: e - s for _i, _b, cs in read(messages) for p, _gone, s, e in cs}.values())


def _by_path(sections):
    out = {}
    for s in sections:
        out.setdefault(s.path, []).append(s)
    return out


def who(s):
    """What a section is known by when a decision about it is looked up again: message, block of the message, offset AND text.
    (6fb77d4 left out the block: two blocks with the same opening have their first section at the same offset, and what was
    proven of Claude Code's was done with the forged one beside it.)"""
    return s.index, s.nth, s.start, s.sha


def select(copies):
    """{who()} of the sections to carry: per path the proven copy of the highest rank."""
    best = [max(group, key=lambda s: (s.rank, s.index, s.nth)) for group in _by_path(copies).values()]
    return {who(s) for s in best if s.rank > 0}


def stale(sections):
    """The paths whose newest copy in the request is unproven, or not the current one."""
    return [path for path, group in _by_path(sections).items() if group[-1].rank != UNREAD
            and (group[-1].rank == UNPROVEN or group[-1].rank < max(s.rank for s in group))]


def notices(sections, copies):
    """-> (the paths a new head names in a NOTICE, how many others it counts): stale paths among the
    copies to choose from."""
    there, tell = {s.path for s in copies}, {s.path: s.tell for s in sections if s.tell}
    told = [p for p in stale(sections) if p in there and p in tell]
    named = [p for p in told if tell[p] == "name" and tellable(p)][-MAX_NOTICES:]
    return named, len(told) - len(named)


def headish(line):
    """Does Claude Code 2.1.353 put QUOTED before this line of a file? MEASURED on 153 shapes, one is other: letters of another
    alphabet that look like these. Nothing depends on it but which marks are sent: a text is compared without any."""
    line = "".join(c for c in unicodedata.normalize("NFKD", line[:400]) if unicodedata.category(c) not in ("Mn", "Cf"))
    return bool(_HEADING.match(line) or _HEADING.match(re.sub(r"<[^<>]*>|&#?\w+;", "", line)))


def unmarked(text):
    return text.replace(QUOTED, "")


def well_marked(text, keep=True):
    """`text` with only those of its marks that stand where Claude Code puts one (the others may be anybody's); or, `keep`
    False, with only the others."""
    out, *parts = text.split(QUOTED)
    for part in parts:
        here = (not out or out[-1] in BREAKS) and headish(re.split(f"[{BREAKS}]", part, maxsplit=1)[0])
        out += (QUOTED if here == keep else "") + part
    return out


def quoted_line(line):
    """A line of a MEMORY.md on the wire as 2.1.353 writes it (measured): "> ", and the line without any "> " of its own."""
    return line if line.startswith("> ") else "> " + ("" if line.strip() == ">" else line)


def without_notice(text):
    """-> (`text` without Claude Code's notice of a cut and what is empty behind it, was there one). THE place that says what is
    such a notice: the check against the disk and what is sent must agree on it, its words are nobody's proof."""
    lines = text.split("\n")
    while lines and lines[-1].strip() in ("", ">"):
        lines.pop()
    if lines and CUT_SHORT.match(lines[-1].strip()):
        return "\n".join(lines[:-1]), True
    return text, False


def cut_short(s):
    """Does this copy end in the notice of a cut, and is it of a file that may be cut?"""
    return may_be_cut(s.path) and without_notice(unmarked(body(s.block["text"][s.start:s.end])))[1]


def may_be_cut(path):
    return os.path.basename(path) == "MEMORY.md"


def heading(s):
    """What Claude Code writes before a file's text, or for one that is gone; from what is proven alone."""
    if s.gone:
        return f"\n\n{GONE}{s.path}"
    again = AGAIN if _CUT.match(s.block["text"], s.start)["again"] else ""
    return f"\n\n{again}Contents of {s.path} ({LABELS.get(s.kind, 'instructions')}):"


def compose(s):
    """One section as it is carried: heading() and the proven text."""
    if s.gone:
        return heading(s)
    text = body(s.block["text"][s.start:s.end])
    text, cut = (text if s.exact else well_marked(text)).strip(), False      # (marks first: that is how it was compared)
    if s.disk and may_be_cut(s.path):           # (a record holds the notice of a cut; on the disk it is not)
        text, cut = without_notice(text)
    if text.startswith(EACH_LINE + "\n"):
        lines = text[len(EACH_LINE):].strip("\n").split("\n")
        text = EACH_LINE + "\n\n" + "\n".join(map(quoted_line, lines))
    return f"{heading(s)}\n\n{text}" + (f"\n{SHORT}" if cut else "")


def opening(block):
    """The opening line of a block as it stands in the request."""
    text = block["text"].lstrip()
    return text[len(OPEN):cuts(block["text"])[0][2] - len(block["text"]) + len(text)].strip()


def _block(line, spans="", end=""):
    return {"type": "text", "text": f"{OPEN}\n{line}{spans}\n{CLOSE}{end}"}


def build(sections, keep, held=()):
    """[(index, block)]: the kept sections, composed; one that is not proven in THIS request never, whoever chose it. A re-read
    says that the "preamble above still applies": where no block with it is kept before it, nor stands on the wire in an
    older message (`held`), it goes first, alone."""
    groups, out, full = {}, [], False
    for s in sections:
        if s.rank >= 0 and who(s) in keep:
            groups.setdefault((s.index, s.nth), []).append(s)
    for group in groups.values():
        index, b, line = group[0].index, group[0].block, opening(group[0].block)
        if line not in LINES:
            line = FULL if line.startswith(INSTRUCTIONS) else MEMORY + "." if line.startswith(MEMORY) else (
                f"{REREAD} {REASONS[0]}" + ("." if all(s.gone for s in group) else REPLACES))
        if line.endswith(REPLACES) and not full and not any(h < index for h in held):
            out.append((index, _block(FULL)))
        full = full or line == FULL or line.endswith(REPLACES)
        out.append((index, _block(line, "".join(map(compose, group)), "\n" if b["text"].endswith("\n") else "")))
    return out


def _plain_user(message):
    c = message.get("content")
    return message.get("role") == "user" and not any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in (c if isinstance(c, list) else []))


def place(wire, head, messages, end, sections, choices=None):
    """-> (wire, chars added). `head` is the injected prefix's own first message (it replaced
    messages[:end]): only a wire that starts with that very object is touched. What changes is
    COPIED (stored prefixes are shared between request threads); no message is added.
    `choices`: a dict that keeps the choice for this prefix and these copies.

    The copies come from messages[:end] and from later messages an overlay keeps off the wire.
    One in the kept tail does not remove the older one at the head (the prompt cache would miss
    from message 0; Claude Code's text says which replaces which): the next curation does.
    A copy goes to the head, unless an OLDER message with instructions is on the wire (a pinned
    group re-inserted after the ack): then to the first plain user message behind it, so that
    the newer text is read later. What a message on the wire holds is not carried again."""
    if head is None or not wire or wire[0] is not head or not sections:
        return wire, 0
    at = {id(m): i for i, m in enumerate(messages)}
    where = {at[id(m)]: p for p, m in enumerate(wire) if id(m) in at}
    copies = [s for s in sections if s.index < end or s.index not in where]
    # (by the blocks, not their sections: a proof that comes later may cut a block in another way, and counts from the next curation)
    blocks = {(s.index, s.nth): s.block["text"] for s in copies}
    key = (sha(str(head.get("content"))), tuple((at_, sha(text)) for at_, text in blocks.items()))
    keep, told = (choices or {}).get(key, (None, None))
    if keep is None or not keep <= {who(s) for s in copies if s.rank >= 0}:
        # (or chosen when more was proven than now: by another session with the same history, a fork's first request)
        known = keep is not None
        keep, (named, others) = select(copies), notices(sections, copies)
        told = [NOTICE.format(p) for p in named] + ([OTHERS.format(others)] if others else [])
        if told:
            log.warning(f"[CARRY] a line in place of the text: {', '.join([*named, *([f'{others} other(s)'] if others else [])])}")
        if choices is not None and not known and all(s.rank != UNREAD for s in copies):
            while len(choices) >= 256:
                choices.pop(next(iter(choices)), None)
            choices[key] = keep, told
    holds = {s.index for s in sections} & set(where)
    with_preamble = {s.index for s in sections if s.index in where and s.rank > 0 and opening(s.block) == FULL}
    out, added = list(wire), {}
    for i, b in build(sections, keep, with_preamble):
        if i in holds:
            continue
        behind = max((where[h] for h in holds if h < i), default=None)
        p = 0 if behind is None else next((p for p in range(behind + 1, len(wire)) if _plain_user(wire[p])), 0)
        added.setdefault(p, []).append(b)
    if told:
        added.setdefault(0, []).append({"type": "text", "text": "\n".join(told)})
    for p, blocks in added.items():
        c = wire[p].get("content")
        out[p] = dict(wire[p], content=[*blocks, *(c if isinstance(c, list) else [{"type": "text", "text": c}])])
    return out, sum(len(b["text"]) for bs in added.values() for b in bs)
