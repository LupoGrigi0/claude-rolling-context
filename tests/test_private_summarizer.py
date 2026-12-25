#!/usr/bin/env python3
"""A private page is NEVER sent to a summarizer (Lupo decided, 2026-12-19; Crossing's and
Forge's recommendation).

Ferry mode (ROLLING_CONTEXT_CURATION=ferry) sends no page text to any model: it archives and
indexes. Every OTHER value of ROLLING_CONTEXT_CURATION (unset, "summarize", anything not
"ferry") summarizes with a model, by one of four routes in proxy/compressor.py compress():

  native            no summarizer config: the session's own request cloned up to the cut
                    (_summarize_native) -> the upstream, /v1/messages, stream
  native-fallback   native against a non-Anthropic host that refuses it: one flattened
                    retry (_messages_to_text -> _summarize_flattened) to the same host
  flat-anthropic    ROLLING_CONTEXT_SUMMARIZER_URL/KEY: the flattened prompt -> /v1/messages
  flat-openai       ..._FORMAT=openai: the flattened prompt -> /v1/chat/completions

Each route runs here through a REAL proxy (tests/_tags_proxy.start_proxy, curation mode
overridden to a non-ferry value) against a stub that is BOTH the upstream and the summarizer
and RECORDS every request body it receives: the evidence is the receiver's record.

For every route:
  * a beaconed private page (a user page, an assistant page, a tool_use and its tool_result,
    bound private in tags.json, the stage-2b store read only): the beacon is in NO request the
    summarizer received and NOT in the resulting prefix; each private page's place in the
    summarizer input and in the prefix is `[private, N tokens] → ptr`; every pointer resolves
    with bin/ferry-fetch to the page (beacon in the archived record, "private": true); the
    public page beside it IS in the summarizer input (the grep can see page text).
  * FAIL CLOSED: tags.json unreadable (invalid JSON; chmod 000; bindings that make the
    decision raise; missing while a private archive record proves it existed): no text of
    ANY page reaches the summarizer; the evicted pages are `[private, N tokens] → ptr`.
  * no private bindings (no tags.json; a tags.json with none): the summarizer's request body
    is BYTE-IDENTICAL to the pre-fix tree's for the same history, and so is the prefix.
  * CONTROL: the pre-fix tree, taken from HISTORY (the parent of the commit that added
    `_mask_private_for_summarizer`, found with git log -S), sends the beacon to the
    summarizer. Without git history the control cannot look: that is a FAIL, not a skip.

Synthetic text only. Temp dirs removed on success.
"""
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import tarfile
import io
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import _tags_proxy as tp  # noqa: E402
import pagekey  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:600]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-private-summarizer-"))
PROCS = []
SYMBOL = "_mask_private_for_summarizer"

# ---- the stub: upstream AND summarizer, recording every body ----------------------------
NATIVE_MARK = "Act as a context compressor"
FLAT_MARK = "You are a context compressor"
SUMTEXT = "SUMMARY-FROM-STUB: a timeline of the earlier work."
FLAG = {"over": False, "native_fail": False}
TRIG, TARG = 10000, 6000


def is_summarizer(path, body):
    if "chat/completions" in path:
        return True
    msgs = body.get("messages") or []
    if not msgs:
        return False
    last = msgs[-1].get("content")
    return isinstance(last, str) and (NATIVE_MARK in last or (len(msgs) == 1 and FLAT_MARK in last))


def tool_pairing_error(msgs):
    """What Anthropic answers 400 to: a tool_result whose tool_use is not in the message
    just before it, or a tool_use (not in the last message) with no result in the next."""
    for i, m in enumerate(msgs or []):
        c = m.get("content")
        if not isinstance(c, list):
            continue
        uses = {b.get("id") for b in c if isinstance(b, dict) and b.get("type") == "tool_use"}
        res = {b.get("tool_use_id") for b in c if isinstance(b, dict) and b.get("type") == "tool_result"}
        pc = msgs[i - 1].get("content") if i else None
        prev = {b.get("id") for b in (pc if isinstance(pc, list) else [])
                if isinstance(b, dict) and b.get("type") == "tool_use"}
        if res - prev:
            return f"orphaned tool_result {sorted(res - prev)} at message {i}"
        if uses and i + 1 < len(msgs):
            nxt = msgs[i + 1].get("content")
            have = {b.get("tool_use_id") for b in (nxt if isinstance(nxt, list) else [])
                    if isinstance(b, dict) and b.get("type") == "tool_result"}
            if uses - have:
                return f"tool_use {sorted(uses - have)} at message {i} has no result"
    return None


