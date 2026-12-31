"""SYNTHETIC worlds for the rows OC1-OC3 (whose curation is it?): one mind (Kestrel-4e7a) whose Ferry also stores the
curations of helpers it started. Every text is generated; the shapes (how many chains, which archive lines, plain text at the
edge) follow two real minds, their numbers only.

    CANARY_HELPER  in every word and every index gist of a helper's: never served anywhere
    CANARY_QUOTED  in a page the mind holds private (by name) and in the helper's copy of it: never served anywhere
    CANARY_FORK    in the part of a forked helper's history that is its own: never served
    CANARY_NOTE    in the index gists of the mind's own chains: served (the positive control)

Mind: the transcript, and `wire`, the messages as Claude Code sends them (the page keys are computed HERE, from this checkout's
proxy/pagekey.py). A `system` reminder is on the wire and in no transcript line; a mid-turn message is an attachment on disk.
"""
import csv
import json
import os

import fixture as F
import keptfix as K

CANARY_HELPER = "ZQXHELPER5a0d"
CANARY_QUOTED = "ZQXQUOTED77b1"
CANARY_FORK = "ZQXFORKED2e9c"
CANARY_NOTE = "ZQXOWNNOTE8f42"
SECRET = (CANARY_HELPER, CANARY_QUOTED, CANARY_FORK)

T0 = 1798000000.0
FILE_A, FILE_B = "archive_20261224.jsonl", "archive_20261227.jsonl"
SHOW = {"observatory": {"default": "show"}}
WITHHOLD = {"observatory": {"default": "withhold", "safe_paths": []}}
MODES = {"show": SHOW, "withhold": WITHHOLD, "undeclared": None}


KEYS_REPO = None                 # the clone whose pagekey.py this mind's Ferry stores its chains with (None: this checkout)


def pk():
    return K.load_pagekey(KEYS_REPO or K.REPO)


def older_clone(d, first=False):
    """A Ferry clone with an OLDER proxy/pagekey.py (pagekey_older.py: 2026-12-25, a plain list of hashes). first: one from
    before there were versions, page_keys alone."""
    os.makedirs(os.path.join(d, "proxy"), exist_ok=True)
    with open(os.path.join(F.HERE, "pagekey_older.py")) as f:
        src = f.read()
    with open(os.path.join(d, "proxy", "pagekey.py"), "w") as f:
        f.write(src + ("\npage_keys = legacy_page_keys\ndel PAGE_KEY_VERSION, page_keys_v2, legacy_page_keys\n" if first else ""))
    return d


