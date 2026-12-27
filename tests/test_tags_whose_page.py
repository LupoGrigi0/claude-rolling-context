#!/usr/bin/env python3
"""A private mark is on the page of the one who asked, at once, and what `status` says is so (review of 3663f99; Hark, 2026-12-27).

  WHO     a helper (subagent) shares the mind's session id: its op is refused, never put on the mind's turn, whichever of the two speaks first.
          Two conversations with the same label: only the one that asked is marked. The proof is the command's own answer in the history: not a
          helper's report that quotes it, not the answer to `status`. Hidden output: refused after 15 minutes, never guessed. An operator's
          terminal: --session. Another conversation's words wait in the queue, in no other file.
          Nor a helper's answer that reaches the mind by another tool, a file, or a message.
  OWN     asked in the very turn that has the words: it waits for the end of that turn, and then that turn is marked.
  COUNT   `status` counts the index lines of the op's own pages.
  NOW     a page curated before the mark: its words leave the index at the next message (--later: at the next curation), and the first
          line of `status` says what stands in the stored prefixes, looked up; the second, that the provider has had the words.
  STANDS  the alarm about a private mark that was not put stands over good turns and a restart, until the same is asked again and put, the page is
          private or gone, or `withdraw`; one of a helper is another alarm, low, for an hour. What both say.
  LANES   two curations at once, a helper's and the mind's: the words of a page marked meanwhile leave at the next message whichever runs; the
          forced re-curation is the mind's lane's and does not wait for a helper's.
  QUEUE   a queue Ferry would not read: the command says so and queues nothing; the alarm stands until it is mended.
  FERRY   this conversation's Ferry is asked, not the one that was started last; a conversation switched off is still so after a restart.
  RULE    a rule named like a built-in kind (`Doorbell_Ring`) is an error of the config, not an extra to be left out.
  REAL    with FERRY_REAL_CLAUDE=<claude binary>: Claude Code itself, a helper and the mind, both marking the same label.

Controls: 3663f99 and 958b048, from history. Synthetic text only. Private temp root.
"""
import importlib.util
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
from _isolate import home_env  # noqa: E402
from _tags_s3 import Checker, asst, user, work  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-whose-")).resolve()
PROCS, EXTRA = [], [0]
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
rec = tp.Recorder(tokens_for_body=lambda ms: 2000 + EXTRA[0])
MINE, OTHER, AGENT = "sess-mine-0001", "sess-other-0002", {"x-claude-code-agent-id": "a1bedb21fd6cc69dc"}
LABEL = "KEEP-CORE-01"


class Ferry:
    """One proxy; conversations are plain lists; `run` is ferry_tag.py in the Bash of the one who speaks in `hist`."""

    def __init__(self, name, tree=REPO, block=None, data=None, **kw):
        self.name, self.tree = name, Path(tree)
        self.block = {"enabled": True, "kill_switch": str(root / f"{name}-switch"), "capacity_margin_tokens": 500, "pin_budget_tokens": 4000, **(block or {})}
        self.kw = dict(trigger=30000, target=16000, extra_env={"ROLLING_CONTEXT_MIN_INTERVAL": "0", "ROLLING_CONTEXT_MAX_CYCLES": "50"}, **kw)
        self.px = tp.start_proxy(root, name, self.block, rec.port, PROCS, tree=tree, data=data, **self.kw)
        self.data = self.px.data

    def restart(self):
        self.px.stop()
        self.px = tp.start_proxy(root, self.name, self.block, rec.port, PROCS, tree=self.tree, data=self.data, **self.kw)

    def send(self, hist, session=MINE, agent=False):
        tp.send(self.px.port, fx.payload(hist), session=session, extra_headers=AGENT if agent else None)
        return rec.last["messages"]

    def cli(self, *args, session=MINE, base=None):
        env = {k: v for k, v in os.environ.items() if k != "FERRY_DATA"}
        env.update(home_env(root / self.name / "home"))
        if session:
            env.update(CLAUDE_CODE_SESSION_ID=session, ANTHROPIC_BASE_URL=base or f"http://127.0.0.1:{self.px.port}")
        r = subprocess.run([sys.executable, str(self.tree / "proxy" / "ferry_tag.py"), "--data", str(self.data), *args],
                           capture_output=True, text=True, timeout=60, env=env)
        return r.returncode, r.stdout + r.stderr

    def run(self, hist, *args, session=MINE, base=None):
        """-> (the op id, exit code, output, the history with the call and its answer)."""
        rc, out = self.cli(*args, session=session, base=base)
        return tp.queued_id(out), rc, out, hist + tp.ran(out, args)

    def store(self):
        p = self.data / "tags.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def private(self):
        return sorted(k for k, b in (self.store().get("bindings") or {}).items() if b.get("private") and not b.get("alias_of"))

    def alarm(self):
        return tp.health(self.px.port).get("alarm") or {}

    def curate(self, hist, session=MINE, agent=False):
        log = root / self.name / "debug.log"
        n = log.read_text(errors="replace").count("[BG] Compression ready")
        EXTRA[0] = 30000
        try:
            self.send(hist, session, agent)
        finally:
            EXTRA[0] = 0
        return tp.wait_until(lambda: log.read_text(errors="replace").count("[BG] Compression ready") > n, timeout=30)


def first(out):
    return out.strip().splitlines()[0] if out.strip() else ""


def index(wire):
    c = wire[0]["content"]
    c = c if isinstance(c, str) else "".join(b.get("text", "") for b in c)
    return c if "[ROLLING_CONTEXT_SUMMARY]" in c else ""


def more(h, text="on"):
    return h + [asst("k"), user(text)]


def keys_of(hist):
    sys.path.insert(0, str(REPO / "proxy"))
    from pagekey import hash_messages, page_keys
    del hash_messages
    return page_keys(hist)


MIND = work(4, "mind") + [user(f"{LABEL} the mind's own"), asst("kept")] + work(1, "later") + [user("go")]
OTHERS = work(4, "other") + [user(f"{LABEL} of another conversation"), asst("kept too")] + work(1, "later") + [user("go")]
HELPER = [user(f"You are a helper. {LABEL} what only the helper was told. Do it.")]
MARK = ("add", "private", "--grep", LABEL)


def helper(name, tree, mind_first):
    """The helper marks "its" page. -> what became of it."""
    f = Ferry(name, tree)
    f.send(MIND)
    op, rc, out, h = f.run(HELPER, *MARK)
    if mind_first:
        f.send(more(MIND))
    f.send(h, agent=True)
    alarm = f.alarm().get("ops", "")
    st = f.cli("status", op)
    f.send(more(MIND, "a report came"))
    after = f.cli("status", op)
    o = {"asked": rc, "status": (st[0], first(st[1])), "later": (after[0], first(after[1])), "private": len(f.private()), "alarm": alarm}
    f.px.stop()
    return o


