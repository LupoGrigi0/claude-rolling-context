"""The disk check on carried instruction files (Crossing's merge condition; Hark, 2026-12-25).

A block that looks like Claude Code's can still be somebody's text (an SDK prompt of several
blocks). So a file's copy is VERIFIED only if
  1. its path is one Claude Code loads by itself (_loads), or a file that a verified copy
     @imports, or one verified before; and
  2. the file on disk renders to it (renders): every line of the copy is in the file, in order,
     and what the copy lacks is only what Claude Code removes. A removal: the path is absent.
(path, sha) is kept in carry-verified.json in the order of confirmation, so an edit on disk
never takes away the copy a history holds. An older text that comes again as the newest copy
must match the disk again to count as the current one: a replay does not, a real revert does.

A copy that fails is
  UNMATCHED when its path passes 1: its text is not sent, a fixed line may name the file, alarm;
  REFUSED when it does not, or when the path was never verified and is not on disk (its NAME
    could be a message): nothing is sent, alarm while it is on the wire, counted; after that
    /health "carry" goes on listing it.
The first main request with instructions after this gate is installed is the FIRST START
(carry-first-start.json): files may have changed since they were read, so where a path has no
verified copy its newest text is ACCEPTED: carried, marked. It takes more than one request only
if there are more newest copies than one request compares. If carry-verified.json is gone later,
that is an alarm, not a second first start.

renders(), measured on Claude Code 2.1.285 and 2.1.353: front matter and HTML comments that
start a line are removed (what follows on the closing line stays); inline, indented, fenced and
unclosed ones stay; blank ends, BOM trimmed; CRLF kept. 2.1.353 puts "> " before each MEMORY.md
line that has none and marks quoted headings. A MEMORY.md cut at its limit ends in a WARNING.

NOT ACCEPTED: an organization's managed-policy files. They live in machine-wide places, which no
file of Ferry names (tests/test_no_machine_wide_paths.py). One is refused, with the alarm.

WHAT REMAINS. A 2.1.353 hook's output is a `system` message, like Claude Code's own environment
text: one that quotes an environment adds a directory. To use it takes a second forgery, a block
that names a file in that directory whose text is that file's. A block that repeats a file's
current text passes, which changes nothing.

Paths and hashes are stored, never text. Files are owner-only. No disk read holds the lock.
"""
import json
import os
import re
import stat
import threading
import time

import lead_context
import upstream_errors
from lead_context import ACCEPTED, UNMATCHED, UNREAD, Section, log

VERSION = 1
MAX_FILE = 1 << 20            # bytes; Claude Code sent two 300 kB files whole
MAX_READS = 64                # copies compared with the disk per request, the newest of each path
                              # first; the rest wait for the next request
QUOTED = "[text of this file, not a heading from Claude Code] "
EACH_LINE = "Each line's leading \"> \" was added here"
CUT_SHORT = re.compile(r"(?:> )?WARNING: .* Only part of it was loaded: ")
IMPORT = re.compile(r"(?:^|[\s*])@((?:\\ |[^\s`])+)")            # also @my\ file.md, **@bold.md**
PRIMARY = re.compile(r"\n - Primary working directory: ([^\n]+)")
MOVED = re.compile(r"(.+) \(was (.+)\)")                        # or a directory that is called that
FURTHER = re.compile(r"\n - Additional working directories:((?:\n  - [^\n]+)+)")


def _stat(path):
    """-> (signature, regular file of a readable size) or None when absent."""
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino), stat.S_ISREG(st.st_mode) and st.st_size <= MAX_FILE


def _read(path):
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return ""
        return f.read(MAX_FILE).decode("utf-8", "replace")


def _mask_comments(text):
    """`text` with \\0 for every character of an HTML comment, \\1 on its second and later lines."""
    out, i = [], 0
    while (a := text.find("<!--", i)) >= 0 and (b := text.find("-->", a + 4)) >= 0:
        first, _nl, rest = text[a:b + 3].partition("\n")
        out += [text[i:a], "\0" * len(first), _nl, re.sub(r"[^\n]", "\1", rest)]
        i = b + 3
    return "".join(out) + text[i:]


