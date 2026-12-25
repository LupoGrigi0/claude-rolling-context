"""Which copies of instruction files may be carried (Crossing's merge condition; Hark, 2026-12-25).

A block that looks like Claude Code's can still be somebody's text (an SDK prompt of several
blocks, a hook's output), and so can a text that says where the session runs. So nothing in a
request makes a copy trusted. A copy is PROVEN only if
  1. this session's transcript holds Claude Code's own record of that path with that text
     (lead_records.py); or
  2. for sessions older than those records: its path is one that no message can add to, and the
     file on disk renders to it (renders). Exactly: <config dir>/CLAUDE.md, <config dir>/rules/*.md,
     $HOME/CLAUDE.md (of Ferry's own environment, not of any text; not if that is "/"), and MEMORY.md
     in the memory folder beside this session's transcript. Symlinks are resolved first: one that
     leads elsewhere is not such a path. The file belongs to the user Ferry runs as and not everyone
     may write it (a group may: most minds' files are 0664). (path, sha) is kept in
     carry-verified.json, so that a later edit does not take away the copy a history holds.
A removal: the record names it, or (2), the path is absent and the disk had proven a copy of it before
(else the NAME of a file that never was could be a sentence).

A MEMORY.md may be cut: the disk proves its first lines then, and its notice proves nothing. So no other
file may be cut, and a cut copy never stands for a whole one that the disk proved, nor for a longer cut one
that begins with the same lines. The price, only in a session without a record: a MEMORY.md that really grew
over the limit since is carried in its older, whole text, with an alarm, until a resume writes a record.

Any other copy is UNPROVEN: its text is not sent. A fixed line names the file if there is one and
its path is the mind's own: one of (2), or one this session's records know. "Read the file" about any
other path would be a stranger's instruction in Ferry's voice, so those are only counted
(lead_context.NOTICE, OTHERS); /health "carry" lists them. No alarm, unless an older copy of the same file in
the same request IS proven: then somebody's text, or a changed client, stands in for the file.
A record is written just after its request arrives, so a copy with no answer behind it, or a
transcript not read to the end, is UNREAD: neither told nor settled, looked at again at the next
request. A proof that comes later than a curation takes effect at the next one: the head is
chosen once per curated prefix.

Of several proven copies the current one is the one Claude Code recorded last; an old text sent
again has no new record, a real revert has one. Copies proven by the disk come before those, in
the order of confirmation; an older text again counts only if it is the file again.

renders(), measured on Claude Code 2.1.285 and 2.1.353: front matter and HTML comments that
start a line are removed (what follows on the closing line stays); inline, indented, fenced and
unclosed ones stay; blank ends, BOM trimmed; CRLF kept. 2.1.353 puts "> " before each MEMORY.md
line that has none and marks quoted headings. A MEMORY.md cut at its limit ends in a WARNING,
which the file does not hold: Ferry carries its own words for it (lead_context.compose).

A block may name thousands of files: MAX_PATHS of them are looked at, and that a path is not one of
(2) is remembered for a while.

LEFT OUT: a CLAUDE.md that Claude Code finds beside a file it reads. It has a record too
(`nested_memory`), but on the wire it stands in or behind a tool result, not in a block of its own.

Paths and hashes are stored, never text. Files are owner-only. No disk read holds the lock.
"""
import json
import os
import re
import stat
import threading
import time

import lead_context
import lead_records
import upstream_errors
from lead_context import EACH_LINE, UNPROVEN, UNREAD, Section, log, unmarked

VERSION = 4                   # 1 trusted directories named in a text, 2 the words around it, 3 any cut: checked again
RECORDED = 10 ** 6            # ranks of recorded copies start here, those proven by the disk at 1
MAX_FILE = 1 << 20            # bytes
MAX_READS, MAX_EACH = 64, 4   # copies compared with the disk per request, and of one path (its newest)
MAX_PATHS = 500               # files of one block looked at
REMEMBER = 30.0               # seconds a path is known not to be one of the mind's own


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


