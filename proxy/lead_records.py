"""Claude Code's own record of the instruction files it sent (Crossing and Hark, 2026-12-25).

Each time Claude Code (2.1.285, 2.1.353) puts instruction files into a request it also writes a
line of its own to the session's transcript, <config dir>/projects/<folder>/<session id>.jsonl:
    {"type":"attachment","attachment":{"type":"instructions","files":[{"path","type","content"}],
     "removed":[path]}, "timestamp":...}
MEASURED: the texts are those on the wire but for the marks normal() takes away; the line is there
0.3 s after the request, not when it arrives; a prompt, a tool result and a hook's output are
other lines, and what they quote is escaped inside them, so no text in a request makes such a
line. A subagent's request carries its parent's session id and the same texts. A long session
may have no such line for its first part (one had the first at line 14,934 of 16,364, with the
other typed attachments from line 7): that is not a changed client.

Reading: each transcript once, then only what was appended: whole lines, from a kept offset. A run
does not stop inside a line. One longer than MAX_LINE is not parsed, only counted. From
the start again only when the inode changed, the file shrank, or the block before the offset is
not the one that was read (an in-place rewrite; on Windows this and the size alone, inodes are not
stable there). In a thread beside the request, which waits WAIT for it; one run lasts at most
RUN and the next request goes on from there. The offsets and results are kept in
carry-transcripts.json, so a restart of Ferry does not read again. Paths and hashes, never text.
One session may have two files (a transcript copied to another project's folder and resumed
there): Claude Code wrote both, so both count, in the order of the lines' own timestamps. A
transcript that moved (EnterWorktree) is found again, and what was read of it stays. A project
folder that is a link is followed if where it leads belongs to this user.
"""
import hashlib
import json
import os
import re
import stat
import threading
import time

from lead_context import EACH_LINE, LABELS, QUOTED, log, quoted_line, unmarked, well_marked

VERSION = 3
SESSION_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
WAIT, RUN = 0.25, 2.0         # seconds: a request waits for the reader; one run of the reader
CHUNK, BLOCK = 1 << 20, 1024
LOOK_AGAIN = 5.0              # seconds between two looks for a second or moved file of a session
SAVE_EVERY = 4 << 20          # bytes read without a new result before the offset is written down
KEPT = 64                     # transcripts remembered
MAX_LINE = 32 << 20           # bytes
MAX_TEXTS = 10000             # hashes remembered of one transcript
RECORD = re.compile(rb'"type"\s*:\s*"instructions"')


def write_json(path, data):
    """Owner-only, whole or not at all. -> why not, or ""."""
    tmp = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
        return ""
    except OSError as e:
        return f"{os.path.basename(path)}: {type(e).__name__}"


def _hash(kind, text):
    return kind + hashlib.blake2b(text.encode("utf-8", "surrogatepass"), digest_size=16).hexdigest()


def as_memory(text):
    """The lines of a MEMORY.md as 2.1.353 puts them on the wire."""
    return "\n".join("> " + re.sub(r"^(?:> )+", "", ln) for ln in text.split("\n"))


def normal(text):
    """The hashes, one of which a record of this copy has. `text`: as it stands on the wire, without its heading. Claude Code's
    marks are left out on both sides, wherever they stand: a rule for where it puts them would lose a file it is wrong
    about, and the marks that are sent are chosen by lead_context.well_marked(). "e": for a file that holds such words itself:
    the very text, or that without the marks Claude Code puts there."""
    plain = unmarked(text).strip()                       # (in this order: compose() does the same)
    if plain.startswith(EACH_LINE + "\n"):               # MEMORY.md on 2.1.353: "> " before each line
        return (_hash("m", "\n".join(map(quoted_line, plain[len(EACH_LINE):].strip("\n").split("\n")))),)
    if QUOTED not in text:
        return (_hash("t", plain),)
    return _hash("e", text.strip()), _hash("e", well_marked(text, keep=False).strip()), _hash("t", plain)


