#!/usr/bin/env python3
"""Private pins (docs/PRIVATE-PINS.md; Lupo, 2026-12-25): a page that is private AND pinned.

  STORY  a real proxy: a page made private and pinned (both orders), a curation, a model change, a history another
         model rewrote, a restart, a rollback to the Ferry before this change, and forward again. The page's words
         (a beacon) are on the mind's own wire, verbatim, and otherwise ONLY in archive records marked private: in no
         other file the proxy writes (data dir, debug.log, proxy.log, home) and in no output of the CLI or /health.
         Its key is in no receipt, metrics row or log, and no readout names its position.
         Controls: curation ignoring the privacy decision; the debug log before it stopped printing text; the
         re-insertion row naming the group; the tree before private pins (no pin on the wire).
  AGENT  the same history sent by a subagent: Ferry does not put the page on its wire; a forked session gets it.
         Control (planted): without the rule the subagent gets it.
  F13    a full-history request refused (400) before any curation, and one refused with the pin riding on it: the retry is
         the curated prefix without the pin; the next request carries it again. Control: F13 without the decision.
  RECUR  another group, its tool_use already in a stored ack, is made private: the forced re-curation, with a private
         pin beside it. The pin is on every wire, the words in no prefix. Control: curation ignoring the decision.
  OTHERS another session's own history and prefix never carry the pin (its pages are taken from the request itself, so there
         is nothing to plant); a session whose history holds the same page has it private and pinned too.
         (Summarize mode, where no pin rides: tests/test_private_summarizer.py.)
  OPS    in process: rm private keeps the pin, unpin keeps the mark; a full budget refuses and drops nothing; an op
         held in tags.json holds no typed words; a private pinned kind page is never a `discard`; another
         provider is said once; a start removes the temp files a killed proxy left (proxy/tmpfiles.py, all three stores); refusals and old receipts are printed without key or position; tags off, the mark
         still holds. Controls from history (the tree before) or planted.

Synthetic text only. Private temp root. Hark, 2026-12-25.
"""
import importlib.util
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
from _tags_s3 import Checker, find_run  # noqa: E402
from pagekey import hash_messages, page_keys  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-private-pins-"))
PROCS = []
BEACON = "BEACON" + secrets.token_hex(8)
A, B = "claude-opus-5-5", "claude-opus-5-6"


