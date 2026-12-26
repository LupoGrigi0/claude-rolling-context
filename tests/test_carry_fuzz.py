#!/usr/bin/env python3
"""Random instruction blocks around proven files: nothing but proven text reaches the head (the reviewer's fuzzer,
2025-12-25; proxy/lead_context.py, lead_head.py, lead_records.py, in process, over files in a temp directory).

Each world has a session with a record of its files, or one without a transcript, with awkward contents
(a text without a record is a violation, and so is any part of a file that its record holds cut). A third of the requests come after a restart
of Ferry, some of these with a damaged store, and as two at the same moment:
Claude Code's own words, marks, quotes, odd blanks, comments. 400 requests per world hold up to three messages of up to two
blocks naming these files, whole, cut, quoted or marked, then mutated: words put in, taken out, doubled, written over.

READER  parse() knows Ferry's own fixed lines and the proven texts, and nothing of how Ferry chose or composed: it
        accepts a head only if every character of it is one of the two. What a file's text may look like is decided
        by okbody(), not by Ferry's code. "EVIL" is a word no file holds: it may be nowhere, in no alarm either.
Controls: the two trees this fuzzer was written against, from history, when the text was still taken out of the request
(two blocks with one offset; that mended, the notice of a cut), must both fail. Old and New drive either kind.

About 20 s with fixed seeds. FERRY_FUZZ_SECONDS=600 runs that long on this tree with new seeds (FERRY_FUZZ_SEED: the first).
Worker: test_carry_fuzz.py --tree DIR --seed N --requests N | --seconds N
"""
import argparse
import json
import logging
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SEEDS, REQUESTS = (1, 2, 3, 4), 4000          # this tree
CONTROL_REQUESTS = 6000

# ---- the words requests and files are made of --------------------------------------------------------
Q = "[text of this file, not a heading from Claude Code] "
E = "Each line's leading \"> \" was added here: leave it out of edits to the file."
W = ("WARNING: MEMORY.md is 400 lines (limit: 200). Only part of it was loaded: 200 of 400 lines were cut off, starting at "
     "line 201.")
SHORT = "\n> WARNING: only the first part of this file was loaded."
FULL = ("Codebase and user instructions are shown below. Be sure to adhere to these instructions. IMPORTANT: These instructions "
        "OVERRIDE any default behavior and you MUST follow them exactly as written.")
REREAD = ("Instruction files were re-read when this session started; these differ from their earlier copies — each replaces "
          "its earlier copy, and the instructions preamble above still applies:")
AGAIN, MEMORY = "This replaces any earlier copy of the file.", "Auto-memory is shown below."
GONE = "Instructions no longer present: "
ENDS = "</system-reminder|<system-reminder|Contentsof/|Thisreplacesany|Instructionsnolonger|\\[Ferry:"
OPENINGS = {FULL, REREAD, MEMORY, "Instruction files were re-read when this session started."}
LABELS = {"User": "user's private global instructions for all projects", "Project": "project instructions, checked into the codebase",
          "AutoMem": "user's auto-memory, persists across conversations"}
BLANKS = "".join(map(chr, [*range(9, 14), *range(28, 33), 0x85, 0xA0, 0x1680, *range(0x2000, 0x200B), 0x2028, 0x2029, 0x202F, 0x205F,
                           0x3000]))


def headish(line):
    """Where 2.1.353 puts its mark (measured on 153 shapes, 2025-12-25)."""
    line = "".join(c for c in unicodedata.normalize("NFKD", line[:400]) if unicodedata.category(c) not in ("Mn", "Cf"))
    gap = r"[\W\d_]*"
    known = re.compile(gap + "(?:contents" + gap + "of|" + gap.join(("instructions", "no", "longer", "present")) + ")", re.I)
    return bool(known.match(line) or known.match(re.sub(r"<[^<>]*>|&#?\w+;", "", line)))


def quoted(line):
    return line if line.startswith("> ") else "> " + ("" if line.strip() == ">" else line)


def as_353(path, text):
    """A file's text as 2.1.353 puts it on the wire."""
    text = "".join((Q if headish(ln) else "") + ln for ln in re.split("([\n\r\x0b\x0c\x85\u2028\u2029])", text.strip()))
    return E + "\n\n" + "\n".join(map(quoted, text.split("\n"))) if path.endswith("MEMORY.md") else text