class _File:
    """One transcript: how far it was read, and what its records say."""

    def __init__(self, path, kept=None):
        self.path, self.there, self.ino, self.offset, self.block = path, True, 0, 0, ""
        self.first, self.typed, self.bad, self.lines = "", False, False, 0      # lines: `instructions` records
        self.texts, self.gone, self.kinds = {}, {}, {}   # (path, hash) -> timestamp; path -> timestamp; path -> type
        self.size = self.read_bytes = self.saved = self.skipped = 0      # skipped: lines longer than MAX_LINE
        if kept:
            self.ino, self.offset, self.block, self.first, self.typed, self.bad, self.lines = (
                int(kept["ino"]), int(kept["offset"]), str(kept["block"]), str(kept["first"]), bool(kept["typed"]),
                bool(kept["bad"]), int(kept["lines"]))
            self.texts = {(str(p), str(h)): str(t) for p, h, t in kept["texts"]}
            self.gone = {str(p): str(t) for p, t in kept["gone"]}
            self.kinds, self.skipped = {str(p): str(k) for p, k in kept["kinds"]}, int(kept["skipped"])
            self.saved = self.offset

    def kept(self):
        return {**{k: getattr(self, k) for k in ("ino", "offset", "block", "first", "typed", "bad", "lines", "skipped")},
                "kinds": list(self.kinds.items()), "texts": [[p, h, t] for (p, h), t in self.texts.items()], "gone": list(self.gone.items())}

    def _goes_on(self, h, st):
        """Is this still the file that was read up to self.offset? -> the block before it, or None."""
        if st.st_size < self.offset or os.name != "nt" and st.st_ino != self.ino:
            return None
        h.seek(max(0, self.offset - BLOCK))
        block = h.read(min(BLOCK, self.offset))
        self.read_bytes += len(block)
        return block if hashlib.blake2b(block, digest_size=16).hexdigest() == self.block else None

    def read(self, stop):
        """What was appended. -> read to the end? False when there is no file, or `stop` came first."""
        self.read_bytes = 0
        try:
            fd = os.open(self.path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
                         | getattr(os, "O_BINARY", 0))
        except OSError:
            self.there = False
            return False
        with os.fdopen(fd, "rb", buffering=0) as h:
            st = os.fstat(fd)
            self.there, self.size = stat.S_ISREG(st.st_mode), st.st_size
            if not self.there:
                return False
            recent = self._goes_on(h, st) if self.offset else b""    # the last BLOCK bytes read
            if recent is None:
                log.info(f"[CARRY] a transcript was replaced or rewritten: read again from the start ({st.st_size:,} bytes)")
                self.offset, recent = 0, b""             # (what its records said stays: Claude Code wrote them)
            self.ino = st.st_ino
            h.seek(self.offset)
            part, pending, skip = [], 0, False           # of a line whose end has not come yet; its length; too long
            while True:
                data = h.read(CHUNK)
                if not data:
                    return True
                self.read_bytes += len(data)
                cut = data.rfind(b"\n") + 1
                if cut:
                    self._take(data[data.find(b"\n") + 1:cut] if skip else b"".join(part) + data[:cut])
                    self.skipped += skip
                    self.offset += pending + cut
                    self.block = hashlib.blake2b((recent + data[:cut])[-BLOCK:], digest_size=16).hexdigest()
                    part, pending, skip = [], 0, False
                recent = (recent + data)[-BLOCK:]
                pending += len(data) - cut
                if pending > MAX_LINE:
                    part, skip = [], True
                elif data[cut:]:
                    part.append(data[cut:])
                if cut and time.monotonic() > stop:      # never inside a line: the next run would begin it again
                    return False

    def _take(self, data):
        if not self.first:
            m = re.search(rb'"timestamp":"([0-9TZ:.+-]{10,40})"', data)
            self.first = m.group(1).decode() if m else ""
        self.typed = self.typed or b'"type":"environment"' in data
        if RECORD.search(data):
            for line in data.split(b"\n"):
                if RECORD.search(line):
                    self._record(line)

    def _record(self, line):
        try:
            d = json.loads(line)
        except ValueError:
            return
        a = d.get("attachment") if isinstance(d, dict) and d.get("type") == "attachment" else None
        if not isinstance(a, dict) or a.get("type") != "instructions":
            return
        files, gone, when = a.get("files"), a.get("removed") or [], d.get("timestamp")
        if not (isinstance(files, list) and isinstance(gone, list) and isinstance(when, str) and all(
                isinstance(f, dict) and isinstance(f.get("path"), str) and isinstance(f.get("content"), str) for f in files)
                and all(isinstance(p, str) for p in gone)):
            self.bad = True
            return
        self.bad, self.lines = False, self.lines + 1
        for f in files:
            text = f["content"]
            self.kinds[f["path"]] = f["type"] if f.get("type") in LABELS else ""
            for h in (*normal(text), _hash("m", as_memory(unmarked(text).strip()))):
                self.texts.pop((f["path"], h), None)
                self.texts[(f["path"], h)] = when
        self.gone.update({p: when for p in gone})
        while len(self.texts) > MAX_TEXTS:
            self.texts.pop(next(iter(self.texts)))