def plain(n, tag, chars=560):
    out = []
    for i in range(n):
        out.append({"role": "user", "content": f"{tag}{i} " + "lorem ipsum " * (chars // 12)})
        out.append({"role": "assistant", "content": [{"type": "text", "text": f"ok {tag}{i}"}]})
    return out


def reply(text, think=None):
    return {"role": "assistant", "content": ([{"type": "thinking", "thinking": "", "signature": think}] if think else [])
            + [{"type": "text", "text": text}]}


PRIV = [{"role": "user", "content": f"{BEACON} what I told no one PRIVSEL " + "q" * 240}, reply(f"{BEACON} kept", "SIG-1")]
HIST = plain(2, "a") + PRIV + plain(18, "b") + [{"role": "user", "content": "event"}]
ORD = "5-6"                                               # PRIV's position in HIST


def strip(msgs):
    """The history as Claude Code sends it to the other model of the pair: no thinking."""
    return [dict(m, content=[b for b in m["content"] if b.get("type") != "thinking"]) if isinstance(m["content"], list) else m
            for m in msgs]


def more(h, tag):
    return h + [reply(f"r {tag}"), {"role": "user", "content": f"next {tag}"}]


FLAG = {"over": False}
TRIG, TARG = 10000, 6000
rec = tp.Recorder(tokens_for_body=lambda ms: max(TRIG + 500, len(json.dumps(ms)) // 4) if FLAG["over"] else 1000)
BLOCK = {"enabled": True, "kill_switch": str(root / "no-switch"), "capacity_margin_tokens": 1000}
ENV = {"ROLLING_CONTEXT_MIN_INTERVAL": "0", "ROLLING_CONTEXT_MAX_CYCLES": "50", "FERRY_INDEX_DETAIL_LINES": "5000"}


class Run:
    """One mind: its proxy (which may be replaced), every request it makes, every CLI output it sees."""

    def __init__(self, name, tree=REPO):
        self.name, self.dirs, self.said, self.data = name, [], [], None
        self.up(tree)

    def up(self, tree):
        self.tree = Path(tree)
        d = f"{self.name}-{len(self.dirs)}"
        self.dirs.append(root / d)
        self.px = tp.start_proxy(root, d, BLOCK, rec.port, PROCS, tree=tree, trigger=TRIG, target=TARG, extra_env=ENV,
                                 data=self.data)
        self.data = self.px.data

    def move_to(self, tree):
        self.px.stop()
        self.up(tree)

    def send(self, msgs, model=A, session="sess-pp", agent=None):
        pl = {"model": model, "max_tokens": 64, "stream": True, "messages": msgs}
        tp.send(self.px.port, pl, session=session, extra_headers={"x-claude-code-agent-id": agent} if agent else None)
        return rec.last["messages"]

    def curate(self, msgs, **kw):
        def n():
            return len([r for r in tp.rows_of(self.data) if r["event"] == "archive_write"])
        was = n()
        FLAG["over"] = True
        try:
            self.send(msgs, **kw)
            return tp.wait_until(lambda: n() > was, timeout=60)
        finally:
            FLAG["over"] = False

    def cli(self, *args):
        r = subprocess.run([sys.executable, str(self.tree / "proxy" / "ferry_tag.py"), "--data", str(self.data), *args],
                           capture_output=True, text=True, timeout=60)
        self.said.append((args, r.stdout + r.stderr))
        return r.returncode, r.stdout + r.stderr

    def op(self, *args, then=HIST):
        """Queue it, send a request, ask for its status. -> (exit code of status, the receipt)."""
        rc, out = self.cli(*args)
        oid = out.split()[1].rstrip(":") if rc == 0 and out.startswith("queued ") else "none"
        self.send(then)
        rc, out = self.cli("status", oid)
        try:
            return rc, json.loads(next(x for x in out.splitlines() if x.startswith("{")))
        except (ValueError, StopIteration):
            return rc, {"raw": out}

    def look(self):
        """Everything a mind or a watcher can print."""
        for a_ in (("ls",), ("quota",), ("health",), ("sets",), ("receipts", "200")):
            self.cli(*a_)
        body = urllib.request.urlopen(f"http://127.0.0.1:{self.px.port}/health", timeout=10).read().decode()
        self.said.append((("GET /health",), body))
        return json.loads(body)["tags"]

    def side(self):
        return json.loads((self.data / "tags.json").read_text(encoding="utf-8"))


def places(run, needle):
    """Every file under the proxy's directories that holds `needle`, but for the CONTENT of a private archive record."""
    out = []
    for d in {run.data, *run.dirs}:
        for p in d.rglob("*"):
            if not p.is_file() or needle.encode() not in p.read_bytes():
                continue
            if p.parent.name == "archive" and p.name.startswith("archive_") and p.suffix == ".jsonl":
                recs = [json.loads(x) for x in p.read_text(encoding="utf-8").split("\n") if needle in x]
                if all(r.get("private") in (True, "unknown") and needle not in json.dumps({k: v for k, v in r.items() if k != "content"})
                       for r in recs):
                    continue
            out.append(str(p.relative_to(root)))
    return sorted(set(out))


def summary(wire):
    c = wire[0].get("content") if wire else ""
    return c if isinstance(c, str) and "→ archive_" in c else ""


def story(name, tree=REPO, pin_first=False, old=None):
    """-> what every claim of STORY is read from."""
    r, o = Run(name, tree), {}
    r.send(HIST)
    ops = [("add", "private", "--ord", ORD), ("pin", "--ord", ORD)]
    o["ops"] = [r.op(*x) for x in (reversed(ops) if pin_first else ops)]
    quiet_from = 2 * len(ops) if pin_first else 0         # what was printed while the page was still public
    o["health"] = r.look()
    o["curated"] = r.curate(HIST)
    h = more(HIST, "1")
    w = r.send(h)
    o["summary"], o["rides"] = summary(w), [find_run(w, PRIV) is not None]
    r.look()
    w = r.send(strip(h), model=B)                         # the other model of the pair: thinking stripped
    o["rides"].append(find_run(w, strip(PRIV)) is not None and bool(summary(w)))
    # a model that rewrites old pages: the private one is the first page that differs from the stored chain
    other = [dict(PRIV[0], content=[{"type": "text", "text": PRIV[0]["content"]}, {"type": "text", "text": "rewritten"}])
             if m is PRIV[0] else m for m in h]
    r.send(other, session="sess-other")
    r.move_to(tree)                                       # a restart
    h = more(h, "2")
    o["rides"].append(find_run(r.send(h), PRIV) is not None)
    h = h[:-1] + plain(18, "c") + [{"role": "user", "content": "event 2"}]
    o["curated"] = o["curated"] and r.curate(h)           # a second, rolling curation
    h = more(h, "3")
    w = r.send(h)
    o["rides"].append(find_run(w, PRIV) is not None)
    o["summary"] += summary(w)
    r.look()
    if old:                                               # a rollback, and forward again
        r.move_to(old)
        h = more(h, "4")
        o["old_rides"] = find_run(r.send(h), PRIV) is not None
        st = r.side()
        o["old_store"] = (len(st["pins"]), sum(bool(b.get("private")) for b in st["bindings"].values() if not b.get("alias_of")))
        r.move_to(tree)
        h = more(h, "5")
        o["rides"].append(find_run(r.send(h), PRIV) is not None)
    o["last"] = r.look()
    r.move_to(tree)                                       # stop() kills, perhaps in the middle of a write of tags.json: the
    r.px.stop()                                           # next start removes what that left, and writes nothing itself
    keys = [k.split(".")[0] for k in page_keys(HIST)[4:6]]
    o.update(run=r, files=places(r, BEACON), said=[a_ for a_, out in r.said if BEACON in out],
             key_files=sorted({Path(p).name for k in keys for p in places(r, k)}),
             key_said=[a_ for a_, out in r.said[quiet_from:] if any(k in out for k in keys) and a_ != ("ls",)],
             ord_said=[a_ for a_, out in r.said[quiet_from:] if f"ords:{ORD}" in out or f"ord {ORD[0]}" in out])
    return o


def load(tree):
    spec = importlib.util.spec_from_file_location(f"ft_{secrets.token_hex(3)}", str(Path(tree) / "proxy" / "ferry_tags.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def before(name, symbol, rel="proxy/ferry_tags.py"):
    tree, sha, _i = tp.history_tree(root, name, symbol, rel)
    check(f"control setup: the tree before `{symbol[:40]}`, from history ({sha[:10]})", tree is not None, sha)
    return tree


try:
    OLD = before("before-private-pins", "pinned_kept")
    print("STORY")
    for pin_first in (False, True):
        how = "pinned, then made private" if pin_first else "private, then pinned"
        o = story(f"story-{int(pin_first)}", pin_first=pin_first, old=OLD)
        check(f"{how}: both ops applied; the later receipt says what a provider sees, and to whom", [x[0] for x in o["ops"]] == [0, 0]
              and str(o["ops"][1][1].get("sent_to", "")).startswith("127.0.0.1: verbatim"), o["ops"])
        check(f"{how}: /health says pins 1, pins_private 1, private 2", (o["health"].get("pins"), o["health"].get("pins_private"),
              o["health"].get("private")) == (1, 1, 2), o["health"])
        check(f"{how}: verbatim on the wire after a curation, under the other model, after a restart, after a second curation and after "
              "a rollback and forward again", o["curated"] and o["rides"] == [True] * 5, (o["curated"], o["rides"]))
        check(f"{how}: the prefix holds `[private, N tokens] → ptr` for it and not one of its words",
              o["summary"].count("- [private, ") >= 2 and BEACON not in o["summary"])
        check(f"{how}: under the rolled-back Ferry it does not ride, and is neither un-pinned nor un-privated",
              not o["old_rides"] and o["old_store"] == (1, 2), (o["old_rides"], o["old_store"]))
        check(f"{how}: THE BEACON is in no file the proxy writes but private archive records, and in no output of the CLI or /health",
              not o["files"] and not o["said"], (o["files"], o["said"]))
        check(f"{how}: no output names its key (but `ls`) or its position", not o["key_said"] and not o["ord_said"],
              (o["key_said"], o["ord_said"]))
        if not pin_first:                                 # (rows and receipts of a page that was still public carry its key)
            check(f"{how}: its key is only in the two stores and the match table", set(o["key_files"]) <= {
                "tags.json", "tags.view.json", "proxy-state.json"}, o["key_files"])

    print("  controls")
    tree, prob = tp.plant_tree(root, "plant-ignored", {
        "proxy/curation.py": [("        if private:\n            _all, _idx", "        if False:  # PLANTED\n            _all, _idx")],
        "proxy/server.py": [("            _tagger.reconcile_curation(_batch, page_keys, _btoks, _decided, _land,\n"
                             "                                       ack_ids=_ack_tool_ids(prefix), raw=messages)\n",
                             "            _land(None)  # PLANTED\n")]})
    oc = story("ctl-ignored", tree)
    check("CONTROL (must FAIL the grep): curation ignoring the decision writes the beacon into the store of prefixes",
          not prob and any("proxy-state.json" in f for f in oc["files"]), (prob, oc["files"]))
    tree = before("before-quiet-log", "_debug_view: never its text", "proxy/server.py")
    oc = story("ctl-log", tree)
    check("CONTROL (must FAIL the grep): before, the debug log's mismatch line printed the private page's text",
          any(f.endswith("debug.log") for f in oc["files"]), oc["files"])
    check("CONTROL (must FAIL the ride): that tree refuses the pin, and after a curation the page is off the wire",
          oc["ops"][1][0] == 3 and not any(oc["rides"]), (oc["ops"][1], oc["rides"]))
    tree, prob = tp.plant_tree(root, "plant-row", {"proxy/ferry_tags.py": [(
        "group={'private' if private else gid} pages", "group={gid} pages")]})
    oc = story("ctl-row", tree)
    check("CONTROL (must FAIL the key claim): a re-insertion row that names the group puts the key into metrics.csv",
          not prob and "metrics.csv" in oc["key_files"], (prob, oc["key_files"]))

    print("AGENT")

    def agent_run(name, tree=REPO):
        r = Run(name, tree)
        r.send(HIST)
        r.op("add", "private", "--grep", "PRIVSEL")
        r.op("pin", "--grep", "PRIVSEL")
        r.curate(HIST)
        h = more(HIST, "1")
        r.send(h)
        wa = r.send(h[:-1] + [{"role": "user", "content": "do this for me"}], session="sess-pp", agent="agent-1")
        wf = r.send(h[:-1] + [{"role": "user", "content": "a forked session"}], session="sess-fork")
        w = r.send(more(h, "2"))
        r.px.stop()
        return {"agent": (bool(summary(wa)), BEACON in json.dumps(wa)), "fork": BEACON in json.dumps(wf), "mind": BEACON in json.dumps(w)}
    o = agent_run("agent")
    check("a subagent with the parent's whole history gets the prefix and not the private pin; a forked session, and the mind "
          "itself after that, get it", o == {"agent": (True, False), "fork": True, "mind": True}, o)
    tree, prob = tp.plant_tree(root, "plant-agent", {"proxy/ferry_tags.py": [(
        "        return private_keys if d.agent else frozenset()", "        return frozenset()  # PLANTED")]})
    oc = agent_run("ctl-agent", tree)
    check("CONTROL (must FAIL it): without the rule the subagent's wire carries it", not prob and oc["agent"] == (True, True), (prob, oc))

    IGNORED = {"proxy/curation.py": [("        if private:\n            _all, _idx", "        if False:  # PLANTED\n            _all, _idx")],
               "proxy/server.py": [("            _tagger.reconcile_curation(_batch, page_keys, _btoks, _decided, _land,\n"
                                    "                                       ack_ids=_ack_tool_ids(prefix), raw=messages)\n",
                                    "            _land(None)  # PLANTED\n")]}
    SIZE_400 = (400, json.dumps({"type": "error", "error": {"type": "invalid_request_error", "message":
                                 "prompt is too long: 250000 tokens > 200000 maximum"}}).encode())

    print("F13")

    def f13_run(name, tree=REPO):
        r, o = Run(name, tree), {}
        r.send(HIST)
        r.op("add", "private", "--grep", "PRIVSEL")
        r.op("pin", "--grep", "PRIVSEL")

        def refused(msgs):
            """-> per body the upstream got for one request: (has a curated prefix, has the page)."""
            n = len(rec.got)
            rec.statuses[:] = [SIZE_400]
            r.send(msgs)
            rec.statuses[:] = []
            return [(bool(summary(g["messages"])), BEACON in json.dumps(g["messages"])) for g in rec.got[n:]]
        o["first"] = refused(HIST)                        # nothing curated yet: F13 curates now
        o["ls"] = "pointer=archive_" in r.cli("ls")[1]
        h = more(HIST, "1")
        w = r.send(h)
        o["then"] = (bool(summary(w)), find_run(w, PRIV) is not None, BEACON in summary(w))
        h = more(h, "2")
        o["riding"] = refused(h)                          # refused with the pin on it: sent again without the overlay
        w = r.send(more(h, "3"))
        o["after"] = (bool(summary(w)), find_run(w, PRIV) is not None, BEACON in summary(w))
        r.look()
        r.px.stop()
        o["told"] = [x["pins"] for x in (json.loads(ln) for ln in (r.data / "tags.receipts.jsonl").read_text(encoding="utf-8").splitlines())
                     if x["op"] == "pin-off-wire"]
        o.update(files=places(r, BEACON), said=[a_ for a_, out in r.said if BEACON in out])
        return o
    o = f13_run("f13")
    check("each retry without the pin has a receipt, by size only, that says why; and `ls` has the pointer at once", len(o["told"]) == 2 and o["ls"]
          and all(len(x) == 1 and x[0].get("private") is True and "key" not in x[0] and x[0]["off"] == "wholly"
                  and "refused this request (400)" in x[0]["why"] for x in o["told"]), (o["told"], o["ls"]))
    tree = before("before-retry-told", "def note_retry(")
    oc = f13_run("ctl-f13-told", tree)
    check("CONTROL (must FAIL it): before, a reply was written without the pin and nobody said so", oc["first"] == o["first"] and not oc["told"], oc["told"])
    check("a 400 before any curation: the raw body with the page, then the curated one without it; the next request has the prefix "
          "and the pin", o["first"] == [(False, True), (True, False)] and o["then"] == (True, True, False), o)
    check("a 400 on a body with the pin riding: sent again as prefix and tail, without the pin; the next request has it again",
          o["riding"] == [(True, True), (True, False)] and o["after"] == (True, True, False), o)
    check("... its words are in no file but private archive records, and in no output", not o["files"] and not o["said"], (o["files"], o["said"]))
    tree, prob = tp.plant_tree(root, "plant-f13", {"proxy/server.py": [
        ("                    _f13_priv = _curation_private(messages, msg_hashes, messages)\n", "                    _f13_priv = None  # PLANTED\n"),
        *IGNORED["proxy/server.py"]]})
    oc = f13_run("ctl-f13", tree)
    check("CONTROL (must FAIL it): F13's curation without the privacy decision writes the words into the store of prefixes",
          not prob and any("proxy-state.json" in f for f in oc["files"]), (prob, oc["files"]))

    print("RECUR")
    RUNB = "RUNBEACON" + secrets.token_hex(6)

    def run_pages(lo, hi):
        out = []
        for i in range(lo, hi):
            tid = f"toolu_pp_{i:03d}"
            out.append({"role": "assistant", "content": [{"type": "tool_use", "id": tid, "name": "Bash", "input": {"command": f"step {i} {RUNB} RUNSEL"}}]})
            out.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": "o" * 300}]})
        return out

    def recur(name, tree=REPO):
        r, o = Run(name, tree), {}
        log = r.dirs[0] / "debug.log"

        def ready():
            return log.read_text(encoding="utf-8", errors="replace").count("Compression ready")

        def curate(msgs):
            n = ready()
            return r.curate(msgs) and tp.wait_until(lambda: ready() > n, timeout=30)
        H0 = plain(2, "a") + PRIV + plain(4, "rc") + [{"role": "user", "content": "start the long task"}] + run_pages(0, 20)
        r.send(H0)
        o["ops"] = [r.op("add", "private", "--grep", "PRIVSEL", then=H0)[0], r.op("pin", "--grep", "PRIVSEL", then=H0)[0]]
        o["curated"] = [curate(H0), curate(H0 + run_pages(20, 40))]
        h = H0 + run_pages(20, 40) + [reply("the task is done"), {"role": "user", "content": "next"}]
        w = r.send(h)
        ack = w[1].get("content")
        o["ack"] = isinstance(ack, list) and RUNB in json.dumps(ack)
        o["rides"] = [find_run(w, PRIV) is not None]
        n = ready()
        h = more(h, "1")
        rc, rcpt = r.op("add", "private", "--grep", "RUNSEL", then=h)
        o["op"], o["raw"] = (rc, str(rcpt.get("recurate"))[:13]), rec.last["messages"] == json.loads(json.dumps(h))
        o["rides"].append(find_run(rec.last["messages"], PRIV) is not None)
        o["landed"] = tp.wait_until(lambda: ready() > n, timeout=60)
        o["prefix"] = []
        for i in range(3):
            h = more(h, f"r{i}")
            w = r.send(h)
            o["rides"].append(find_run(w, PRIV) is not None)
            o["prefix"].append((bool(summary(w)), any(x in json.dumps(w[:2]) for x in (BEACON, RUNB))))
        r.look()
        r.px.stop()
        o.update(files=places(r, BEACON), said=[a_ for a_, out in r.said if BEACON in out],
                 run_files=[f for f in places(r, RUNB) if "/archive/" not in f])
        return o
    o = recur("recur")
    check("setup: a private pin; another group's tool_use, public so far, carried in a promoted ack", o["ops"] == [0, 0]
          and o["curated"] == [True, True] and o["ack"], o)
    check("that group made private: the raw history is sent until the forced re-curation lands, then a prefix with neither one's words",
          o["op"] == (0, "private from ") and o["raw"] and o["landed"] and o["prefix"] == [(True, False)] * 3, o)
    check("the private pin is on the wire before, meanwhile and after", o["rides"] == [True] * 5, o["rides"])
    check("... and its words in no file but private archive records, nor the other group's but in the archive",
          not o["files"] and not o["said"] and not o["run_files"], (o["files"], o["said"], o["run_files"]))
    tree, prob = tp.plant_tree(root, "plant-recur", IGNORED)
    oc = recur("ctl-recur", tree)
    check("CONTROL (must FAIL it): curation ignoring the decision writes them into the store of prefixes",
          not prob and any("proxy-state.json" in f for f in oc["files"]), (prob, oc["files"]))

    print("OTHERS")
    r = Run("others")
    r.send(HIST)
    r.op("add", "private", "--grep", "PRIVSEL")
    r.op("pin", "--grep", "PRIVSEL")
    got = [r.curate(HIST)]
    mine = more(HIST, "1")
    r.send(mine)
    HB = plain(20, "z") + [{"role": "user", "content": "event of b"}]
    HC = plain(3, "y") + PRIV + plain(18, "x") + [{"role": "user", "content": "event of c"}]
    wires = {}
    for who, hh in (("b", HB), ("c", HC)):
        r.send(hh, session=f"sess-{who}")
        got.append(r.curate(hh, session=f"sess-{who}"))
        wires[who] = r.send(more(hh, "1"), session=f"sess-{who}")
    w = r.send(more(mine, "2"))
    r.look()
    r.px.stop()
    check("another session with a history and a prefix of its own never gets the pin", got == [True] * 3 and summary(wires["b"])
          and BEACON not in json.dumps(wires["b"]), got)
    check("a session whose history holds the same page: private in its prefix, and pinned there too; the first session keeps it",
          summary(wires["c"]) and BEACON not in summary(wires["c"]) and find_run(wires["c"], PRIV) is not None
          and find_run(w, PRIV) is not None and BEACON not in summary(w), len(wires["c"]))
    check("... its words are in no file but private archive records, and in no output",
          not places(r, BEACON) and not [a_ for a_, out in r.said if BEACON in out], places(r, BEACON))

    print("OPS")
    NOW, BEFORE = load(REPO), load(OLD)
    seq = [0]

    def do(t, data, msgs, *ops, cut=0, session="sess-rules"):
        """One request with `ops` in the spool; `cut` > 0: a curated prefix stands for msgs[:cut]. -> (decision, wire)."""
        for x in ops:
            seq[0] += 1
            fd = os.open(data / "tags.ops.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            os.write(fd, (json.dumps(dict(x, op_id=f"op-pp-{seq[0]:03d}", via="cli")) + "\n").encode())
            os.close(fd)
        pl = fx.payload(msgs)
        d = t.classify(msgs, hash_messages(msgs), "/v1/messages?beta=true", {"x-claude-code-session-id": session}, pl)
        t.consume(d, pl)
        cur = ([fx.user("=== ARCHIVED TURNS ==="), fx.assistant("ok")] + msgs[cut:]) if cut else msgs
        w = t.resolve(d, cur, lambda x: x)
        t.mark_seen(d, 200)
        return d, (w if w is not None else cur)

    def receipts(data):
        return [json.loads(x) for x in (data / "tags.receipts.jsonl").read_text(encoding="utf-8").splitlines()]

    def make(name, cls, **kw):
        return fx.make(root, name, cls=cls, trigger=2000000, target=1500000, **kw)

    def sel(text):
        return {"selector": {"grep": text}}
    PIN, PRIVATE = dict(sel("PRIVSEL"), op="pin"), dict(sel("PRIVSEL"), op="add", tag="private")
    H = fx.slab(2) + PRIV + fx.slab(4, start=10) + [fx.user("go")]
    N = len(fx.slab(2))

    t, data, rows, alarms = make("ops-order", cls=NOW.Tags)
    do(t, data, H)
    do(t, data, H, PRIVATE, PIN)
    _d, w1 = do(t, data, H, cut=N + 2)
    do(t, data, H, dict(sel("PRIVSEL"), op="rm", tag="private"))
    _d, w2 = do(t, data, H, cut=N + 2)
    st = json.loads((data / "tags.json").read_text())
    check("`rm private` on a private pin: still pinned, still riding, no mark left", find_run(w1, PRIV) is not None
          and find_run(w2, PRIV) is not None and len(st["pins"]) == 1
          and not any(b.get("private") for b in st["bindings"].values()), st["bindings"])
    do(t, data, H, PRIVATE, dict(sel("PRIVSEL"), op="unpin"))
    d, w3 = do(t, data, H, cut=N + 2)
    dec = t.curation_private(H, hash_messages(H), H)
    check("`unpin` on a private pin: off the wire after a curation, still private", BEACON not in json.dumps(w3)
          and not t.state["pins"] and dec and dec["idx"] == [N, N + 1], dec)

    t, data, rows, alarms = make("ops-budget", cls=NOW.Tags, block=fx.block_for(root, pin_budget_tokens=200))
    BIG = [fx.user("BIGSEL " + "z" * 4000), fx.assistant("big")]
    HB = fx.slab(2) + PRIV + BIG + fx.slab(3, start=10) + [fx.user("go")]
    do(t, data, HB)
    do(t, data, HB, PRIVATE, PIN, dict(sel("BIGSEL"), op="add", tag="private"), dict(sel("BIGSEL"), op="pin"))
    _d, w = do(t, data, HB, cut=N + 4)
    r = receipts(data)[-1]
    key_text = page_keys(HB)[N + 2].split(".")[0]
    check("a full budget refuses a second private pin, with an alarm and no key, and drops nothing: the first rides on",
          r["outcome"] == "refused:budget" and find_run(w, PRIV) is not None and len(t.state["pins"]) == 1
          and any("budget" in a_[0] for a_ in alarms.raised) and key_text not in json.dumps([r, alarms.raised, rows.rows], default=str),
          (r, alarms.raised))

    def off_wire(mod, name, how, private=False):
        """A pin that a curated prefix takes off the wire, wholly or in part, three requests; then another prefix.
        -> (the receipts, what of the group is on the wire)."""
        g4 = [fx.user("GROUPSEL ask"), dict(role="assistant", content=[fx.tool_use("toolu_g4", "Read", file_path="/x")]),
              {"role": "user", "content": [fx.tool_result("toolu_g4", "GROUPSEL result")]}, fx.assistant("GROUPSEL done")]
        h = fx.slab(2) + g4 + fx.slab(3, start=10) + [fx.user("go")]
        t, data, _r, _a = make(name, cls=mod.Tags)
        do(t, data, h)
        do(t, data, h, dict(sel("GROUPSEL"), op="pin"), *([dict(sel("GROUPSEL"), op="add", tag="private")] if private else []))
        cut = N + 4
        if how == "straddle":                             # (a cut a repaired boundary can make: its tail stays)
            cut = N + 2
        elif how == "first page":
            h = h[:N] + [fx.user("GROUPSEL ask, reworded")] + h[N + 1:]
        elif how == "one page left":                      # only `next` proves it: a two-page group, its question reworded
            h = fx.slab(2) + PRIV + fx.slab(3, start=10) + [fx.user("go")]
            do(t, data, h)
            do(t, data, h, dict(PIN))
            h, cut = h[:N] + [fx.user("reworded")] + h[N + 1:], N + 2
        was = len(receipts(data))
        for k in range(3):
            _d, w = do(t, data, h + [x for i in range(k) for x in (fx.assistant(f"r{i}"), fx.user(f"n{i}"))], cut=cut)
        other = [fx.user("=== ANOTHER PREFIX ==="), fx.assistant("ok")]
        pl = fx.payload(h)
        d = t.classify(h, hash_messages(h), "/v1/messages?beta=true", {"x-claude-code-session-id": "sess-rules"}, pl)
        t.resolve(d, other + h[cut:], lambda x: x)
        rr = [x for x in receipts(data)[was:] if x["op"] == "pin-off-wire"]
        r_ = subprocess.run([sys.executable, str(REPO / "proxy" / "ferry_tag.py"), "--data", str(data), "receipts", "50"],
                            capture_output=True, text=True, timeout=60)
        return rr, page_keys(h), r_.stdout
    for how, off in (("straddle", "partly"), ("first page", "wholly"), ("one page left", "wholly")):
        rr, kk, _out = off_wire(NOW, f"off-{how.replace(' ', '-')}", how)
        check(f"a pin off the wire ({how}): one receipt per prefix (two), with its size, `{off}` and why", len(rr) == 2
              and all(x["pins"][0]["off"] == off and x["pins"][0]["est"] > 0 and x["pins"][0].get("key") for x in rr), rr)
    rr, kk, out = off_wire(NOW, "off-private", "straddle", private=True)
    check("... a private one by its size only: no key in the receipt or in what the CLI prints of it", len(rr) == 2
          and rr[0]["pins"][0].get("private") is True and "key" not in rr[0]["pins"][0]
          and not any(k.split(".")[0] in json.dumps(rr) for k in kk[N:N + 4]), rr)
    t, data, _r, _a = make("off-elsewhere", cls=NOW.Tags)
    SHORT = [fx.user("a question only this one asks"), fx.assistant("ok")]
    ha = fx.slab(2) + SHORT + fx.slab(3, start=10) + [fx.user("go")]
    do(t, data, ha)
    do(t, data, ha, dict(sel("only this one asks"), op="pin"))
    hb = fx.slab(2, start=30) + [fx.user("something else"), fx.assistant("ok")] + fx.slab(3, start=40) + [fx.user("go")]
    do(t, data, hb, cut=N + 2, session="sess-other")
    check("another conversation that only shares an `ok` with a pinned group gets no such receipt",
          not [x for x in receipts(data) if x["op"] == "pin-off-wire"], receipts(data)[-1:])
    tree = before("before-off-wire", "def _note_off_wire(")
    rr, _kk, _out = off_wire(load(tree), "off-old", "straddle")
    check("CONTROL (must FAIL it): before, a pin off the wire was a log line and nothing else", not rr, rr)

    def waits(mod, name):
        """The cut fell into a long run of tool calls, so no pin can stand behind the prefix; three requests; then the run ends.
        -> (the receipts, is the pin on the wire: in the run, after it)."""
        steps = [x for i in range(6) for x in (dict(role="assistant", content=[fx.tool_use(f"toolu_w{i}", "Bash", command="x")]),
                                               {"role": "user", "content": [fx.tool_result(f"toolu_w{i}", "out")]})]
        h = fx.slab(2) + PRIV + fx.slab(1, start=10) + [fx.user("work alone")] + steps
        t, data, _r, _a = make(name, cls=mod.Tags)
        do(t, data, H)
        do(t, data, H, PRIVATE, PIN)
        cut, on = len(h) - 9, []                          # h[cut] answers toolu_w1, which the ack carries
        prefix = [fx.user("=== ARCHIVED TURNS ==="), dict(role="assistant", content=[{"type": "text", "text": "ok"}, *h[cut - 1]["content"]])]
        for hh in (h, h, h, h + [fx.assistant("done"), fx.user("and now?")]):
            d = t.classify(hh, hash_messages(hh), "/v1/messages?beta=true", {"x-claude-code-session-id": "sess-rules"}, fx.payload(hh))
            cur = prefix + hh[cut:]
            w = t.resolve(d, cur, lambda x: x)
            on.append(find_run(w if w is not None else cur, PRIV) is not None)
        return [x for x in receipts(data) if x["op"] == "pin-off-wire"], on
    rr, on = waits(NOW, "off-waits")
    check("a pin that has no place in a run of tool calls: one receipt that says it waits; after the run it rides", on == [False] * 3 + [True]
          and len(rr) == 1 and "waits for a place" in rr[0]["pins"][0]["why"] and rr[0]["pins"][0].get("private") is True, (on, rr))
    tree = before("before-waits", "waits for a place")
    rr, on = waits(load(tree), "off-waits-old")
    check("CONTROL (must FAIL it): before, that was a log line", on == [False] * 3 + [True] and not rr, (on, rr))

    def after_unpin(tree, name):
        """What `status` says of a pin op, and of the `add private` on it, before and after `unpin`: is it still sent?"""
        t, data, _r, _a = make(name, cls=NOW.Tags, upstream="one.example")
        do(t, data, H)
        do(t, data, H, PIN)
        first_ = f"op-pp-{seq[0]:03d}"
        do(t, data, H, PRIVATE)
        second = f"op-pp-{seq[0]:03d}"
        do(t, data, H, PIN)                               # pinned already: its receipt says where it is sent all the same
        third = f"op-pp-{seq[0]:03d}"

        def ask():
            out = []
            for oid in (first_, second, third):
                r = subprocess.run([sys.executable, str(Path(tree) / "proxy" / "ferry_tag.py"), "--data", str(data), "status", oid],
                                   capture_output=True, text=True, timeout=60)
                out.append(str(json.loads(next(x for x in r.stdout.splitlines() if x.startswith("{"))).get("sent_to")).split(":")[0])
            return out
        was = ask()
        do(t, data, H, dict(sel("PRIVSEL"), op="unpin"))
        return was, ask()
    o = after_unpin(REPO, "ops-unpin")
    check("`status` of an op says where the pinned page is sent, and after `unpin` that it is not sent any more", o == (
        ["None", "one.example", "one.example"], ["None", "nobody any more", "nobody any more"]), o)
    tree = before("before-still-pinned", "def still_pinned(", "proxy/ferry_tag.py")
    oc = after_unpin(tree, "ops-unpin-old")
    check("CONTROL (must FAIL it): before, the old op said for ever that the page goes out on every request", oc[1][1:] == ["one.example"] * 2, oc)

    def held(mod, name):
        busy = [False]
        t, data, _r, _a = make(name, cls=mod.Tags, curation_busy=lambda: busy[0])
        do(t, data, H)
        do(t, data, H, PRIVATE)
        busy[0] = True
        do(t, data, H, dict(op="yeet", selector={"grep": BEACON}))
        stored = BEACON in (data / "tags.json").read_text(encoding="utf-8")
        waiting = len(t.state["held_ops"])
        busy[0] = False
        _d, w = do(t, data, H + [fx.assistant("k"), fx.user("on")])
        return stored, waiting, receipts(data)[-1]["outcome"], BEACON in json.dumps(w)
    o = held(NOW, "ops-held")
    check("a `yeet --grep <its words>` held for a curation: tags.json has the op and none of the words; then it is applied to the "
          "pages that were meant", o == (False, 1, "applied", False), o)
    oc = held(BEFORE, "ops-held-old")
    check("CONTROL (must FAIL it): before, the typed words sat in tags.json", oc[0] is True, oc)

    def kind(mod, name):
        t, data, _r, _a = make(name, cls=mod.Tags)
        k = fx.keepalive_group()
        h = fx.slab(2) + k + fx.slab(3, start=10) + fx.keepalive_group() + fx.slab(1, start=20) + [fx.user("go")]
        gid = page_keys(h)[N]
        do(t, data, h)
        t.state["bindings"].update({x: {"tags": ["private"], "private": True, "pointer": None, "tokens_est": 1, "pin_reason": None}
                                    for x in page_keys(h)[N:N + len(k)]})
        d, _w = do(t, data, h)
        arg = t.curation_pins(d, h, None, lambda ms: 0) or {}
        mine = [(arg.get("pointer_of") or {}).get(id(m)) for m in h[N:N + len(k)]]
        return [bool(isinstance(x, tuple) and x[0] == "discard") for x in mine], gid
    o, _g = kind(NOW, "ops-kind")
    check("a private page of a declared kind is handed to curation to be archived, never as a `discard`", not any(o), o)
    oc, _g = kind(BEFORE, "ops-kind-old")
    check("CONTROL (must FAIL it): before, it was a discard: no archive record, and a receipt with its key", all(oc), oc)

    def provider(host, name="ops-provider"):
        t, data, rows, alarms = make(name, cls=NOW.Tags, upstream=host)
        return t, data, alarms
    t, data, alarms = provider("one.example")
    do(t, data, H)
    do(t, data, H, PRIVATE, PIN)
    do(t, data, H, cut=N + 2)
    first = len(alarms.raised)
    t, data, alarms = provider("two.example")             # a restart with another upstream
    for _ in range(3):
        _d, w = do(t, data, H, cut=N + 2)
    said = [a_ for a_ in alarms.raised if "another provider" in a_[0]]
    rr = [x for x in receipts(data) if x["op"] == "private-pin-provider"]
    check("another provider than the mind was told of: it rides on, ONE alarm naming the host, ONE receipt, no key",
          first == 0 and find_run(w, PRIV) is not None and len(said) == 1 and said[0][1].get("provider") == "two.example"
          and len(rr) == 1 and "two.example" in rr[0]["sent_to"]
          and page_keys(H)[N].split(".")[0] not in json.dumps([said, rr], default=str), (alarms.raised, rr))

    spec = importlib.util.spec_from_file_location("tmpfiles_t", str(REPO / "proxy" / "tmpfiles.py"))
    tmpfiles = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tmpfiles)
    FORMS = ("tags.json.tmp.{}", "tags.view.json.tmp.{}", "proxy-state.json.tmp.{}.140001", "carry-heads.json.tmp.{}", "carry-verified.json.tmp.{}.140001")
    OTHERS = ("carry-notes.json.tmp.1", "tags.json.tmp.notes", "proxy-state.json.tmp", "tags.json.corrupt.20261225T000000Z", "metrics.csv.tmp.1")

    def leave(data, tags="reads"):
        """Temp files of a dead process, a live one and our own pid. -> (the two, what is left of each after `then`)."""
        dead = subprocess.Popen([sys.executable, "-c", ""])
        dead.wait()
        live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        PROCS.append(live)
        data.mkdir(parents=True, exist_ok=True)
        who = {"dead": dead.pid, "live": live.pid, "own": os.getpid()}
        for f in FORMS:
            for pid in who.values():
                (data / f.format(pid)).write_text(BEACON, encoding="utf-8")
        for f in OTHERS:
            (data / f).write_text("someone's", encoding="utf-8")
        if tags != "missing":
            (data / "tags.json").write_text('{"schema": "ferry-tags/1", "ledger": {}}' if tags == "reads" else "{torn", encoding="utf-8")
        return lambda: ({w: [(data / f.format(pid)).exists() for f in FORMS] for w, pid in who.items()},
                        [f for f in OTHERS if not (data / f).exists()])
    left = leave(root / "sweep-1")
    n = tmpfiles.sweep(str(root / "sweep-1"))
    check("one helper for all stores, the carry's too: a dead process's temp files and those of our own pid go; a live process's, and files "
          "that are none, stay", (n, left()) == (10, ({"dead": [False] * 5, "live": [True] * 5, "own": [False] * 5}, [])), (n, left()))
    for tags in ("missing", "torn"):
        left = leave(root / f"sweep-{tags}", tags)
        tmpfiles.sweep(str(root / f"sweep-{tags}"))
        check(f"with tags.json {tags} the tag store's stay (they are the evidence that it existed); proxy-state.json's go",
              left()[0]["dead"] == [True, True] + [False] * 3, left())
    check("no data dir: nothing happens", tmpfiles.sweep(str(root / "never")) == 0)

    def started(name, tree):
        """A real proxy on a data dir with leftovers: what a start leaves of the dead process's."""
        left = leave(root / name / "ferry-data")
        px = tp.start_proxy(root, name, BLOCK, rec.port, PROCS, tree=tree, trigger=TRIG, target=TARG)
        px.stop()
        return left()[0]
    o = started("sweep-start", REPO)
    check("a proxy's start does it", o["dead"] == [False] * 5 and o["live"] == [True] * 5, o)
    oc = started("ctl-sweep-start", OLD)
    check("CONTROL (must FAIL it): before, a dead proxy's copies of the stores stayed for good", oc["dead"] == [True] * 5, oc)
    if os.name != "nt":
        def tmp_mode(mod, name):
            """The mode tags.json's temp file has while it is written, under umask 022."""
            t, data, _r, _a = make(name, cls=mod.Tags)
            do(t, data, H)
            seen, real, mask = [], os.fsync, os.umask(0o022)

            def fsync(fd):
                seen.append(oct(os.fstat(fd).st_mode & 0o777))
                return real(fd)
            os.fsync = fsync
            try:
                with t.lock:
                    t.persist(force=True)
            finally:
                os.fsync = real
                os.umask(mask)
            return seen
        o, oc = tmp_mode(NOW, "ops-mode"), tmp_mode(BEFORE, "ops-mode-old")
        check("tags.json's temp file is 0600 while it is written", o == ["0o600"], o)
        check("CONTROL (must FAIL it): before, it was readable by others until the end", oc == ["0o644"], oc)

    def unrecorded(mod, name):
        """A private pin whose store names no provider (an upgrade), then two requests. -> the alarms about it."""
        t, data, rows, alarms = make(name, cls=mod.Tags, upstream="one.example")
        do(t, data, H)
        do(t, data, H, PRIVATE, PIN)
        for p in t.state["pins"].values():
            p.pop("sent_to")
        for _ in range(2):
            do(t, data, H, cut=N + 2)
        return [a_[0] for a_ in alarms.raised]
    o = unrecorded(NOW, "ops-unrecorded")
    check("no provider recorded for the pin: `a private pin now rides to <host>`, once, not `another provider`",
          o == ["tags: a private pin now rides to one.example"], o)
    tree = before("before-unrecorded", "a private pin now rides to")
    oc = unrecorded(load(tree), "ops-unrecorded-old")
    check("CONTROL (must FAIL it): before, it said another provider although the host never changed",
          oc == ["tags: private pins go to another provider"], oc)

    ks = page_keys(H)
    t, data, rows, alarms = make("ops-refusals", cls=NOW.Tags)
    do(t, data, H)
    ord_ = {"selector": {"ord": f"{N + 1}-{N + 2}"}}
    good = dict(ord_, expect={"n": len(H), "key": ks[N], "end_key": ks[N + 1]})
    do(t, data, H, dict(good, op="pin"))                  # while it is public: its receipt has key and position
    do(t, data, H, dict(good, op="add", tag="private"))
    do(t, data, H, dict(good, op="pin"))
    do(t, data, H, dict(ord_, op="unpin", expect={"n": len(H), "key": ks[N + 2], "end_key": ks[N + 1]}))
    do(t, data, H, dict(ord_, op="add", tag="private", expect={"n": len(H) + 9, "key": ks[N], "end_key": ks[N + 1]}))
    rr = receipts(data)
    late = json.dumps(rr[1:])
    check("every receipt from `add private` on, a wrong stamp's refusal included, names neither key nor position",
          len(rr) == 5 and str(rr[3]["outcome"]).startswith("failed:history-changed") and "ords:(private)" in late
          and not any(x in late for x in (ks[N], ks[N + 1], f"ords:{N + 1}", f"ord {N + 1} ")), rr)
    r = subprocess.run([sys.executable, str(REPO / "proxy" / "ferry_tag.py"), "--data", str(data), "receipts", "50"],
                       capture_output=True, text=True, timeout=60)
    check("the receipt from before it was private keeps key and position in the append-only file, and is printed without them",
          ks[N] in json.dumps(rr[0]) and r.returncode == 0 and len(r.stdout.splitlines()) == 5 and ks[N] not in r.stdout
          and f"ords:{N + 1}" not in r.stdout, r.stdout[:600])
    def told(tree, name):
        """`status` of an op with three lines: queued, decided, and one that Ferry wrote later. -> what it prints."""
        t, data, _r, _a = make(name, cls=NOW.Tags, upstream="one.example")
        do(t, data, H)
        do(t, data, H, PRIVATE, PIN)
        mine = [x for x in receipts(data) if x.get("tag") == "private"][-1]
        lines = [dict(mine, outcome="queued", note="curation in flight"),
                 dict(mine, note=None, recurate="pending re-curation", prefix_kept="too large"),
                 dict(op_id=mine["op_id"], ts="2099-01-01T00:00:00Z", op="add", tag="private", outcome="applied", provenance="auto",
                      by="ferry", recurate="private from T; prefix dropped until the re-curation lands"),
                 dict(op_id=mine["op_id"], ts="2099-01-01T00:00:01Z", op="add", tag="private", outcome="applied", provenance="auto",
                      by="ferry", gist_removed_at="next-curation (done T)")]
        (data / "tags.receipts.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
        r = subprocess.run([sys.executable, str(Path(tree) / "proxy" / "ferry_tag.py"), "--data", str(data), "status", mine["op_id"]],
                           capture_output=True, text=True, timeout=60)
        got = json.loads(next(x for x in r.stdout.splitlines() if x.startswith("{")))
        return (r.returncode, got.get("recurate"), got.get("gist_removed_at"), got.get("ts"), got.get("by"), got.get("private_n"),
                got.get("note"), "prefix_kept" in got)
    o = told(REPO, "ops-told")
    check("`status` prints the op as it stands: what was decided, completed by later lines, nothing stale: the forced re-curation "
          "stays in sight after the line about the gist", o == (0, "private from T; prefix dropped until the re-curation lands",
          "next-curation (done T)", "2099-01-01T00:00:01Z", "declared:mind", 2, None, False), o)
    tree = before("before-so-far", "def so_far(", "proxy/ferry_tag.py")
    oc = told(tree, "ops-told-old")
    check("CONTROL (must FAIL it): before, only the newest line was printed, without a word of the re-curation", oc[:2] == (0, None), oc)

    dec = NOW.readonly_private(str(data), H, hash_messages(H), H)
    check("tags off (as in summarize mode, where no pin rides): the mark of a private pin is still honoured, read only",
          dec and dec["idx"] == [N, N + 1], dec)
except tp.CouldNotLook as e:
    print(f"COULD-NOT-LOOK: {e}")
    check("the proxies came up", False, e)
finally:
    tp.stop_all(PROCS)
    if check.failed or not check.passed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed or not check.passed else 0)