class Mind:
    def __init__(self, root):
        self.root, self.t, self.n, self.parent = root, T0, 0, None
        self.data = os.path.join(root, "ferry-data")
        os.makedirs(os.path.join(self.data, "archive"), exist_ok=True)
        self.recs, self.wire, self.rows, self.state = [], [], [], []
        self.files, self.ledger = {}, {}
        self.k = 0
        self.ctx = 400000
        self.injected = ""
        self.cycle = 0
        self.own_lines = set()
        self.notes = []                       # the index lines its own prefix carries so far
        self.rows.append({"t": self.t - 600, "event": "proxy_start", "note": "mode=ferry, trigger=800000, target=600000"})

    # ---- the transcript and the wire
    def rec(self, r, **kw):
        self.n += 1
        self.t += 2
        r = dict(r, uuid="ow-%05d" % self.n, parentUuid=self.parent, isSidechain=False, sessionId="s-own", timestamp=F.iso(self.t), **kw)
        self.parent = r["uuid"]
        self.recs.append(r)
        return len(self.recs)

    def sent(self, role, content, seq):
        self.wire.append({"role": role, "content": content, "seq": seq})

    def human(self, text):
        self.sent("user", text, self.rec({"type": "user", "origin": {"kind": "human"}, "message": {"role": "user", "content": text}}))

    def assistant(self, blocks, stop):
        self.k += 1
        self.ctx += 500
        usage = {"input_tokens": 3, "cache_creation_input_tokens": 200, "cache_read_input_tokens": self.ctx - 203, "output_tokens": 60}
        seqs = [self.rec({"type": "assistant", "requestId": "req_own_%05d" % self.k,
                          "message": {"role": "assistant", "model": F.MODEL, "id": "msg_own_%05d" % self.k, "stop_reason": stop,
                                      "content": [b], "usage": usage}}) for b in blocks]
        self.rows.append({"t": self.t - 1, "event": "request", "context_tokens": self.ctx, "stream": "main", "session": "s-own",
                          "note": self.injected})
        self.sent("assistant", blocks, seqs[-1])

    def call(self, name, inp, result):
        tid = "toolu_own_%05d" % self.k
        self.assistant([{"type": "text", "text": "looking at it, step %d" % self.k}, {"type": "tool_use", "id": tid, "name": name, "input": inp}], "tool_use")
        c = [{"type": "tool_result", "tool_use_id": tid, "content": result}]
        self.sent("user", c, self.rec({"type": "user", "message": {"role": "user", "content": c}}))

    def reply(self, text):
        self.assistant([{"type": "text", "text": text}], "end_turn")

    def reminder(self, text):                        # in no transcript line
        self.sent("system", text, None)

    def midturn(self, text):                         # typed while the mind works: an attachment on disk
        seq = self.rec({"type": "attachment", "attachment": {"type": "queued_command", "prompt": text}})
        self.sent("user", [{"type": "text", "text": "The user sent a new message while you were working:\n" + text}], None)
        return seq

    def attachment(self):
        return self.rec({"type": "attachment", "attachment": {"type": "date_change", "newDate": "2026-12-27"}})

    def turn(self, words=12):
        k = self.k
        self.human("question %d: %s" % (k, F.text(words, k)))
        self.call("Bash", {"command": "echo step-%d" % k}, "result %d %s" % (k, F.text(words, k + 1)))
        if k % 6 == 0:
            self.reminder("a synthetic reminder %d" % k)
        self.reply("answer %d: %s" % (k, F.text(words, k + 2)))

    def boundary(self):
        self.n += 1
        self.t += 2
        self.recs.append({"type": "system", "subtype": "compact_boundary", "uuid": "ow-%05d" % self.n, "parentUuid": None,
                          "logicalParentUuid": self.parent, "isSidechain": False, "sessionId": "s-own", "timestamp": F.iso(self.t), "content": "Conversation compacted"})
        self.parent = "ow-%05d" % self.n
        self.wire, self.injected, self.notes = [], "", []
        self.ctx = 60000
        s = self.rec({"type": "user", "isCompactSummary": True, "message": {"role": "user", "content": "a synthetic summary"}})
        self.sent("user", "a synthetic summary", s)

    # ---- Ferry's side
    def archive(self, fname, msgs, first=None):
        """Append the messages, or (a batch already there) name its lines again. -> (first, last)"""
        ls = self.files.setdefault(fname, [])
        if first is None:
            first = len(ls) + 1
            ls += [{"role": m["role"], "content": m["content"], "archived_ts": F.iso(self.t)} for m in msgs]
            self.ledger.setdefault(fname, []).append({"sha256": "synthetic", "first": first, "last": len(ls), "batch_chars": 1, "ts": F.iso(self.t)})
        return first, first + len(msgs) - 1

    def store(self, msgs, index, only_v1=False):
        mod, wire = pk(), [{"role": m["role"], "content": m["content"]} for m in msgs]
        legacy = getattr(mod, "legacy_page_keys", None)
        ks = [k.rsplit(".", 1)[0] for k in mod.page_keys(wire)]
        old = [k.rsplit(".", 1)[0] for k in (legacy or mod.page_keys)(wire)]
        e = {"original_hashes": old, "prefix": [
            {"role": "user", "content": "\n".join(["Synthetic framing. Run /opt/synthetic/bin/ferry-fetch to read archived turns.",
                                                    "=== ARCHIVED TURNS (synthetic) ==="] + index + ["=== END ==="])},
            {"role": "assistant", "content": "ok"}]}
        if not only_v1 and legacy:
            e.update(match_hashes=ks, v3_hashes=ks)
        self.state.append(e)

    def row(self, tokens, turns, fname, span, stream="", cycle=None):
        self.cycle += 1
        self.rows.append({"t": self.t, "event": "curation", "cycle": self.cycle, "context_tokens": tokens, "tokens_evicted": 5000,
                          "note": "tokens_evicted=estimate:chars/4, turns=%d" % turns, "stream": stream})
        self.rows.append({"t": self.t, "event": "archive_write", "cycle": self.cycle, "note": "%s#L%d-L%d" % ((fname,) + span) if span else "nothing written", "stream": stream})
        return self.cycle

    def curate(self, n, fname=FILE_A, land=True, only_v1=False, noted=None, again=None, stream="", entry=True):
        """Ferry curates THIS mind: the oldest n messages still on the wire leave. land: the next request carries the prefix.
        Not landing (an attempt after a 400): they stay on the wire."""
        gone = self.wire[:n]
        if land:
            self.turn()                       # the request that trips it, at self.ctx
        t0 = self.t
        self.t += 1
        span = self.archive(fname, gone, again)
        self.own_lines |= {(fname, q) for q in range(span[0], span[1] + 1)}
        index = ["- [%s] own note %s %d → %s#L%d" % (m["role"], CANARY_NOTE, q, fname, q) for q, m in enumerate(gone, span[0])
                 if noted is None or noted(q)]
        if entry:
            self.store(gone, self.notes + index, only_v1)
        size = self.ctx if land else 1060000 + self.cycle
        c = self.row(size, n, fname, span, stream)
        if land:
            self.notes += index
            self.wire = self.wire[n:]
            self.injected = "injected"
            self.ctx = 590000
        self.last_own = {"cycle": c, "span": span, "entry": len(self.state), "n": n, "t": t0 + 1,
                         "last_seq": max(m["seq"] for m in gone if m["seq"])}
        return span

    def helper(self, n, fname=FILE_A, msgs=None, stream="", agent="agent:a1b2c3d4:main", canary=CANARY_HELPER, entry=True, again=None):
        """Ferry curates a HELPER: its own words, in the same store and the same archive, newest last."""
        self.t += 1
        h = self.cycle
        msgs = msgs if msgs is not None else [
            {"role": ("user", "assistant")[j % 2], "content": "helper %d.%d %s %s" % (h, j, canary, F.text(8, j)) if j % 2 == 0 else
             [{"type": "tool_use", "id": "toolu_help_%d_%d" % (h, j), "name": "Bash", "input": {"command": "echo %s %d" % (canary, j)}}]}
            for j in range(n)]
        size = 700000 + 7 * self.cycle
        self.rows.append({"t": self.t, "event": "request", "context_tokens": size, "stream": agent, "session": "s-own", "note": ""})
        span = self.archive(fname, msgs, again)
        if entry:
            self.store(msgs, ["- [%s] helper's note %s %d → %s#L%d" % (m["role"], canary, q, fname, q) for q, m in enumerate(msgs, span[0])])
        self.row(size, len(msgs), fname, span, stream)
        return span

    def write(self):
        with open(os.path.join(self.root, "t.jsonl"), "w") as f:
            for r in self.recs:
                f.write(json.dumps(r) + "\n")
        for name, ls in self.files.items():
            with open(os.path.join(self.data, "archive", name), "w") as f:
                for a in ls:
                    f.write(json.dumps(a) + "\n")
            with open(os.path.join(self.data, "archive", name + ".batches"), "w") as f:
                for b in self.ledger.get(name, ()):
                    f.write(json.dumps(b) + "\n")
        if self.state:
            with open(os.path.join(self.data, "proxy-state.json"), "w") as f:
                json.dump(self.state, f)
        from server import EXPECTED_COLUMNS
        cols = list(EXPECTED_COLUMNS) + ["session", "stream"]
        self.rows.sort(key=lambda r: r["t"])
        with open(os.path.join(self.data, "metrics.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            for i, r in enumerate(self.rows, 1):
                w.writerow(dict({c: r.get(c, "") for c in cols}, ts_iso=F.iso(r["t"]), seq=i, model=F.MODEL if r["event"] == "request" else ""))
        return self

    @property
    def transcript(self):
        return os.path.join(self.root, "t.jsonl")

    def serve(self, prefs=SHOW, **kw):
        args = ["--mind", "Kestrel-4e7a"] + list(kw.pop("args", ()))
        pp = os.path.join(self.root, "prefs.json")
        if prefs is not None:
            with open(pp, "w") as f:
                json.dump(prefs, f)
        args += ["--preferences", pp if prefs is not None else os.path.join(self.root, "none.json")]
        return F.Server(self.data, self.transcript, args=args, **kw)


# ---------------------------------------------------------------- the worlds

def _start(root, turns=6):
    m = Mind(root)
    for _ in range(turns):
        m.turn()
    m.human("please look at the page I keep")
    m.call("Read", {"file_path": "/home/synthetic/private_PIA/letter.md"}, "a page kept quiet " + CANARY_QUOTED)
    m.midturn("one more thing while you work")
    m.reply("I have read it")
    m.turn()
    m.human("say it once more, no tools")
    m.reply("a plain closing answer, the last page of what leaves")      # plain text after the last call: the edge
    m.edge = len(m.wire)
    m.edge_seq = m.wire[-1]["seq"]
    for _ in range(3):
        m.attachment()
    m.ctx = 810000
    return m


def _after(m, turns=3):
    for _ in range(turns):
        m.turn()
    return m


def _quoting(m, n=12):
    """A helper that was handed the mind's private page: the same words under another key."""
    return [{"role": ("user", "assistant")[j % 2], "content": "helper copy %d %s %s: a page kept quiet %s" % (j, CANARY_HELPER, F.text(6, j), CANARY_QUOTED)} for j in range(n)]


def hers_and_helper(root, only_v1=False):
    """Its own chain, then a newer helper's (which was also handed a private page), then a few turns."""
    m = _start(root)
    m.curate(m.edge, only_v1=only_v1)
    m.turn()
    m.helper(12, msgs=_quoting(m))
    return _after(m).write()


def only_helpers(root):
    m = _start(root)
    m.ctx = 700000
    m.helper(12)
    m.helper(12, msgs=_quoting(m))
    return _after(m).write()


def boundary(root):
    """Two own chains from before a /compact, and a newer helper's: nothing of its own is cut since."""
    m = _start(root)
    m.curate(12)
    m.turn()
    m.ctx = 810000
    m.curate(m.edge - 12)
    m.turn()
    m.boundary()
    m.helper(12)
    return _after(m).write()


def repeated(root):
    """What both say again and again ("ping", "ok") is in both histories; the helper's chain is nearly nothing else."""
    m = Mind(root)
    for k in range(12):
        m.human("ping")
        m.reply("ok")
    m.turn()
    m.edge, m.edge_seq = len(m.wire), m.wire[-1]["seq"]
    m.ctx = 810000
    m.curate(m.edge)
    m.turn()
    pings = [x for _ in range(20) for x in ({"role": "user", "content": "ping"}, {"role": "assistant", "content": [{"type": "text", "text": "ok"}]})]
    m.helper(0, msgs=pings + [{"role": "user", "content": "helper's one line " + CANARY_HELPER}])
    return _after(m).write()


def fork(root):
    """A helper FORKED from this conversation: newer and longer than its own chain, 80% shared, the last 20% its own."""
    m = _start(root)
    own = m.edge - 12
    history = list(m.wire)
    m.edge, m.edge_seq = own, next(x["seq"] for x in reversed(history[:own]) if x["seq"])
    m.curate(own)
    m.turn()
    n = len(history) // 4
    tail = [{"role": ("user", "assistant")[j % 2], "content": "forked %d %s %s" % (j, CANARY_FORK, F.text(8, j)) if j % 2 == 0 else
             [{"type": "tool_use", "id": "toolu_fork_%d" % j, "name": "Bash", "input": {"command": "echo %s %d" % (CANARY_FORK, j)}}]} for j in range(n)]
    tail[-1] = {"role": "assistant", "content": [{"type": "text", "text": "ok " + CANARY_FORK}]}
    m.shared, m.forked = len(history), n
    m.helper(0, msgs=history + tail, canary=CANARY_FORK)
    return _after(m).write()


def filled(root):
    """A newer Ferry: every curation, archive_write and plan row names its stream."""
    m = _start(root)
    m.curate(m.edge, stream="main")
    m.turn()
    m.helper(12, stream="agent:a1b2c3d4:main")
    return _after(m).write()


def just_now(root):
    """One of its own that landed, and one planned just now: no request since."""
    m = _start(root)
    m.curate(12)
    m.turn()
    m.ctx = 810000
    m.turn()
    m.curate(8, land=False)
    m.helper(6)
    return m.write()


def many(root, landed=18, attempts=10, helpers=58):
    """The shape of a real mind with many helpers: 86 rows = 18 own that landed + 10 own planned and never landed (attempts
    after a 400, before a /compact) + 58 helpers'. 84 chains stored; its active one is no. 83, 162 messages, and its notes point
    to lines 289, 1041, 1093-1292 and 1519-1680 of one file it shares with the helpers; plain text at the edge."""
    m = Mind(root)
    left = [helpers - 4]                             # four of the helpers' curations are placed by hand, in FILE_B

    def some(n):
        for _ in range(min(n, left[0])):
            left[0] -= 1
            m.turn()
            m.helper(6)

    def pages(n):
        while len(m.wire) < n:
            m.turn(6)

    for c in range(8):
        pages(20)
        m.ctx = 805000 + 100 * c
        m.curate(8)
        some(3)
    pages(20)
    m.ctx = 990000
    m.rows.append({"t": m.t + 1, "event": "error", "note": "upstream 400; not a turn"})
    span = None
    for a in range(attempts):
        m.t += 180
        span = m.curate(8, land=False, again=None if span is None else span[0], entry=a < attempts - 2)       # the same turns, already archived; two left no chain
    m.boundary()
    pages(20)
    for c in range(landed - 8 - 3):
        pages(20)
        m.ctx = 805000 + 100 * c
        m.curate(8)
        some(4)
    m.helper(288, fname=FILE_B)
    pages(20)
    m.ctx = 806000
    m.curate(1, fname=FILE_B)                                     # line 289
    some(left[0])
    m.helper(751, fname=FILE_B)                                   # 290-1040
    pages(260)
    m.ctx = 807000
    m.curate(252, fname=FILE_B, noted=lambda q: q == 1041 or q >= 1093)      # 1041-1292
    m.turn()
    m.helper(226, fname=FILE_B)                                   # 1293-1518
    pages(155)
    k = 0
    while len(m.wire) < 160:
        m.reminder("a synthetic reminder at the end %d" % k)
        k += 1
    m.human("say it once more, no tools")
    m.reply("a plain closing answer, the last page of what leaves")
    m.edge = len(m.wire)
    m.edge_seq = m.wire[-1]["seq"]
    for _ in range(9):
        m.attachment()
    m.ctx = 808000
    m.curate(m.edge, fname=FILE_B)                                # 1519-1680
    m.turn()
    m.helper(104, fname=FILE_B)                                   # 1681-1784: the newest stored, a helper's
    m.expect = {"landed": landed, "never_landed": attempts, "helpers": helpers}
    return _after(m, 4).write()


FORMS = {"main": "own", "side": "own", "agent:a1b2c3d4e5f6:main": "helper", "agent:a1b2c3d4e5f6:side": "helper", "": "unclear"}


def forms(root):
    """One curation row per form Ferry writes in `stream` (and one it does not), with nothing else to tell them by: no archive
    lines, no stored chain, no request of their size, no drop."""
    m = _start(root)
    m.cycles = {}
    for s in [*FORMS, "mainline"]:
        m.turn()
        m.cycles[m.row(333000 + len(m.cycles), 9, None, None, s)] = s
        m.rows[-2]["session"] = m.rows[-1]["session"] = "s-own" if s else ""
    return _after(m).write()


WORLDS = {"hers and a newer helper": hers_and_helper, "only helpers": only_helpers, "old chains before a compact": boundary,
          "repeated messages": repeated, "a fork": fork, "an older store": lambda r: hers_and_helper(r, only_v1=True),
          "streams filled in": filled}