class Session:
    """What the transcripts of one session prove."""

    def __init__(self, sid):
        self.sid, self.files, self.thread, self.looked, self.want = sid, [], None, 0.0, False
        self.running, self.done = False, threading.Event()       # a run is reading; it has stopped reading
        self.ended, self.slow = False, False             # the last run read to the end; a request waited in vain
        self.strange = False                             # its folder is a link to somewhere that is not this user's

    def ready(self):
        return not self.sid or self.ended and not self.running

    def index(self):
        """-> (path -> {hash or None (removed): timestamp})."""
        out = {}
        for f in list(self.files):
            for (path, h), when in [*dict(f.texts).items(), *(((p, None), w) for p, w in dict(f.gone).items())]:
                was = out.setdefault(path, {})
                was[h] = max(when, was.get(h, ""))
        return out

    def kind(self, path):
        return next((f.kinds[path] for f in reversed(list(self.files)) if path in f.kinds), "")

    def folders(self):
        return [os.path.dirname(f.path) for f in list(self.files) if f.there]

    def about(self):
        """For /health. Sizes and a state."""
        there = [f for f in list(self.files) if f.there]
        state = ("no session id in the request" if not self.sid else "reading" if not self.ready() else
                 "a project folder that is a link to another user's" if not there and self.strange else
                 "not found" if not there else "a record Ferry cannot read" if any(f.bad for f in there) else
                 "ok" if any(f.lines for f in there) else "no record in it")
        return {"state": state, "records": sum(f.lines for f in there), "bytes": sum(f.size for f in there),
                "read_to": sum(f.offset for f in there), "last_read_bytes": sum(f.read_bytes for f in there),
                "skipped_lines": sum(f.skipped for f in there)}