def renders(disk, copy):
    """Does Claude Code render the file text `disk` to `copy` (a section without its heading)?"""
    want = [ln for ln in (x.strip() for x in copy.split("\n")) if ln]
    memory = bool(want) and want[0].startswith(EACH_LINE)
    if memory:
        want = [ln for ln in want[1:] if ln != ">"]
    short = bool(want) and CUT_SHORT.match(want[-1])
    if short:
        want.pop()
    if not want:
        return False
    disk = disk.lstrip("\ufeff")
    if disk.startswith("---"):
        end = re.search(r"\n---[ \t]*\r?(?:\n|$)", disk)
        disk = disk[end.end():] if end else disk
    n, kept = 0, False                              # kept: the comment this line is in was not removed
    for raw, masked in zip(disk.split("\n"), _mask_comments(disk).split("\n")):
        inner, raw = masked.startswith("\1"), raw.strip()
        bare = masked.replace("\0", "").replace("\1", "").strip()
        if not raw:
            continue
        now = want[n] if n < len(want) else None
        whole = now in (raw, QUOTED + raw) or memory and now == "> " + raw
        if whole and (kept or not inner):
            n, kept = n + 1, True
        elif bare and (now in (bare, QUOTED + bare) or memory and now == "> " + bare):
            n, kept = n + 1, False
        elif bare and not (short and now is None):
            return False
        elif not inner:
            kept = False
    return n == len(want)


def project_dirs(messages, system=None):
    """Where the session runs, from Claude Code's own environment texts: the system prompt, a
    `system` message, or a leading reminder that opens with one. Every statement in them counts
    ("# Environment", "# Environment update ... (was OLD)", additional working directories)."""
    def texts(content):
        return [content] if isinstance(content, str) else [
            b.get("text") or "" for b in (content or []) if isinstance(b, dict) and b.get("type") == "text"]
    own = texts(system) + [t for m in messages if m.get("role") == "system" for t in texts(m.get("content"))]
    own += [t for m in messages for _b, t in lead_context.reminders(m) if t.startswith(lead_context.OPEN + "\n# Environment")]
    found = set()
    for t in own:
        if "# Environment" in t:
            for line in PRIMARY.findall(t):
                found.update([line, *(m.groups() if (m := MOVED.fullmatch(line)) else ())])
            found.update(ln[4:] for m in FURTHER.finditer(t) for ln in m.group(1).split("\n") if ln)
    return {os.path.normpath(d.strip()) for d in found if os.path.isabs(d.strip())}


def _shas(book):
    """A {path: [sha]} read from a file, or ValueError."""
    if not isinstance(book, dict) or not all(
            isinstance(v, list) and all(isinstance(s, str) for s in v) for v in book.values()):
        raise ValueError("not {path: [hash]}")
    return {p: list(v) for p, v in book.items() if v}