def bang(command, out):
    """A human's `! command`, as Claude Code 2.1.285 and 2.1.353 send it (measured)."""
    return {"role": "user", "content": [{"type": "text", "text": f"<bash-input>{command}</bash-input>\n"},
                                        {"type": "text", "text": f"<bash-stdout>{out}</bash-stdout><bash-stderr></bash-stderr>"}]}


def steered(name, tree):
    """A helper queues an op and is gone before its next request; its answer comes to the mind another way. -> {way: (status, private pages)}."""
    f, sent = Ferry(name, tree), {}
    ways = {
        "TaskOutput": lambda out: tp.ran(out, MARK, tool="TaskOutput"), "SendMessage": lambda out: tp.ran(out, MARK, tool="SendMessage"),
        "Read of its transcript": lambda out: tp.ran(out, MARK, tool="Read"), "a web page": lambda out: tp.ran(out, MARK, tool="WebFetch"),
        "cat of its transcript": lambda out: tp.ran(out, (), command="cat /tmp/tasks/a1bedb21.output"),
        "grep ferry_tag in it": lambda out: tp.ran(out, (), command="grep -A3 ferry_tag /tmp/tasks/a1bedb21.output"),
        "a message that quotes a `!` command": lambda out: [asst("k"), user(f"<task-notification>it said <bash-stdout>{out}</bash-stdout></task-notification>")],
        "a human's `! cat`": lambda out: [asst("k"), bang("cat /tmp/tasks/a1bedb21.output", out)],
        "a result beside a ferry_tag call of the mind's, but another call's": lambda out: [
            {"role": "assistant", "content": [fx.tool_use(f"toolu_a{len(sent)}", "Bash", command="python3 ferry_tag.py add private --grep other"),
                                              fx.tool_use(f"toolu_b{len(sent)}", "Read", file_path="/tmp/tasks/x")]},
            {"role": "user", "content": [fx.tool_result(f"toolu_a{len(sent)}", "ok"), fx.tool_result(f"toolu_b{len(sent)}", out)]}]}
    h = work(2, "s")
    for k in range(len(ways)):
        h += [user(f"STEER{k}X the mind's own"), asst("kept")]
    h += [user("go")]
    f.send(h)
    for k, (way, pages) in enumerate(ways.items()):
        n = len(f.private())
        op, _rc, out, _h = f.run(HELPER, "add", "private", "--grep", f"STEER{k}X")
        h = more(h + pages(out))
        f.send(h)
        sent[way] = (f.cli("status", op)[0], len(f.private()) - n)
    f.px.stop()
    return sent


def told_now(name, tree):
    """Somebody tells the mind something, and it marks that turn while it is still in it. -> what happened, step by step."""
    f = Ferry(name, tree)
    f.send(MIND)
    h = MIND + [asst("k"), user("TOLDNOW this is only for you")]
    f.send(h)
    a, _rc, _out, h = f.run(h, "add", "private", "--grep", "TOLDNOW")
    b, _rc, _out, h = f.run(h, "pin", "--grep", "TOLDNOW")
    f.send(h)
    o = {"asked": [(r, first(x)) for r, x in (f.cli("status", a), f.cli("status", b))], "private": [len(f.private())], "alarm": f.alarm().get("kind")}
    o["words in tags.json"] = "TOLDNOW" in (f.data / "tags.json").read_text(encoding="utf-8")
    f.restart()
    h = h + [{"role": "assistant", "content": [fx.tool_use("toolu_more", "Bash", command="ls")]}, {"role": "user", "content": [fx.tool_result("toolu_more", "x")]}]
    f.send(h)                                             # it goes on working in that turn, and Ferry was started anew
    o["private"].append(len(f.private()))
    f.send(more(h, "the next message"))
    o["over"] = [(r, first(x)) for r, x in (f.cli("status", a), f.cli("status", b))]
    o["private"].append(f.private() == sorted(keys_of(h + [asst("k")])[len(MIND) + 1:]))
    f.px.stop()
    return o


def marked_again(name, tree):
    """Two pages are private, their lines still in the index; one of them is marked again. -> what `status` of that op counts."""
    f = Ferry(name, tree)
    h = [user("PAGEONE first"), asst("kept one"), user("PAGETWO second"), asst("kept two")] + work(28, "w", chars=900) + [user("go")]
    f.send(h)
    f.curate(more(h))
    h = more(more(h))
    f.send(h)
    for sel in ("PAGEONE", "PAGETWO", "PAGEONE"):
        op, _rc, _out, h = f.run(h, "add", "private", "--grep", sel, "--later")
        f.send(h)
    st = first(f.cli("status", op)[1])
    f.px.stop()
    return st


def two(name, tree):
    f = Ferry(name, tree)
    f.send(MIND)
    f.send(OTHERS, OTHER)
    op, _rc, _out, h = f.run(OTHERS, *MARK, session=OTHER)
    f.send(more(MIND))                                    # the first that speaks is not the one that asked
    o = {"after mine": (f.cli("status", op)[0], len(f.private()))}
    f.send(h, OTHER)
    o["after the other's"] = (f.cli("status", op)[0], f.private() == sorted(keys_of(OTHERS)[8:10]), f.private() == sorted(keys_of(MIND)[8:10]))
    f.px.stop()
    return o


def late(name, tree, *flags):
    """The page is curated first, then marked."""
    f = Ferry(name, tree)
    h = [user(f"{LABEL} SECRETWORDS of mine"), asst("SECRETWORDS kept")] + work(28, "w", chars=900) + [user("go")]
    f.send(h)
    o = {"curated": f.curate(more(h))}
    h = more(more(h))
    o["before"] = "SECRETWORDS" in index(f.send(h))
    op, _rc, _out, h = f.run(h, *MARK, *flags)
    w = f.send(h)
    st = f.cli("status", op)
    o["next message"], o["status"] = "SECRETWORDS" in index(w), (st[0], st[1].strip().splitlines())
    o["in proxy-state.json"] = "SECRETWORDS" in (f.data / "proxy-state.json").read_text(encoding="utf-8")
    heads = [json.dumps(w[0])] + [json.dumps(f.send(h + [asst("k"), user(f"on {i}")])[0]) for i in range(2)]
    o["the prefix stands"] = len(set(heads)) == 1
    o["curated again"] = f.curate(h + [asst("k")] + work(14, "x", chars=900) + [user("go on")])
    o["after it"] = "SECRETWORDS" in index(f.send(h + [asst("k")] + work(14, "x", chars=900) + [user("go on"), asst("k"), user("on")]))
    o["status later"] = first(f.cli("status", op)[1])
    f.px.stop()
    return o


