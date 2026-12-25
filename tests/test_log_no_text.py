#!/usr/bin/env python3
"""No page text, and no word of a provider's error, in anything Ferry writes but the archive (2026-12-25).

A provider's error can echo the request. Until this change Ferry wrote up to 500 characters of it to the debug log, the
proxy log, metrics.csv, status.json and /health, printed up to 500 characters of a page whose stored chain did not match,
and logged query strings.

  TURNS  a real proxy whose upstream answers every error path with a text that echoes the request beside a short secret, the
         secret also in the status line and in a response header: a minimal body refused, a full-history 400 (F13) twice,
         429, 529, an error inside a 200 stream, a status line that is no HTTP, a relayed GET and a count_tokens probe; and
         a history that no longer matches its stored chain. The secret, a page's words and the query string are in no file
         but the page's archive record, and not in /health. The log still says what a human needs.
         control: the tree before (from history) writes all three.
  F13    twelve shapes of a "too long" error, the tree before against this one: the same estimate, the same messages kept.
         control: the strict pattern for what is written, used to decide, does not
  SUM    the summarizer, native and flat: a refusal, an error in its stream, no text, an answer of another shape.
  OPT    FERRY_LOG_ERROR_BODY=1 writes the body to the debug log and nowhere else; /health says so; off by default.
  WORDS  upstream_errors.describe: each known phrase in our words; numbers only beside their phrase; a beta or model name only
         when the request itself named it; anything else withheld.

Synthetic text only. Private temp root. Hark, 2026-12-25.
"""
import http.client
import importlib.util
import json
import os
import secrets
import shutil
import signal
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
import _tags_min as mn  # noqa: E402
from _tags_s3 import Checker, Mind  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-log-no-text-"))
PROCS = []
SECRET = "Zq" + secrets.token_hex(4) + "x"                # 11 characters: too short for any "long strings" filter
PAGE = "PAGEBEACON" + secrets.token_hex(6)
QUERY = "QS" + secrets.token_hex(6)
ROLE = "ROLE" + secrets.token_hex(6)
PHRASE = "prompt is too long: 250000 tokens > 200000 maximum"
TRIG, TARG = 10000, 6000


