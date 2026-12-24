"""Shared builders for the tags rule suites (test_tags_rules.py, test_tags_discard.py).

Every ring, canary, launch and keepalive text here is ASSEMBLED FROM THE CAPTURED
FIXTURES under tests/fixtures/tags/ (card T2: derived from a forwarded request
body, never typed):
  * ring_api_form.json   preface, open tag (example + pattern), body (example +
                         pattern), close tag, the VERSIONED harness tail;
  * chassis_kinds.json   the two launch text variants, the canary body pattern;
  * keepalive_forge.json Forge's real prompt and the three group shapes.
A variant (another from-name, another sender, a nonce) is a SUBSTITUTION into the
captured example, so what the regex is tested against is the capture with one
field changed, not a sentence someone remembered.

The in-process harness is test_tags_core.py's: a Rows metrics stand-in, an Alarms
collector, make() / turn() driving classify -> resolve -> mark_seen in the
handler's order, with the hashes from pagekey exactly as server.py computes them.
"""
import copy
import json
import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "proxy"))
import ferry_tags as ft  # noqa: E402
import metrics as mx  # noqa: E402
from pagekey import hash_messages  # noqa: E402

FIXDIR = REPO / "tests" / "fixtures" / "tags"
FORM = json.loads((FIXDIR / "ring_api_form.json").read_text(encoding="utf-8"))["api_form"]
CHASSIS = json.loads((FIXDIR / "chassis_kinds.json").read_text(encoding="utf-8"))
KEEPALIVE = json.loads((FIXDIR / "keepalive_forge.json").read_text(encoding="utf-8"))
CAPTURED = json.loads((FIXDIR / "ring_captured.json").read_text(encoding="utf-8"))["ring_user_message"]

PREFACE = FORM["preface"]
OPEN_EXAMPLE = FORM["open_tag_example"]
BODY_EXAMPLE = FORM["body_example"]
CLOSE = FORM["close_tag"]
TAIL = FORM["harness_tail"]
TAIL_VERSION = FORM["harness_tail_version"]
CAPTURED_FROM_NAME = re.search(r'from-name="([^"]+)"', OPEN_EXAMPLE).group(1)      # hacs-ringer-1d
CAPTURED_IDS = re.search(r"\(ids: (\d+)\)", BODY_EXAMPLE).group(1)
CAPTURED_SENDER = re.search(r"from (\S+)\.", BODY_EXAMPLE).group(1)                 # hark
LAUNCH_TEXTS = CHASSIS["kinds"]["chassis-launch"]["user_text_variants"]
CANARY_BODY_PATTERN = CHASSIS["kinds"]["chassis-canary"]["user_body_pattern"]
TOOLS_MAIN = [{"name": f"tool{i}", "description": "t", "input_schema": {"type": "object", "properties": {}}}
              for i in range(187)]


# ---- texts, by substitution into the capture -------------------------------------------------
def open_tag(from_name=CAPTURED_FROM_NAME):
    assert f'from-name="{CAPTURED_FROM_NAME}"' in OPEN_EXAMPLE
    return OPEN_EXAMPLE.replace(f'from-name="{CAPTURED_FROM_NAME}"', f'from-name="{from_name}"')


def ring_body(channel="hacs", ids=CAPTURED_IDS, sender=CAPTURED_SENDER, n=1):
    b = BODY_EXAMPLE.replace("[doorbell] hacs: 1 new", f"[doorbell] {channel}: {n} new")
    b = b.replace(f"from {CAPTURED_SENDER}.", f"from {sender}.").replace(f"(ids: {CAPTURED_IDS})", f"(ids: {ids})")
    return b


def ring_text(body=None, from_name=CAPTURED_FROM_NAME, tail=TAIL, preface=PREFACE):
    """preface + open tag + body + close tag + harness tail: the forwarded form."""
    return preface + open_tag(from_name) + (body if body is not None else ring_body()) + CLOSE + tail


def canary_body(nonce="canary-amber-fox-4242"):
    """The canary body from the fixture's PATTERN with the nonce substituted."""
    body = CANARY_BODY_PATTERN.replace(r"canary-[a-z]+-[a-z]+-\d{4}", nonce).replace(r"\.", ".")
    assert re.fullmatch(CANARY_BODY_PATTERN, body), body
    return body


