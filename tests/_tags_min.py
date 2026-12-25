"""Shared harness for the stage-4 `minimal` review suites (test_tags_minimal_review.py,
test_tags_minimal_plumbing.py): a REAL proxy (python3 server.py) against _tags_proxy's recording
stub, driven the way a mind drives it. The evidence is what the stub RECEIVED and the proxy's
own files (metrics.csv, tags.json, tags.receipts.jsonl), never what the proxy says about itself.

The governing rule these suites test: a human's words must NEVER reach a minimal body. Human
text here is SYNTHETIC (HUMAN below); Claude Code's injected blocks are represented by their
literal tag names as data.

Controls are taken from HISTORY: `before(name, needle, rel)` is the parent of the commit that
introduced `needle` into `rel` (git log -S; HEAD while the fix is uncommitted), never a branch
name. Hark, 2026-12-19 (stage-4 adversarial review).
"""
import json
import re
import sys
import urllib.error
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
from _tags_s3 import Mind, Checker, honest, work  # noqa: E402,F401

KA = fx.KEEPALIVE["prompt"]
KCMD = fx.KEEPALIVE["reply_command"]
# The heartbeat's one in-loop command, both ways: `command_exact` (stage-4 review M3) and a
# literal anchored `command_regex`, so the SAME config loads on a tree from before M3 (whose
# ferry_config requires a command_regex for Bash) and on this one.
LOOP_BASH = {"tool": "Bash", "command_regex": "^" + re.escape(KCMD) + "$", "command_exact": [KCMD]}
HB = {"name": "heartbeat",
      "match": {"role": "user", "text_prefix": ["[keepalive check]"], "only_content": True, "reply_tools": "any"},
      "policy": "minimal", "context": ["for:heartbeat"], "loop_tools": [LOOP_BASH]}
KEEP = {"name": "keepalive-check", "prompt": KA}
# Synthetic human text: a message the mind must read on FULL context.
HUMAN = "Sam (synthetic): STOP. Do not push the branch; reply to me first."
NEEDLE = "Sam (synthetic): STOP"
MAIL = "from sam (synthetic): dinner moved to nine"


def block(ks, rules=None, **kw):
    b = {"enabled": True, "kill_switch": str(ks), "capacity_margin_tokens": 1000, "set_op_max_per_window": 50,
         "rules": rules if rules is not None else [KEEP, HB]}
    b.update(kw)
    return b


# ---- builders ---------------------------------------------------------------------------------
def u(t):
    return {"role": "user", "content": [{"type": "text", "text": t}]}


def ub(*ts):
    return {"role": "user", "content": [{"type": "text", "text": t} for t in ts]}


def a(t):
    return {"role": "assistant", "content": [{"type": "text", "text": t}]}


def use(tid, cmd=KCMD, **kw):
    return {"role": "assistant", "content": [{"type": "tool_use", "id": tid, "name": "Bash",
                                              "input": dict({"command": cmd, "description": "d"}, **kw)}]}


def tool(tid, name, inp):
    return {"role": "assistant", "content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}


def result(tid, out="age_s=14"):
    return {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": out}]}


def reminder(text):
    """Claude Code's injected block, as data."""
    return f"<system-reminder>The user sent the following message:\n{text}\n</system-reminder>"


GUIDE = [u("PILOTS-GUIDE: a keepalive is answered with one stat and one short line."), a("Understood the pilots guide.")]


# ---- the wire -----------------------------------------------------------------------------------
def nrows(m):
    return sum(1 for r in tp.rows_of(m.data) if r["event"] in ("request", "error", "probe"))


def send(m, session=None, headers=None, pl=None):
    """-> the last non-count_tokens body the stub received for this send (or None)."""
    pl, session = pl if pl is not None else fx.payload(m.hist), session or getattr(m, "session", "s")
    b, n0 = len(m.rec.got), nrows(m)
    try:
        tp.send(m.px.port, pl, session=session, extra_headers=headers)
    except urllib.error.HTTPError:
        pass
    tp.wait_until(lambda: nrows(m) > n0, timeout=20)
    g = [x for x in m.rec.got[b:] if "count_tokens" not in x["path"]]
    return g[-1] if g else None


def setup(m, session="s"):
    """Base history, tag GUIDE for:heartbeat, the consuming request. -> the op's status code."""
    m.hist = work(4, "w", 600) + GUIDE + work(2, "x", 600) + [u("tag please")]
    send(m, session)
    oid = m.queue("add", "for:heartbeat", "--grep", "PILOTS-GUIDE")[0]
    m.hist += [a("queued"), u("carry on")]
    send(m, session)
    m.hist += [a("ok")]
    return m.status(oid)[0]


def close(m, tag, session="s"):
    """End the open group: the closing reply, a new work turn (sent), its reply."""
    m.hist += [a("fresh"), u(f"work {tag}")]
    send(m, session)
    m.hist += [a("ok")]


def on_body(g, needle):
    return g is not None and needle in json.dumps(g["messages"], ensure_ascii=False)


def is_minimal(g, m):
    """The stub's body is a minimal one: it starts with the working set (GUIDE), where a FULL
    body (overlaid or not) starts with the client's first page."""
    return (g is not None and bool(g["messages"]) and g["messages"][0] == json.loads(json.dumps(GUIDE[0]))
            and g["messages"][0] != json.loads(json.dumps(m.hist[0])))


def last_req(m):
    rr = [r for r in tp.rows_of(m.data) if r["event"] == "request"]
    return rr[-1] if rr else {}


def min_notes(m):
    return [r.get("note") or "" for r in m.tag_rows("minimal")]


def receipts_min(m):
    return [r for r in (m.side().get("receipts") or []) if r.get("op") == "minimal"]


def before(root, name, needle, rel):
    """The tree before the fix that introduced `needle` into `rel`, from HISTORY."""
    return tp.history_tree_before(root, name, needle, rel)