def renders(disk, copy, may_be_cut=True):
    """Does Claude Code render the file text `disk` to `copy` (a section without its heading)? Its marks do not count."""
    disk, copy = unmarked(disk), unmarked(copy)
    copy, short = lead_context.without_notice(copy) if may_be_cut else (copy, False)
    memory = copy.lstrip().startswith(EACH_LINE + "\n")
    if memory:                                      # both sides as the client writes them, then without the "> "
        copy = "\n".join(lead_context.quoted_line(ln)[2:] for ln in copy.lstrip()[len(EACH_LINE):].strip("\n").split("\n"))
    want = [ln for ln in (x.strip() for x in copy.split("\n")) if ln]
    if not want:
        return False
    disk = disk.lstrip("\ufeff")
    if disk.startswith("---"):
        end = re.search(r"\n---[ \t]*\r?(?:\n|$)", disk)
        disk = disk[end.end():] if end else disk
    n, kept = 0, False                              # kept: the comment this line is in was not removed
    for raw, masked in zip(disk.split("\n"), _mask_comments(disk).split("\n")):
        inner, bare = masked.startswith("\1"), masked.replace("\0", "").replace("\1", "")
        raw, bare = ((lead_records.as_memory(x)[2:] if memory else x).strip() for x in (raw, bare))
        if not raw:
            continue
        now = want[n] if n < len(want) else None
        whole = now == raw
        if whole and (kept or not inner):
            n, kept = n + 1, True
        elif bare and now == bare:
            n, kept = n + 1, False
        elif bare and not (short and now is None):
            return False
        elif not inner:
            kept = False
    return n == len(want)


def _shas(book):
    """A {path: [sha]} read from a file, or ValueError."""
    if not isinstance(book, dict) or not all(
            isinstance(v, list) and all(isinstance(s, str) for s in v) for v in book.values()):
        raise ValueError("not {path: [hash]}")
    return {p: list(v) for p, v in book.items() if v}


def _proven_lines(s):
    """The lines of a MEMORY.md copy that the disk proves: without the notice of a cut and blank lines, which are anybody's."""
    text = lead_context.without_notice(unmarked(lead_context.body(s.block["text"][s.start:s.end])))[0].lstrip()
    memory = text.startswith(EACH_LINE + "\n")
    lines = (text[len(EACH_LINE):] if memory else text).split("\n")
    return [x for x in ((lead_context.quoted_line(ln)[2:] if memory else re.sub(r"^(?:> )+", "", ln)).strip() for ln in lines) if x]