def queue_file(name, tree):
    f = Ferry(name, tree)
    f.send(MIND)
    op, _rc, _out, h = f.run(MIND, *MARK)
    sp = f.data / "tags.ops.jsonl"
    os.chmod(sp, 0o644)
    was = sp.read_bytes()
    o = {"again": f.cli("pin", "--grep", LABEL), "status": f.cli("status", op)}
    o["nothing added"] = sp.read_bytes() == was
    for i in range(3):
        f.send(h := more(h, f"good {i}"))
    o["alarm after three good turns"] = f.alarm().get("kind")
    os.chmod(sp, 0o600)
    f.send(more(h))
    o["mended"] = (f.cli("status", op)[0], f.alarm().get("kind"))
    f.px.stop()
    return o


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def real(claude, tree, name, before=False):
    """Claude Code itself behind this Ferry, over a scripted model. The last prompt's lines say what the model does."""
    f = Ferry(name, tree)
    home = root / name / "cc"
    (home / "work").mkdir(parents=True)
    tag = f"python3 {tree}/proxy/ferry_tag.py --data {f.data}"
    lock, n = threading.Lock(), [0]

    def words(m):
        c = m.get("content")
        return c if isinstance(c, str) else "\n".join(b.get("text", "") for b in c if b.get("type") == "text")

    def model(body, _path):
        with lock:
            n[0] += 1
            k = n[0]
        ms, tools = body.get("messages") or [], [t.get("name") for t in body.get("tools") or []]
        at = max((i for i, m in enumerate(ms) if m.get("role") == "user" and re.search(r"^(RUN|HELPER): ", words(m), re.M)), default=None)
        plain = max((i for i, m in enumerate(ms) if m.get("role") == "user" and re.sub(r"<system-reminder>.*?</system-reminder>", "", words(m), flags=re.S).strip()), default=None)
        block = None
        if at is not None and at == plain and tools:
            steps = re.findall(r"^(RUN|HELPER): (.*)$", words(ms[at]), re.M)
            done = sum(1 for m in ms[at + 1:] if m.get("role") == "assistant" and any(b.get("type") == "tool_use" for b in m["content"] if isinstance(b, dict)))
            if done < len(steps):
                kind, arg = steps[done]
                block = {"name": "Bash", "input": {"command": arg.replace("$T", tag), "description": "d"}} if kind == "RUN" else {
                    "name": "Agent" if "Agent" in tools else "Task", "input": {"description": "sub", "subagent_type": "general-purpose", "prompt": arg.replace(" / ", "\n")}}
        head = {"type": "message_start", "message": {"id": f"msg_{k}", "type": "message", "role": "assistant", "model": body.get("model"), "content": [],
                                                     "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 2000, "output_tokens": 1}}}
        if block:
            mid = [{"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": f"toolu_{k:06d}", "name": block["name"], "input": {}}},
                   {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}}]
        else:
            mid = [{"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                   {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": f"done {k}"}}]
        return [head, *mid, {"type": "content_block_stop", "index": 0}, {"type": "message_delta", "delta": {
            "stop_reason": "tool_use" if block else "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 5}}, {"type": "message_stop"}]

    sid = [None]

    def say(prompt):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC", "FERRY", "ROLLING"))}
        env.update(home_env(home), CLAUDE_CONFIG_DIR=str(home / ".claude"), ANTHROPIC_BASE_URL=f"http://127.0.0.1:{f.px.port}", ANTHROPIC_API_KEY="test-key",
                   DISABLE_AUTOUPDATER="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
        r = subprocess.run([claude, "-p", "--model", "claude-opus-4-8", "--permission-mode", "default", "--allowedTools", "Bash", "Task", "Agent", "--output-format", "json",
                            *(["--resume", sid[0]] if sid[0] else [])], input=prompt, capture_output=True, text=True, timeout=180, env=env, cwd=home / "work")
        sid[0] = json.loads(r.stdout[r.stdout.index("{"):])["session_id"]
    was, rec.events_for = rec.events_for, model
    n0 = len(rec.got)
    try:
        for i in range(3):
            say(f"turn {i}")
        say(f"{LABEL} the mind's own words")
        say("turn 5")
        say(f"HELPER: {LABEL} what only the helper was told / RUN: $T add private --grep {LABEL} / RUN: $T receipts 3")
        say("turn 6")
        o = {"after the helper": len(f.private()), "receipts": [(r.get("tag"), str(r.get("outcome")).split(" ")[0]) for r in tp_receipts(f.data)]}
        seen = json.dumps([g["messages"] for g in rec.got[n0:]])
        o["the helper could read it"] = "refused:subagent" in seen
        if not before:
            say(f"RUN: $T add private --grep \"{LABEL} the\"")
            say("turn 7")
            say("turn 8")
            o["after the mind"] = len(f.private())
            o["receipts"] = [(r.get("tag"), str(r.get("outcome")).split(" ")[0]) for r in tp_receipts(f.data)]
            say("TOLDREAL this is only for you\nRUN: $T add private --grep TOLDREAL")
            ops = [r for r in tp_receipts(f.data) if r.get("own_turn")]
            say("turn 9")
            o["the turn it was told in"] = ([r["outcome"] for r in ops], first(f.cli("status", ops[-1]["op_id"])[1]) if ops else None)
    finally:
        rec.events_for = was
        f.px.stop()
    return o


def tp_receipts(data):
    p = Path(data) / "tags.receipts.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


try:
    before, sha = tp.history_tree_before(root, "before", "refused:subagent", "proxy/ferry_tags.py")
    check(f"control setup: the tree before, from history ({str(sha)[:10]})", before is not None, sha)
    steer, sha2 = tp.history_tree_before(root, "steer", "def _answer_at(", "proxy/ferry_tags.py")

    print("WHO")
    for mind_first in (True, False):
        o = helper(f"helper-{mind_first}", REPO, mind_first)
        check(f"a helper marks \"its\" page, {'the mind' if mind_first else 'the helper'} speaks first: refused at the helper's own next request, nothing of the mind's is private, an alarm",
              o["asked"] == 0 and o["status"] == o["later"] and o["status"][0] == 3 and "the page is NOT private. A helper (subagent) cannot" in o["status"][1] and o["private"] == 0
              and "refused:subagent" in o["alarm"], o)
    o = helper("helper-before", before, True)
    check("CONTROL (must FAIL it): before, the MIND's turn was marked, and the helper read `applied: 1 turn`", o["status"][0] == 0 and o["status"][1].startswith("applied: 1 turn") and o["private"] == 2, o)
    o = two("two", REPO)
    check("two conversations with one label: only the one that asked decides, and its own turn is private", o == {"after mine": (1, 0), "after the other's": (0, True, False)}, o)
    o = two("two-before", before)
    check("CONTROL (must FAIL it): before, the first that spoke was marked", o["after mine"] == (0, 2) and o["after the other's"][2], o)

    check(f"control setup: 958b048, from history ({str(sha2)[:10]})", steer is not None, sha2)
    o = steered("steered", REPO)
    check(f"a helper's answer that comes to the mind another way is no proof ({'; '.join(o)}): nothing of the mind's is marked", set(o.values()) == {(1, 0)}, o)
    o = steered("steered-before", steer)
    check("CONTROL (must FAIL it): before, each of them had the mind's page marked", set(o.values()) == {(0, 2)}, o)

    f = Ferry("proof")
    f.send(MIND)
    op, _rc, out, h = f.run(MIND, *MARK)
    quoted = {"a helper's report that quotes it": tp.ran(f"I ran it: {out}", MARK, tool="Agent"), "the answer to `status <op id>`": tp.ran(f.cli("status", op)[1], ("status", op)),
              "a receipt": tp.ran(json.dumps({"op_id": op, "outcome": "queued"}), ("receipts", "3")), "my own words": [asst(f"it said queued {op}: NOT applied yet"), user("on")]}
    got = {}
    for what, pages in quoted.items():
        f.send(more(MIND + pages))
        got[what] = (f.cli("status", op)[0], len(f.private()))
    check("no proof that this conversation ran the command: " + ", ".join(quoted), set(got.values()) == {(1, 0)}, got)
    sp = f.data / "tags.ops.jsonl"
    was = (sp.stat().st_ino, sp.stat().st_mtime_ns, sp.read_bytes())
    f.send(OTHERS, OTHER)
    check("it waits in the queue file, which is not written again for it; its words stand in no other file", (sp.stat().st_ino, sp.stat().st_mtime_ns, sp.read_bytes()) == was
          and not [p.name for p in f.data.rglob("*") if p.is_file() and p != sp and LABEL.encode() in p.read_bytes()], [p.name for p in f.data.rglob("*") if p.is_file() and LABEL.encode() in p.read_bytes()])
    op2, _rc, _out, h2 = f.run(OTHERS, "pin", "--grep", LABEL, session=OTHER)
    f.send(h2, OTHER)
    left = [json.loads(x)["op_id"] for x in sp.read_text(encoding="utf-8").splitlines()]
    check("two ops of two conversations in it: the one is applied, the other still waits, once", f.cli("status", op2)[0] == 0 and left == [op] and f.cli("status", op)[0] == 1, left)
    f.send(more(MIND + [asst("k"), bang("python3 ferry_tag.py add private --grep x", out)]))
    check("what a human's own `!` command printed is proof", f.cli("status", op)[0] == 0 and f.private() == sorted(keys_of(MIND)[8:10]), f.cli("status", op))
    op, _rc, _out, _h = f.run(MIND, "add", "private", "--grep", "later")
    line = json.loads(sp.read_text(encoding="utf-8"))
    n = len(f.private())
    f.send(more(MIND, "its output was hidden"))
    one = f.cli("status", op)[0]
    sp.write_text(json.dumps(dict(line, ts="2026-12-27T00:00:00Z")) + "\n", encoding="utf-8")
    f.send(more(MIND, "its output was hidden, still"))
    st = f.cli("status", op)
    check("a command whose output was hidden: it waits, and after 15 minutes it has failed, with an alarm; nothing was guessed", one == 1 and st[0] == 2
          and "failed:asker-unknown" in first(st[1]) and "NOT private" in first(st[1]) and len(f.private()) == n and "asker-unknown" in f.alarm().get("ops", ""), (one, st, f.alarm()))
    rc, out = f.cli(*MARK, session=None)
    check("an operator's terminal, and Ferry knows two conversations: exit 2, nothing queued, both named", rc == 2 and MINE in out and OTHER in out and not sp.exists(), (rc, out))
    op, rc, out, _h = f.run([], "add", "note", "--grep", LABEL, "--session", MINE, session=None)
    f.send(more(OTHERS), OTHER)
    one = f.cli("status", op)[0]
    f.send(more(MIND))
    check("... with --session: that one decides it", (rc, one, f.cli("status", op)[0]) == (0, 1, 0), (rc, one, out))
    f.px.stop()

    print("OWN")
    o = told_now("told-now", REPO)
    check("marked in the very turn that has the words: `status` says that it waits for the end of it, and that it is NOT private / NOT pinned yet; no alarm; no word of it in tags.json",
          [x[0] for x in o["asked"]] == [1, 1] and all(x[1].startswith("waits: ") for x in o["asked"]) and "NOT private" in o["asked"][0][1] and "NOT pinned" in o["asked"][1][1]
          and o["alarm"] is None and not o["words in tags.json"], o)
    check("... it goes on in that turn, Ferry is restarted: it still waits; at the next message that whole turn is private and pinned", o["private"] == [0, 0, True]
          and [x[0] for x in o["over"]] == [0, 0] and all(x[1].startswith("applied: 1 turn (the one it was asked in), ") for x in o["over"]), o)
    o = told_now("told-now-before", steer)
    check("CONTROL (must FAIL it): before, both failed: no-match", [x[0] for x in o["asked"]] == [2, 2] and all("failed:no-match" in x[1] for x in o["asked"]) and o["private"][-1] is False, o)
    f = Ferry("own")
    f.send(MIND)
    h = MIND + [asst("k"), user("please mark that page")]
    op, _rc, _out, h2 = f.run(h, "add", "private", "--grep", "NOWHERE")
    f.send(h2)
    st = first(f.cli("status", op)[1])
    check("words that stand only in the command itself: no turn; the line says what a finished turn is, and to look at the label", "failed:no-match. No finished turn has these words" in st
          and "nor has the turn this was asked in" in st, st)
    h = more(h2, f"mark {LABEL} for me")
    op, _rc, _out, h = f.run(h, *MARK)
    f.send(h)
    check("a finished turn has the words, and this one too: the finished one alone is marked, at once, as before", f.cli("status", op)[0] == 0 and f.private() == sorted(keys_of(MIND)[8:10]), f.cli("status", op))
    h = more(h, "read it")
    h = h + [{"role": "assistant", "content": [fx.tool_use("toolu_cat", "Bash", command="echo KEEP-CORE-07; cat f")]}, {"role": "user", "content": [fx.tool_result("toolu_cat", "KEEP-CORE-07 text")]}]
    n = len(f.private())
    op, _rc, _out, h = f.run(h, "add", "private", "--grep", "KEEP-CORE-07")
    f.send(h)
    one = f.cli("status", op)[0]
    f.send(h + [user("stop, something else")])            # broken off: no last reply
    st = f.cli("status", op)
    check("the file was read in the same turn; but then the turn is broken off: failed, the line says why, an alarm stands", one == 1 and st[0] == 2 and "broken off before its last reply" in first(st[1])
          and len(f.private()) == n and "not-closed-group" in f.alarm().get("ops", ""), (one, st, f.alarm()))
    f.px.stop()
    f = Ferry("own-long")
    h = work(6, "w", chars=900) + [user("LONGTURN told in the long turn")] + [m for i in range(40) for m in (
        {"role": "assistant", "content": [fx.tool_use(f"toolu_l{i}", "Bash", command=f"step {i}")]}, {"role": "user", "content": [fx.tool_result(f"toolu_l{i}", "o" * 4000)]})]
    f.send(h)
    op, _rc, _out, h = f.run(h, "add", "private", "--grep", "LONGTURN")
    cur = f.curate(h)                                     # (this one cuts before the turn, the next can only cut inside it)
    h = h + [m for i in range(40, 90) for m in ({"role": "assistant", "content": [fx.tool_use(f"toolu_l{i}", "Bash", command=f"step {i}")]},
                                                {"role": "user", "content": [fx.tool_result(f"toolu_l{i}", "o" * 4000)]})]
    cur = f.curate(h) and cur
    h = h + [{"role": "assistant", "content": [fx.tool_use("toolu_end", "Bash", command="end")]}, {"role": "user", "content": [fx.tool_result("toolu_end", "x")]}]
    w = f.send(h)
    o = {"curated in the turn": cur and bool(index(w)), "in the index then": "LONGTURN" in index(w), "waits": f.cli("status", op)[0] == 1}
    w = f.send(more(h, "next"))
    o["gone"] = "LONGTURN" not in index(w) and "LONGTURN" not in (f.data / "proxy-state.json").read_text(encoding="utf-8")
    o["said"] = first(f.cli("status", op)[1]).endswith("no index line has a word of them")
    f.px.stop()
    check("a curation cuts through that long turn while the op waits: at the next message its words are out of the index", all(o.values()), o)

    print("COUNT")
    st = marked_again("again", REPO)
    check("a page that is private already is marked again: `status` counts the index lines of that page alone", "; 2 index lines STILL SAY" in st, st)
    st = marked_again("again-before", steer)
    check("CONTROL (must FAIL it): before, those of every private page", "; 4 index lines STILL SAY" in st, st)

    print("NOW")
    o = late("late", REPO)
    check("curated first, marked then: the words are out of the index and of proxy-state.json at the next message, by one change of the prefix", o["curated"] and o["before"]
          and not o["next message"] and not o["in proxy-state.json"] and o["the prefix stands"] and o["curated again"] and not o["after it"], o)
    check("... `status`, first line: no index line has a word of them; second: the provider has had them", o["status"][0] == 0 and o["status"][1][0].endswith("private; no index line has a word of them")
          and "went to 127.0.0.1 with the conversation" in o["status"][1][1], o["status"])
    o = late("later", REPO, "--later")
    check("--later: they stand there until the next curation, and the first line says THAT", o["next message"] and o["in proxy-state.json"] and "2 index lines STILL SAY their first words" in o["status"][1][0]
          and o["curated again"] and not o["after it"] and o["status later"].endswith("no index line has a word of them"), o)
    o = late("late-before", before)
    check("CONTROL (must FAIL it): before, they went out with every request, and the first line said only `private`", o["next message"] and o["in proxy-state.json"]
          and o["status"][1][0].endswith("characters, private"), o)

    print("STANDS")
    MISS = ("add", "private", "--grep", "KEEP-CORE-02")

    def kinds(f):
        a = f.alarm()
        return [x.get("kind") for x in ([a] if a else []) + (a.get("others") or [])]

    def stands(name, tree):
        """A mark that fails, three good turns, a restart, a good turn."""
        f = Ferry(name, tree)
        f.send(MIND)
        op, _rc, _out, h = f.run(MIND, *MISS)
        f.send(h)
        o = [f.cli("status", op)[0], kinds(f)]
        for i in range(3):
            f.send(h := more(h, f"good {i}"))
        o.append(kinds(f))
        f.restart()
        o.append([k for k in kinds(f) if not str(k).startswith("carried:")])
        f.send(h := more(h))
        o.append(kinds(f))
        return f, h, op, o
    f, h, op, o = stands("stands", REPO)
    U = "tags-private-undone"
    check("no turn has the words: failed, and the alarm stands, over three good turns, a restart, and a good turn after it", o == [2, [U], [U], [U], [U]], o)
    side = (f.data / "tags.json").read_text(encoding="utf-8")
    check("tags.json has it without a word of what was typed", op in side and "KEEP-CORE" not in side, side[-400:])
    st = f.cli("status", op)[1]
    ok, _rc, _out, h = f.run(h, *MARK)
    f.send(h)
    st2 = f.cli("status", ok)[1]
    check("`status` of it says that an alarm stands and how to end it; another mark that WAS put does not end it, and names it", f"withdraw {op}" in st and kinds(f) == [U] and op in st2, (st, st2))
    h = h + [asst("k"), user("KEEP-CORE-02 now it is here"), asst("yes"), user("on")]
    again, _rc, _out, h = f.run(h, *MISS)
    f.send(h)
    check("the same asked again, and put: it ends", f.cli("status", again)[0] == 0 and kinds(f) == [], (f.cli("status", again), kinds(f)))
    a, _rc, _out, h = f.run(h, "add", "private", "--grep", "NOWHERE-1")
    f.send(h)
    b, _rc, _out, h = f.run(h, "add", "private", "--grep", "NOWHERE-2")
    f.send(h)
    w, rc, _out, h = f.run(h, "withdraw", a)
    f.send(h)
    one = (kinds(f), f.alarm().get("ops"), first(f.cli("status", w)[1]))
    _w, rc2, _out, _h = f.run([], "withdraw", b, session=None)
    f.send(more(OTHERS), OTHER)
    check("`withdraw`: that one ends, the other stands; from a terminal, decided by whichever conversation speaks next", rc == rc2 == 0 and one[0] == [U] and a not in one[1] and b in one[1]
          and one[2].startswith("applied: withdrawn") and "NOT private" in one[2] and kinds(f) == [], (one, kinds(f)))
    w, _rc, _out, h = f.run(h, "withdraw", a)
    f.send(h)
    check("... of one that is not open: refused, and said", f.cli("status", w)[0] == 2 and "nothing-to-withdraw" in f.cli("status", w)[1], f.cli("status", w))
    # pages that are known, but could not be marked: the words are in two turns, and one of them was interrupted
    broken = [asst("k"), user("TWICE in a turn that was interrupted"), {"role": "assistant", "content": [fx.tool_use("toolu_broken", "Bash", command="x")]}]
    whole = [user("TWICE in a whole turn, ALONE"), asst("yes")]
    base = h
    h = h + broken + whole + [user("on")]
    f.send(h)
    op, _rc, _out, hh = f.run(h, "add", "private", "--grep", "TWICE")
    f.send(hh)
    one = (f.cli("status", op)[1].split("\n")[0], kinds(f))
    h = base + [asst("k")] + whole + [user("on")]             # a rewind took the broken one away
    f.send(h)
    two_ = kinds(f)
    p, _rc, _out, hh = f.run(h, "add", "private", "--grep", "ALONE")
    f.send(hh)
    check("two turns with the words, one of them interrupted: failed, it stands; that one is rewound: it stands for the other; the other is private by other words: it ends",
          "not-closed-group" in one[0] and one[1] == two_ == [U] and f.cli("status", p)[0] == 0 and kinds(f) == [], (one, two_, f.cli("status", p), kinds(f)))
    h = hh + broken + [user("on")]
    f.send(h)
    op, _rc, _out, h = f.run(h, "add", "private", "--grep", "interrupted")
    f.send(h)
    one = kinds(f)
    f.send(more(OTHERS), OTHER)
    two_ = kinds(f)
    f.send([user("This session is being continued from a previous conversation: a summary")] + work(3, "new") + [user("go")])
    check("the page is gone from its conversation (/compact): it ends; another conversation, which never had it, does not end it", one == two_ == [U] and kinds(f) == [], (one, two_, kinds(f)))
    f.px.stop()

    def aged(name, days, helper):
        f = Ferry(name)
        f.send(MIND)
        op, _rc, _out, h = f.run(HELPER if helper else MIND, *(MARK if helper else MISS))
        f.send(h, agent=helper)
        got = [kinds(f)]
        f.px.stop()
        s = f.store()
        x = s["private_undone"][op]
        x["ts"] = x["seen"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days * 86400))
        (f.data / "tags.json").write_text(json.dumps(s), encoding="utf-8")
        f.restart()
        f.send(more(OTHERS), OTHER)
        f.send(more(OTHERS), OTHER)
        got.append(kinds(f))
        f.px.stop()
        return got
    o = [aged("aged-6", 6, False), aged("aged-8", 8, False), aged("aged-h0", 0.02, True), aged("aged-h2", 0.1, True)]
    HU = "tags-helper-undone"
    check("nobody has spoken of it: it stands for 7 days; a helper's, an alarm of its own kind, for an hour; then it ends", o == [[[U], [U]], [[U], []], [[HU], [HU]], [[HU], []]], o)

    # what the alarms say for each op, and where (the Observatory reads it)
    f = Ferry("fields")
    f.send(MIND)
    slip, _rc, _out, h = f.run(MIND, *MISS)
    f.send(h)
    h = h + [asst("k"), user("TWOFOLD in a turn that was interrupted"), {"role": "assistant", "content": [fx.tool_use("toolu_x", "Bash", command="x")]}, user("on")]
    f.send(h)
    known, _rc, _out, h = f.run(h, "add", "private", "--grep", "TWOFOLD")
    f.send(h)
    hop, _rc, _out, hh = f.run(HELPER, *MARK)
    f.send(hh, agent=True)
    lost, _rc, _out, _h = f.run(MIND, "add", "private", "--grep", "later")
    sp = f.data / "tags.ops.jsonl"
    queued = [json.loads(x) for x in sp.read_text(encoding="utf-8").splitlines()]
    sp.write_text("".join(json.dumps(dict(x, ts="2026-12-27T00:00:00Z") if x["op_id"] == lost else x) + "\n" for x in queued), encoding="utf-8")
    f.send(more(h))
    al = f.alarm()
    st = json.loads((f.data / "status.json").read_text(encoding="utf-8"))
    low = next((x for x in al.get("others") or [] if x.get("kind") == HU), {})
    got = [(x["op_id"], x["whose"], x["why"], x["pages"]) for x in al.get("open") or []]
    check("the alarm, for each op: its id, whose, why, how many pages are known or null; a helper's is not among them but in its own, which stands below",
          al.get("kind") == U and [x[:2] + x[3:] for x in got] == [(lost, "unknown", None), (known, "mind", 2), (slip, "mind", None)] and al.get("open_total") == 3
          and got[0][2] == "failed:asker-unknown" and got[1][2].startswith("failed:not-closed-group") and got[2][2] == "failed:no-match"
          and [(x["op_id"], x["whose"], x["why"]) for x in low.get("open") or []] == [(hop, "helper", "refused:subagent")], (al, got))
    check("... status.json says the same", st.get("open") == al.get("open") and [x.get("open") for x in st.get("others") or []] == [x.get("open") for x in al.get("others") or []], st)
    und = f.store()["private_undone"]
    all_keys = {k for x in und.values() for k in x["keys"]}
    said = json.dumps([al, st]) + (f.data / "metrics.csv").read_text(encoding="utf-8") + (root / "fields" / "debug.log").read_text(encoding="utf-8", errors="replace")
    check("tags.json `private_undone`: the seven names of the contract; the page keys stand there, and in no alarm, row or log line",
          all(set(x) >= {"helper", "keys", "session", "why", "ts", "seen", "asked"} for x in und.values()) and [und[o_]["helper"] for o_ in (slip, known, hop, lost)] == [False, False, True, False]
          and len(und[known]["keys"]) == 2 and und[slip]["keys"] == [] and not any(k in said for k in all_keys), und)
    f.px.stop()
    f, _h, _op, o = stands("stands-before", before)
    f.px.stop()
    check("CONTROL (must FAIL it): before, it was gone with the next good turn", o[0] == 2 and o[2] == [] and o[4] == [], o)

    print("LANES")
    line = '    log.info(f"[BG] Starting compression of {len(messages)} messages...")\n'
    pause = ("    import json as _j, os as _o, time as _t\n    _c = 'HELPERTALK' if 'HELPERTALK' in _j.dumps(messages) else 'MINDTALK'\n"
             "    _d, _w = _o.environ['FERRY_DATA'], _t.monotonic()\n    if _o.path.exists(f'{_d}/HOLD-{_c}'):\n        open(f'{_d}/IN-{_c}', 'w').close()\n"
             "        while _o.path.exists(f'{_d}/HOLD-{_c}') and _t.monotonic() - _w < 90:\n            _t.sleep(0.01)\n")
    lanes_tree, prob = tp.plant_tree(root, "lanes", {"proxy/server.py": [(line, pause + line)]})

    def start_curation(f, hist, who, **kw):
        """Begin one and hold it there."""
        (f.data / f"HOLD-{who}").write_text("", encoding="utf-8")
        EXTRA[0] = 30000
        try:
            f.send(hist, **kw)
        finally:
            EXTRA[0] = 0
        return tp.wait_until(lambda: (f.data / f"IN-{who}").exists(), timeout=30)

    def ready(f):
        return (root / f.name / "debug.log").read_text(errors="replace").count("[BG] Compression ready")

    def let_go(f, who):
        n = ready(f)
        (f.data / f"HOLD-{who}").unlink()
        (f.data / f"IN-{who}").unlink()
        return tp.wait_until(lambda: ready(f) > n, timeout=30)

    def words(f, wire):
        return "SECRETWORDS" in index(wire) or "SECRETWORDS" in (f.data / "proxy-state.json").read_text(encoding="utf-8")
    A = [user(f"MINDTALK {LABEL} SECRETWORDS of mine"), asst("SECRETWORDS kept")] + work(28, "w", chars=900) + [user("go")]
    B = [user("HELPERTALK do it")] + [asst("begun")] + work(28, "h", chars=900) + [user("go")]
    f = Ferry("lane-late", lanes_tree)
    f.send(A)
    o = {"curated": f.curate(more(A))}
    h = more(more(A))
    o["before"] = "SECRETWORDS" in index(f.send(h))
    o["helper's runs"] = start_curation(f, B, "HELPERTALK", agent=True)
    op, _rc, _out, h = f.run(h, *MARK)
    w = f.send(h)
    o["gone at once"] = not words(f, w)
    o["said"] = first(f.cli("status", op)[1])
    o["landed"] = let_go(f, "HELPERTALK")
    f.send(more(B), agent=True)
    o["and after"] = not words(f, f.send(more(h)))
    f.px.stop()
    check("a helper's curation runs while the mind marks a page that is in the index already: the words are gone at the mind's next message all the same", not prob
          and all(o[k] for k in ("curated", "before", "helper's runs", "gone at once", "landed", "and after")), (prob, o))
    f = Ferry("lane-both", lanes_tree)
    f.send(A)
    o = {"both run": [start_curation(f, more(A), "MINDTALK"), start_curation(f, B, "HELPERTALK", agent=True)]}
    op, _rc, _out, h = f.run(more(A), *MARK)
    f.send(h)
    o["asked while both run"] = first(f.cli("status", op)[1])
    o["the helper's lands first"] = let_go(f, "HELPERTALK")
    f.send(more(B), agent=True)
    o["clean"] = [not words(f, f.send(more(h)))]
    o["then the mind's"] = let_go(f, "MINDTALK")
    w = f.send(more(more(h)))
    o["curated"] = bool(index(w))
    o["clean"].append(not words(f, w))
    o["status"] = first(f.cli("status", op)[1])
    f.px.stop()
    check("both lanes curate, the page is marked in the middle, the helper's lands first: no word in the index the mind's then writes", o["both run"] == [True, True] and o["the helper's lands first"]
          and o["then the mind's"] and o["curated"] and o["clean"] == [True, True] and o["status"].endswith("no index line has a word of them"), o)

    def run_of_tools(lo, hi):
        return [m for i in range(lo, hi) for m in ({"role": "assistant", "content": [fx.tool_use(f"toolu_l{i}", "Bash", command=f"step {i} SECRETWORDS {LABEL}")]},
                                                   {"role": "user", "content": [fx.tool_result(f"toolu_l{i}", "o" * 1200)]})]
    f = Ferry("lane-forced", lanes_tree)
    A = [m for m in work(4, "MINDTALK", chars=900)] + [user("start the long task")] + run_of_tools(0, 40)
    f.send(A)
    o = {"curated": [f.curate(A)]}
    A = A + run_of_tools(40, 90)
    o["curated"].append(f.curate(A))
    h = A + [asst("the task is done"), user("next")]
    w = f.send(h)
    o["a tool call of it is in the stored ack"] = "SECRETWORDS" in json.dumps(w[1])
    o["helper's runs"] = start_curation(f, B, "HELPERTALK", agent=True)
    n = ready(f)
    op, _rc, _out, h = f.run(h, *MARK)
    w = f.send(h)
    o["the forced one lands, the helper's still runs"] = tp.wait_until(lambda: ready(f) > n, timeout=30) and (f.data / "HOLD-HELPERTALK").exists()
    w = f.send(more(h))
    o["clean"] = bool(index(w)) and "SECRETWORDS" not in json.dumps(w[:2])
    let_go(f, "HELPERTALK")
    f.px.stop()
    check("a tool call of the page is in the stored prefix, so a curation is forced: it runs in the mind's lane and lands while a helper's still runs", all(
        all(v) if isinstance(v, list) else v for v in o.values()), o)

    print("QUEUE")
    if os.name != "nt":
        o = queue_file("queue", REPO)
        check("the queue file has mode 0644: exit 4, NOT PINNED, how to mend it, and nothing is added", o["again"][0] == 4 and "NOT queued, NOT PINNED" in o["again"][1] and "chmod 600" in o["again"][1]
              and o["nothing added"], o)
        check("... `status` of an op that waits in it: NOT PROTECTED, exit 5", o["status"][0] == 5 and first(o["status"][1]).startswith("NOT PROTECTED: Ferry does not read its queue"), o["status"])
        check("... the alarm stands over three good turns, and ends when it is mended; then the op is applied", o["alarm after three good turns"] == "tags-spool" and o["mended"] == (0, None), o)
        o = queue_file("queue-before", before)
        check("CONTROL (must FAIL it): before, `queued`, exit 0, and no alarm after a good turn", o["again"][0] == 0 and not o["nothing added"] and o["alarm after three good turns"] is None, o)
        sys.path.insert(0, str(REPO / "proxy"))
        cli = load(REPO / "proxy" / "ferry_tag.py", "ferry_tag_whose")
        d = root / "uid"
        d.mkdir()
        (d / "tags.json").write_text("{}", encoding="utf-8")
        (d / "tags.ops.jsonl").write_text("", encoding="utf-8")
        os.chmod(d / "tags.ops.jsonl", 0o600)
        stat_, me = os.lstat, os.geteuid()

        def of_another(p, *a, **k):
            s = stat_(p, *a, **k)
            return s if not str(p).endswith("tags.ops.jsonl") else os.stat_result([*s[:4], me + 1, *s[5:10]])
        ok = cli.spool_fault(str(d))
        cli.os.lstat = of_another
        theirs = cli.spool_fault(str(d))
        cli.os.lstat = stat_
        uid_, cli.os.geteuid = os.geteuid, lambda: me + 1
        run_as = cli.spool_fault(str(d))
        cli.os.geteuid = uid_
        check("a queue of another uid, and a command run as another uid than Ferry's: said, with what to do", ok is None and f"belongs to uid {me + 1}" in theirs[0] and f"runs as uid {me + 1}" in run_as[0], (ok, theirs, run_as))

    print("FERRY")

    def ferries(name, tree):
        """This conversation's Ferry has its tags off; another, started later on the same data dir, has them on."""
        a = Ferry(name + "-a", tree, block={"enabled": False})
        b = Ferry(name + "-b", tree, data=a.data)
        o = {"off here": a.cli(*MARK, base=f"http://127.0.0.1:{a.px.port}"), "on here": b.cli(*MARK, base=f"http://127.0.0.1:{b.px.port}")}
        a.px.stop()
        a = Ferry(name + "-c", tree, data=b.data)          # both on now; the file names this one
        o["two"] = b.cli(*MARK, base=f"http://127.0.0.1:{b.px.port}")
        c = Ferry(name + "-other", tree)
        o["another data dir"] = b.cli(*MARK, base=f"http://127.0.0.1:{c.px.port}")
        o["no Ferry"] = b.cli(*MARK, base="https://api.example.com")
        for x in (a, b, c):
            x.px.stop()
        return o
    o = ferries("ferries", REPO)
    check("two Ferries on one data dir: the one ANTHROPIC_BASE_URL names is asked, so its tags are off: NOT PROTECTED, exit 5", o["off here"][0] == 5 and first(o["off here"][1]).startswith("NOT PROTECTED: tags are off")
          and o["on here"][0] == 0, o)
    check("... both on: queued, and a note that there are two", o["two"][0] == 0 and "TWO Ferries run on this data dir" in o["two"][1], o["two"])
    check("the conversation's Ferry has another data dir: NOT PROTECTED, it never reads this queue, exit 5; it goes to no Ferry here: CANNOT TELL, exit 6",
          o["another data dir"][0] == 5 and "never reads this queue" in first(o["another data dir"][1]) and o["no Ferry"][0] == 6 and "goes to api.example.com" in first(o["no Ferry"][1]), o)
    o = ferries("ferries-before", before)
    check("CONTROL (must FAIL it): before, every one of them said `queued`, exit 0", {k: v[0] for k, v in o.items()} == dict.fromkeys(o, 0), {k: v[0] for k, v in o.items()})

    def switched(name, tree):
        import switch
        f = Ferry(name, tree)
        h = MIND + [asst("k"), user(f"<local-command-stdout>{switch.MARKER_OFF}</local-command-stdout>")]
        f.send(h)
        o = [f.cli(*MARK)[0]]
        f.restart()
        r = f.cli(*MARK)
        o += [r[0], first(r[1])]
        f.send(h + [asst("k"), user(f"<local-command-stdout>{switch.MARKER_ON}</local-command-stdout>")])
        o.append(f.cli(*MARK)[0])
        f.restart()
        o.append(f.cli(*MARK)[0])
        f.px.stop()
        return o
    sys.path.insert(0, str(REPO / "proxy"))
    o = switched("switched", REPO)
    check("a conversation switched off, then Ferry restarted: still NOT PROTECTED, exit 5; switched on again: nothing is said, also after a restart", (o[0], o[1], o[3], o[4]) == (5, 5, 0, 0)
          and "Ferry is off for this conversation" in o[2], o)
    o = switched("switched-before", before)
    check("CONTROL (must FAIL it): before, after the restart it said nothing", o[:2] == [5, 0], o)

    print("RULE")
    NEAR = ("doorbell_ring", "Doorbell-Ring", "doorbell-ring ", " DOORBELL RING", "doorbellring", "Chassis_Canary", "chassis launch")

    def rules(tree):
        fc = load(Path(tree) / "hooks" / "ferry_config.py", f"fc_{secrets.token_hex(3)}")
        out = {}
        for n in (*NEAR, "doorbell-ring", "Keepalive_Check", "my-bell"):
            for r in ({"name": n, "found_markers": ["urgent"]}, {"name": n, "kind": "builtin", "found_markers": ["urgent"]}):
                left, bad, err = fc.tags_usable(json.dumps({"enabled": True, "rules": [r]}), 30000, 16000)
                out[n, "kind" in r] = "refused" if err else "left out" if bad else "taken"
        return out
    o = rules(REPO)
    check(f"{', '.join(map(repr, NEAR))}: the config is refused", all(o[n, k] == "refused" for n in NEAR for k in (True, False)), o)
    check("... the exact name is taken; a misspelt keepalive-check, which only adds something, is left out alone, and so is an unknown one", o["doorbell-ring", False] == o["doorbell-ring", True] == "taken"
          and o["Keepalive_Check", False] == o["my-bell", False] == "left out", o)
    oc = rules(before)
    check("CONTROL (must FAIL it): before, each was left out, and the built-in kind acted by its defaults", all(oc[n, False] == "left out" for n in NEAR), oc)

    claude = os.environ.get("FERRY_REAL_CLAUDE")
    if claude:
        print("REAL")
        v = subprocess.run([claude, "--version"], capture_output=True, text=True).stdout.strip()
        o = real(claude, REPO, "real")
        check(f"Claude Code {v}: a helper marks: refused, it reads so itself, nothing of the mind's is private; then the mind marks its own turn: applied to that",
              o["after the helper"] == 0 and o["the helper could read it"] and o["receipts"] == [("private", "refused:subagent"), ("private", "applied")] and o["after the mind"] >= 2, o)
        check("... and marked in the turn it was told in: waits, then applied to that turn", o["the turn it was told in"][0] == ["queued"] and o["the turn it was told in"][1].startswith("applied: 1 turn (the one it was asked in)"), o)
        o = real(claude, before, "real-before", before=True)
        check("CONTROL (must FAIL it): before, the helper's command marked the mind's turn", o["after the helper"] >= 2 and o["receipts"] == [("private", "applied")], o)
    else:
        print("REAL not run: set FERRY_REAL_CLAUDE to a claude binary")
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