def canary_text(nonce="canary-amber-fox-4242", from_name=CAPTURED_FROM_NAME, tail=TAIL, wrapped=True):
    if not wrapped:
        return canary_body(nonce)
    return PREFACE + open_tag(from_name) + canary_body(nonce) + CLOSE + tail


def user(text):
    return {"role": "user", "content": [{"type": "text", "text": text}]}


def assistant(text):
    return {"role": "assistant", "content": [{"type": "text", "text": text}]}


def tool_use(tid, name, **inp):
    return {"type": "tool_use", "id": tid, "name": name, "input": inp}


def tool_result(tid, content):
    return {"type": "tool_result", "tool_use_id": tid, "content": content}


# ---- groups ------------------------------------------------------------------------------------
def ring_group(nonce, channel="hacs", from_name=CAPTURED_FROM_NAME, tail=TAIL, reply=None, preface=PREFACE,
               sender=CAPTURED_SENDER):
    """A closed 2-message ring group; `nonce` goes into the body's ids field and the reply;
    `sender` is the body's senders string ("cairn-2001, lupo")."""
    return [user(ring_text(ring_body(channel, ids=nonce, sender=sender), from_name, tail, preface)),
            assistant(reply if reply is not None else f"Noted ({nonce}).")]


def ring_read_group(nonce):
    """A ring whose reply USED A TOOL (hacs read): user / assistant tool_use / user tool_result / assistant."""
    tid = f"toolu_read_{nonce}"
    return [user(ring_text(ring_body(ids=nonce))),
            {"role": "assistant", "content": [tool_use(tid, "Bash", command=f"hacs read {nonce}", description="read")]},
            {"role": "user", "content": [tool_result(tid, f"from hark: please look at ferry ({nonce})")]},
            assistant(f"Read hark's note ({nonce}); on it.")]


def ring_bundled_group(nonce, extra="\nAlso, when you have a moment: is the deploy done?"):
    return [user(ring_text(ring_body(ids=nonce)) + extra), assistant(f"Noted ({nonce}); deploy is done.")]


def ring_with_tool_result_group(nonce, tid):
    """A ring delivered MID-TURN: the user message carries the tool_result the model is waiting
    for AND the ring text (Forge's smaller point). The preceding assistant tool_use is the
    caller's to supply; this is the 2 messages from the result on."""
    return [{"role": "user", "content": [tool_result(tid, "ok"), {"type": "text", "text": ring_text(ring_body(ids=nonce))}]},
            assistant(f"Tool done; noted ({nonce}).")]


def canary_group(nonce, **kw):
    return [user(canary_text(nonce, **kw)), assistant(nonce)]


def launch_group(variant=0, reply="Launched; standing by.", rearm=False):
    if rearm:                                   # Cairn's rewrite: the reply carries a run_in_background Bash
        tid = f"toolu_launch_{variant}"
        return [user(LAUNCH_TEXTS[variant]),
                {"role": "assistant", "content": [tool_use(tid, "Bash", command="bash ~/.hacs-doorbell-keepalive.sh",
                                                           run_in_background=True, timeout=7200000)]},
                {"role": "user", "content": [tool_result(tid, "Command running in background with ID: b1")]},
                assistant(reply)]
    return [user(LAUNCH_TEXTS[variant]), assistant(reply)]


def keepalive_group(reply=None):
    g = copy.deepcopy(KEEPALIVE["group_plain"])
    if reply is not None:
        g[3]["content"][0]["text"] = reply
    return g


def keepalive_rearmed_group():
    return copy.deepcopy(KEEPALIVE["group_rearmed_keep"])


def keepalive_double_group(extra=""):
    """Two byte-identical copies of the prompt in ONE user message (two crons fired together)."""
    g = keepalive_group()
    g[0] = copy.deepcopy(KEEPALIVE["user_two_copies_same_message"])
    if extra:
        g[0]["content"][0]["text"] += extra
    return g


def keepalive_found_mail_group():
    """stat, then `hacs read`: a second tool_use. Six messages, closed."""
    g = keepalive_group()
    tid = "toolu_fx_keepalive_read"
    return g[:3] + [
        {"role": "assistant", "content": [tool_use(tid, "Bash", command="hacs read 1797138855841719", description="read")]},
        {"role": "user", "content": [tool_result(tid, "from lupo: dinner at eight")]},
        assistant("Lupo wrote: dinner at eight. Keepalive fresh."),
    ]