class Gate:
    def __init__(self, data_dir, config_dir):
        self.lock = threading.Lock()                   # the book and its file; never held over a disk check
        self.config_dir = os.path.realpath(os.path.expanduser(config_dir))
        home = os.environ.get("USERPROFILE" if os.name == "nt" else "HOME") or ""
        home = os.path.realpath(home) if os.path.isabs(home) else ""
        self.home = home if os.path.dirname(home) != home else ""          # ("" and "/" are their own parent)
        self.transcripts = lead_records.Transcripts(data_dir, config_dir)
        self.path = os.path.join(data_dir, "carry-verified.json")
        self.verified = {}                             # path -> [sha], last confirmed last
        self.seen = {}                                 # (path, sha) -> (file signature, renders, could a longer cut)
        self.hashes, self.said = {}, set()             # (sha of a block, start, end) -> normal(); told in the log
        self.joined = {}                               # (sha of a block, cut) -> the cut a proven file ended with: _ends()
        self.strangers, self.odd = {}, {"opening": set(), "heading": set(), "mark": set()}     # (path, the session's folders) -> until when; other_words()
        self.writing, self.dirty = threading.Lock(), False         # held over the write; `lock` never is
        self.lost, self.newer, self.failed = None, False, ""
        try:
            with open(self.path, encoding="utf-8") as f:
                st = json.load(f)
            version = st["version"]
            self.newer = isinstance(version, int) and version > VERSION
            if version == VERSION:
                self.verified = _shas(st["verified"])
            elif version not in (1, 2, 3):
                raise ValueError(f"version {version!r}")
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as e:
            self.lost = f"{type(e).__name__}: {e}"

    def unwritten(self):
        return [x for x in (self.failed, self.transcripts.unwritten) if x]

    def other_words(self):
        """How many openings and headings around proven texts were not in words Ferry knows, and how many texts had Claude
        Code's mark for a quoted heading where Ferry does not expect one."""
        return {k: len(v) for k, v in self.odd.items()}

    # ---- by the disk ---------------------------------------------------------------------------
    def _kind(self, path, session):
        now, key = time.monotonic(), (path, *session.folders())          # (a MEMORY.md is one session's own)
        if now < self.strangers.get(key, 0):
            return ""
        kind = self._own(path, session)
        if not kind and session.ready():
            if len(self.strangers) > 20000:
                self.strangers.clear()
            self.strangers[key] = now + REMEMBER
        return kind

    def _own(self, path, session):
        """Is this one of the files no message can add to (2. above)? -> the kind Claude Code gives it, or ""."""
        folder, name = os.path.split(path)
        if not (name == "CLAUDE.md" or name == "MEMORY.md" or name.endswith(".md") and os.path.basename(folder) == "rules"):
            return ""
        if os.path.normpath(path) != path or upstream_errors.on_disk(folder) != "dir":
            return ""
        real = os.path.realpath(folder)
        kind = {(self.home or None, "CLAUDE.md"): "Project", (self.config_dir, "CLAUDE.md"): "User",
                (os.path.join(self.config_dir, "rules"), name if name.endswith(".md") else ""): "User",
                **{(os.path.join(d, "memory"), "MEMORY.md"): "AutoMem" for d in session.folders()}}.get((real, name))
        if not kind or os.path.realpath(path) != os.path.join(real, name):
            return ""
        try:
            st = os.stat(path)
        except OSError:
            return kind                                  # no file: a removal, or the copy of one that is gone
        return kind if os.name == "nt" or st.st_uid == os.getuid() and not st.st_mode & stat.S_IWOTH else ""

    def _matches(self, path, gone, text, sha):
        """-> (is this copy the file on disk now, could a longer cut be)."""
        st = _stat(path)
        if gone:
            return st is None and "\n" not in text.strip(), False
        if st is None or not st[1]:
            return False, False
        was = self.seen.get((path, sha))
        if was and was[0] == st[0]:
            return was[1:]
        try:
            disk = _read(path)
            ok = renders(disk, lead_context.body(text), lead_context.may_be_cut(path))
            longer = not ok and ("Contents of " in disk or "Instructions no longer present: " in disk)
        except OSError:
            ok = longer = False
        if len(self.seen) > 4096:
            self.seen.clear()
        self.seen[(path, sha)] = (st[0], ok, longer)
        return ok, longer

    def _is_file(self, s):
        return self._matches(s.path, s.gone, s.block["text"][s.start:s.end], s.sha)[0]

    # ---- one request ---------------------------------------------------------------------------
    def _normal(self, block_sha, text, start, end):
        key = (block_sha, start, end)
        if key not in self.hashes:
            if len(self.hashes) > 20000:
                self.hashes.clear()
            self.hashes[key] = lead_records.normal(lead_context.body(text[start:end]))
        return self.hashes[key]

    def _ends(self, block_sha, k, n):
        """The cuts a file that begins with cut `k` may end with. A file may quote a heading, and a later version of it may be no
        more than its first part: a block that was once read as the whole file is read so again."""
        ends, was = range(k, min(k + 8, n)), self.joined.get((block_sha, k))
        return ends if was is None else (was, *ends)

    def judge(self, messages, session_id=""):
        """-> the Sections of a request, in order, with their rank; and the reasons for an alarm."""
        found = lead_context.read(messages)
        if not found:
            return [], []
        session = self.transcripts.look(session_id)
        index, ready = session.index(), session.ready()
        order = {w: RECORDED + n for n, w in enumerate(sorted({w for v in index.values() for w in v.values()}))}
        answered = max((i for i, m in enumerate(messages) if m.get("role") == "assistant"), default=-1)
        at, own = {}, {}
        for n, (_i, _b, cuts) in enumerate(found):
            for k, cut in enumerate(cuts):
                at.setdefault(cut[0], []).append((n, k))
        may_read = {x for v in at.values() for x in v[-MAX_EACH:]}
        # The files of this mind's, for the alarm that one is lost: those a record or the disk rule knows, and those of the first
        # block of the history, which is Claude Code's own (a MEMORY.md block belongs to it).
        first = {c[0] for i, b, cuts in found[:2] if cuts and i == found[0][0] and (
            b is found[0][1] and lead_context.opening(b).startswith(lead_context.INSTRUCTIONS)
            or lead_context.opening(b).startswith(lead_context.MEMORY)) for c in cuts[:MAX_PATHS]}
        reads, rows, blocks = MAX_READS, [], {}
        for n, (i, block, cuts) in enumerate(found):
            nth = blocks[i] = blocks.get(i, -1) + 1
            text, block_sha, k = block["text"], lead_context.sha(block["text"]), 0
            while k < len(cuts):
                path, gone, start, end = cuts[k]
                rank, to, known, disk = None, k, index.get(path) if k < MAX_PATHS else None, False
                exact = False
                # A 285 file may quote a heading: if this cut is not its file, is it with the next?
                for j in self._ends(block_sha, k, len(cuts)) if known else ():
                    hit = None if gone else next((h for h in self._normal(block_sha, text, start, cuts[j][3]) if h in known), "")
                    when = known.get(hit)
                    if when:
                        rank, to, exact = order[when], j, not gone and hit.startswith("e")
                    if when or gone:
                        break
                if rank is None and k < MAX_PATHS:
                    if path not in own:
                        own[path] = self._kind(path, session) if len(own) < 256 else ""
                    disk = True
                    # a cut, or some joined, proven once stays so whatever the disk says now: looked for before any comparison
                    book = self.verified.get(path, ()) if own[path] else ()
                    for j in self._ends(block_sha, k, len(cuts)) if book else ():
                        if lead_context.sha(text[start:cuts[j][3]]) in book:
                            rank, to = 1, j
                            break
                    for j in range(k, min(k + 8, len(cuts))) if own[path] and rank is None else ():
                        part = text[start:cuts[j][3]]
                        sha, longer = lead_context.sha(part), True
                        if not known and (n, k) in may_read and not (gone and path not in self.verified):
                            if reads <= 0:
                                rank = UNREAD
                                break
                            reads -= 1
                            ok, longer = self._matches(path, gone, part, sha)
                            if ok:
                                rank, to = 1, j
                        if rank or gone or not longer:
                            break
                if rank is None:
                    rank = UNREAD if i > answered or not ready else UNPROVEN
                if to > k:
                    if len(self.joined) > 20000:
                        self.joined.clear()
                    self.joined[(block_sha, k)] = to
                end = cuts[to][3]
                rows.append(Section(i, block, path, gone, start, end, lead_context.sha(text[start:end]), rank,
                                    own.get(path, "") if disk else session.kind(path), disk, exact,
                                    path in index or bool(own.get(path)) or path in first, nth=nth))
                k = to + 1
        rows = self._by_the_book(rows)
        why, places = [], {}
        for k, s in enumerate(rows):
            places.setdefault(s.path, []).append(k)
        loose = [s for s in rows if s.rank == UNPROVEN]
        new = [s for s in {(s.path, s.sha): s for s in loose}.values() if (s.path, s.sha) not in self.said]
        if new and len(self.said) < 20000:
            self.said.update((s.path, s.sha) for s in new)
            session.looked = float("-inf")              # its record may be in a file made since: look at the next request
            for s in new[:20]:
                log.warning(f"[CARRY] not carried: a copy of {upstream_errors.path_shown(s.path)} "
                            f"({s.end - s.start:,} chars) has no record in this session's transcript")
            if len(new) > 20:
                log.warning(f"[CARRY] not carried: {len(new) - 20} more copies without a record")
        session.want = bool(loose)                     # look for another transcript now and then
        self._listen(rows)
        for p in lead_context.stale(rows):
            mine = places[p]
            best = max(mine, key=lambda k: (rows[k].rank, k))
            proven = rows[best].rank > 0
            tell = "count" if p not in index and not own.get(p) else "" if (
                upstream_errors.on_disk(p) != "file" or _stat(p) is None or proven and self._is_file(rows[best])) else "name"
            rows[best] = rows[best]._replace(tell=tell)
            if proven:
                why.append(f"{upstream_errors.path_shown(p)}: its newest copy is not the one Claude Code recorded")
        if loose and ready and (changed := self.transcripts.changed(session)):
            why.append(changed)
        return rows, why

    def _listen(self, rows):
        """Count the words around proven texts that are not the ones Ferry will write there."""
        lines = {}
        for s in rows:
            if s.rank <= 0:
                continue
            if (s.index, s.nth) not in lines:           # (the same section may stand under another opening)
                lines[(s.index, s.nth)] = lead_context.opening(s.block)
            line = lines[(s.index, s.nth)]
            if (s.path, s.sha, line in lead_context.LINES or line) not in self.said and len(self.said) < 20000:
                self.said.add((s.path, s.sha, line in lead_context.LINES or line))
                head = s.block["text"][s.start:s.end]
                said = "" if s.gone or s.exact else lead_context.body(head)
                head = head if s.gone else head[:len(head) - len(lead_context.body(head))]
                for what, words, known in (("opening", line, line in lead_context.LINES), ("heading", head, head == lead_context.heading(s)),
                                           ("mark", said, lead_context.well_marked(said) == said)):
                    if not known and lead_context.sha(words) not in self.odd[what] and len(self.odd[what]) < 1000:
                        self.odd[what].add(lead_context.sha(words))
                        log.warning(f"[CARRY] the {what} of an instructions block ({len(words):,} chars) is not in words Ferry knows: "
                                    f"its own are sent. If this is a new Claude Code, see the constants in lead_context.py")

    def _by_the_book(self, rows):
        """The ranks of the copies the disk proved: their place in the book, brought up to date first."""
        mine = [s for s in rows if s.rank == 1]
        if not mine:
            return rows
        newest = {s.path: s for s in mine}
        again = [s for s in newest.values() if s.sha in self.verified.get(s.path, ())[:-1] and self._is_file(s)]
        with self.lock:
            for s in [s for s in mine if s.sha not in self.verified.get(s.path, ())] + again:
                # a new list: other threads read the old one without the lock
                self.verified[s.path] = [x for x in self.verified.get(s.path, []) if x != s.sha][-199:] + [s.sha]
                self.dirty = True
            ranks = {p: {sha: i + 1 for i, sha in enumerate(v)} for p, v in self.verified.items()}
        if (self.dirty or self.failed) and not self.newer:
            threading.Thread(target=self._save, daemon=True).start()         # no request waits for the disk
        others = {}                                    # path -> [(is it cut, its proven lines)]
        for s in mine:
            if not s.gone and lead_context.may_be_cut(s.path):
                others.setdefault(s.path, []).append((lead_context.cut_short(s), _proven_lines(s)))

        def beaten(s):
            if s.gone or not lead_context.cut_short(s):
                return False
            have = _proven_lines(s)
            return any(not cut or len(x) > len(have) and x[:len(have)] == have for cut, x in others[s.path])
        return [s if s.rank != 1 else s._replace(rank=0 if beaten(s) else ranks[s.path][s.sha]) for s in rows]

    def _save(self):
        with self.writing:
            with self.lock:
                if not self.dirty and not self.failed:
                    return
                self.dirty, data = False, {"version": VERSION, "verified": dict(self.verified)}
            failed = lead_records.write_json(self.path, data)
            if failed and not self.failed:
                log.error(f"[CARRY] not written: {failed}")
            self.failed = failed
