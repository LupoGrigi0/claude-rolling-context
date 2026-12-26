"""Claude Code's own record of the instruction files it sent (docs/CARRY-FROM-RECORD.md has the measurements).

Each time Claude Code (2.1.285, 2.1.353) puts instruction files into a request it writes a line to the transcript,
<config dir>/projects/<folder>/<session id>.jsonl, for a subagent <session id>/subagents/agent-<agent id>.jsonl beside it:
    {"parentUuid", "attachment": {"type": "instructions", "files": [{"path", "type", "content"}], "removed": [path],
     "changed": true}, "uuid", "timestamp", "rendered": [{"content": the finished blocks, as on the wire}], "cwd"}
What a prompt, a tool, a hook, MCP or an SDK caller says stands inside other lines, escaped: no text makes such a line.

THE BRANCH. A rewind leaves the lines it abandons in the file, so the newest record may be of a branch that is over.
Every line names its parent: from the last line of the file (not the latest by its clock) that is the way back (branch()).
A "fork" agent's own file begins with the place in its parent's transcript it goes on from.

READING happens beside the requests: whole lines, only what was appended, from the start again when the file was replaced,
shrank or was rewritten. No text is kept: a record is read again from its place when it is needed.
"""
import json
import os
import re
import stat
import threading
from collections import namedtuple

from lead_context import AGAIN, CLOSE, EACH_LINE, MARK, same, sha      # noqa: F401 (two of them for the tests)

SESSION_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
AGENT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
MAX_LINE = 8 << 20            # bytes; a longer line is not parsed, only counted
TAIL = 1024                   # bytes before the offset by which a rewritten file is noticed
PATIENCE = 1.0                # seconds one project folder may take to answer before the others are looked at without it

# `sizes`: path -> chars.
Record = namedtuple("Record", "file offset length uuid changed sizes removed")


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
    files = [(f["path"], same(f["content"])) for f in d["attachment"]["files"]]
    for text in blocks:
        last, found, at = text.rfind(CLOSE), [], 0
        for k, (path, want) in enumerate(files):
            # Its heading is a whole line; another file, whole or cut, may quote one: the first behind which its text is whole.
            for m in re.finditer(rf"\n\n(?:{re.escape(AGAIN)})?{re.escape(f'Contents of {path} (')}[^\n]*\):\n", text[:max(last, 0)]):
                # It ends where another file of this record begins, a removal, or the block: where its text is just whole.
                ends = [last, *(e.start() for s in ["Instructions no longer present: ", *(f"Contents of {p} (" for p, _w in files[k + 1:])]
                                for e in re.finditer(r"\n\n(?:" + re.escape(AGAIN) + ")?" + re.escape(s), text[:last]) if e.start() >= m.end())]
                end = next((e for e in sorted(ends) if same(text[m.end():e]) == want), None) if m.start() >= at else None
                if end is not None:
                    found.append((path, m.start(), end))
                    at = end
                    break
        out.append((text, found))
    return out


class Transcript:
    """What the transcript of one session, or of one agent of it, says. Use under .lock."""

    def __init__(self, folders, sid, agent=""):
        self.lock, self.folders, self.sid, self.agent = threading.Lock(), folders, sid, agent
        self.state = "not read yet"
        self._start()

    def _start(self):
        self.files = {}               # path -> [offset, sha of the TAIL before it, size]
        self.lines, self.records = {}, {}        # uuid -> (its parent, the line before it); uuid -> Record
        self.tip = None               # uuid of the last line of the conversation
        self.cwd, self.fork, self.skipped, self.odd, self.nested = "", None, 0, False, set()

    def _paths(self):
        """The files, the one written last at the end: a session resumed in another folder may have two. A link counts if it leads
        to this user's."""
        found, theirs = self.folders.find(*([self.sid, "subagents", f"agent-{self.agent}.jsonl"] if self.agent else [f"{self.sid}.jsonl"]))
        self.state = "ok" if found else "a project folder that is a link to another user's" if theirs else "not found"
        return sorted(found, key=found.get)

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
        uuid = d.get("uuid")
        if not isinstance(uuid, str) or not isinstance(d.get("timestamp"), str) or d.get("isSidechain") and not self.agent:
            return
        a = d.get("attachment") if d.get("type") == "attachment" and isinstance(d.get("attachment"), dict) else {}
        if a.get("type") == "nested_memory" and isinstance(a.get("path"), str):
            self.nested.add(a["path"])
        if a.get("type") == "instructions":
            files, removed = a.get("files"), a.get("removed") or []
            self.odd = not (isinstance(files, list) and isinstance(removed, list) and all(
                isinstance(f, dict) and isinstance(f.get("path"), str) and isinstance(f.get("content"), str) for f in files))
            if not self.odd:
                self.records[uuid] = Record(path, offset, size, uuid, bool(a.get("changed")), {f["path"]: len(f["content"]) for f in files}, tuple(removed))
        self.lines[uuid] = d.get("parentUuid") or d.get("logicalParentUuid"), self.tip
        self.tip, self.cwd = uuid, d["cwd"] if isinstance(d.get("cwd"), str) else self.cwd

    def branch(self, tip=None):
        """The records on the way back from the last line, or from `tip`, newest first."""
        uuid = tip or self.tip
        for _ in range(len(self.lines)):                 # (not `while`: a broken file may lead in a circle)
            if uuid not in self.lines:
                return
            if uuid in self.records:
                yield self.records[uuid]
            parent, before = self.lines[uuid]
            uuid = parent if parent is None or parent in self.lines else before      # (unknown: a line that was skipped)

    def current(self, tip=None):
        """-> ({path: its Record}, the records they come from, oldest first). Claude Code's own rule: from the last record that is
        not `changed`, add `files`, take `removed` away."""
        way, now = [], {}
        for r in self.branch(tip):
            way.insert(0, r)
            if not r.changed:
                break
        for r in way:
            now = {**{p: x for p, x in now.items() if p not in r.sizes and p not in r.removed}, **{p: r for p in r.sizes}}
        return now, way

    def about(self):
        """For /health. Sizes and a state."""
        return {"state": self.state if self.state != "ok" or self.records else "no record in it", "records": len(self.records),
                "nested_files_not_carried": len(self.nested),
                "bytes": sum(f[2] for f in self.files.values()), "read_to": sum(f[0] for f in self.files.values()),
                "skipped_lines": self.skipped}


