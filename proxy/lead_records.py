"""Claude Code's own record of the instruction files it sent (docs/CARRY-FROM-RECORD.md has the measurements).

Each time Claude Code (2.1.285, 2.1.353) puts instruction files into a request it writes a line to the transcript,
<config dir>/projects/<folder>/<session id>.jsonl, for a subagent <session id>/subagents/agent-<agent id>.jsonl beside it:
    {"parentUuid", "attachment": {"type": "instructions", "files": [{"path", "type", "content"}], "removed": [path],
     "changed": true}, "uuid", "timestamp", "rendered": [{"content": the finished blocks, as on the wire}], "cwd"}
What a prompt, a tool, a hook, MCP or an SDK caller says stands inside other lines, escaped: no text makes such a line.

THE BRANCH. A rewind leaves the lines it abandons in the file, so the newest record may be of a branch that is over.
Every line names its parent, and a parent always comes first: each line gets the number of the newest record above it, each
record that of the one above it. From the last line, that is the way back (current()). A "fork" agent's own file begins
with the place in its parent's transcript it goes on from.

READING happens beside the requests: whole lines, only what was appended, from the start again when the file was replaced,
shrank or was rewritten. No text is kept: a record is read again from its place when it is needed.
"""
import json
import os
import re
import stat
import threading
from collections import namedtuple

from lead_context import sha

SESSION_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
AGENT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
MAX_LINE = 8 << 20            # bytes; a longer line is not parsed, only counted
TAIL = 1024                   # bytes before the offset by which a rewritten file is noticed
CLOSE = "\n</system-reminder>"
AGAIN = "This replaces any earlier copy of the file.\n"
# What Claude Code 2.1.353 adds inside a file's text on the wire; left out of account when a text is looked for in its block.
MARK = "[text of this file, not a heading from Claude Code]"
EACH_LINE = "Each line's leading \"> \" was added here: leave it out of edits to the file."

# `above`: the number of the record above it on its branch, or -1. `sizes`: path -> chars.
Record = namedtuple("Record", "above file offset length uuid changed sizes removed")


def _same(text):
    """A text without what may differ between a file's record and its finished block: marks, quotes, blanks."""
    text = text.strip()
    return re.sub(r"[>\s]", "", (text[len(EACH_LINE):] if text.startswith(EACH_LINE) else text).replace(MARK, ""))


def finished(record):
    """-> [(a finished block of this record, [(path, start, end)])]: where in it each file stands, heading and text.
    THE GUARD: only a file whose text is there whole. Claude Code may send a file cut, or as a list of changes."""
    with open(record.file, "rb") as h:
        h.seek(record.offset)
        d = json.loads(h.read(record.length))
    blocks, out = [], []
    for r in d.get("rendered") or []:
        c = r.get("content") if isinstance(r, dict) else None
        blocks += [c] if isinstance(c, str) else [b["text"] for b in c or [] if isinstance(b, dict) and isinstance(b.get("text"), str)]
    files = [(f["path"], _same(f["content"])) for f in d["attachment"]["files"]]
    for text in blocks:
        last, found, at = text.rfind(CLOSE), [], 0
        for k, (path, want) in enumerate(files):
            starts = [f"\n\n{again}Contents of {path} (" for again in ("", AGAIN)]
            start = min((i for i in (text.find(s, at) for s in starts) if i >= 0), default=-1)
            if start < 0 or last < 0:
                continue
            body = text.find(":\n", start) + 2
            # It ends where another file of this record begins, a removal, or the block: where its text is just whole.
            ends = [last, *(m.start() for s in ["Instructions no longer present: ", *(f"Contents of {p} (" for p, _w in files[k + 1:])]
                            for m in re.finditer(r"\n\n(?:" + re.escape(AGAIN) + ")?" + re.escape(s), text[:last]) if m.start() >= body)]
            end = next((e for e in sorted(ends) if _same(text[body:e]) == want), None)
            if end is not None:
                found.append((path, start, end))
                at = end
        out.append((text, found))
    return out


