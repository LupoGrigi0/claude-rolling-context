"""Shared harness for the ferry-tags STAGE 3 suites (test_tags_sets.py, test_tags_yeet.py,
test_tags_priority.py): a REAL proxy (python3 server.py) against _tags_proxy's recording
stub upstream, driven the way a mind drives it -- send the history, run proxy/ferry_tag.py
from "the Bash tool" (a subprocess), send the next request, read `status`.

The evidence is always what the stub RECEIVED (Recorder.got), what the archive holds,
what bin/ferry-fetch returns for a pointer, and the proxy's own files (tags.json,
tags.receipts.jsonl, metrics.csv). Builders make closed groups with nonces so a page
can be found on the wire, in the archive and in a prefix by grep.

Nothing here reads outside its temp root and the repo. Hark, 2026-12-19.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402

FRAME_TOOLS = fx.TOOLS_MAIN
FRAME_CHARS = sum(len(json.dumps(t)) for t in FRAME_TOOLS) + len("sys")


def payload(messages):
    return fx.payload(messages)


def honest(msgs):
    """input_tokens a fake upstream reports: chars/4 of the message CONTENT it received
    (json of each message's content, the tags layer's documented `est`) plus the frame."""
    return (sum(len(json.dumps(m.get("content", ""), ensure_ascii=False)) for m in msgs) + FRAME_CHARS) // 4


# ---- builders -----------------------------------------------------------------------------
def user(text):
    return {"role": "user", "content": text}


def asst(text):
    return {"role": "assistant", "content": [{"type": "text", "text": text}]}


def work(n, tag, chars=1100):
    """n closed 2-page groups (user / assistant text)."""
    out = []
    for i in range(n):
        out.append(user(f"{tag}-{i} " + ("lorem ipsum " * (chars // 12))))
        out.append(asst(f"ok {tag}-{i}"))
    return out


def table_group(i, beacon=None, chars=420):
    """A closed 4-page DnD table-read group: user / assistant(tool_use Read) /
    user(tool_result) / assistant reply. `beacon` rides in the tool_result."""
    tid = f"toolu_dnd_{i:04d}"
    body = f"TABLE-{i} " + ("the goblin rolls a d20 " * (chars // 23))
    if beacon:
        body += f" {beacon}"
    return [user(f"table read {i}: what does the map say?"),
            {"role": "assistant", "content": [{"type": "text", "text": "reading the table"},
                                              {"type": "tool_use", "id": tid, "name": "Read",
                                               "input": {"file_path": f"/srv/dnd/table-{i}.md"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": body}]},
            asst(f"the party learns secret {i}")]


def pairs_ok(wire):
    """Every tool_result answers a tool_use of the IMMEDIATELY preceding message, every
    tool_use is answered, roles alternate: the shape the API enforces."""
    for i, m in enumerate(wire):
        if i and m.get("role") == wire[i - 1].get("role"):
            return False
        c = m.get("content")
        res = {b.get("tool_use_id") for b in (c if isinstance(c, list) else [])
               if isinstance(b, dict) and b.get("type") == "tool_result"}
        if res:
            pc = wire[i - 1].get("content") if i else None
            uses = {b.get("id") for b in (pc if isinstance(pc, list) else [])
                    if isinstance(b, dict) and b.get("type") == "tool_use"}
            if not res <= uses:
                return False
    for i, m in enumerate(wire[:-1]):
        c = m.get("content")
        uses = {b.get("id") for b in (c if isinstance(c, list) else [])
                if isinstance(b, dict) and b.get("type") == "tool_use"}
        if uses:
            nc = wire[i + 1].get("content")
            res = {b.get("tool_use_id") for b in (nc if isinstance(nc, list) else [])
                   if isinstance(b, dict) and b.get("type") == "tool_result"}
            if not uses <= res:
                return False
    return True


def find_run(wire, group):
    for i in range(len(wire) - len(group) + 1):
        if wire[i:i + len(group)] == group:
            return i
    return None


def is_subsequence(wire, raw):
    """Every wire message equals a raw message, in order (nothing inserted, nothing composed)."""
    j = 0
    for m in wire:
        while j < len(raw) and raw[j] != m:
            j += 1
        if j == len(raw):
            return False
        j += 1
    return True


def contains(wire, text):
    return any(text in json.dumps(m, ensure_ascii=False) for m in wire)


def summary_of(wire):
    c = wire[0].get("content") if wire else None
    return c if isinstance(c, str) and "→ archive_" in c else ""


# ---- the mind's side ----------------------------------------------------------------------
class Mind:
    """One proxy + the client's history + the CLI. `send()` ships the history as it is."""

    def __init__(self, root, name, block, rec, procs, tree=REPO, trigger=200000, target=60000, env=None):
        self.root, self.name, self.rec, self.tree = Path(root), name, rec, Path(tree)
        self.block, self.procs, self.trigger, self.target = block, procs, trigger, target
        self.env = dict({"ROLLING_CONTEXT_MIN_INTERVAL": "0", "ROLLING_CONTEXT_MAX_CYCLES": "50"}, **(env or {}))
        self.px = tp.start_proxy(root, name, block, rec.port, procs, tree=tree, trigger=trigger,
                                 target=target, extra_env=self.env)
        self.data = self.px.data
        self.hist = []

    def restart(self, env=None):
        self.px.stop()
        self.px = tp.start_proxy(self.root, self.name, self.block, self.rec.port, self.procs, tree=self.tree,
                                 data=self.data, trigger=self.trigger, target=self.target,
                                 extra_env=dict(self.env, **(env or {})))

    def send(self, session="sess-s3"):
        tp.send(self.px.port, payload(self.hist), session=session)
        return self.rec.last["messages"]

    def cli(self, *args):
        r = subprocess.run([sys.executable, str(self.tree / "proxy" / "ferry_tag.py"), "--data", str(self.data), *args],
                           capture_output=True, text=True, timeout=60)
        if os.environ.get("CLAUDE_CODE_SESSION_ID") and args[0] != "status" and "\nqueued op-" in "\n" + r.stdout:
            self.hist += tp.ran(r.stdout, args)                 # a suite that says which conversation it is in: the answer stands in it
        return r.returncode, r.stdout + r.stderr

    def queue(self, *args):
        rc, out = self.cli(*args)
        oid = tp.queued_id(out) if rc in (0, 5, 6) else None      # (5, 6: queued, with a warning about tags ahead)
        return oid, (rc, out)

    def status(self, oid):
        rc, out = self.cli("status", oid)
        try:
            rec = json.loads(next(x for x in out.splitlines() if x.startswith("{")))
        except (ValueError, IndexError, StopIteration):
            rec = {"raw": out}
        return rc, rec

    def side(self):
        p = self.data / "tags.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def receipts(self, oid=None):
        p = self.data / "tags.receipts.jsonl"
        rows = [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()] if p.exists() else []
        return [r for r in rows if oid is None or r.get("op_id") == oid]

    def rows(self, event=None):
        return [r for r in tp.rows_of(self.data) if event is None or r["event"] == event]

    def tag_rows(self, op=None):
        return [r for r in self.rows("tag") if op is None or (r.get("note") or "").startswith(f"op={op};")]

    def archive_lines(self):
        out = []
        ad = self.data / "archive"
        for f in sorted(ad.glob("archive_*.jsonl")) if ad.is_dir() else []:
            out.extend(f.read_text(encoding="utf-8").splitlines())
        return out

    def archive_hits(self, text):
        return sum(1 for ln in self.archive_lines() if text in ln)

    def fetch(self, pointer):
        r = subprocess.run([sys.executable, str(REPO / "bin" / "ferry-fetch"), "--json", str(pointer)],
                           capture_output=True, text=True, env=dict(os.environ, FERRY_DATA=str(self.data)))
        try:
            return [{"role": x["role"], "content": x["content"]} for x in json.loads(r.stdout)]
        except Exception:
            return None

    def curations(self):
        return tp.curations(self.data, self.root / self.name / "debug.log")

    def reconcile(self):
        r = subprocess.run([sys.executable, str(REPO / "tools" / "reconcile-archive.py"), "--data",
                            str(self.data.parent)], capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def stop(self):
        self.px.stop()


class Checker:
    finding = staticmethod(tp.finding)                    # an unproven clause: printed, never counted

    def __init__(self):
        self.passed = self.failed = 0

    def __call__(self, desc, cond, ctx=None):
        if cond:
            self.passed += 1
            print(f"  ok   {desc}")
        else:
            self.failed += 1
            print(f"  FAIL {desc}" + (f"  ({str(ctx)[:600]})" if ctx is not None else ""))
        return bool(cond)