class Folders:
    """The project folders. Each session's transcript is looked for in all of them, so one that hangs (a dead network mount) must
    not cost the sessions of the others their files."""

    def __init__(self, top):
        self.top, self.hung = top, {}                    # folder -> the thread that waits for it

    def find(self, *tail):
        """-> ({a file of this name: when it was written}, is there one that is another user's?). A folder that does not answer within
        PATIENCE is left out if the file is in another one; if it is in none, it is waited for: it may be there."""
        while True:
            skip, at, found, theirs = {f for f, t in list(self.hung.items()) if t.is_alive()}, [None], {}, []

            def run(skip=skip, at=at, found=found, theirs=theirs):
                try:
                    folders = [e.path for e in os.scandir(self.top)]
                except OSError:
                    return
                for folder in folders:
                    if folder in skip:
                        continue
                    at[0], path = folder, os.path.join(folder, *tail)
                    try:
                        st = os.lstat(path)
                        mine = os.name == "nt" or not os.path.islink(folder) or {os.stat(folder).st_uid, st.st_uid} == {os.getuid()}
                    except OSError:
                        continue
                    if not mine:
                        theirs.append(path)
                    elif stat.S_ISREG(st.st_mode):
                        found[os.path.realpath(path)] = st.st_mtime_ns
                at[0] = None
            t = threading.Thread(target=run, daemon=True)
            t.start()
            while t.is_alive():
                was = at[0]
                t.join(PATIENCE if len(skip) < 3 else None)          # (more than that: it is not a folder, it is the disk)
                if t.is_alive() and was is not None and at[0] == was:
                    self.hung[was] = t
                    break
            else:
                if found or not skip:
                    return found, bool(theirs)
                for folder in skip:
                    self.hung[folder].join()
            self.hung = {f: t for f, t in list(self.hung.items()) if t.is_alive()}


class Transcripts:
    """The last KEPT transcripts looked at."""
    KEPT = 64

    def __init__(self, config_dir):
        self.folders = Folders(os.path.join(os.path.realpath(os.path.expanduser(config_dir)), "projects"))
        self.lock, self.known = threading.Lock(), {}

    def of(self, sid, agent=""):
        """-> the Transcript, or None for ids no path is made of."""
        if not SESSION_ID.fullmatch(sid or "") or agent and not AGENT_ID.fullmatch(agent):
            return None
        with self.lock:
            t = self.known[(sid, agent)] = self.known.pop((sid, agent), None) or Transcript(self.folders, sid, agent)
            while len(self.known) > self.KEPT:
                self.known.pop(next(iter(self.known)))
        return t

    def current(self, sid, agent="", at=None):
        """-> (*Transcript.current(), the transcript), brought up to date; `at`: as of the record with this uuid, "": before any."""
        t = self.of(sid, agent)
        if t is None:
            return {}, [], None
        with t.lock:
            t.read()
            found, fork = ({}, []) if at == "" else t.current(at if at in t.records else None), t.fork
        parent = self.of(*fork[:1]) if fork and not found[1] else None
        if parent is not None:
            with parent.lock:
                parent.read()
                found = parent.current(fork[1]) if fork[1] in parent.lines else found
        return *found, t