class Stub:
    def __init__(self):
        self.got = []           # {path, raw, body, summ}
        self.bad = []           # (path, why): requests answered 400 for broken tool pairing
        rec = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def reply(self, status, body, ctype):
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.reply(200, b'{"data": []}', "application/json")

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                try:
                    body = json.loads(raw)
                except ValueError:
                    body = {}
                summ = is_summarizer(self.path, body)
                why = tool_pairing_error(body.get("messages")) if isinstance(body, dict) else None
                if why:
                    rec.bad.append((self.path, why))
                    return self.reply(400, b'{"type":"error","error":{"message":"tool pairing"}}',
                                      "application/json")
                rec.got.append({"path": self.path, "raw": raw, "body": body, "summ": summ})
                if "count_tokens" in self.path:
                    return self.reply(200, b'{"input_tokens": 4242}', "application/json")
                if "chat/completions" in self.path:
                    return self.reply(200, json.dumps({"choices": [{"message": {"content": SUMTEXT}}]}).encode(),
                                      "application/json")
                if summ and body.get("stream"):
                    if FLAG["native_fail"]:
                        return self.reply(400, b'{"type":"error","error":{"message":"no native here"}}',
                                          "application/json")
                    ev = [{"type": "message_start", "message": {"usage": {"input_tokens": 10}}},
                          {"type": "content_block_delta", "delta": {"type": "text_delta", "text": SUMTEXT}},
                          {"type": "message_stop"}]
                    return self.reply(200, "".join(f"data: {json.dumps(e)}\n\n" for e in ev).encode(),
                                      "text/event-stream")
                if summ:
                    return self.reply(200, json.dumps({"content": [{"type": "text", "text": SUMTEXT}]}).encode(),
                                      "application/json")
                msgs = body.get("messages") or []
                toks = max(TRIG + 500, len(json.dumps(msgs)) // 4) if FLAG["over"] else 1000
                ev = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant",
                       "model": "m", "content": [], "usage": {"input_tokens": toks, "output_tokens": 1}}},
                      {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
                      {"type": "message_stop"}]
                self.reply(200, "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev).encode(),
                           "text/event-stream")

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def summ(self):
        return [g for g in self.got if g["summ"]]


stub = Stub()
URL = f"http://127.0.0.1:{stub.port}"

# ---- the history (synthetic) ------------------------------------------------------------
BEACON = "BEACON" + secrets.token_hex(8)
TOOLNAME = "gmail_read_from_BEACON" + secrets.token_hex(6)   # a tool NAME that names a person
PUBLIC = "PUBLIC" + secrets.token_hex(8)
MARKS = []          # one unique marker per page (fail-closed: none may reach the summarizer)


def mark():
    m = "PG" + secrets.token_hex(6)
    MARKS.append(m)
    return m