def keepalive_two_tools_group():
    """stat AND a second tool in the SAME assistant message (two tool_use blocks)."""
    g = keepalive_group()
    tid2 = "toolu_fx_keepalive_ls"
    g[1]["content"].append(tool_use(tid2, "Bash", command="ls ~/.hacs-doorbell", description="list"))
    g[2]["content"].append(tool_result(tid2, "keepalive.last"))
    return g


def slab(n, tag="turn", start=0):
    out = []
    for i in range(start, start + n):
        out.append({"role": "user", "content": f"{tag} {i}: " + ("lorem ipsum " * 20)})
        out.append(assistant(f"reply {tag} {i}"))
    return out


def event(text):
    return [user(text)]


def payload(messages, tools=TOOLS_MAIN, system=True, model="claude-opus-5-5"):
    p = {"model": model, "max_tokens": 16, "stream": True, "tools": tools, "messages": messages}
    if system:
        p["system"] = [{"type": "text", "text": "sys"}]
    return p


# ---- the in-process harness -------------------------------------------------------------------
class Rows:
    """A MetricsWriter stand-in: every row kept, `tag` rows through metrics.tag_row."""
    def __init__(self):
        self.rows = []

    def row(self, event, session=None, stream_key=None, **fields):
        self.rows.append(dict(fields, event=event, session=session))

    def of(self, event):
        return [r for r in self.rows if r["event"] == event]

    def tags(self, op):
        return [r for r in self.of("tag") if f"op={op}" in (r.get("note") or "")]


class Alarms:
    def __init__(self):
        self.raised = []

    def __call__(self, why, **d):
        self.raised.append((why, d))


def block_for(root, **extra):
    # The switch's DIRECTORY exists, as on an armed box (pin-rollout fix 3): with it missing,
    # ferry-canary prints `TAGS kill-switch-unarmed`, which suites asserting "no tags line"
    # on a healthy layer would read as a tags problem. The switch FILE is never made here.
    (Path(root) / "fleet").mkdir(parents=True, exist_ok=True)
    b = {"enabled": True, "kill_switch": str(Path(root) / "fleet" / "tags-kill-switch"),
         "rules": [{"name": "keepalive-check", "prompt": KEEPALIVE["prompt"]}]}
    b.update(extra)
    return b


def make(root, name, cls=ft.Tags, block=None, **kw):
    data = Path(root) / name
    data.mkdir(parents=True, exist_ok=True)
    rows, alarms = Rows(), Alarms()
    t = cls(block or block_for(root), str(data), metrics=rows, tag_row=mx.tag_row, raise_alarm=alarms,
            flush_seconds=0, **kw)
    return t, data, rows, alarms


def turn(t, messages, *, session="sess-rules", agent=None, tools=TOOLS_MAIN, system=True,
         path="/v1/messages?beta=true", status=200, model="claude-opus-5-5", validate=lambda w: w):
    """classify -> resolve -> mark_seen, the handler's three hook calls in order.
    -> (decision, wire or None)."""
    hashes = hash_messages(messages)
    headers = {"x-claude-code-session-id": session}
    if agent:
        headers["x-claude-code-agent-id"] = agent
    d = t.classify(messages, hashes, path, headers, payload(messages, tools, system, model))
    wire = t.resolve(d, messages, validate) if d.live else None
    t.mark_seen(d, status)
    return d, wire


def key_of(messages, idx):
    """The page key server-side: <hash>.<ordinal of that hash in the request>."""
    return ft.Tags.page_keys_of(hash_messages(messages))[idx]


def idx(messages, msg):
    """Index by IDENTITY (list.index compares by value: two plain keepalive prompts are equal)."""
    for i, m in enumerate(messages):
        if m is msg:
            return i
    raise ValueError("message not in list")


def on_wire(wire, msg):
    return wire is not None and any(w is msg for w in wire)


def identity_ok(wire, raw):
    return wire is not None and all(any(w is r for r in raw) for w in wire)


def alternates(wire):
    return ft.alternates(wire)