class Transcript:
    """What the transcript of one session, or of one agent of it, says. Use under .lock."""

    def __init__(self, top, sid, agent=""):
        self.lock, self.top, self.sid, self.agent = threading.Lock(), top, sid, agent
        self.state = "not read yet"
        self._start()

    def _start(self):
        self.files = {}               # path -> [offset, sha of the TAIL before it, size]
        self.at, self.records = {}, []           # uuid of a line -> number of the newest record at or above it, or -1
        self.tip, self.when = -1, ""  # the same for the last line of the conversation; its time
        self.cwd, self.fork, self.skipped, self.odd = "", None, 0, False

    def _paths(self):
        """The files: a session resumed in another folder may have two. A link counts if it leads to this user's."""
        found, theirs = set(), False
        try:
            folders = [e.path for e in os.scandir(self.top) if e.is_dir()]
        except OSError:
            folders = []
        for folder in folders:
            path = os.path.join(folder, *([self.sid, "subagents", f"agent-{self.agent}.jsonl"] if self.agent else [f"{self.sid}.jsonl"]))
            try:
                st = os.lstat(path)
                mine = os.name == "nt" or not os.path.islink(folder) or {os.stat(folder).st_uid, st.st_uid} == {os.getuid()}
            except OSError:
                continue
            theirs = theirs or not mine
            if mine and stat.S_ISREG(st.st_mode):
                found.add(os.path.realpath(path))
        self.state = "ok" if found else "a project folder that is a link to another user's" if theirs else "not found"
        return sorted(found)

    def read(self):
        """What was appended."""
        paths = self._paths()
        if not all(self._goes_on(p) for p in self.files):
            self._start()                                # gone, moved, replaced, shrunk, rewritten
        for path in paths:
            try:
                with open(path, "rb") as h:
                    self._read(path, h)
            except OSError as e:
                self.state = f"unreadable ({type(e).__name__})"
        if self.state == "ok" and self.odd:
            self.state = "a record in a form Ferry does not know"

    def _goes_on(self, path):
        offset, tail, _size = self.files[path]
        try:
            with open(path, "rb") as h:
                h.seek(max(0, offset - TAIL))
                return sha(h.read(min(TAIL, offset)).hex()) == tail
        except OSError:
            return False

    def _read(self, path, h):
        at = self.files.get(path, [0])[0]
        h.seek(at)
        while line := h.readline(MAX_LINE):
            size, whole = len(line), line.endswith(b"\n")
            while line and not line.endswith(b"\n"):     # longer than MAX_LINE, or its end is not written yet
                line = h.readline(MAX_LINE)
                size += len(line)
            if not line:
                break
            if whole:
                self._line(path, at, size, line)
            self.skipped += not whole
            at += size
        h.seek(max(0, at - TAIL))
        self.files[path] = [at, sha(h.read(min(TAIL, at)).hex()), os.fstat(h.fileno()).st_size]

    def _line(self, path, offset, size, line):
        try:
            d = json.loads(line)
        except ValueError:
            return
        if not isinstance(d, dict):
            return
        if d.get("type") == "fork-context-ref":
            self.fork = str(d.get("parentSessionId")), d.get("parentLastUuid")
        uuid, when = d.get("uuid"), d.get("timestamp")
        if not isinstance(uuid, str) or not isinstance(when, str) or d.get("isSidechain") and not self.agent:
            return
        parent = d.get("parentUuid") or d.get("logicalParentUuid")
        number = self.at.get(parent, self.tip) if isinstance(parent, str) else -1     # (unknown: a line that was skipped)
        a = d.get("attachment")
        if d.get("type") == "attachment" and isinstance(a, dict) and a.get("type") == "instructions":
            files, removed = a.get("files"), a.get("removed") or []
            self.odd = not (isinstance(files, list) and isinstance(removed, list) and all(
                isinstance(f, dict) and isinstance(f.get("path"), str) and isinstance(f.get("content"), str) for f in files))
            if not self.odd:
                self.records.append(Record(number, path, offset, size, uuid, bool(a.get("changed")),
                                           {f["path"]: len(f["content"]) for f in files}, tuple(removed)))
                number = len(self.records) - 1
        self.at[uuid] = number
        if when >= self.when:
            self.when, self.tip = when, number
            self.cwd = d["cwd"] if isinstance(d.get("cwd"), str) else self.cwd

    def branch(self, tip=None):
        """The records on the way back from the last line, newest first."""
        number = self.tip if tip is None else tip
        while number >= 0:
            yield self.records[number]
            number = self.records[number].above

    def current(self, tip=None):
        """-> ({path: its Record}, the full record they start from, the newest one), or three None. Claude Code's own rule: from
        the last record that is not `changed`, add `files`, take `removed` away."""
        way = []
        for r in self.branch(tip):
            way.append(r)
            if not r.changed:
                break
        now = {}
        for r in reversed(way):
            now = {**{p: x for p, x in now.items() if p not in r.sizes and p not in r.removed}, **{p: r for p in r.sizes}}
        return (now, way[-1], way[0]) if way else (None, None, None)

    def about(self):
        """For /health. Sizes and a state."""
        return {"state": self.state if self.state != "ok" or self.records else "no record in it", "records": len(self.records),
                "bytes": sum(f[2] for f in self.files.values()), "read_to": sum(f[0] for f in self.files.values()),
                "skipped_lines": self.skipped}


class Transcripts:
    """The last KEPT transcripts looked at."""
    KEPT = 64

    def __init__(self, config_dir):
        self.top = os.path.join(os.path.realpath(os.path.expanduser(config_dir)), "projects")
        self.lock, self.known = threading.Lock(), {}

    def of(self, sid, agent=""):
        """-> the Transcript, or None for ids no path is made of."""
        if not SESSION_ID.fullmatch(sid or "") or agent and not AGENT_ID.fullmatch(agent):
            return None
        with self.lock:
            t = self.known[(sid, agent)] = self.known.pop((sid, agent), None) or Transcript(self.top, sid, agent)
            while len(self.known) > self.KEPT:
                self.known.pop(next(iter(self.known)))
        return t

    def current(self, sid, agent="", at=None):
        """-> (Transcript.current(), the transcript), brought up to date; `at`: as of the record with this uuid, "": before any."""
        t = self.of(sid, agent)
        if t is None:
            return (None, None, None), None
        with t.lock:
            t.read()
            found, fork = t.current(-1 if at == "" else t.at.get(at)), t.fork
        parent = self.of(*fork[:1]) if found[0] is None and fork else None
        if parent is not None:
            with parent.lock:
                parent.read()
                found = parent.current(parent.at.get(fork[1], -1))
        return found, t