class Transcripts:
    def __init__(self, data_dir, config_dir):
        self.top = os.path.join(os.path.realpath(os.path.expanduser(config_dir)), "projects")
        self.path = os.path.join(data_dir, "carry-transcripts.json")
        self.lock, self.sessions, self.unwritten = threading.Lock(), {}, ""
        self.writing, self.dirty = threading.Lock(), False         # held over the write; `lock` never is
        self.since, self.kept = "", {}                   # the first record ever seen here; path -> _File.kept()
        try:
            with open(self.path, encoding="utf-8") as f:
                st = json.load(f)
            if st["version"] == VERSION:
                kept = {str(p): _File(str(p), k).kept() for p, k in st["files"].items()}
                self.since, self.kept = str(st["since"]), kept
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass                                         # nothing is lost with it but time

    def look(self, sid):
        """-> the Session, brought up to date, or as far as it got (then .ready() is False)."""
        if not SESSION_ID.fullmatch(sid or ""):
            return Session("")
        with self.lock:
            s = self.sessions.pop(sid, None) or Session(sid)
            self.sessions[sid] = s                       # last used last
            while len(self.sessions) > KEPT:
                self.sessions.pop(next(iter(self.sessions)))
            if not s.running:
                s.running, s.ended = True, False
                s.done.clear()
                s.thread = threading.Thread(target=self._run, args=(s,), daemon=True)
                s.thread.start()
        s.done.wait(0.02 if s.slow else WAIT)
        slow = not s.ready()
        if slow and not s.slow:
            a = s.about()
            log.warning(f"[CARRY] the session's transcript is still being read ({a['read_to']:,} of {a['bytes']:,} bytes): the "
                        f"request goes on without it, the next one goes on reading")
        s.slow = slow
        return s

    def about(self, sid):
        """For /health: the session as the last look() left it."""
        return (self.sessions.get(sid) or Session("")).about()

    def _run(self, s):
        try:
            stop = time.monotonic() + RUN
            if not any(f.there for f in s.files) or s.want and time.monotonic() - s.looked > LOOK_AGAIN:
                self._find(s)
            were = [f for f in s.files if f.there]
            done = [f.read(stop) for f in were]
            if any(not f.there for f in were):           # it moved, or was deleted
                self._find(s)
                done = [f.read(stop) for f in s.files if f.there]
            self._keep(s)
            s.ended = all(done)
        except Exception as e:
            log.error(f"[CARRY] reading a transcript failed: {type(e).__name__}")
            s.ended = True
        s.running = False
        s.done.set()
        self._write()                                    # nobody waits for it

    def _find(self, s):
        """The transcripts of this session: regular files right inside the folders of projects/."""
        s.looked, s.strange, have = time.monotonic(), False, {f.path: f for f in s.files}
        try:
            folders = {(os.path.realpath(e.path), e.is_symlink()) for e in os.scandir(self.top) if e.is_dir()}
        except OSError:
            return
        for d, link in sorted(folders):
            path = os.path.join(d, s.sid + ".jsonl")
            try:
                st = os.lstat(path)
                theirs = link and os.name != "nt" and {os.stat(d).st_uid, st.st_uid} != {os.getuid()}
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if theirs:
                s.strange = True
                continue
            if path in have:
                have[path].there = True
                continue
            moved = next((f for f in s.files if not f.there and f.ino == st.st_ino and f.ino), None)
            if moved:
                moved.path, moved.there = path, True
            else:
                s.files = [*s.files, _File(path, self.kept.get(path))]

    def _keep(self, s):
        """Note offsets and results when there is something new to lose; _write() writes them down."""
        with self.lock:
            for f in s.files:
                was = self.kept.get(f.path)
                if f.there and (was is None or was["lines"] != f.lines or was["bad"] != f.bad or f.offset < f.saved
                                or f.offset - f.saved > SAVE_EVERY):
                    self.kept.pop(f.path, None)
                    self.kept[f.path], f.saved, self.dirty = f.kept(), f.offset, True
                    self.since = min(x for x in (self.since, *f.texts.values(), *f.gone.values()) if x) if f.lines else self.since
            while len(self.kept) > KEPT:
                self.kept.pop(next(iter(self.kept)))

    def _write(self):
        with self.writing:
            with self.lock:
                if not self.dirty and not self.unwritten:
                    return
                self.dirty, data = False, {"version": VERSION, "since": self.since, "files": dict(self.kept)}
            self.unwritten = write_json(self.path, data)

    def changed(self, s):
        """Does the client seem to have changed its records? -> why, or "". Only for a session whose transcript was read:
        a record of another shape; or none in a session that began after the first record seen here."""
        there = [f for f in s.files if f.there]
        if any(f.bad for f in there):
            return "Claude Code writes its record of instruction files in a form Ferry does not know"
        if there and not any(f.lines for f in there) and self.since and all(f.typed and f.first > self.since for f in there):
            return "Claude Code sent instruction files in a new session and wrote no record of them"
        return ""
