"""The disk check on carried instruction files (Crossing's merge condition; Hark, 2026-12-25).

A block that looks like Claude Code's can still be somebody's text (an SDK prompt of several
blocks). So a file's copy is VERIFIED only if
  1. its path is one Claude Code loads by itself (_loads), or a file that an already verified
     copy @imports, or one verified before; and
  2. the file on disk renders to it (renders): every line of the copy is in the file, in order,
     and what the copy lacks is only what Claude Code removes. A removal: the path is absent.
Verified once is verified for good: (path, sha) is kept in carry-verified.json, so an edit on
disk never takes away the copy a history already holds.

A copy that fails is
  UNVERIFIED (carried, marked, alarm) when the path was verified before, or when the project
    directory is not in the request, so that the path cannot be judged;
  UNVERIFIED without alarm when it was already in a history at the FIRST start with this gate
    (carry-first-start.json): the file may have changed long ago, and the copy is all there is;
  REFUSED (not carried, logged, counted) otherwise.
If carry-verified.json is gone later that is an alarm, not a second first start.

renders(), measured on Claude Code 2.1.285 and 2.1.353: front matter and HTML comments that
start a line are removed (what follows on the closing line stays); inline, indented, fenced and
unclosed ones stay; blank ends, BOM trimmed; CRLF kept. 2.1.353 puts "> " before each MEMORY.md
line and marks quoted headings. A MEMORY.md cut at its limit ends in a WARNING line.

Paths and hashes are stored, never text. Files are owner-only.
"""
import json
import os
import re
import stat
import threading
import time

import lead_context
from lead_context import Section, log

VERSION = 1
MAX_FILE = 1 << 20            # bytes; Claude Code sent two 300 kB files whole
MAX_READS = 64                # files read per request; the rest wait for the next one
QUOTED = "[text of this file, not a heading from Claude Code] "
EACH_LINE = "Each line's leading \"> \" was added here"
CUT_SHORT = re.compile(r"(?:> )?WARNING: .* Only part of it was loaded: ")
COMMENT = re.compile(r"<!--.*?-->", re.S)
IMPORT = re.compile(r"(?:^|\s)@((?:~?/|[\w.])[^\s`]*)")
ENVIRONMENT = "# Environment\nYou have been invoked in the following environment"
WORKDIR = re.compile(r"\n - Primary working directory: ([^\n]+)")
MANAGED = ("/etc/claude-code", "/Library/Application Support/ClaudeCode", r"C:\Program Files\ClaudeCode",
           r"C:\ProgramData\ClaudeCode")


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


def renders(disk, copy):
    """Does Claude Code render the file text `disk` to `copy` (a section without its heading)?"""
    want = [ln.strip() for ln in copy.replace(QUOTED, "").split("\n")]
    want = [ln for ln in want if ln]
    if want and want[0].startswith(EACH_LINE):
        want = [ln[1:].strip() for ln in want[1:]]
        want = [ln for ln in want if ln]
    short = bool(want) and CUT_SHORT.match(want[-1])
    if short:
        want.pop()
    disk = disk.lstrip("\ufeff")
    if disk.startswith("---"):
        end = re.search(r"\n---[ \t]*\r?(?:\n|$)", disk)
        disk = disk[end.end():] if end else disk
    # A comment becomes \0 per character: a line of nothing else may be missing from the copy,
    # and a line with a comment may appear with or without it.
    bare = COMMENT.sub(lambda m: re.sub(r"[^\n]", "\0", m.group()), disk).split("\n")
    n = 0
    for raw, line in zip(disk.split("\n"), bare):
        raw, line = raw.strip(), line.replace("\0", "").strip()
        if not raw:
            continue
        if n < len(want) and want[n] in (raw, line):
            n += 1
        elif line and not (short and n == len(want)):
            return False
    return bool(want) and n == len(want)


def project_dirs(messages, system=None):
    """Where the session runs, from Claude Code's own environment text: the system prompt or a
    `system` message, else the first leading reminder that opens with it."""
    def texts(content):
        return [content] if isinstance(content, str) else [
            b.get("text") or "" for b in (content or []) if isinstance(b, dict) and b.get("type") == "text"]
    own = texts(system) + [t for m in messages if m.get("role") == "system" for t in texts(m.get("content"))]
    found = [WORKDIR.search(t) for t in own if ENVIRONMENT in t]
    if not any(found):
        first = next((t for m in messages if m.get("role") == "user" and isinstance(m.get("content"), list)
                      for t in texts(m["content"][:-1]) if t.startswith(lead_context.OPEN + "\n" + ENVIRONMENT)), "")
        found = [WORKDIR.search(first)]
    return {os.path.normpath(m.group(1).strip()) for m in found if m}