def plain(n, chars=560):
    out = []
    for _ in range(n):
        out.append({"role": "user", "content": f"{mark()} " + ("lorem ipsum " * (chars // 12))})
        out.append({"role": "assistant", "content": [{"type": "text", "text": f"ok {mark()}"}]})
    return out


PRIV = [{"role": "user", "content": f"{BEACON} {mark()} the game master's notes for tonight " + "q" * 240},
        {"role": "assistant", "content": [{"type": "text", "text": f"{BEACON} {mark()} noted, kept to myself"},
                                          {"type": "tool_use", "id": "toolu_priv1", "name": TOOLNAME,
                                           "input": {"command": f"echo {BEACON} {mark()}"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_priv1",
                                      "content": f"{BEACON} {mark()} the secret output"}]},
        {"role": "assistant", "content": [{"type": "text", "text": f"{BEACON} {mark()} done"}]}]
PUB = [{"role": "user", "content": f"{PUBLIC} {mark()} the shared plan for tonight " + "p" * 240},
       {"role": "assistant", "content": [{"type": "text", "text": f"shared plan noted {mark()}"}]}]
MIX = [{"role": "assistant", "content": [{"type": "text", "text": f"checking {mark()}"},
                                         {"type": "tool_use", "id": "toolu_mix1", "name": "lookup_public",
                                          "input": {"q": f"{mark()}"}}]},
       {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_mix1",
                                     "content": f"{BEACON} {mark()} a private result of a public call"}]}]
HIST = plain(2) + PRIV + PUB + MIX + plain(16) + [{"role": "user", "content": f"event {mark()}"}]
P0 = 4                                    # PRIV occupies HIST[4:8]


def page_keys(msgs):
    seen, keys = {}, []
    for h in pagekey.hash_messages(msgs):
        seen[h] = seen.get(h, 0) + 1
        keys.append(f"{h}.{seen[h]}")
    return keys


def store(bindings):
    return {"schema": "ferry-tags/1", "ledger": {}, "elements": {}, "bindings": bindings, "sets": {}, "kinds": {}}


KEYS = page_keys(HIST)
PRIVATE_STORE = store({KEYS[P0 + i]: {"private": True, "tokens_est": 50, "pointers": []}
                       for i in (0, 1, 2, 3, 7)})          # PRIV, and MIX's result (HIST[P0+7])
PINNED_STORE = json.loads(json.dumps(PRIVATE_STORE))      # PRIV is pinned too (docs/PRIVATE-PINS.md); no pin rides in these modes
for _k in KEYS[P0:P0 + 4]:
    PINNED_STORE["bindings"][_k].update(tags=["private", "pinned"], pin=KEYS[P0])
PINNED_STORE["pins"] = {KEYS[P0]: {"keys": KEYS[P0:P0 + 4], "tokens_est": 200, "pointer": None, "sent_to": "127.0.0.1"}}
NOPRIV_STORE = store({KEYS[P0 + 4]: {"pinned": True, "tokens_est": 50, "pointers": []}})

MODES = {
    "native": ({"ROLLING_CONTEXT_CURATION": ""}, False),
    "native-fallback": ({"ROLLING_CONTEXT_CURATION": "summarize"}, True),
    "flat-anthropic": ({"ROLLING_CONTEXT_CURATION": "", "ROLLING_CONTEXT_SUMMARIZER_URL": URL,
                        "ROLLING_CONTEXT_SUMMARIZER_KEY": "test-key"}, False),
    "flat-openai": ({"ROLLING_CONTEXT_CURATION": "summarize", "ROLLING_CONTEXT_SUMMARIZER_URL": URL,
                     "ROLLING_CONTEXT_SUMMARIZER_FORMAT": "openai", "ROLLING_CONTEXT_MODEL": "stub-model"}, False),
}
BASE_ENV = {"ROLLING_CONTEXT_MIN_INTERVAL": "0", "ROLLING_CONTEXT_MAX_CYCLES": "50"}


def payload(msgs):
    return {"model": "claude-opus-4-1", "max_tokens": 64, "stream": True, "messages": msgs}


def run(name, mode, tree=REPO, plant=None):
    """One curation in `mode` from `tree`: plant(data) prepares FERRY_DATA, one request over
    the trigger, wait for the summarizer request, then the next turn until the prefix is
    injected. -> {summ: [raw bodies], prefix: str|None, data}."""
    env, native_fail = MODES[mode]
    data = root / name / "ferry-data"
    data.mkdir(parents=True, exist_ok=True)
    if plant:
        plant(data)
    n0 = len(stub.got)
    FLAG["native_fail"] = native_fail
    px = tp.start_proxy(root, name, None, stub.port, PROCS, tree=tree, trigger=TRIG, target=TARG,
                        extra_env=dict(BASE_ENV, **env), data=data)
    S = f"sess-{name}"
    try:
        FLAG["over"] = True
        tp.send(px.port, payload(HIST), session=S)
        FLAG["over"] = False
        tp.wait_until(lambda: any(g["summ"] for g in stub.got[n0:]), timeout=30)
        prefix = None
        h = HIST + [{"role": "assistant", "content": [{"type": "text", "text": "ok next"}]},
                    {"role": "user", "content": "next turn"}]
        for _ in range(40):
            time.sleep(0.25)
            k = len(stub.got)
            tp.send(px.port, payload(h), session=S)
            mains = [g for g in stub.got[k:] if not g["summ"] and "count_tokens" not in g["path"]]
            c = (mains[-1]["body"].get("messages") or [{}])[0].get("content") if mains else None
            if isinstance(c, str) and "[ROLLING_CONTEXT_SUMMARY]" in c:
                prefix = c
                break
    finally:
        FLAG["over"] = False
        px.stop()
    got = stub.got[n0:]
    return {"summ": [g for g in got if g["summ"]], "prefix": prefix, "data": data}


def text_of(g):
    """A request body as text, non-ASCII unescaped (the → in a line)."""
    return json.dumps(g["body"], ensure_ascii=False)


def plines(s):
    return [ln for ln in (s or "").splitlines() if ln.startswith("- [private, ") and "→ archive_" in ln]


def ptrs_of(s):
    return [ln.rsplit("→", 1)[1].strip() for ln in plines(s)]


def fetch(data, ptr):
    r = subprocess.run([sys.executable, str(REPO / "bin" / "ferry-fetch"), "--json", ptr],
                       capture_output=True, text=True, env=dict(os.environ, FERRY_DATA=str(data)))
    try:
        return json.loads(r.stdout)[0]
    except (ValueError, IndexError):
        return None


def pre_fix_tree(symbol=None):
    """The tree BEFORE the fix, from history: the parent of the oldest commit whose diff
    adds or removes SYMBOL in proxy/compressor.py. -> (tree path, parent sha) or (None, why)."""
    try:
        r = subprocess.run(["git", "-C", str(REPO), "log", "-S", symbol or SYMBOL, "--format=%H", "--",
                            "proxy/compressor.py"], capture_output=True, text=True, timeout=30)
        shas = r.stdout.split()
        if r.returncode != 0 or not shas:
            return None, f"git log -S {symbol or SYMBOL} found no commit ({r.stderr.strip()[:200]})"
        parent = subprocess.run(["git", "-C", str(REPO), "rev-parse", shas[-1] + "^"],
                                capture_output=True, text=True, timeout=30).stdout.strip()
        arc = subprocess.run(["git", "-C", str(REPO), "archive", "--format=tar", parent, *tp.TREE_DIRS],
                             capture_output=True, timeout=60)
        if arc.returncode != 0:
            return None, f"git archive failed: {arc.stderr.decode()[:200]}"
        tree = root / ("pre-fix-tree-" + (symbol or SYMBOL))
        with tarfile.open(fileobj=io.BytesIO(arc.stdout)) as t:
            t.extractall(tree, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
        if (symbol or SYMBOL) in (tree / "proxy" / "compressor.py").read_text(encoding="utf-8"):
            return None, "the parent tree already has the symbol"
        return tree, parent
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def plant_store(st, raw=None, mode=None):
    def f(data):
        p = data / "tags.json"
        p.write_text(raw if raw is not None else json.dumps(st), encoding="utf-8")
        if mode is not None:
            os.chmod(p, mode)
    return f


def plant_missing(data):
    a = data / "archive"
    a.mkdir(parents=True, exist_ok=True)
    (a / "archive_20260101.jsonl").write_text(json.dumps(
        {"role": "user", "content": "synthetic earlier private record", "private": True}) + "\n", encoding="utf-8")


def page_text_in(summ):
    """Every page marker found in any summarizer request."""
    t = "\n".join(text_of(g) for g in summ)
    return [m for m in MARKS if m in t]


try:
    PRE, PARENT = pre_fix_tree()
    PRE2, PARENT2 = pre_fix_tree("_tool_ids")   # the commit before the tool-name fix (it adds _tool_ids)
    print(f"pre-tool-name-fix tree from history: {PARENT2 if PRE2 else 'NONE: ' + str(PARENT2)}")
    print(f"pre-fix tree from history: {PARENT if PRE else 'NONE: ' + str(PARENT)}")
    for mode in MODES:
        print(f"== mode {mode}")
        # ---- the private page ------------------------------------------------------------
        r = run(f"{mode}-private", mode, plant=plant_store(PRIVATE_STORE))
        summ_t = "\n".join(text_of(g) for g in r["summ"])
        check(f"[{mode}] a curation ran: the stub received a summarizer request and the prefix was injected",
              bool(r["summ"]) and r["prefix"] is not None, (len(r["summ"]), r["prefix"] is not None))
        check(f"[{mode}] the beacon is in NO request the summarizer received",
              r["summ"] and BEACON not in summ_t and all(BEACON.encode() not in g["raw"] for g in r["summ"]))
        check(f"[{mode}] control (the grep sees page text): the public page IS in the summarizer's input",
              PUBLIC in summ_t)
        check(f"[{mode}] the private tool's NAME ({TOOLNAME[:24]}...) is in no summarizer request",
              bool(r["summ"]) and TOOLNAME not in summ_t and all(TOOLNAME.encode() not in g["raw"] for g in r["summ"]))
        check(f"[{mode}] the stub (400 on an orphaned tool_result / tool_use, as Anthropic does) rejected "
              f"nothing: every body it saw was valid", not stub.bad, stub.bad[:2])
        check(f"[{mode}] the beacon is NOT in the resulting prefix", r["prefix"] and BEACON not in r["prefix"])
        pl = plines(r["prefix"])
        check(f"[{mode}] the prefix carries one `[private, N tokens] → ptr` line per private page (5)",
              len(pl) == 5, pl)
        check(f"[{mode}] each private page's place in the summarizer input is its `[private, N tokens] → ptr` line",
              pl and all(ln.split("- ", 1)[1] in summ_t for ln in pl), pl[:1])
        if mode.startswith("native"):
            nat = [g for g in r["summ"] if g["body"].get("stream")]
            ms = (nat[0]["body"].get("messages") if nat else None) or []
            blocks = [b for m in ms if isinstance(m.get("content"), list) for b in m["content"] if isinstance(b, dict)]
            check(f"[{mode}] the native request was made and has NO tool_use / tool_result for the private "
                  f"pair, nor for the mixed pair (public tool_use + private result: both sides went to text)",
                  bool(nat) and not any(b.get("id") in ("toolu_priv1", "toolu_mix1")
                                        or b.get("tool_use_id") in ("toolu_priv1", "toolu_mix1")
                                        for b in blocks), [b for b in blocks if b.get("type", "").startswith("tool")][:3])
        if mode == "native-fallback":
            check(f"[{mode}] the native request was refused and the flattened retry was made (2 requests)",
                  len(r["summ"]) == 2 and not r["summ"][1]["body"].get("stream"), len(r["summ"]))
        recs = [fetch(r["data"], p) for p in ptrs_of(r["prefix"])]
        check(f"[{mode}] every pointer resolves with ferry-fetch to the page (beacon in the archived "
              f"record, private: true)",
              len(recs) == 5 and all(x and BEACON in json.dumps(x.get("content")) and x.get("private") is True
                                     for x in recs), recs[:1])

        # ---- a private page that is pinned too: private as before, and the pin does not ride --------
        r = run(f"{mode}-private-pin", mode, plant=plant_store(PINNED_STORE))
        wire = json.dumps([g for g in stub.got if not g["summ"]][-1]["body"])
        check(f"[{mode}] a private page that is PINNED: its words reach no summarizer, and are not in the prefix (its line is)",
              bool(r["summ"]) and all(BEACON.encode() not in g["raw"] and TOOLNAME.encode() not in g["raw"] for g in r["summ"])
              and r["prefix"] and BEACON not in r["prefix"] and len(plines(r["prefix"])) == 5, len(plines(r["prefix"])))
        check(f"[{mode}] ... no pin rides in this mode (the page is off the wire), and the store is left as it was, pin and mark",
              r["prefix"] and BEACON not in wire
              and json.loads((r["data"] / "tags.json").read_text(encoding="utf-8")) == PINNED_STORE)
        if PRE is not None:
            rc_ = run(f"{mode}-private-pin-ctl", mode, tree=PRE, plant=plant_store(PINNED_STORE))
            check(f"[{mode}] CONTROL (must FAIL it): the tree before the mask sends it to the summarizer",
                  any(BEACON.encode() in g["raw"] for g in rc_["summ"]))

        # ---- fail closed -----------------------------------------------------------------
        fcs = [("invalid-json", plant_store(None, raw="{not json")),
               ("bindings-raise", plant_store(None, raw=json.dumps(store("not-a-dict"))))]
        if mode == "native":
            fcs.append(("chmod-000", plant_store(PRIVATE_STORE, mode=0)))
        if mode == "flat-anthropic":
            fcs.append(("missing-after-existed", plant_missing))
        for label, pf in fcs:
            r = run(f"{mode}-fc-{label}", mode, plant=pf)
            leak = page_text_in(r["summ"])
            pl = plines(r["prefix"])
            check(f"[{mode}] FAIL CLOSED ({label}): a summarizer request was made and NO page text reached it "
                  f"(no page marker, no beacon, no public text)",
                  bool(r["summ"]) and not leak, (len(r["summ"]), leak[:3]))
            check(f"[{mode}] FAIL CLOSED ({label}): the evicted pages are `[private, N tokens] → ptr` in the "
                  f"prefix, pointers resolve (records private: \"unknown\")",
                  r["prefix"] and pl and BEACON not in r["prefix"] and PUBLIC not in r["prefix"]
                  and all((fetch(r["data"], p) or {}).get("private") == "unknown" for p in ptrs_of(r["prefix"])),
                  (len(pl), (r["prefix"] or "")[:200]))

        # ---- no private bindings: byte-identical to the pre-fix tree ------------------------
        if PRE is None:
            check(f"[{mode}] no private bindings: identical to the pre-fix tree (COULD NOT LOOK: {PARENT})", False)
            check(f"[{mode}] CONTROL: the pre-fix tree sends the beacon (COULD NOT LOOK: {PARENT})", False)
            continue
        m_none = run(f"{mode}-master-none", mode, tree=PRE)
        f_none = run(f"{mode}-fixed-none", mode)
        f_nopr = run(f"{mode}-fixed-nopriv", mode, plant=plant_store(NOPRIV_STORE))
        mh = [hashlib.sha256(g["raw"]).hexdigest() for g in m_none["summ"]]
        check(f"[{mode}] no tags.json: the summarizer's request bodies are byte-identical to the pre-fix "
              f"tree's, and so is the prefix",
              mh and mh == [hashlib.sha256(g["raw"]).hexdigest() for g in f_none["summ"]]
              and m_none["prefix"] is not None and m_none["prefix"] == f_none["prefix"],
              (mh, [hashlib.sha256(g["raw"]).hexdigest() for g in f_none["summ"]]))
        check(f"[{mode}] a tags.json with no private binding: byte-identical to the pre-fix tree as well",
              mh and mh == [hashlib.sha256(g["raw"]).hexdigest() for g in f_nopr["summ"]]
              and m_none["prefix"] == f_nopr["prefix"])
        # ---- CONTROL: the pre-fix tree sends the beacon -----------------------------------
        c = run(f"{mode}-control", mode, tree=PRE, plant=plant_store(PRIVATE_STORE))
        check(f"[{mode}] CONTROL (must show the leak): the pre-fix tree {PARENT[:10]} sends the beacon to the "
              f"summarizer, the same private store planted",
              c["summ"] and BEACON in "\n".join(text_of(g) for g in c["summ"]))
        if PRE2 is None:
            check(f"[{mode}] CONTROL for the tool name (COULD NOT LOOK: {PARENT2})", False)
        else:
            c2 = run(f"{mode}-control-toolname", mode, tree=PRE2, plant=plant_store(PRIVATE_STORE))
            ctext = "\n".join(text_of(g) for g in c2["summ"])
            check(f"[{mode}] CONTROL (must show the leak): the commit before the tool-name fix {PARENT2[:10]} "
                  f"sends the private tool's NAME to the summarizer", bool(c2["summ"]) and TOOLNAME in ctext)
except tp.CouldNotLook as e:
    check(f"could not look: {e}", False)
finally:
    tp.stop_all(PROCS)
    stub.server.shutdown()
    for dp, dn, fn in os.walk(root):
        for f in fn:
            try:
                os.chmod(os.path.join(dp, f), 0o600)
            except OSError:
                pass
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
