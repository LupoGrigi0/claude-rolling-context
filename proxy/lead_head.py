"""What stands at the head of a curated prefix in place of the instruction files it left out.

A head is CHOSEN in the background run of a curation (choose()) and stays until the next one, so message 0
changes only when a curation does. A request only looks it up. It is chosen anew on two occasions: a prefix
no head is known for (another session with the same history, the carry just switched on), and what check() finds
after a response: a rewind behind the record that was the newest then, or a file that is on the wire no more.

WHERE THE TEXT COMES FROM, only for files the turns that left the wire name (lead_context.names):
  1. Claude Code's records of this session, for an agent its own transcript's: the files in force on the conversation's
     branch, cut out of Claude Code's own finished blocks. Unedited files give the very blocks that were on the wire.
  2. Without any record (a session older than those): the mind's own files as they are on disk now, exactly
     <config dir>/CLAUDE.md, <config dir>/rules/*.md, $HOME/CLAUDE.md of Ferry's own environment and the memory/MEMORY.md
     beside the transcript; links resolved, this user's, not writable for everyone. As Claude Code renders them (render()).
  3. Else a line that names the file (lead_context.NOTICE): one whose text is not whole in its finished block, or a project's
     file (of the folder the transcript names) in a session without a record. And an alarm.

STORED (carry-heads.json): for each head the uuid of the record that was the newest when it was chosen. With it the same choice
is made again after a restart. Never text.
"""
import json
import os
import re
import stat
import threading
import time
from collections import namedtuple

import upstream_errors
from lead_context import NOTICE, log, names, sha, shown
from lead_records import CLOSE, Transcripts, finished

VERSION = 1
WAIT = 1.0                    # seconds a request waits for a head that is not known yet
KEPT, SEEN_FOR = 256, 3600.0  # heads; seconds a session that is not seen any more holds its alarm
MAX_FILE = 1 << 20            # bytes
MAX_LINES, MAX_UNITS = 200, 25000                        # of a MEMORY.md: Claude Code's own limits, UTF-16 units
OPENING = ("<system-reminder>\nCodebase and user instructions are shown below. Be sure to adhere to these instructions. IMPORTANT: "
           "These instructions OVERRIDE any default behavior and you MUST follow them exactly as written.")
LABELS = {"User": "user's private global instructions for all projects", "Project": "project instructions, checked into the codebase",
          "AutoMem": "user's auto-memory, persists across conversations"}
SHORT = "\n\n> WARNING: only the first part of this file was loaded."
LOST = {None: "the requests carry no session id Ferry can use",
        "not found": "this session's transcript is not under Ferry's config dir (another CLAUDE_CONFIG_DIR, or --no-session-persistence)"}

# `files`: [(path, uuid of its record or "disk")]; `missing`: the paths in the NOTICE; `why`: the reasons for an alarm; `newest`:
# uuid of the newest record then, or "".
Head = namedtuple("Head", "blocks files missing why newest")


# A fence, which is left alone; or comments at the start of a line, and what is empty behind them.
_COMMENT = re.compile(r"^(?P<fence> {0,3}(```+|~~~+).*?(?:^ {0,3}\2[^\n]*$|\Z))|^<!--(?!-?>).*?-->(?:[ \t]*<!--.*?-->)*(?:[ \t]*(?:\n[ \t]*)*(?:\n|\Z))?", re.M | re.S)


def render(text, memory=False):
    """A file as Claude Code puts it into a request: no BOM, no front matter, no HTML comment that is a block of its own; a
    MEMORY.md cut at its limits. MEASURED on 37 shapes, 2 are other: a comment that is indented stays, one in a <div> goes."""
    text = re.sub(r"^\ufeff", "", text).replace("\r\n", "\n")
    text = re.sub(r"\A---[ \t]*\n(?:.*?\n)??---[ \t]*(?:\n|\Z)", "", text, flags=re.S)
    text = re.sub(r"\A[\s\ufeff]+|[\s\ufeff]+\Z", "", _COMMENT.sub(lambda m: m["fence"] or "", text))      # (as JavaScript's trim())
    if memory:
        units = lambda t: len(t.encode("utf-16-le", "surrogatepass")) // 2
        whole, text = text, "\n".join(text.split("\n")[:MAX_LINES])
        if units(text) > MAX_UNITS:
            text = text.encode("utf-16-le", "surrogatepass")[:2 * MAX_UNITS].decode("utf-16-le", "ignore")
            text = text[:text.rfind("\n")] if "\n" in text else text
        text += SHORT if text != whole else ""
    return text