class Stub:
    """The upstream (and summarizer). `plan` / `summ`: what the next requests get; empty: a good answer."""

    def __init__(self):
        self.got, self.plan, self.summ, self.over, self.summarized = [], [], [], False, 0
        me = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def out(self, status, body, ctype="application/json", reason=None):
                self.send_response(status, reason)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                if reason:
                    self.send_header("X-Echo", SECRET)
                self.end_headers()
                self.wfile.write(body)

            def answer(self, what, raw):
                if isinstance(what, bytes):
                    return self.out(400, what)
                echo = f"{PHRASE} {SECRET}: your request was {raw[:6000].decode('utf-8', 'replace')}"
                err = {"type": "error", "error": {"type": SECRET, "message": echo}}
                if isinstance(what, int):
                    return self.out(what, json.dumps(err).encode(), reason=f"No {SECRET}")
                if what == "sse":
                    return self.out(200, f"event: error\ndata: {json.dumps(err)}\n\n".encode(), "text/event-stream", "OK")
                if what == "empty":
                    return self.out(200, f": {SECRET}\n\ndata: {json.dumps({'type': 'ping', 'x': SECRET})}\n\n".encode(),
                                    "text/event-stream", "OK")
                if what == "shape":
                    return self.out(200, json.dumps({SECRET: echo}).encode(), reason="OK")
                self.wfile.write(f"{SECRET} is not HTTP\r\n\r\n".encode())     # "garbage"
                self.close_connection = True

            def do_GET(self):
                self.answer(404, b"")

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                body = json.loads(raw)
                msgs = body.get("messages") or []
                last = msgs[-1].get("content") if msgs else ""
                if isinstance(last, str) and "a context compressor" in last:
                    me.summarized += 1
                    return self.answer(me.summ.pop(0) if me.summ else 400, raw)
                me.got.append({"path": self.path, "n": len(msgs), "messages": msgs})
                if me.plan:
                    return self.answer(me.plan.pop(0), raw)
                n = 12000 if me.over else 1000
                ev = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "m",
                                                            "content": [], "usage": {"input_tokens": n, "output_tokens": 1}}},
                      {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
                      {"type": "message_stop"}]
                self.out(200, "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev).encode(), "text/event-stream")

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def ask(port, path, body=None):
    """-> the status the client got, or the name of what went wrong. Then a moment: Ferry's last lines come after it."""
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "x-api-key": "t", "X-Claude-Code-Session-Id": "s"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            r.read()
            got = r.status
    except urllib.error.HTTPError as e:
        e.read()
        got = e.code
    except (OSError, http.client.HTTPException) as e:
        got = type(e).__name__
    time.sleep(0.4)
    return got


def holds(name, needle, archive=False):
    """The files under the proxy's directory that hold `needle`; archive=False: its archive records are not listed."""
    out = []
    for p in (root / name).rglob("*"):
        if p.is_file() and needle.encode() in p.read_bytes() and (archive or p.parent.name != "archive"):
            out.append(p.name)
    return sorted(out)


ZERO = [mn.u("page zero " + "lorem ipsum " * 25 + PAGE), mn.a("ok zero")]     # (past what a gist quotes)


def turns(name, tree=REPO, env=None):
    stub = Stub()
    m = Mind(root, name, mn.block(root / "no-switch"), stub, PROCS, tree=tree, trigger=TRIG, target=TARG, env=env)
    o = {"codes": {}}

    def step(label, *plan, path="/v1/messages?beta=true&k=" + QUERY, hist=None):
        stub.plan = list(plan)
        n = len(stub.got)
        o["codes"][label] = ask(m.px.port, path, fx.payload(hist if hist is not None else m.hist))
        return [g["n"] for g in stub.got[n:]]
    m.hist = ZERO + mn.work(16, "w", 600) + mn.GUIDE + mn.work(2, "x", 600) + [mn.u("tag please")]
    mn.send(m)
    m.queue("add", "for:heartbeat", "--grep", "PILOTS-GUIDE")
    m.hist += [mn.a("queued"), mn.u("carry on")]
    mn.send(m)
    m.hist += [mn.a("ok"), mn.u(mn.KA)]
    o["minimal"] = step("minimal", 400)
    o["alarm"] = json.dumps(tp.health(m.px.port).get("alarm"))
    m.hist += [mn.a("fresh"), mn.u("work on")]
    stub.over = True
    step("curate")
    o["curated"] = tp.wait_until(lambda: m.curations() >= 1, timeout=60)
    stub.over = False
    m.hist += [mn.a("ok"), mn.u("on we go")]
    step("landed")
    # new work first: right after a curation nothing is left to evict, and F13 relays the 400 without a retry
    m.hist += [mn.a("ok")] + mn.work(16, "y", 600) + [mn.u("and on")]
    o["f13"] = step("f13", 400, 400)
    for code in (429, 529, "sse", "garbage"):
        step(str(code), code)
    step("count_tokens", 400, path=f"/v1/messages/count_tokens?beta=true&k={QUERY}")
    o["codes"]["GET"] = ask(m.px.port, f"/v1/models?k={QUERY}")
    step("other history", hist=[mn.u("another page zero")] + m.hist[1:])
    step("odd role", hist=[{"role": ROLE, "content": "x"}] + m.hist[1:])
    o["health"] = json.dumps(tp.health(m.px.port))
    m.stop()
    o["log"] = (root / name / "debug.log").read_text(encoding="utf-8")
    o.update(role=holds(name, ROLE), secret=holds(name, SECRET), page=holds(name, PAGE), query=holds(name, QUERY),
             archived=[f for f in holds(name, PAGE, archive=True) if f.startswith("archive_")])
    return o


def summarizer(name, plan, tree=REPO):
    stub = Stub()
    stub.summ, stub.over = list(plan), True
    px = tp.start_proxy(root, name, None, stub.port, PROCS, tree=tree, trigger=TRIG, target=TARG,
                        extra_env={"ROLLING_CONTEXT_CURATION": "", "ROLLING_CONTEXT_MIN_INTERVAL": "0"})
    ask(px.port, "/v1/messages?beta=true", fx.payload(ZERO + mn.work(18, "w", 600) + [mn.u("go")]))
    log = root / name / "debug.log"
    failed = tp.wait_until(lambda: "Compression failed" in log.read_text(encoding="utf-8"), timeout=60)
    time.sleep(0.4)
    px.stop()
    return {"failed": failed, "asked": stub.summarized, "secret": holds(name, SECRET), "page": holds(name, PAGE),
            "log": log.read_text(encoding="utf-8")}


try:
    OLD, sha, _i = tp.history_tree(root, "before", "_debug_view: never its text", "proxy/server.py")
    check(f"control setup: the tree before, from history ({sha[:10]})", OLD is not None, sha)

    print("TURNS")
    o = turns("now")
    check("setup: every path was taken: the minimal body refused and sent again whole, a curation, F13's two bodies, the rest",
          len(o["minimal"]) == 2 and o["minimal"][0] < 6 < o["minimal"][1] and o["curated"] and len(o["f13"]) == 2
          and [o["codes"][k] for k in ("minimal", "f13", "429", "529", "sse", "count_tokens", "GET")] == [200, 400, 429, 529, 200, 400, 404]
          and o["archived"], (o["minimal"], o["f13"], o["codes"], o["archived"]))
    check("the secret in the provider's errors, status lines and headers is in no file and not in /health",
          not o["secret"] and SECRET not in o["health"] + o["alarm"], o["secret"])
    check("the page's words are in no file but its archive record", not o["page"] and PAGE not in o["health"] + o["alarm"], o["page"])
    check("the query string is in no file; the path is in the log", not o["query"] and "POST /v1/messages (" in o["log"]
          and "GET /v1/models" in o["log"], o["query"])
    check("the log says what a human needs, for every refusal: status, type, size, the known phrase with its two numbers",
          all(f"status {c}, type unknown, " in o["log"] for c in (400, 404, 429, 529))
          and "says: prompt is too long (250,000 > 200,000 tokens)" in o["log"], [x for x in o["log"].splitlines() if "status 4" in x][:4])
    check("an error inside a 200 stream: one described line", o["log"].count("[MSG] an error inside the stream: status 200, type unknown, ") == 1
          and o["log"].count("an error inside the stream") == 1, [x for x in o["log"].splitlines() if "inside the stream" in x])
    check("the alarm of the refused minimal body says it too", "prompt is too long (250,000 > 200,000 tokens)" in o["alarm"], o["alarm"])
    check("Ferry still decides on the error's own number (F13)", "~250,000 tokens from the error" in o["log"])
    check("a chain that no longer matches: role and size of the page", "[MATCH] Mismatch at [0]: stored user, " in o["log"])
    check("a role that is none is `other`, in both lines that print one", not o["role"] and ROLE not in o["health"]
          and "first_role=other " in o["log"] and "; incoming other, " in o["log"], o["role"])
    oc = turns("ctl-turns", OLD)
    check("CONTROL (must FAIL the role): before, it was in the debug log", "debug.log" in oc["role"], oc["role"])
    check("CONTROL (must FAIL the secret): before, it was in the debug log, the proxy log, metrics.csv and the alarm",
          {"debug.log", "proxy.log", "metrics.csv"} <= set(oc["secret"]) and SECRET in oc["alarm"], (oc["secret"], oc["alarm"]))
    check("CONTROL (must FAIL the page and the query string): before, both were in the debug log",
          "debug.log" in oc["page"] and "debug.log" in oc["query"], (oc["page"], oc["query"]))

    print("F13")

    def shape(message):
        return json.dumps({"type": "error", "error": {"type": "invalid_request_error", "message": message}}).encode()
    SHAPES = [shape(x) for x in (
        "prompt is too long: 25000 tokens > 20000 maximum", "prompt is too long: 25,000 tokens > 20,000 maximum",
        "too long\n25000 tokens > 20000", "too long\t25000 tokens > 20000", "25000      tokens      >      20000",
        "123456789 tokens > 100000000", "prompt is too long", "25000 token > 20000", "in25000 tokens > 20000",
        "1.25000 tokens > 20000", "25000 tokens\n> 20000")] + [b"too long: 25000 tokens\n> 20000 (plain text)"]

    def decide(name, tree):
        """[(the estimate Ferry logged, the messages of its second body behind the index)] per shape, each on a fresh proxy."""
        out = []
        for i, body in enumerate(SHAPES):
            stub = Stub()
            px = tp.start_proxy(root, f"{name}-{i}", None, stub.port, PROCS, tree=tree, trigger=20000, target=12000)
            stub.plan = [body]
            ask(px.port, "/v1/messages?beta=true", fx.payload(mn.work(30, "w", 600) + [mn.u("go")]))
            px.stop()
            line = next((x for x in (root / f"{name}-{i}" / "debug.log").read_text(encoding="utf-8").splitlines()
                         if "curating NOW" in x), "")
            est = line.partition("messages, ~")[2].partition(")")[0]
            out.append((est, len(stub.got), stub.got[-1]["messages"][2:]))
        return out
    was, now = decide("f13-was", OLD), decide("f13-now", REPO)
    check(f"{len(SHAPES)} error shapes: the same estimate and the same messages kept as before {[x[0] for x in now]}",
          was == now and all(e and n == 2 and 0 < len(m) < 60 for e, n, m in now), [(a[:2], b[:2], len(a[2]), len(b[2])) for a, b in zip(was, now)])
    check("...and the shapes do tell: with a count (whatever stands around it), and without one (estimated from the size)",
          [x[0].split(" ")[0] for x in now][:6] == ["25,000"] * 5 + ["123,456,789"] and "2.5 chars" in now[6][0]
          and "2.5 chars" in now[10][0] and len({len(x[2]) for x in now}) > 1, [(x[0], len(x[2])) for x in now])
    strict, prob = tp.plant_tree(root, "strict", {"proxy/server.py": [
        ('m = re.search(r"(\\d[\\d,]{3,})\\s*tokens?\\s*>\\s*(\\d[\\d,]{3,})",\n                      body_bytes',
         'm = upstream_errors.TOKENS_OVER.search(\n                      body_bytes')]})
    bad_ = decide("f13-strict", strict)
    check("CONTROL (must FAIL the same estimate): deciding with the strict pattern misses four shapes or more", not prob
          and sum(a[0] != b[0] for a, b in zip(was, bad_)) >= 4, (prob, [x[0] for x in bad_]))

    print("SUM")
    CASES = {"refused, native then flat": ([400, 400], 2, "the summarizer answered status 400, type unknown, "),
             "an error in the native stream, then flat refused": (["sse", 400], 2, "the summarizer's stream ended in an error: "),
             "no text, then an answer of another shape": (["empty", "shape"], 2, "the summarizer returned no text")}
    for i, (what, (plan, asked, line)) in enumerate(CASES.items()):
        o = summarizer(f"sum-{i}", plan)
        check(f"summarizer, {what}: failed and said so in our words; neither the secret nor the page's words in any file",
              o["failed"] and o["asked"] == asked and line in o["log"] and not o["secret"] and not o["page"],
              (o["failed"], o["asked"], o["secret"], o["page"]))
        oc = summarizer(f"ctl-sum-{i}", plan, OLD)
        check("CONTROL (must FAIL it): before, the secret was in the debug log and the proxy log",
              oc["failed"] and oc["secret"] == ["debug.log", "proxy.log"], (oc["failed"], oc["secret"]))

    if hasattr(signal, "SIGUSR1"):
        stub = Stub()
        px = tp.start_proxy(root, "sum-usr1", None, stub.port, PROCS, extra_env={"ROLLING_CONTEXT_CURATION": ""})
        os.kill(px.proc.pid, signal.SIGUSR1)
        time.sleep(1)
        alive = px.proc.poll() is None and ask(px.port, "/v1/messages?beta=true", fx.payload([mn.u("hello")])) == 200
        dump = (root / "sum-usr1" / "proxy.log").read_text(encoding="utf-8", errors="replace")
        px.stop()
        check("summarize mode: SIGUSR1 writes the threads' stacks to the proxy log and the proxy goes on; no ~/ferry-data for it",
              alive and "hread 0x" in dump and not (root / "sum-usr1" / "home" / "ferry-data").exists(), (px.proc.poll(), dump[-300:]))
        oc = tp.start_proxy(root, "ctl-usr1", None, stub.port, PROCS, tree=OLD, extra_env={"ROLLING_CONTEXT_CURATION": ""})
        os.kill(oc.proc.pid, signal.SIGUSR1)
        time.sleep(1)
        check("CONTROL (must FAIL it): before, the signal ended the process", oc.proc.poll() == -signal.SIGUSR1, oc.proc.poll())

    print("OPT")

    def opt(name, env):
        stub = Stub()
        px = tp.start_proxy(root, name, None, stub.port, PROCS, trigger=TRIG, target=TARG, extra_env=env)
        stub.plan = [400]
        ask(px.port, "/v1/messages?beta=true", fx.payload([mn.u("hello")]))
        h = tp.health(px.port).get("log_error_body")
        px.stop()
        return holds(name, SECRET), h
    o = {v: opt(f"opt-{v}", env) for v, env in (("off", {}), ("0", {"FERRY_LOG_ERROR_BODY": "0"}), ("1", {"FERRY_LOG_ERROR_BODY": "1"}))}
    check("off by default, and with 0: nothing is written and /health does not have the field", o["off"] == o["0"] == ([], None), o)
    check("with 1: the body is in the debug log and in no other file, and /health says log_error_body: true",
          o["1"] == (["debug.log"], True), o["1"])

    print("WORDS")
    spec = importlib.util.spec_from_file_location("upstream_errors_t", str(REPO / "proxy" / "upstream_errors.py"))
    ue = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ue)
    HD = {"Anthropic-Beta": "context-1m-2025-08-07,oauth-2025-04-20"}
    MODEL = "claude-opus-5-5"

    def said(message, kind="invalid_request_error", **kw):
        body = json.dumps({"type": "error", "error": {"type": kind, "message": message}}).encode()
        return ue.describe(400, body, **{"headers": HD, "model": MODEL, **kw})
    T = [("prompt is too long: 215000 tokens > 200000 maximum", "prompt is too long (215,000 > 200,000 tokens)"),
         ("prompt is too long", "prompt is too long"),
         ("input is 215,000 tokens > 200,000 allowed", "over the token limit (215,000 > 200,000 tokens)"),
         ("This model's maximum context length is 128000 tokens.", "maximum context length (128,000 tokens)"),
         ("Unexpected value(s) `context-1m-2025-08-07` for the `anthropic-beta` header.", "unexpected or unsupported beta (context-1m-2025-08-07)"),
         (f"Unexpected value(s) `beta-{SECRET}` for the `anthropic-beta` header.", "unexpected or unsupported beta"),
         ("The long context beta is not yet available for this subscription.", "unexpected or unsupported beta"),
         (f"model: {MODEL}", f"model not found ({MODEL})"), (f"No such model {SECRET}", "model not found"),
         ("Overloaded", "overloaded"), ("This request would exceed your rate limit", "rate limit"),
         ("Your credit balance is too low", "credit balance"), ("invalid x-api-key", "authentication"),
         ("`tool_use` ids were found without `tool_result` blocks immediately after: toolu_1", "tool_use/tool_result pairing"),
         ("Invalid `signature` in `thinking` block", "thinking signature"),
         ("Request exceeds the maximum size", "request too large"),
         ("input length and `max_tokens` exceed context limit: 190000 + 21333 > 200000, decrease input length or `max_tokens`",
          "input plus max_tokens over the limit (190,000 + 21,333 > 200,000 tokens)"),
         ("A maximum of 4 blocks with cache_control may be provided. Found 5.", "too many cache_control blocks"),
         ("messages.0.content.1.image.source.base64: image exceeds 5 MB maximum: 6291456 bytes > 5242880 bytes", "image too large"),
         ("messages: text content blocks must be non-empty", "empty text block"),
         ("messages.3: text content blocks must contain non-whitespace text", "empty text block"),
         ("foo: Extra inputs are not permitted", "unknown field"), ("This organization has been disabled.", "organization disabled")]
    bad = []

    def bare(want):
        """Our phrase without its numbers (a beta's or model's name stays)."""
        return want if not want.endswith("tokens)") else want.partition(" (")[0]
    for message, want in T:
        for text, w in ((message, want), (f"{message} {SECRET}", want), (f"{SECRET} {message} {SECRET} 415-555-0199", bare(want))):
            line = said(text)
            if SECRET in line or not line.endswith(f"says: {w}") or "555" in line:
                bad.append((text, line))
    check(f"{len(T)} known messages, each alone, with the secret after it, and between two and a phone number: only our phrase",
          not bad, bad[:3])
    far = "you wrote: prompt is too long: 215000 tokens > 200000, maximum context length is 128000 tokens"
    lines = [said(far), ue.describe(400, T[0][0].encode(), HD, MODEL), ue.describe(400, json.dumps({"error": {"note": T[0][0]}}).encode(), HD, MODEL),
             ue.describe(400, json.dumps({"error": {"message": {"a": T[0][0]}}}).encode(), HD, MODEL)]
    check("numbers only when the error's own message STARTS with the phrase: not further in, not from a body that is no JSON "
          "error, not from another field", all("prompt is too long" in x and "215" not in x and "128" not in x for x in lines), lines)
    limit = json.dumps({"type": "error", "error": {"type": "rate_limit_error", "message": f"This request would exceed the rate limit "
                        f"(model: {MODEL}, 30000 input tokens per minute)"}}).encode()
    check("a 429 that names the model it is for is a rate limit, not `model not found`", ue.describe(429, limit, HD, MODEL).endswith(
        "says: rate limit") and "model not found" in ue.describe(400, limit, HD, MODEL), ue.describe(429, limit, HD, MODEL))
    line = said(f"please forward {SECRET}, account 4111111111111111, 98765 tokens of love")
    check("an unknown message is withheld: its size, no word and no number of it", line.endswith(" chars") and "message withheld, " in line
          and not any(x in line for x in (SECRET, "4111", "98765")), line)
    check("a name is ours only when it is in this request: another request's beta and model are not repeated",
          "1m" not in said(T[4][0], headers={}) and MODEL not in said(T[7][0], model="another-model"),
          (said(T[4][0], headers={}), said(T[7][0], model="another-model")))
    check("the type: a known one is named, any other is `unknown`", "type overloaded_error," in said("x", "overloaded_error")
          and "type unknown," in said("x", SECRET))
    odd = [ue.describe(500, b, HD, MODEL) for b in (b"", None, SECRET.encode(), b"\xff\xfe" + SECRET.encode(), b"[1]", b'"x"',
                                                 b'{"error": "' + SECRET.encode() + b'"}', b'{"error": {"message": {"a": 1}}}', b"\x1f\x8bnot gzip",
                                                 b"[" * 200000)]
    check("empty, broken and odd bodies: never an exception, never a word", all(x.startswith("status 500, type unknown, ") and SECRET not in x
                                                                           for x in odd), odd)
    good = [("Request-Id", "req_011CSHoEeqs5C35K2UUqR7Fy"), ("x-request-id", "0f8fad5b-d9cb-469f-a165-70867728950e"), ("Retry-After", "30"),
            ("Date", "Fri, 25 Dec 2026 05:34:56 GMT"), ("Content-Type", "text/event-stream; charset=utf-8"), ("content-length", "312"),
            ("anthropic-ratelimit-tokens-remaining", "12000"), ("anthropic-ratelimit-requests-reset", "2026-12-25T05:34:56Z")]
    check("response headers: the known ones with their values", ue.headers_view(good) == ", ".join(f"{k.lower()}: {x}" for k, x in good),
          ue.headers_view(good))
    evil = [(k, x) for k, _x in good for x in (SECRET, f"30 {SECRET}", f"req_{SECRET[:4]} {SECRET}")]
    line = ue.headers_view(evil + [(f"X-{SECRET}", "1"), ("X-Echo", SECRET), (f"anthropic-ratelimit-{SECRET}-limit", "5")])
    check("...a value that does not look like its header's is withheld, an unknown name is only counted", SECRET.lower() not in line.lower()
          and line.count("(value withheld)") == len(evil) and line.endswith(", 3 others"), line)
    v = [ValueError(f"invalid literal: {SECRET}"), http.client.BadStatusLine(SECRET), KeyError(SECRET), json.JSONDecodeError(SECRET, SECRET, 0)]
    try:
        try:
            raise ValueError(SECRET)
        except ValueError as inner:
            raise ConnectionRefusedError(111, "Connection refused") from inner
    except OSError as e:
        chain = ue.trace(e)
    check("an exception: the system's own errors in full, any that quotes what it read by its class; behind it too",
          not any(SECRET in ue.safe(x) for x in v) and "Connection refused" in chain and "ValueError" in chain and SECRET not in
          "\n".join(ln for ln in chain.splitlines() if "raise ValueError" not in ln), chain)
    check("a target loses its query string and keeps its path", [ue.path_of(x) for x in (
        f"/v1/messages?beta=true&k={QUERY}", f"/a#{QUERY}", f"http://h/v1/x?{QUERY}", "")] == ["/v1/messages", "/a", "/v1/x", ""])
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