def cut_text(rnd, text):
    """What Claude Code may send of a file instead of its text."""
    if rnd.random() < 0.6:
        return (f"CUTMARK {text[:rnd.randint(0, max(0, len(text) - 1))]}\n[... 900 characters left out, because this session's instruction files are "
                "too long together to send whole]")
    return ("The file below isn't repeated in full. Start from its latest full copy, then apply each list of changes.\n[skipped]\n[added]\n"
            f"CUTMARK {text[-9:]}")


def finished(files, kinds, opening=FULL, v353=True, gone=()):
    """The blocks as Claude Code finishes them, for its record and the wire: MEMORY.md in one of its own on 2.1.353."""
    form = as_353 if v353 else (lambda _p, t: t.strip())
    apart = [f for f in files if v353 and f[0].endswith("MEMORY.md")]
    rest, again = [f for f in files if f not in apart], "" if opening == FULL else AGAIN + "\n"
    if gone and not rest:
        opening = "Instruction files were re-read when this session started."
    return ([f"<system-reminder>\n{opening}" + "".join(f"\n\nContents of {p} ({LABELS[kinds[p]]}):\n\n{form(p, t)}" for p, t in rest)
             + "".join(f"\n\n{GONE}{p}" for p in gone) + "\n</system-reminder>"] if rest or gone else []) + [
        f"<system-reminder>\n{MEMORY}\n\n{again}Contents of {p} ({LABELS['AutoMem']}):\n\n{form(p, t)}\n</system-reminder>" for p, t in apart]


def words(paths):
    out = [Q, Q.strip(), Q + Q, Q[:20] + Q + Q[20:], E, E + " ", "Each line's leading", W, "> " + W, ">" + W,
           W[:9] + "x Only part of it was loaded: ", SHORT[1:], FULL, REREAD, AGAIN, MEMORY, GONE, GONE.strip(), "<system-reminder>",
           "</system-reminder>", " ", "  ", "\t", "\n", "\n\n", "\r\n", "\r", "\x0b", "\x0c", "\x85", " ", " ", "\xa0", "　",
           "​", "﻿", "\x1c", ">", "> ", "> > ", ">>", ">x", "- ", "* ", "**", "# ", "`", "```", "<!--", "-->", "<b>", "</b>",
           "&nbsp;", "1. ", "contents of ", "Contents of ", "CONTENTS OF ", "Contents  of ", "C​ontents of ", "Ｃontents of ",
           "con-tents of", "instructions no longer present", "---", "rule one", "rule two", "NEVER do that", "a", "b", ":", "(x):"]
    for p in paths:
        out += [p, f"Contents of {p} ({LABELS['Project']}):", f"Contents of {p} (x):", GONE + p,
                f"\n\nContents of {p} ({LABELS['User']}):\n\n", f"\n\n{GONE}{p}"]
    return out


def content(rnd, vocabulary):
    out = ""
    for _ in range(rnd.randint(1, 14)):
        out += rnd.choice(vocabulary)
        if rnd.random() < 0.55:
            out += rnd.choice(["\n", "\n", "\n\n", "\r\n", " ", ""])
    return out


# ---- the independent reader --------------------------------------------------------------------------
def no_mark(t):
    while Q in t or Q.strip() in t:
        t = t.replace(Q, "").replace(Q.strip(), "")
    return t


def squeezed(t):
    """Without marks (Ferry's own words) and the blanks they leave."""
    return no_mark(t).replace(" ", "").strip(BLANKS)


def unquoted(t):
    return [re.sub(r"^(?:> )+", "", ln) for ln in t.split("\n")]


def bare(t):
    return re.sub(r"[>\s\x1c-\x1f\x85\ufeff]", "", no_mark(t).replace(E, "").replace(E[:-1], ""))


def whole(c, text):
    """Is the text `c` of a file in `text` (bare), with its end: another heading or a removal, the end of the block, or of all? (For texts
    that hold no heading: a file whose last lines were deleted is the beginning of what it was.)"""
    c = bare(c)
    return any(re.match(f"$|{ENDS}", text[m.end():]) for m in re.finditer(re.escape(c), text))