class Heads:
    def __init__(self, data_dir, config_dir):
        self.config_dir = os.path.expanduser(config_dir)
        home = os.environ.get("USERPROFILE" if os.name == "nt" else "HOME") or ""
        self.homes = [h for h in dict.fromkeys([home, os.path.realpath(home)]) if os.path.dirname(h) != h] if os.path.isabs(home) else []
        self.transcripts = Transcripts(config_dir)
        self.path, self.failed, self.broken = os.path.join(data_dir, "carry-heads.json"), "", {}
        self.lock, self.writing = threading.Lock(), threading.Lock()
        self.where = {}                                  # session -> {path of a file it has: was it on the wire of the last request}
        self.heads, self.stored, self.seen = {}, {}, {}   # key -> Head; key -> its `newest`; session -> [when, its head's key, lost()]
        try:
            with open(self.path, encoding="utf-8") as f:
                st = json.load(f)
            self.stored = {k: str(v) for k, v in st["heads"].items()} if st["version"] == VERSION else {}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass                                         # nothing is lost with it: the heads are chosen again

    # ---- the mind's own files, without a record --------------------------------------------------
    def _places(self, t):
        """-> [(path, kind)]: the only files whose text may come from the disk; folder and file as Claude Code may spell them."""
        out = [(os.path.join(h, "CLAUDE.md"), "Project") for h in self.homes]
        for c in dict.fromkeys([self.config_dir, os.path.realpath(self.config_dir)]):
            out.append((os.path.join(c, "CLAUDE.md"), "User"))
            rules = os.path.join(c, "rules")
            if os.path.realpath(rules) == os.path.join(os.path.realpath(c), "rules") and os.path.isdir(rules):
                out += [(os.path.join(rules, n), "User") for n in sorted(os.listdir(rules)) if n.endswith(".md")]
        return out + [(os.path.join(os.path.dirname(f), "memory", "MEMORY.md"), "AutoMem") for f in (t.files if t else ())]

    @staticmethod
    def _own_text(path, kind):
        """The text of one of these files, or None: not there, a link to elsewhere, somebody else's, writable for everyone."""
        try:
            if os.path.realpath(path) != os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path)):
                return None
            with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)), "rb") as f:
                st = os.fstat(f.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE or os.name != "nt" and (
                        st.st_uid != os.getuid() or st.st_mode & stat.S_IWOTH):
                    return None
                return render(f.read().decode("utf-8", "replace"), kind == "AutoMem") or None
        except OSError:
            return None

    # ---- choosing --------------------------------------------------------------------------------
    def _decide(self, sid, agent, evicted, at, also):
        """-> the Head for turns that left the wire. `at`: the uuid of the record that is to be the newest; None: today's. `also`:
        paths to carry though these turns do not name them."""
        (now, base, newest), t = self.transcripts.current(sid, agent, at)
        asked = lambda path: path in also or any(names(m, path) for m in evicted)
        blocks, files, missing, why = [], [], [], []
        if now is not None:
            wanted = {p: r for p, r in now.items() if asked(p)}
            later = sorted({r.uuid: r for r in wanted.values() if r is not base}.values(), key=lambda r: (r.file, r.offset))
            for r in [base, *later]:
                mine = [p for p in wanted if wanted[p] is r]
                for n, (text, found) in enumerate(finished(r) if mine or later else []):
                    keep = [f for f in found if f[0] in mine]
                    if keep or r is base and later and not n and found:      # (a re-read says "the instructions preamble above still applies")
                        blocks.append(text[:found[0][1]] + "".join(text[a:b] for _p, a, b in keep) + text[text.rfind(CLOSE):])
                    files += [(f[0], r.uuid) for f in keep]
            blocks = blocks if files else []
            missing = [p for p in wanted if p not in dict(files)]
            why += [f"{shown(p)}: its text is not whole in Claude Code's own record" for p in missing]
        elif not agent or t is not None and t.files:
            places = [(p, kind, self._own_text(p, kind)) for p, kind in self._places(t) if asked(p)]
            files = [(p, "disk") for p, _kind, text in places if text]
            if files:
                blocks.append(OPENING + "".join(f"\n\nContents of {p} ({LABELS[kind]}):\n\n{text}" for p, kind, text in places if text) + CLOSE)
            folder, project = t.cwd if t else "", []
            while folder and os.path.dirname(folder) != folder:
                project += [os.path.join(folder, n) for n in ("CLAUDE.md", os.path.join(".claude", "CLAUDE.md"), "CLAUDE.local.md")]
                folder = os.path.dirname(folder)
            missing = [p for p in dict.fromkeys([*(x[0] for x in places), *project]) if p not in dict(files) and asked(p) and os.path.isfile(p)]
            state = t.state if t else None
            if state != "ok":
                why.append(f"instruction files cannot be carried: {LOST.get(state, f'this session has {state}')}")
            elif missing:
                why.append(f"{len(missing)} instruction file(s) left the wire and are not carried: this session's transcript has no record of them")
        if t is not None and t.odd:
            why.append("Claude Code writes its record of instruction files in a form Ferry does not know")
        if missing:
            blocks.append("\n".join(NOTICE.format(shown(p)) for p in missing))
        return Head(blocks, files, missing, why, newest.uuid if newest else "")

    def choose(self, sid, agent, first, messages, end, again=True, also=()):
        """Choose the head for the prefix that begins with message `first` and replaces messages[:end]. Not `again`: a request asks,
        for one that is not known, or was before a restart. -> the Head."""
        key = self._key(sid, agent, first, end)
        with self.lock:
            if not again and key in self.heads:
                return self.heads[key]
            head = self.heads[key] = self._decide(sid, agent, messages[:end], None if again else self.stored.get(key), also)
            self.stored[key] = head.newest
            for kept in (self.heads, self.stored):
                while len(kept) > KEPT:
                    kept.pop(next(iter(kept)))
        said = [f"{shown(p)} from {'the disk' if of == 'disk' else 'record ' + of}" for p, of in head.files]
        log.info(f"[CARRY] session {sid[:8]}{' agent ' + agent[:8] if agent else ''}: {'; '.join(said) or 'nothing to carry'}")
        for x in head.why:
            log.warning(f"[CARRY] {x}")
        self._save()
        return head

    @staticmethod
    def _key(sid, agent, first, end):
        return f"{sid}:{agent}:{sha(str(first.get('content')))}:{end}"

    # ---- for a request -------------------------------------------------------------------------------
    def head(self, sid, agent, first, messages, end):
        """The Head of this prefix; None when it is not known within WAIT (then it is at the next request)."""
        key = self._key(sid, agent, first, end)
        head = self.heads.get(key)
        if head is None:
            t = threading.Thread(target=self.do, args=(self.choose, sid, agent, first, messages, end, False), daemon=True)
            t.start()
            t.join(WAIT)
            head = self.heads.get(key)
        if head is not None and not agent:
            self.seen[sid] = [time.monotonic(), key, self.seen.pop(sid, [0, "", []])[2]]
        return head

    def check(self, sid, first, messages, end, wire):
        """After a response, for a main session; `first` None: no prefix was injected. Reads the transcript, so that /health is true, and
        with a prefix looks after the head: is the record that was the newest for it still on the conversation's branch, and is
        every file the session has on the `wire`? A record that came since for a session without one ends its alarm: the resume that
        wrote it has sent the files again."""
        t = self.transcripts.of(sid)
        if t is None:
            return
        with t.lock:
            t.read()
            now, on, lines = t.current()[0], {r.uuid for r in t.branch()}, set(t.at)
        # (without a record: the one file Claude Code always sends, however it spells the config dir)
        own = [p for p, kind in self._places(t) if kind == "User" and p.endswith("CLAUDE.md") and self._own_text(p, kind)]
        spelled = {p: [p] for p in now} if now is not None else {own[0]: own} if own else {}
        key = self._key(sid, "", first or {}, end)
        head = self.heads.get(key)
        rest = wire[1:] if head else wire                # (the index may quote anything)
        found = {p: any(names(m, q) for m in rest for q in ps) for p, ps in spelled.items()}
        if head is None and sid in self.where and not any(found.values()):
            return                                       # one of Claude Code's short requests within a turn
        self.where[sid] = found
        while len(self.where) > KEPT:
            self.where.pop(next(iter(self.where)))
        if head is None:
            return
        have = {*head.missing, *dict(head.files)}
        lost = [p for p, there in found.items() if not there and not have & set(spelled[p])]
        hidden = [p for p in lost if any(names(m, p) for m in messages)]
        if head.newest in lines and head.newest not in on or hidden:
            log.info("[CARRY] " + ("a page with instruction files is off the wire" if hidden else "a rewind went behind the newest record of the head") + ": chosen again")
            self.choose(sid, "", first, messages, end, also=hidden)
        elif head.why and not head.newest and on:
            self.heads[key] = head._replace(why=[])
        if sid in self.seen:
            self.seen[sid][2] = [f"{shown(p)}: this session has it, and it is neither on the wire nor carried" for p in lost if p not in hidden]

    def do(self, what, *args):
        """THE way in from the proxy, for each method. A failure costs the carry, and is an alarm, never the request or the curation."""
        try:
            result = what(*args)
            self.broken.pop(what.__name__, None)
            return result
        except Exception as e:
            self.broken[what.__name__] = f"the carry failed: {type(e).__name__} in {what.__name__}"
            log.error(f"[CARRY] {what.__name__}: {upstream_errors.trace(e)}")
            return None

    # ---- for a curation, /health and the alarm ----------------------------------------------------------
    def plan(self, sid, agent, to_curate, placed):
        """What a curation plan must know, or None: `inside`, chars per index of `to_curate` that stay on the wire whichever side of
        the cut they fall, and `extra`, chars on the wire now that are not in it."""
        (now, _base, _newest), t = self.transcripts.current(sid, agent)
        sizes = {p: r.sizes[p] for p, r in now.items()} if now is not None else {
            p: len(self._own_text(p, k) or "") for p, k in self._places(t)}
        inside = {}
        for path, size in sizes.items():
            k = max((i for i, m in enumerate(to_curate) if names(m, path)), default=None)
            if k is not None and size:
                inside[k] = inside.get(k, 0) + size + len(path) + 80
        return {"inside": inside, "extra": placed} if inside or placed else None

    def why(self):
        """The reasons for an alarm of all sessions seen in the last hour."""
        now = time.monotonic()
        for sid in [s for s, x in list(self.seen.items()) if now - x[0] > SEEN_FOR] + list(self.seen)[:-64]:
            self.seen.pop(sid, None)
        lost = {f"session {sid[:8]}: {w}" for sid, (_t, key, more) in list(self.seen.items()) for w in [*getattr(self.heads.get(key), "why", ()), *more]}
        return [*self.broken.values(), *sorted(lost)]

    def about(self, sid, head):
        """For /health: paths, sizes, where from. Never text."""
        t = self.transcripts.of(sid)
        head, found = head or Head([], [], [], [], ""), self.where.get(sid, {})
        return {"paths": [{"path": shown(p), "from": of} for p, of in head.files], "not_carried": [shown(p) for p in head.missing],
                "chars": sum(map(len, head.blocks)), "unwritten": self.failed, "session": sid[:8],
                "transcript": t.about() if t else {"state": "no session id Ferry can use"},
                "on_the_wire": {shown(p): there or p in dict(head.files) for p, there in found.items()}}

    def _save(self):
        """Owner-only, whole or not at all."""
        with self.writing:
            tmp = f"{self.path}.tmp.{os.getpid()}"
            try:
                with self.lock:
                    data = json.dumps({"version": VERSION, "heads": self.stored})
                with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                    f.write(data)
                os.replace(tmp, self.path)
                self.failed = ""
            except OSError as e:
                self.failed = f"{os.path.basename(self.path)}: {type(e).__name__}"
                log.error(f"[CARRY] not written: {self.failed}")