class Gate:
    def __init__(self, data_dir, config_dir):
        self.lock = threading.Lock()
        self.config_dir = os.path.normpath(os.path.expanduser(config_dir))
        self.path = os.path.join(data_dir, "carry-verified.json")
        self.verified, self.accepted = {}, {}          # path -> [sha], newest last
        self.refused = {}                              # sha -> path, this process
        self.seen = {}                                 # (path, sha) -> (file signature, what it said)
        self.lost = None
        started = os.path.join(data_dir, "carry-first-start.json")
        self.first_start = not os.path.exists(started)
        try:
            with open(self.path, encoding="utf-8") as f:
                st = json.load(f)
            if st["version"] != VERSION:
                raise ValueError(f"version {st['version']!r}")
            self.verified, self.accepted = dict(st["verified"]), dict(st["accepted"])
        except (OSError, ValueError, KeyError, TypeError) as e:
            if not self.first_start:
                self.lost = f"{type(e).__name__}: {e}"
        if self.first_start:
            self._write(started, {"version": VERSION, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        self._save()

    def _write(self, path, data):
        tmp = f"{path}.tmp.{os.getpid()}"
        try:
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, path)
        except OSError as e:
            log.error(f"[CARRY] {os.path.basename(path)} not written: {e}")

    def _save(self):
        self._write(self.path, {"version": VERSION, "verified": self.verified, "accepted": self.accepted})

    @staticmethod
    def _add(book, path, sha):
        shas = book.setdefault(path, [])
        shas.append(sha)
        del shas[:-200]

    # ---- the path ------------------------------------------------------------------------------
    def _loads(self, path, dirs):
        """A path Claude Code loads by itself, for a session in one of `dirs`."""
        name, folder = os.path.basename(path), os.path.dirname(path)
        if name == "MEMORY.md":
            return bool(re.fullmatch(re.escape(os.path.join(self.config_dir, "projects") + os.sep)
                                     + r"[^/\\]+[/\\]memory", folder))
        ups = set()
        for d in dirs:
            while d not in ups:
                ups.add(d)
                d = os.path.dirname(d)
        roots = {self.config_dir} | {os.path.join(d, ".claude") for d in ups} | set(MANAGED)
        roots |= {os.path.join(m, ".claude") for m in MANAGED}
        if name == "CLAUDE.md" and folder in roots or name in ("CLAUDE.md", "CLAUDE.local.md") and folder in ups:
            return True
        return name.endswith(".md") and any(path.startswith(os.path.join(r, "rules") + os.sep) for r in roots)

    @staticmethod
    def _imports(path, text):
        """The files a copy names with @, as absolute paths."""
        out = set()
        for ref in IMPORT.findall(text):
            for r in (ref, ref.rstrip(".,;:!?)")):
                out.add(os.path.normpath(os.path.join(os.path.dirname(path), os.path.expanduser(r))))
        return out

    # ---- one copy ------------------------------------------------------------------------------
    def _check(self, path, gone, text, sha, dirs, imports, budget):
        """-> verified: True, False, or None when this request has read enough files already."""
        if sha in self.verified.get(path, ()):
            return True
        if not os.path.isabs(path) or path.startswith(("//", "\\\\")) or os.path.normpath(path) != path:
            return False
        if not (path in self.verified or path in imports or self._loads(path, dirs)):
            return False
        st = _stat(path)
        if gone:
            ok = st is None and "\n" not in text.strip()
        elif st is None or not st[1]:
            ok = False
        else:
            was = self.seen.get((path, sha))
            if was and was[0] == st[0]:
                ok = was[1]
            elif budget[0] <= 0:
                return None
            else:
                budget[0] -= 1
                try:
                    ok = renders(_read(path), lead_context.body(text))
                except OSError:
                    ok = False
                if len(self.seen) > 4096:
                    self.seen.clear()
                self.seen[(path, sha)] = (st[0], ok)
        return ok

    def judge(self, messages, system=None):
        """-> the Sections of a request that may be carried, in order, `verified` or not; and the
        reasons for an alarm. Called on every request, so a file is compared when its copy first
        appears, not when it is evicted."""
        found = lead_context.read(messages)
        if not found:
            return [], []
        dirs = project_dirs(messages, system)
        with self.lock:
            return self._judge(found, dirs)

    def _judge(self, found, dirs):
        budget, imports, saved = [MAX_READS], set(), False
        out, why = [], {}            # why: path -> reason, while its newest copy is unverified
        for index, block, cuts in found:
            text, k = block["text"], 0
            while k < len(cuts):
                path, gone, start, _end = cuts[k]
                # A 285 file may quote a heading: if this cut is not its file, is it with the next?
                for j in range(k, min(k + 8, len(cuts))):
                    end = cuts[j][3]
                    sha = lead_context.sha(text[start:end])
                    ok = self._check(path, gone, text[start:end], sha, dirs, imports, budget)
                    if ok or ok is None or gone:
                        break
                if ok:
                    k = j + 1
                    why.pop(path, None)
                    if sha not in self.verified.get(path, ()):
                        self._add(self.verified, path, sha)
                        saved = True
                    imports |= self._imports(path, text[start:end])
                else:
                    end = cuts[k][3]
                    sha = lead_context.sha(text[start:end])
                    k += 1
                    if ok is None or sha in self.accepted.get(path, ()):
                        pass
                    elif path in self.verified:
                        why[path] = f"{path}: its newest copy does not match the file"
                    elif self.first_start:
                        self._add(self.accepted, path, sha)
                        saved = True
                    elif not dirs:
                        why[path] = f"{path}: the request does not say where the session runs"
                    else:
                        if sha not in self.refused:
                            self.refused[sha] = path
                            log.warning(f"[CARRY] refused: a copy of {path} is not that file, or Claude Code does not "
                                        f"load that path ({end - start:,} chars)")
                        continue
                out.append(Section(index, block, path, gone, start, end, sha, bool(ok)))
        if saved:
            self._save()
        return out, list(why.values())
