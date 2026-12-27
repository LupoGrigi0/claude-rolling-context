"""What stands at the head of a curated prefix in place of the instruction files it left out.

A head is CHOSEN in the background run of a curation (choose()) and stays until the next one, so message 0
changes only when a curation does. A request only looks it up. It is chosen anew on two occasions: a prefix
no head is known for (another session with the same history, the carry just switched on), and what check() finds
after a response: a rewind behind the record that was the newest then, or a file that is on the wire no more.

WHERE THE TEXT COMES FROM, only for files the turns that left the wire name (lead_context.names): from Claude Code's records of
this session, for an agent its own transcript's, and from nothing else: the files in force on the conversation's branch, cut out of
Claude Code's own finished blocks. Unedited files give the very blocks that were on the wire. A file whose text is not whole there, or a
session of which there is no record, gets a line instead (lead_context.NOTICE, UNKNOWN), and an alarm.

STORED (carry-heads.json): for each head the uuid of the record that was the newest when it was chosen, the paths check() added, and
how it is put together: Claude Code's own first and last lines, and of each file's piece the path, length and SHA-256. Never a file's
text; and a checksum of all of it: an entry that is damaged is none. After a restart the pieces are cut out of the client's own history, which still holds the turns left out, and proven by their hash: no
file is read and nobody waits (_again()). Where one is not there, the same choice is made again from the transcript.

NOTHING WAITS FOR A DISK FOR LONG, AND NOTHING IS LOST IN SILENCE. A request that goes out without its head, for whatever reason,
carries a line that says so (LATE), and there is an alarm at once. It ends with a request that began later and has its files.
"""
import glob
import json
import os
import threading
import time
from collections import namedtuple

from lead_context import AGAIN, CLOSE, LATE, NOTICE, UNKNOWN, _texts, found, log, names, proof, same, sha, shown, shows_files
from lead_records import Transcripts, finished

VERSION = 4
WAIT, WAIT_KNOWN = 1.0, 5.0   # seconds a request waits for a head that is not known yet; for one it had before a restart
LOOK_AGAIN = 1.5              # seconds between two looks at what seems amiss
STUCK, THREADS = 10.0, 64     # seconds after which a thread that is still at it is said; at most so many at once
KEPT, SEEN_FOR = 256, 3600.0  # heads; seconds a session that is not seen any more holds its alarm
LOST = {None: "the requests carry no session id Ferry can use",
        "not found": "this session's transcript is not under Ferry's config dir (another CLAUDE_CONFIG_DIR, or --no-session-persistence)"}

WITHOUT = "a request went out without the instruction files: a slow disk, or a fault, which is named here too then"

# `files`: [(path, uuid of its record)]; `missing`: the paths in the NOTICE; `why`: the reasons for an alarm; `newest`:
# uuid of the newest record then, "" if there is none; None: it is no head, but the line of a request without one. `parts`: how the first
# blocks are put together, [(first line, [(path, its piece)], end)].
Head = namedtuple("Head", "blocks files missing why newest parts", defaults=((),))