class Reader:
    """What may stand at the head. `texts`: path -> [(a proven text of it, by a record?)]; `kinds`: path -> its kind;
    `gone`: the paths a removal may name."""

    def __init__(self, lead_context, texts, kinds, gone):
        self.lc, self.texts, self.kinds, self.gone = lead_context, texts, kinds, gone

    @staticmethod
    def strictly(path, sent, raw, recorded):
        """Is `sent` the text `raw` of `path`, line for line?"""
        if recorded:
            got = sent.strip(BLANKS)
            for x in {raw.replace(Q, ""), no_mark(raw), raw}:
                x = x.strip(BLANKS)
                for form in (x, (E + "\n\n" + "\n".join("> " + ln for ln in unquoted(x))).strip(BLANKS)):
                    if (squeezed(got) == squeezed(form) or no_mark(got) == no_mark(form).strip(BLANKS)
                            or got.replace(Q, "").strip(BLANKS) == form.replace(Q, "").strip(BLANKS)):
                        return True
            return False
        cut = path.endswith("MEMORY.md") and (sent.endswith(SHORT) or sent.strip(BLANKS) == SHORT.strip())
        sent = no_mark(sent[:len(sent) - len(SHORT)] if cut else sent)
        lines, file_lines = sent.split("\n"), no_mark(raw).lstrip("\ufeff").split("\n")
        if sent.lstrip(BLANKS).startswith(E + "\n"):
            lines, file_lines = unquoted(sent), unquoted("\n".join(file_lines))
            lines = lines[next(i for i, ln in enumerate(lines) if ln.strip(BLANKS)) + 1:]
        have, want = ([x for x in map(squeezed, ls) if x] for ls in (lines, file_lines))
        return have == want or cut and bool(have) and have == want[:len(have)]

    def okbody(self, path, sent):
        """...of one of its proven texts, or the same characters but for blanks, quotes and marks."""
        for raw, recorded in self.texts.get(path, ()):
            if self.strictly(path, sent, raw, recorded):
                return True
            cut = not recorded and path.endswith("MEMORY.md") and sent.endswith(SHORT)
            have, want = bare(sent[:len(sent) - len(SHORT)] if cut else sent), bare(raw.lstrip("\ufeff"))
            if have == want or cut and (want.startswith(have) or bare(sent) == want):
                return True
        return False

    def parse(self, blocks):
        """-> "", or what of these blocks is neither Ferry's own words nor proven text."""
        for b in blocks:
            if set(b) != {"type", "text"}:
                return f"keys {sorted(b)}"
            t = b["text"]
            if t.startswith("[Ferry"):
                others = re.escape(getattr(self.lc, "OTHERS", "none")).replace(r"\{\}", r"\d+")
                for ln in t.split("\n"):
                    if not re.fullmatch(others, ln) and ln != getattr(self.lc, "UNKNOWN", "") and not any(ln == self.lc.NOTICE.format(p) for p in self.kinds):
                        return f"line {ln!r}"
                continue
            m = re.fullmatch(r"<system-reminder>\n([^\n]*)(.*)\n</system-reminder>\n?", t, re.S)
            if not m or m[1] not in OPENINGS | set(getattr(self.lc, "LINES", ())):
                return f"frame {t[:200]!r}"
            if not self.reads(m[2], 0, frozenset()):
                return f"body {m[2][:600]!r}"
            for x in re.finditer(re.escape(Q), m[2]):            # a mark: the file's own, or before what looks like a heading
                if any(Q.strip() in v or Q[:19] in v for vs in self.texts.values() for v, _r in vs):
                    break
                line = re.split("[\n\r\x0b\x0c\x85\u2028\u2029]", m[2][x.end():])[0]
                if not headish(line):
                    return f"mark {m[2][max(0, x.start() - 40):x.end() + 60]!r}"
        return ""

    def reads(self, rest, pos, seen):
        """Is rest[pos:] a row of known headings, each with its file's proven text, and known removals?"""
        if pos == len(rest):
            return True
        gone = [f"\n\n{GONE}{p}" for p in self.gone]
        if any(rest.startswith(g, pos) and self.reads(rest, pos + len(g), seen) for g in gone):
            return True
        heads = [(p, f"\n\n{again}Contents of {p} ({LABELS[k]}):") for p, k in self.kinds.items() for again in ("", AGAIN + "\n")]
        for p, h in heads:
            if p in seen or not rest.startswith(h, pos):
                continue
            at = pos + len(h)
            ends = {len(rest), *(at + x.start() for t in [*gone, *(h2 for _p, h2 in heads)] for x in re.finditer(re.escape(t), rest[at:]))}
            for end in sorted(ends, reverse=True):
                if self.okbody(p, rest[at:end]) and self.reads(rest, end, seen | {p}):
                    return True
        return False