class Gate:
    def __init__(self, data_dir, config_dir):
        self.lock = threading.Lock()                   # the books and their file; never held over a disk check
        self.config_dir = os.path.normpath(os.path.expanduser(config_dir))
        self.path = os.path.join(data_dir, "carry-verified.json")
        self.started = os.path.join(data_dir, "carry-first-start.json")
        self.verified, self.accepted = {}, {}          # path -> [sha]; verified: last confirmed last
        self.refused = set()                           # shas, this process
        self.seen = {}                                 # (path, sha) -> (file signature, what it said)
        self.lost, self.newer = None, False
        self.unwritten = {}                            # file -> why it could not be written; tried again
        self.first_start = not os.path.exists(self.started)
        try:
            with open(self.path, encoding="utf-8") as f:
                st = json.load(f)
            version = st["version"]
            self.newer = isinstance(version, int) and version > VERSION
            if version != VERSION:
                raise ValueError(f"version {version!r}")
            self.verified, self.accepted = _shas(st["verified"]), _shas(st["accepted"])
        except (OSError, ValueError, KeyError, TypeError) as e:
            if self.newer or not self.first_start:
                self.lost = f"{type(e).__name__}: {e}"
        if self.lost and not self.newer:
            self._write(self.path, {"version": VERSION, "verified": {}, "accepted": {}})

    def _write(self, path, data):
        tmp = f"{path}.tmp.{os.getpid()}"
        try:
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, path)
            self.unwritten.pop(path, None)
        except OSError as e:
            if path not in self.unwritten:
                log.error(f"[CARRY] {os.path.basename(path)} not written: {e}")
            self.unwritten[path] = f"{os.path.basename(path)}: {type(e).__name__}"

    # ---- the path ------------------------------------------------------------------------------
    def _loads(self, path, dirs):
        """A path Claude Code loads by itself, for a session in one of `dirs`."""
        name, folder = os.path.basename(path), os.path.dirname(path)
        if name == "MEMORY.md":
            try:                                        # the user's own settings, never a project's
                with open(os.path.join(self.config_dir, "settings.json"), encoding="utf-8") as f:
                    own = os.path.normpath(os.path.expanduser(json.load(f)["autoMemoryDirectory"]))
            except (OSError, ValueError, KeyError, TypeError):
                own = None
            here = os.path.realpath(folder)
            top = os.path.join(os.path.realpath(self.config_dir), "projects")
            return folder == own or os.path.basename(here) == "memory" and os.path.dirname(os.path.dirname(here)) == top
        ups = set()
        for d in dirs:
            while d not in ups:
                ups.add(d)
                d = os.path.dirname(d)
        roots = {self.config_dir} | {os.path.join(d, ".claude") for d in ups}
        for where, of in ((folder, lambda p: p), (os.path.realpath(folder), os.path.realpath)):   # as written, then resolved
            tops, above = {of(r) for r in roots}, {of(u) for u in ups}
            if name == "CLAUDE.md" and where in tops or name in ("CLAUDE.md", "CLAUDE.local.md") and where in above:
                return True
            if name.endswith(".md") and any((where + os.sep).startswith(os.path.join(t, "rules") + os.sep) for t in tops):
                return True
        return False

    def _may(self, path, dirs, imports):
        """May this path be checked at all? None: the request does not say where the session runs."""
        if not os.path.isabs(path) or path.startswith(("//", "\\\\")) or os.path.normpath(path) != path:
            return False
        return path in self.verified or path in imports or self._loads(path, dirs) or (False if dirs else None)

    @staticmethod
    def _imports(path, text):
        """The files a copy names with @, as absolute paths."""
        out = set()
        for ref in IMPORT.findall(text):
            ref = ref.replace("\\ ", " ")
            for r in (ref, ref.rstrip(".,;:!?)*_"), ref.split("#")[0]):
                out.add(os.path.normpath(os.path.join(os.path.dirname(path), os.path.expanduser(r))))
        return out

    # ---- one copy ------------------------------------------------------------------------------
    def _matches(self, path, gone, text, sha, work):
        """-> (is this copy the file on disk now, could a longer cut be). (None, False) when this
        request has compared enough. `work`: {"left": comparisons, path: the file's text}."""
        st = _stat(path)
        if gone:
            return st is None and "\n" not in text.strip(), False
        if st is None or not st[1]:
            return False, False
        was = self.seen.get((path, sha))
        if was and was[0] == st[0]:
            return was[1:]
        if work["left"] <= 0:
            return None, False
        work["left"] -= 1
        try:
            if path not in work:
                work[path] = _read(path)
            ok = renders(work[path], lead_context.body(text))
            longer = not ok and ("Contents of " in work[path] or "Instructions no longer present: " in work[path])
        except OSError:
            ok = longer = False
        if len(self.seen) > 4096:
            self.seen.clear()
        self.seen[(path, sha)] = (st[0], ok, longer)
        return ok, longer

    def judge(self, messages, system=None, main=True):
        """-> the Sections of a request, in order, with their rank, refused ones left out; and
        [(index or None, reason, path or None)] for an alarm: a refused copy matters while message
        `index` is on the wire (`path`: to be listed after that), an unmatched newest one always.
        Called on every request, so a file is compared when its copy first appears, not when it is
        evicted. `main`: may be the first start."""
        found = lead_context.read(messages)
        if not found:
            return [], []
        dirs, imports, work, rows, why = project_dirs(messages, system), set(), {"left": MAX_READS}, [], []
        first = main and self.first_start
        newest = {}
        for _i, block, cuts in found:
            for path, gone, start, end in cuts:
                newest.pop(path, None)
                newest[path] = (block["text"][start:end], gone)
        for path, (part, gone) in newest.items():       # these get the comparisons before any older copy
            sha = lead_context.sha(part)
            if sha in self.verified.get(path, ()) or self._may(path, dirs, imports) and (
                    self._matches(path, gone, part, sha, work)[0] or first):
                imports |= self._imports(path, part)
        for index, block, cuts in found:
            text, k = block["text"], 0
            while k < len(cuts):
                path, gone, start, end = cuts[k]
                own = sha = lead_context.sha(text[start:end])
                rank, may, step, longer, listed = None, None, 1, True, path
                # A 285 file may quote a heading: if this cut is not its file, is it with the next?
                for j in range(k, min(k + 8, len(cuts))):
                    part = text[start:cuts[j][3]]
                    sha = lead_context.sha(part)
                    if sha in self.verified.get(path, ()):
                        rank = 1
                    else:
                        may = self._may(path, dirs, imports) if j == k else may
                        if may and longer:
                            ok, longer = self._matches(path, gone, part, sha, work)
                            rank = 1 if ok else UNREAD if ok is None else None
                    if rank == 1 or gone or not may:
                        break
                if rank == 1:
                    end, step = cuts[j][3], j - k + 1
                else:
                    sha, rank = own, rank or (UNMATCHED if may else None)
                k += step
                if sha in self.accepted.get(path, ()) and rank != 1:
                    rank = ACCEPTED
                if rank == 1 or first and may is not False:
                    imports |= self._imports(path, text[start:end])
                    rank = UNMATCHED if rank is None else rank
                if (gone or rank == UNMATCHED) and path not in self.verified \
                        and path not in self.accepted and _stat(path) is None:
                    rank, may, listed = None, False, None    # no such file, and nobody ever verified one
                if rank is None:
                    if sha not in self.refused:
                        self.refused.add(sha)
                        log.warning(f"[CARRY] refused a copy of {upstream_errors.path_shown(path)}: " + (
                            "there is no such file" if listed is None else
                            "Claude Code does not load that path by itself" if may is False else
                            "the request does not say where the session runs"))
                    why.append((index if may is False else None, "a block in Claude Code's form was refused: see "
                                "\"[CARRY] refused\" in the debug log", listed))
                else:
                    rows.append(Section(index, block, path, gone, start, end, sha, rank))
        return self._settle(rows, why, first, work)

    def _settle(self, rows, why, first, work):
        """Bring the books up to date with what was found, and rank the copies by them."""
        newest = {s.path: s for s in rows}
        confirmed = []
        for s in newest.values():                       # an older text again: a revert, or a replay?
            book = self.verified.get(s.path, [None])
            if s.rank == 1 and s.sha != book[-1] and (s.sha not in book or self._is_file(s, work)):
                confirmed.append(s)
        with self.lock:
            changed = first
            for s in [s for s in rows if s.rank == 1 and s.sha not in self.verified.get(s.path, ())] + confirmed:
                # a new list: other threads read the old one without the lock
                self.verified[s.path] = [x for x in self.verified.get(s.path, []) if x != s.sha][-199:] + [s.sha]
                changed = True
            if first:
                for path, s in newest.items():
                    if s.rank == UNMATCHED and path not in self.verified and path not in self.accepted:
                        self.accepted[path] = [s.sha]
                if not any(s.rank == UNREAD for s in newest.values()):
                    self.first_start = False
            if first and not self.first_start or self.started in self.unwritten:
                self._write(self.started, {"version": VERSION, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
            if (changed or self.path in self.unwritten) and not self.newer:
                self._write(self.path, {"version": VERSION, "verified": self.verified, "accepted": self.accepted})
            ranks = {p: {sha: i + 1 for i, sha in enumerate(v)} for p, v in self.verified.items()}
        rows = [s._replace(rank=ranks.get(s.path, {}).get(s.sha) or (
            ACCEPTED if s.sha in self.accepted.get(s.path, ()) else s.rank)) for s in rows]
        stale = lead_context.stale(rows)
        for p in stale:
            k = max((k for k, s in enumerate(rows) if s.path == p), key=lambda k: (rows[k].rank, k))
            rows[k] = rows[k]._replace(current=rows[k].rank > 0 and bool(self._is_file(rows[k], {"left": 1}))
                                       or _stat(p) is None)          # no file to read: no notice, whatever its name
        return rows, why + [(None, f"{upstream_errors.path_shown(p)}: its newest copy does not match the file", None) for p in stale]

    def _is_file(self, s, work):
        return self._matches(s.path, s.gone, s.block["text"][s.start:s.end], s.sha, work)[0]