class Heads:
    def __init__(self, data_dir, config_dir, do=lambda what, *args: what(*args)):
        self.do = do                                     # how a thread of ours calls (server.py's _carry_do: a fault is an alarm)
        config_dir = os.path.expanduser(config_dir)
        home = os.environ.get("USERPROFILE" if os.name == "nt" else "HOME") or ""
        homes = [h for h in dict.fromkeys([home, os.path.realpath(home)]) if os.path.dirname(h) != h] if os.path.isabs(home) else []
        self.dirs = list(dict.fromkeys([config_dir, os.path.realpath(config_dir)]))      # (as Claude Code may spell it)
        self.own = [os.path.join(d, "CLAUDE.md") for d in dict.fromkeys([*homes, *self.dirs])]
        self.transcripts = Transcripts(config_dir)
        self.path, self.failed = os.path.join(data_dir, "carry-heads.json"), ""
        self.lock, self.writing, self.starting, self.news = threading.Lock(), threading.Lock(), threading.Lock(), threading.Condition()
        self.turns, self.pending = {}, {}                # (session, agent) -> the lock of its choices; key -> the thread that chooses
        self.jobs, self.late = {}, {}                    # (session, agent) -> what is to be looked after; -> (when a request went out without its head, WITHOUT)
        self.where = {}                                  # session -> {path of a file it has: was it on the wire of the last request}
        self.heads, self.stored, self.seen = {}, {}, {}   # key -> Head; key -> what carry-heads.json holds of it; (session, agent) -> [when, reasons]
        self.looks, self.running = {}, {}                # (session, agent) -> (id of its newest wire, amiss since or None); thread -> (since, whose)
        try:
            with open(self.path, encoding="utf-8") as f:
                st = json.load(f)
            if st["version"] == VERSION:
                self.stored = {k: v for k, v in st["heads"].items() if isinstance(v, dict) and v.get("sum") == self._sum(k, v)}
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            pass                                         # nothing is lost with it: the heads are chosen again

    @staticmethod
    def _sum(key, entry):
        return proof(json.dumps([key, {k: v for k, v in entry.items() if k != "sum"}], sort_keys=True))[1]

    # ---- threads -------------------------------------------------------------------------------------
    def aside(self, budget, who, what, *args, key=None):
        """THE way anything of the carry that reads a file is run: in a thread, waited for at most budget[0] seconds, which what follows
        has less of then; it goes on by itself. One thread per `key`: who comes later waits for the same. -> its result, or None."""
        t0, box = time.monotonic(), []
        with self.starting:                              # (looked up or started, in one step: two requests may come at the same moment)
            t = self.pending.get(key) or self._start_aside(t0, box, who, what, args, key)
        t.join(max(0.0, min(budget[0], 0.2) if self.stuck(who) else budget[0]))
        budget[0] -= time.monotonic() - t0
        return box[0] if box else None

    def _start_aside(self, t0, box, who, what, args, key):
        if len(self.running) >= THREADS:
            raise RuntimeError("too many threads of the carry are waiting")

        def run():
            try:
                box.append(self.do(what, *args))
            finally:
                self.running.pop(t, None)
                self.pending.pop(key, None)
        t = threading.Thread(target=run, daemon=True)
        self.running[t] = t0, who
        if key:
            self.pending[key] = t                        # (before it runs: it takes itself out again)
        try:
            t.start()
        except BaseException:
            self.running.pop(t, None)
            self.pending.pop(key, None)
            raise
        return t

    def stuck(self, who=None):
        return any(time.monotonic() - since > STUCK and who in (None, whose) for since, whose in list(self.running.values()))

    def after(self, who, job):
        """What is to be looked after beside a request: job(last look?) -> is something amiss? One thread per session or agent; a newer
        request's job takes the place of one that still waits, and of its second look."""
        with self.news:
            at_it = who in self.jobs
            self.jobs[who] = job
            self.news.notify_all()
        if not at_it:
            try:
                self.aside([0.0], who, self._look_after, who)
            except BaseException:
                self.jobs.pop(who, None)
                raise

    def _look_after(self, who):
        try:
            while True:
                with self.news:
                    job, self.jobs[who] = self.jobs.get(who), None
                    if job is None:
                        self.jobs.pop(who, None)
                        return
                self.running[threading.current_thread()] = time.monotonic(), who
                if self.do(job, False):
                    with self.news:
                        newer = self.news.wait_for(lambda: self.jobs.get(who) is not None, LOOK_AGAIN)
                    if not newer:
                        self.do(job, True)
        except BaseException:
            self.jobs.pop(who, None)
            raise

    # ---- choosing --------------------------------------------------------------------------------
    def _decide(self, sid, agent, evicted, at, also):
        """-> the Head for turns that left the wire. `at`: the uuid of the record that is to be the newest; None: today's. `also`:
        paths to carry though these turns do not name them."""
        now, way, t = self.transcripts.current(sid, agent, at)
        asked = lambda path: path in also or any(names(m, path) for m in evicted)
        parts, files, missing, why = [], [], [], []
        if way:
            wanted = {p: r for p, r in now.items() if asked(p)}
            used = [r for r in way if r is way[0] or any(x is r for x in wanted.values())]
            for r in used:
                mine = [p for p in wanted if wanted[p] is r]
                for n, (text, found) in enumerate(finished(r) if mine or len(used) > 1 else []):
                    keep = [f for f in found if f[0] in mine]
                    # (the opening line, alone too: a re-read says that "the instructions preamble above still applies")
                    if CLOSE in text and (keep or r is way[0] and len(used) > 1 and not n):
                        end = text.rfind(CLOSE)
                        parts.append((text[:end].partition("\n\n")[0], [(p, text[a:b]) for p, a, b in keep], text[end:]))
                    files += [(f[0], r.uuid) for f in keep]
            parts = parts if files else []
            missing = [p for p in wanted if p not in dict(files)]
            why += [f"{shown(p)}: its text is not whole in Claude Code's own record" for p in missing]
        elif agent and not (t and t.files and not t.fork):
            missing = [p for p in self.transcripts.current(sid)[0] if asked(p)]
            why += [f"{len(missing)} instruction file(s) left its wire and are not carried: its transcript, or the place it was forked at, is not to be found"] if missing else []
        elif not agent and shows_files(evicted, folded=not (t and t.files)):      # (a transcript without a record: Claude Code folded nothing)
            state = t.state if t else None
            why.append("instruction files left the wire and are not carried: this session's transcript has no record of them. Resume the session" if t and t.files
                       else f"instruction files cannot be carried: {LOST.get(state, f'this session has {state}')}")
            known, folder = [*self.own, *(f for d in self.dirs for f in sorted(glob.glob(os.path.join(glob.escape(d), "rules", "*.md"))))], t.cwd if t else ""
            known += [os.path.join(os.path.dirname(f), "memory", "MEMORY.md") for f in (t.files if t else ())]
            while folder and os.path.dirname(folder) != folder:
                known += [os.path.join(folder, n) for n in ("CLAUDE.md", os.path.join(".claude", "CLAUDE.md"), "CLAUDE.local.md")]
                folder = os.path.dirname(folder)
            missing = [p for p in dict.fromkeys(known) if asked(p) and os.path.isfile(p)]
            parts.append((UNKNOWN, [], ""))
        if t is not None and t.odd:
            why.append("Claude Code writes its record of instruction files in a form Ferry does not know")
        return self._head(parts, files, missing, why, way[-1].uuid if way else "")

    @staticmethod
    def _head(parts, files, missing, why, newest):
        lines = ["\n".join(NOTICE.format(shown(p)) for p in missing)] if missing else []
        return Head([o + "".join(t for _p, t in ps) + c for o, ps, c in parts] + lines, files, missing, why, newest, parts)

    def _again(self, key, messages):
        """The head of before a restart, put together again from the client's own history, or None."""
        st = self.stored[key]
        parts = [(o, [(p, found(messages, p, size, digest)) for p, size, digest in pieces], c) for o, pieces, c in st["parts"]]
        if any(t is None for _o, ps, _c in parts for _p, t in ps):
            return None
        head = self._head(parts, [tuple(f) for f in st["files"]], st["missing"], st["why"], st["newest"])
        log.info(f"[CARRY] session {key[:8]}: the head of before the restart, {len(head.files)} file(s), each proven by its hash")
        return self.heads.setdefault(key, head)

    def choose(self, sid, agent, first, messages, end, again=True, also=()):
        """Choose the head for the prefix that begins with message `first` and replaces messages[:end]. Not `again`: a request asks,
        for one that is not known, or was before a restart. -> the Head."""
        key, who = self._key(sid, agent, first, end), (sid, agent)
        with self.lock:
            turn = self.turns[who] = self.turns.pop(who, None) or threading.Lock()
            while len(self.turns) > KEPT:
                self.turns.pop(next(iter(self.turns)))
        with turn:                                       # (this session's: another one's disk is not waited for)
            if not again and key in self.heads:
                return self.heads[key]
            was = {} if again else self.stored.get(key) or {}
            also = [*(was.get("also") or also)]
            head = self._decide(sid, agent, messages[:end], was.get("newest"), also)
            entry = {"newest": head.newest, "also": also, "files": head.files, "missing": head.missing, "why": head.why,
                     "parts": [[o, [[p, *proof(t)] for p, t in ps], c] for o, ps, c in head.parts]}
            entry["sum"] = self._sum(key, entry)
            with self.lock:
                self.heads[key], self.stored[key] = head, entry
                for kept in (self.heads, self.stored):
                    while len(kept) > KEPT:
                        kept.pop(next(iter(kept)))
        said = [f"{shown(p)} from record {of}" for p, of in head.files]
        log.info(f"[CARRY] session {sid[:8]}{' agent ' + agent[:8] if agent else ''}: {'; '.join(said) or 'nothing to carry'}")
        for x in head.why:
            log.warning(f"[CARRY] {x}")
        self._save()
        return head

    @staticmethod
    def _key(sid, agent, first, end):
        return f"{sid}:{agent}:{sha(str(first.get('content')))}:{end}"

    # ---- for a request -------------------------------------------------------------------------------
    def head(self, sid, agent, first, messages, end, budget=None):
        """The Head of this prefix. One that is not known and does not come within the time (`budget`, if this request has less) is `late`:
        a Head that is a line about it. None: not known, and no file is missed."""
        began, key, who = time.monotonic(), self._key(sid, agent, first, end), (sid, agent)
        head = self.heads.get(key) or key in self.stored and self._again(key, messages) or None
        self.seen[who] = [time.monotonic(), self.seen.pop(who, [0, []])[1]]
        if head is None:
            waits = [WAIT_KNOWN if key in self.stored else WAIT] if budget is None else budget
            self.choose_aside(waits, sid, agent, first, messages, end, False)
            head = self.heads.get(key)
        if head is None and shows_files(messages[:end], folded=True):             # (nothing is known: better a word too many)
            return self.without(who, [p for p in self.own if any(names(m, p) for m in messages[:end])], time.monotonic() - began)
        self.back(who, began)
        return head

    def without(self, who, missing=(), waited=0.0):
        """-> what a request says that goes out without its head. The alarm: why()."""
        log.warning(f"[CARRY] session {who[0][:8]}{' agent ' + who[1][:8] if who[1] else ''}: {WITHOUT} ({waited:.1f} s)")
        self.late[who] = time.monotonic(), WITHOUT
        self.seen[who] = [time.monotonic(), self.seen.pop(who, [0, []])[1]]
        return Head(["\n".join([LATE, *(NOTICE.format(shown(p)) for p in missing)])], [], list(missing), [WITHOUT], None)

    def back(self, who, began):
        """A request that began then has its files. (One that began before another went out without says nothing about that one.)"""
        if self.late.get(who, (began,))[0] < began:
            self.late.pop(who, None)

    def choose_aside(self, budget, sid, agent, first, messages, end, again=True):
        return self.aside(budget, (sid, agent), self.choose, sid, agent, first, messages, end, again, key=self._key(sid, agent, first, end))

    def known(self, sid, agent, first, end):
        """What this prefix has at its head by now, or None."""
        return self.heads.get(self._key(sid, agent, first, end)) if first else None

    def check(self, sid, agent, first, messages, end, wire, last=True):
        """After a request; `first` None: no prefix was injected. Reads the transcript, so that /health is true, and with a prefix
        looks after the head: is the record that was the newest for it still on the conversation's branch, and is the TEXT of every
        file the session has on the `wire`? (That a message names a file says nothing of it.) The reasons for an alarm are told here only.
        They end when the files themselves are back on the wire.
        Claude Code writes its record a moment AFTER the request. So the first look (not `last`) that finds something amiss does nothing:
        -> True, look again a little later. A look that a newer request of the session has overtaken says nothing."""
        now, way, t = self.transcripts.current(sid, agent)
        want, cut = {}, set()                            # path -> what must be there: the file, or Claude Code's block if it cut the file
        for r in {r.uuid: r for r in now.values()}.values():
            for text, found in finished(r):
                want.update({p: same(text[a:b]) for p, a, b in found if now.get(p) is r})
                pieces = {p: same(text) for p in now if now[p] is r and p not in want and f"Contents of {p} (" in text}
                want.update(pieces)
                cut |= set(pieces)
        known = {p for r in [*way, *(t.records.values() if t else ())] for p in r.sizes}
        ends = tuple(same(x) for x in [CLOSE, "Instructions no longer present: ", *(f"{again}Contents of {p} (" for p in known for again in ("", AGAIN))])

        def holds(texts, w):
            """Is `w` in one of them, whole: does another file, or the end, follow? (An older copy may go on: its last lines were deleted.)"""
            for x in texts:
                at = x.find(w)
                while at >= 0:
                    if w.endswith(ends[0]) or at + len(w) == len(x) or x.startswith(ends, at + len(w)):
                        return True
                    at = x.find(w, at + 1)
            return False
        texts = lambda ms: [same(x) for m in ms for x in _texts(m) if "Contents of " in x]
        sent, who, key = texts(wire), (sid, agent), self._key(sid, agent, first, end) if first else ""
        there = {p: p in want and holds(sent, want[p]) for p in now}
        head = self.heads.get(key)
        if head is None and (agent or sid in self.where and not any(there.values())):
            return False                                 # one of Claude Code's short requests within a turn
        lost = [p for p, x in there.items() if not x and not (head and head.why and p in head.missing) and who not in self.late]
        abandoned = False
        if head and t:
            with t.lock:
                abandoned = head.newest in t.lines and head.newest not in {r.uuid for r in t.branch()}
        amiss, (newest, since) = bool(lost or abandoned or head and head.why or not way and not agent and shows_files(messages)), self.looks.pop(who, (None, None))
        if last and newest not in (None, id(wire)):
            self.looks[who] = newest, since
            return False
        self.looks[who] = id(wire), (since or time.monotonic()) if amiss else None
        for kept in (self.looks, self.where):
            while len(kept) > KEPT:
                kept.pop(next(iter(kept)))
        if amiss and not last and time.monotonic() - self.looks[who][1] < STUCK:      # (else it stands: a busy session gets its word too)
            return True
        if not agent:
            self.where[sid] = there
        reasons = []
        if head:
            raw = texts(messages) if lost else []
            hidden = [p for p in lost if dict(head.files).get(p) != now[p].uuid and p in want and p not in cut and holds(raw, want[p])]
            if abandoned or hidden:
                log.info("[CARRY] " + ("a rewind went behind the newest record of the head" if abandoned else "a page with instruction files is off the wire") + ": chosen again")
                head = self.choose(sid, agent, first, messages, end, also=hidden)
                lost = [p for p in lost if dict(head.files).get(p) != now[p].uuid]
            elif head.why and there and all(there.values()) and not t.odd and not cut & set(head.missing):
                head = self.heads[key] = head._replace(why=[])
            reasons = [*head.why, *(f"{shown(p)}: this session has it, and it is neither on the wire nor carried" for p in lost)]
        if who in self.seen and (head or not amiss):
            self.seen[who][1] = reasons
        return amiss and not last

    # ---- for a curation, /health and the alarm ----------------------------------------------------------
    def plan(self, sid, agent, to_curate, placed):
        """What a curation plan must know, or None: `inside`, chars per index of `to_curate` that stay on the wire whichever side of
        the cut they fall, and `extra`, chars on the wire now that are not in it."""
        sizes = {p: r.sizes[p] for p, r in self.transcripts.current(sid, agent)[0].items()}
        inside = {}
        for path, size in sizes.items():
            k = max((i for i, m in enumerate(to_curate) if names(m, path)), default=None)
            if k is not None and size:
                inside[k] = inside.get(k, 0) + size + len(path) + 80
        return {"inside": inside, "extra": placed} if inside or placed else None

    def why(self):
        """-> (the reasons for an alarm of the sessions seen in the last hour, those of their agents)."""
        now, out = time.monotonic(), ([], [])
        if self.stuck():
            out[0].append(f"the carry has been waiting for over {STUCK:.0f} s for a file to be read: does the disk answer? Files may be missing meanwhile")
        for agents in (False, True):
            of = [(k, x) for k, x in list(self.seen.items()) if bool(k[1]) == agents]
            for k, (when, reasons) in of:
                if now - when > SEEN_FOR or k in [k for k, _x in of[:-64]]:
                    self.seen.pop(k, None)
                else:
                    out[agents].extend(f"session {k[0][:8]}{' agent ' + k[1][:8] if agents else ''}: {w}" for w in [
                        *reasons, *[self.late[k][1] for k in [k] if k in self.late]])
        return sorted(set(out[0])), sorted(set(out[1]))

    def about(self, sid, head):
        """For /health: paths, sizes, where from. Never text."""
        t = self.transcripts.of(sid)
        head, found = head or Head([], [], [], [], ""), self.where.get(sid, {})
        return {"paths": [{"path": shown(p), "from": of} for p, of in head.files], "not_carried": [shown(p) for p in head.missing if head.why],
                "chars": sum(map(len, head.blocks)), "unwritten": self.failed, "session": sid[:8],
                "transcript": t.about() if t else {"state": "no session id Ferry can use"},
                "on_the_wire": {shown(p): there for p, there in found.items()}}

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