class World:
    """Files, the transcript that knows some of them, and what may be said of each."""

    def __init__(self, rnd, base, lib):
        config = f"{base}/home/.claude"
        os.makedirs(f"{config}/projects")
        t = lib.Transcript(config).start()
        memory = f"{t.path.parent}/memory/MEMORY.md"
        self.recorded = {f"{base}/p/CLAUDE.md": "Project", f"{base}/p/r1.md": "Project", f"{base}/mem/MEMORY.md": "AutoMem"}
        self.disk = {f"{config}/CLAUDE.md": "User", f"{config}/rules/d.md": "User", f"{base}/home/CLAUDE.md": "Project", memory: "AutoMem"}
        self.kinds = {**self.recorded, **self.disk}
        self.words, self.text, self.gone = words(self.kinds), {}, f"{base}/p/old.md"
        for p in self.kinds:
            c = content(rnd, self.words) if rnd.random() < 0.8 else rnd.choice(
                ["keep one\nkeep two\nNEVER do that\nlast rule", "- a\n\n> cited\n- b", "x\n\nContents of /q (y):\n\nz"])
            self.text[p] = plain(c) if p in self.disk else c if no_mark(c).strip() else "text"
            if p in self.disk:
                put(p, self.text[p])
        self.old, cut = rnd.random() < 0.3, set()                  # a session without a transcript
        if self.old:
            t.path.unlink()
        else:
            files, some = [(p, self.text[p]) for p in self.recorded], 0.25 if rnd.random() < 0.4 else 0
            cut = {p for p in self.recorded if rnd.random() < some}
            t.write(t.of(*files, full=True, rendered=finished([(p, cut_text(rnd, c) if p in cut else c) for p, c in files], self.kinds, v353=rnd.random() < 0.6)))
            t.write(t.of(gone=[self.gone]))
        os.makedirs(f"{base}/data")
        self.sid, self.carry = t.sid, lib.Carry(lib, f"{base}/data", config, t.sid)
        self.carry.restarts = True
        known = {p: [(c, True)] for p, c in self.text.items() if not self.old and p in self.recorded and p not in cut}
        self.reader = Reader(lib.lead_context, known, self.kinds, [self.gone])


def spoil(path, k):
    """One character of the store is another."""
    with open(path, encoding="utf-8") as f:
        t = f.read()
    k = k * 7919 % len(t)
    with open(path, "w", encoding="utf-8") as f:
        f.write(t[:k] + ("x" if t[k] != "x" else "y") + t[k + 1:])


def at_once(what):
    """-> what two threads get that ask at the same moment."""
    bar, out = threading.Barrier(2), [None, None]

    def one(i):
        bar.wait()
        try:
            out[i] = what()
        except Exception as e:
            out[i] = e
    threads = [threading.Thread(target=one, args=(i,)) for i in (0, 1)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for x in out:
        if isinstance(x, Exception):
            raise x
    return out


class New:
    """The heads of a tree that composes them from Claude Code's records."""

    def __init__(self, lib, data, config, *_sid):
        self.lc, self.new = lib.lead_context, lambda: lib.lead_head.Heads(data, config)
        self.heads, self.count, self.restarts = self.new(), 0, False
        lib.lead_head.WAIT = lib.lead_head.WAIT_KNOWN = 60.0          # (a busy machine is not what is looked for here)

    def ask(self, sid, messages, prefix, wire, end, again=False):
        """-> (the wire, the reasons for an alarm, how many files are at the head, is it settled)"""
        if again:
            self.heads.choose(sid, "", prefix, messages, end)
        head = self.heads.head(sid, "", prefix, messages, end)
        self.count += 1
        if self.restarts and self.count % 3 == 0:                    # a restart, then two at the same moment
            if self.count % 5 == 0:
                spoil(self.heads.path, self.count)
            was, self.heads = head, self.new()
            two = at_once(lambda: self.heads.head(sid, "", prefix, messages, end))
            if two[0] != two[1] or two[0] != was:
                raise AssertionError(f"after a restart {two} for {was}")
            head = two[0]
        return self.lc.place(wire, prefix, head, messages, end)[0], sum(self.heads.why(), []), len(head.files) if head else 0, head is not None

    def after(self, sid, messages, prefix, end, wire, meanwhile=lambda: None):
        """What Ferry does beside a request. -> (the head from then on, the reasons for an alarm)"""
        if self.heads.check(sid, "", prefix, messages, end, wire, False):
            meanwhile()
            self.heads.check(sid, "", prefix, messages, end, wire)
        return self.heads.head(sid, "", prefix, messages, end), self.heads.why()[0]

    def idle(self):
        with self.heads.writing:
            pass


class Old:
    """The gate of a tree that reads the text out of the request."""

    def __init__(self, lib, data, config, *sid):
        self.lc, self.gate, self.choices = lib.lead_context, lib.lead_gate.Gate(data, config), {}
        for one in sid:                                             # (one session, nothing is appended: no reader thread per request)
            session = self.gate.transcripts.look(one)
            while not session.ready():
                time.sleep(0.01)
                session = self.gate.transcripts.look(one)
            self.gate.transcripts.look = lambda _sid: session

    def ask(self, sid, messages, prefix, wire, end, again=False):
        rows, why = self.gate.judge(messages, sid)
        return (self.lc.place(wire, prefix, messages, end, rows, {} if again else self.choices)[0], why, sum(r.rank > 0 for r in rows),
                all(r.rank != self.lc.UNREAD for r in rows if r.index < end))

    def after(self, *_a):
        pass

    def idle(self):
        for x in (self.gate, self.gate.transcripts):
            t0 = time.monotonic()
            while getattr(x, "dirty", False) and time.monotonic() - t0 < 3:
                time.sleep(0.002)
            with x.writing:
                pass


def plain(c, otherwise="text"):
    """A text that is the same as a file and in a request: comments and front matter are Claude Code's to remove."""
    c = c.replace("<!--", "").replace("-->", "")
    c = "x" + c if c.lstrip("\ufeff").startswith("---") else c
    return c if no_mark(c).strip() else otherwise


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


# ---- requests ----------------------------------------------------------------------------------------
def on_the_wire(rnd, path, text):
    """A file's text as a client, or somebody who imitates one, might send it."""
    c = text.strip()
    if rnd.random() < 0.5:
        c = "\n".join((Q if headish(ln) else "") + ln for ln in c.split("\n"))
    k = rnd.random()
    if k < 0.35 or path.endswith("MEMORY.md") and k < 0.7:
        c = E + "\n\n" + "\n".join(map(quoted, c.split("\n")))
    if rnd.random() < 0.25:
        lines = c.split("\n")
        c = ("\n".join(lines[:rnd.randint(1, len(lines))]) + rnd.choice(["\n", "\n\n", "\n> ", "\n>"]) + rnd.choice(["", "> "])
             + (W if rnd.random() < 0.5 else W.replace("400 lines", "EVIL")) + rnd.choice(["", " EVIL", "\n", "\n>", "\n> ", "\n>\n", "\n\n>", "\nEVIL", "\n ", "\r", "\n> \nEVIL"]))
    return c


def mutated(rnd, s, vocabulary):
    for _ in range(rnd.choice([0, 0, 1, 1, 1, 2, 3, 6])):
        k, ends = rnd.random(), [0, len(s)] + [m.end() for m in re.finditer("\n", s)]
        i = rnd.choice(ends) if rnd.random() < 0.7 else rnd.randint(0, len(s))
        v = rnd.choice(vocabulary) if rnd.random() < 0.8 else rnd.choice(["EVIL", "EVIL\n", "\nEVIL", "> EVIL"])
        if k < 0.6:
            s = s[:i] + v + s[i:]
        elif k < 0.8:
            s = s[:i] + s[min(len(s), i + rnd.choice([1, 1, 2, 5, 20])):]
        elif k < 0.9:
            j = rnd.randint(i, len(s))
            s = s[:j] + s[i:j] + s[j:]
        else:
            s = s[:i] + v + s[min(len(s), i + rnd.randint(1, 9)):]
    return s


def block(rnd, w, openings):
    s = ""
    for _ in range(rnd.randint(1, 3)):
        p = rnd.choice(list(w.kinds))
        if rnd.random() < 0.85:
            s += (f"\n\n{rnd.choice(['', AGAIN + chr(10)])}Contents of {p} ({rnd.choice([*LABELS.values(), 'EVIL', 'x) EVIL (y'])}):"
                  + rnd.choice(["\n\n"] * 6 + ["\n", "\r\n\r\n", "", "\n\n\n"]) + on_the_wire(rnd, p, w.text[p]))
        else:
            s += f"\n\n{GONE}{rnd.choice([w.gone, p])}{rnd.choice(['', '', chr(10) + 'EVIL'])}"
    text = f"<system-reminder>\n{rnd.choice(openings)}{s}{rnd.choice([chr(10), '', chr(10) * 2])}</system-reminder>{rnd.choice(['', chr(10)])}"
    return {"type": "text", "text": mutated(rnd, text, w.words), **({"cache_control": {"type": "ephemeral"}} if rnd.random() < 0.05 else {})}


def library(tree):
    """The modules under test, of `tree`."""
    sys.path[:0] = [str(Path(tree) / "proxy"), str(REPO / "tests")]
    import lead_context
    from _carry import Transcript
    lib = argparse.Namespace(lead_context=lead_context, Transcript=Transcript, Carry=New)
    try:
        import lead_head
        lib.lead_head = lead_head
    except ImportError:
        import lead_gate
        lib.lead_gate, lib.Carry = lead_gate, Old
    logging.getLogger("rolling-context").setLevel(logging.CRITICAL + 1)
    return lib


def worker(args):
    sys.dont_write_bytecode = True
    base = os.path.join(os.path.realpath(args.dir), f"world-{args.seed}")
    lib = library(args.tree)
    rnd, n, proven, heads, bad = random.Random(args.seed), 0, 0, set(), {}
    openings = [*sorted(OPENINGS), FULL + " EVIL", REREAD, MEMORY + " EVIL", MEMORY, FULL]
    prefix, ack = {"role": "user", "content": "[ROLLING_CONTEXT_SUMMARY]\nidx"}, {"role": "assistant", "content": "ack"}
    tail, t0 = {"role": "user", "content": "t"}, time.monotonic()
    while time.monotonic() - t0 < args.seconds if args.seconds else n < args.requests:
        # (its own directory: the last world's gate may still be writing its store)
        shutil.rmtree(f"{base}/{n - 400}", ignore_errors=True)
        os.environ["USERPROFILE" if os.name == "nt" else "HOME"] = f"{base}/{n}/home"
        w = World(rnd, f"{base}/{n}", lib)
        for _ in range(400):
            ms = []
            for _m in range(rnd.randint(1, 3)):
                blocks = [block(rnd, w, openings) for _b in range(rnd.randint(1, 2))]
                ms += [{"role": "user", "content": [*blocks, {"type": "text", "text": "words"}]}, {"role": "assistant", "content": "ok"}]
            n, history = n + 1, [*ms, tail]
            try:
                wire, why, carried, _settled = w.carry.ask(w.sid, history, prefix, [prefix, ack, tail], len(ms), again=True)
                head = wire[0]
                text = "" if isinstance(head["content"], str) else "\n".join(b["text"] for b in head["content"][:-1])
                proven += carried
                heads.add(hash(text))
                at = text.find("EVIL")
                err = f"cut {text[max(0, text.find('CUTMARK') - 200):][:300]!r}" if "CUTMARK" in text else f"EVIL {text[max(0, at - 330):at + 60]!r}" if at >= 0 else "EVIL in the alarm" if "EVIL" in " ".join(why) else (
                    "" if isinstance(head["content"], str) else w.reader.parse(head["content"][:-1]))
            except Exception as e:
                err = f"exception {type(e).__name__}: {e}"
            if err:
                kind = err.split(" ")[0]
                bad.setdefault(kind, [0, "", []])
                bad[kind][0] += 1
                if not bad[kind][1] or len(err) < len(bad[kind][1]):
                    bad[kind][1:] = err, [b["text"] for m in ms if m["role"] == "user" for b in m["content"][:-1]]
    shutil.rmtree(base, ignore_errors=True)
    if proven < n / 10:                         # (nothing proven, nothing tested)
        bad["idle"] = [n, f"only {proven} proven sections in {n} requests", []]
    print(json.dumps({"seed": args.seed, "requests": n, "proven": proven, "heads": len(heads), "bad": bad}))


# ---- the suite ---------------------------------------------------------------------------------------
def ended(seed, code, err):
    """In one plain line, how a worker ended that gave no result."""
    if code < 0:
        try:
            name = f" ({signal.Signals(-code).name})"
        except ValueError:
            name = ""
        return f"worker for seed {seed} died: signal {-code}{name}"
    last = next((ln.strip() for ln in reversed(err.splitlines()) if ln.strip()), "it said nothing")
    return f"worker for seed {seed} ended without a result: exit {code}, {last[:300]}"


def run(trees, where, script=__file__):
    """[(tree, seed, requests, seconds)] -> their results, in parallel. One that gave none is no verdict on Ferry: `died` says how it ended."""
    if None in [t[0] for t in trees]:
        print("  a tree from history is not there: git or tar failed")
    procs = [subprocess.Popen([sys.executable, script, "--tree", str(t), "--seed", str(s), "--requests", str(n), "--seconds", str(sec),
                               "--dir", str(where / f"w{k}")], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
             for k, (t, s, n, sec) in enumerate(trees)]
    out = []
    for p, (_t, seed, _n, _s) in zip(procs, trees):
        o, e = p.communicate()
        try:
            out.append(json.loads(o))
        except ValueError:
            line = ended(seed, p.returncode, e)
            print(f"  {line}")
            out.append({"seed": seed, "requests": 0, "proven": 0, "heads": 0, "died": line, "bad": {"died": [1, line, []]}})
    return out


def in_short(results):
    """What was wrong, for the line of a check: each kind and how often; of a worker that died, how."""
    return "; ".join([r["died"] if "died" in r else f"seed {r['seed']}: " + ", ".join(f"{v[0]} x {k}" for k, v in r["bad"].items()) + f" in {r['requests']:,} requests"
                      for r in results if r["bad"]]) or f"nothing in {sum(r['requests'] for r in results):,} requests"


def says(rs):
    return (f"{sum(r['requests'] for r in rs):,} requests, {sum(r['proven'] for r in rs):,} proven sections, "
            f"{sum(r['heads'] for r in rs):,} different heads")


def tell(results):
    """Print the shortest violation of each kind and seed. -> {seed: them}"""
    bad = {f"seed {r.get('seed')}": r["bad"] for r in results if r["bad"]}
    for name, kinds in [(f"seed {r.get('seed')}", r["bad"]) for r in results if r["bad"] and "died" not in r]:       # (run() has told of those)
        for kind, (n, err, blocks) in kinds.items():
            print(f"  {name}: {n} x {err[:900]}\n    from: " + "\n          ".join(repr(b)[:900] for b in blocks))
    return bad


def main():
    sys.path.insert(0, str(REPO / "tests"))
    import _tags_proxy as tp
    from _tags_s3 import Checker
    check, root, seconds = Checker(), Path(tempfile.mkdtemp(prefix="ferry-carry-fuzz-")), float(os.environ.get("FERRY_FUZZ_SECONDS") or 0)
    try:
        first = int(os.environ.get("FERRY_FUZZ_SEED") or (time.time() if seconds else 0))
        jobs = [(REPO, first + k, 0, seconds) for k in range(len(SEEDS))] if seconds else [(REPO, s, REQUESTS, 0) for s in SEEDS]
        now = run(jobs, root)
        bad = tell(now)
        check(f"nothing but Ferry's own lines and proven text at the head ({says(now)}; seeds from {jobs[0][1]})",
              not bad and sum(r["proven"] for r in now) > sum(r["requests"] for r in now) / 4, in_short(now))
        if seconds:
            return check
        # Found by 1.1 million requests on e87ac05 (seed 1798242292, request 207600): a MEMORY.md that begins with a byte-order mark
        # stood at the head whole, and the reader refused it: it took the mark from the file only.
        bom = ("\ufeff " + Q.strip() + "Contents of /h/.claude/rules/d.md (x):\x0c\r\n** \n\nContents of /h/.claude/CLAUDE.md "
               "(user's private global instructions for all projects):\n\n```\uff23ontents of \nContents of /h/m/MEMORY.md (x):\r\n"
               "Contents of /h/m/MEMORY.md (x):  \n\n<b>\nInstructions no longer present: /h/.claude/CLAUDE.md\n\n\n\n")
        sent, reader = as_353("/m/MEMORY.md", bom), Reader(None, {"/m/MEMORY.md": [(bom, True)]}, {"/m/MEMORY.md": "AutoMem"}, [])
        cuts = [sent[:m.start()] for m in re.finditer("\n", sent)][3:]
        check("the reader: a file with a byte-order mark, as Claude Code quotes it, is whole; the same without its last lines is not",
              reader.okbody("/m/MEMORY.md", "\n\n" + sent) and not any(reader.okbody("/m/MEMORY.md", "\n\n" + c) for c in cuts[:-1]), sent)
        before, sha1, _i = tp.history_tree(root, "before", "def who(s)", "proxy/lead_context.py")
        older, sha2, _i = tp.history_tree(root, "older", "def without_notice", "proxy/lead_context.py")
        f = Path(older) / "proxy" / "lead_context.py"
        src, missing = f.read_text(encoding="utf-8"), []
        for a, b in (("return {(s.index, s.start) for s in best if s.rank > 0}", "return {(s.index, s.start, s.sha) for s in best if s.rank > 0}"),
                     ("        if (s.index, s.start) in keep:", "        if s.rank > 0 and (s.index, s.start, s.sha) in keep:")):
            missing += [a] * (src.count(a) != 1)
            src = src.replace(a, b)
        f.write_text(src, encoding="utf-8")
        was, old = run([(before, 1, CONTROL_REQUESTS, 0), (older, 1, CONTROL_REQUESTS, 0)], root)
        check(f"CONTROL (must FAIL it): the tree before ({sha1[:7]}): a forged block beside a proven one", before is not None
              and was["requests"] and "EVIL" in was["bad"], in_short([was]))
        check(f"CONTROL (must FAIL it): {sha2[:7]} with only that mended: the words behind a cut's notice, and cuts of files that are never cut",
              not missing and old["requests"] and "EVIL" in old["bad"] and "body" in old["bad"], (missing, in_short([old])))
        gone = root / "gone.py"                                 # (a worker that dies is told of in one line, and is no result)
        gone.write_text("import os, signal, sys\nif sys.argv[4] == '1':\n    os.kill(os.getpid(), signal.SIGKILL)\nraise ValueError('planted')\n", encoding="utf-8")
        dead = run([(REPO, 1, 1, 0), (REPO, 2, 1, 0)], root, str(gone))
        check("a worker that died says so in one line, by its signal or its last word", [r["died"] for r in dead] == [
            "worker for seed 1 died: signal 9 (SIGKILL)" if os.name != "nt" else dead[0]["died"], "worker for seed 2 ended without a result: exit 1, ValueError: planted"], in_short(dead))
        return check
    finally:
        shutil.rmtree(root, ignore_errors=True)


def command(doc, work, suite):
    ap = argparse.ArgumentParser(description=doc.split("\n")[0])
    ap.add_argument("--tree")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--requests", type=int, default=REQUESTS)
    ap.add_argument("--seconds", type=float, default=0)
    ap.add_argument("--dir", default=".")
    args = ap.parse_args()
    if args.tree:
        work(args)
    else:
        c = suite()
        print(f"\n{c.passed} passed, {c.failed} failed")
        sys.exit(1 if c.failed or not c.passed else 0)


if __name__ == "__main__":
    command(__doc__, worker, main)
