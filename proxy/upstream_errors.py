"""What Ferry may WRITE about an answer it got from a provider, and about an exception (2026-12-25).

A provider's error can echo the request, so its body can hold a page: a private one, or one made private later,
when the log line can no longer be taken back. So nothing here ever copies the provider's words. A line says:

    status 400, type invalid_request_error, 312 bytes, says: prompt is too long (250,000 > 200,000 tokens)

status and size always; the type only when it is one of TYPES; and of the message only which of OUR phrases
(PHRASES, COUNTS) it matches, in our wording. Its numbers only when the error's own `message` field STARTS with that
phrase: further in, they may be the request's. The name of a beta or a
model only when it stands in this request's own anthropic-beta header or model field. Anything else is
"message withheld, N chars".

Ferry still DECIDES on the text where it has to (server._estimate_tokens_from_400, with a wider pattern of its own); it
just does not write it.

FERRY_LOG_ERROR_BODY=1 (off by default) writes the first 500 characters of the body to the debug log, and only there;
/health says `log_error_body: true` while it is on. Private pages included: turn it off again.
"""
import gzip
import hashlib
import http.client
import json
import os
import re
import threading
import time
import traceback

import lead_context

TYPES = frozenset((
    # Anthropic
    "invalid_request_error", "authentication_error", "billing_error", "permission_error", "not_found_error",
    "request_too_large", "rate_limit_error", "api_error", "timeout_error", "overloaded_error",
    # OpenAI-shaped
    "server_error", "insufficient_quota", "context_length_exceeded", "invalid_api_key", "model_not_found",
    "rate_limit_exceeded", "invalid_prompt", "tokens", "requests"))

_N = r"(?<![\w.,])(\d{1,3}(?:,\d{3}){1,2}|\d{4,8})(?![\d,]*\d)"
_OVER = _N + r"\s{0,3}tokens?\s{0,3}>\s{0,3}" + _N
# (how the phrase is found anywhere, the whole start of a message that gives its numbers, our words, our words for them)
COUNTS = [(re.compile(rx, re.I), re.compile(start, re.I), words, numbers) for rx, start, words, numbers in (
    (r"prompt is too long", r"prompt is too long:?\s{0,3}" + _OVER, "prompt is too long", "{} > {} tokens"),
    (_OVER, r"(?:(?:the |your )?input is\s{1,3})?" + _OVER, "over the token limit", "{} > {} tokens"),
    (r"maximum context length", r"(?:(?:this|the) (?:model|endpoint)(?:'s)?\s{1,3})?maximum context length (?:is|of)\s{0,3}" + _N,
     "maximum context length", "{} tokens"),
    (r"input length and [`'\"]?max_tokens[`'\"]? exceed", r"input length and [`'\"]?max_tokens[`'\"]? exceed (?:the )?context limit:?\s{0,3}"
     r"(\d{1,8})\s{0,3}\+\s{0,3}(\d{1,8})\s{0,3}>\s{0,3}(\d{1,8})(?!\d)", "input plus max_tokens over the limit", "{} + {} > {} tokens"))]
PHRASES = [(re.compile(rx, re.I), says) for rx, says in (
    (r"(?:unexpected|unsupported|unknown|invalid|not supported)[^\n]{0,200}anthropic-beta"
     r"|anthropic-beta[^\n]{0,120}(?:unexpected|unsupported|unknown|invalid|not supported)"
     r"|(?:unexpected|unsupported) beta|\bbeta\b[^\n]{0,40}\bnot (?:yet )?(?:available|supported|enabled)", "unexpected or unsupported beta"),
    (r"model_not_found|no such model|not a valid model"
     r"|\bmodel\b[^\n]{0,100}(?:not found|does not exist|is not available|not supported)|\bmodel: ?[\w.:/@-]{3,64}",
     "model not found"),
    (r"\boverloaded\b", "overloaded"),
    (r"\brate.?limit|too many requests", "rate limit"),
    (r"credit balance|insufficient (?:funds|credits|balance|quota)|insufficient_quota", "credit balance"),
    (r"invalid x-api-key|invalid (?:bearer|api.?key|authentication)|authentication (?:error|failed)|\bunauthorized\b"
     r"|oauth (?:token|authentication)", "authentication"),
    (r"tool_use[`'\"]? ids? (?:were |was )?found without|unexpected [`'\"]?tool_use_id"
     r"|tool_(?:use|result)[^\n]{0,80}(?:corresponding|must (?:have|be followed)|without)", "tool_use/tool_result pairing"),
    (r"invalid [`'\"]?signature|thinking[^\n]{0,80}(?:cannot be modified|signature)|must start with a thinking block",
     "thinking signature"),
    (r"request_too_large|request (?:entity |body )?(?:is )?too large|payload too large|exceeds the maximum size",
     "request too large"),
    (r"(?:maximum|at most|more than|too many)[^\n]{0,60}\bcache_control\b|\bcache_control\b[^\n]{0,60}(?:maximum|at most|too many)",
     "too many cache_control blocks"),
    (r"\bimage\b[^\n]{0,80}(?:\bexceeds?\b|too large|too big)", "image too large"),
    (r"text content blocks must (?:be non-empty|contain non-whitespace)|\bempty (?:text|content) blocks?\b", "empty text block"),
    (r"extra inputs are not permitted|(?:unrecognized|unknown) (?:request )?(?:argument|field|parameter|property)", "unknown field"),
    (r"organization (?:has been |is )?disabled", "organization disabled"))]
BETA_NAME = re.compile(r"[a-z][a-z0-9-]{2,60}")
MODEL_NAME = re.compile(r"[A-Za-z][A-Za-z0-9._:/@-]{1,63}")
_SCAN = 20000                          # characters of a message looked at
BODY_MAX = 65536                       # bytes of an error a relay keeps to describe it

LOG_BODY = (os.environ.get("FERRY_LOG_ERROR_BODY") or "").strip() == "1"
body_sink = None                       # server.py: writes one line to the debug log's file only


class SummarizerError(RuntimeError):
    """An error of the summarizer call. Its text is ours (describe()), so it may be logged."""


def _text(body):
    b = bytes(body or b"")
    if b[:2] == b"\x1f\x8b":
        try:
            b = gzip.decompress(b)
        except Exception:
            return ""
    return b.decode("utf-8", "replace")


def _fields(text):
    """-> (type or None, message, is that the error's own message field). From a JSON error, in an SSE `error` event too;
    else the whole text."""
    candidates = [text] + [ln[5:] for ln in text.split("\n") if ln.startswith("data:") and '"error"' in ln]
    for c in candidates:
        try:
            obj = json.loads(c)
        except ValueError:
            continue
        err = obj.get("error") if isinstance(obj, dict) else None
        if isinstance(err, str):
            return None, err, True
        if isinstance(err, dict):
            kind = next((err.get(k) for k in ("type", "code") if isinstance(err.get(k), str) and err.get(k) in TYPES), None)
            msg = err.get("message")
            return (kind, msg, True) if isinstance(msg, str) else (kind, json.dumps(err), False)
    return None, text, False


def _names(pattern, own, message):
    """Those of `own` (what this request itself sent) that are short plain names and stand in the message whole."""
    out = []
    for n in own:
        if pattern.fullmatch(n) and re.search(r"(?<![\w.:/@-])" + re.escape(n) + r"(?![\w:/@-])", message):
            out.append(n)
    return out[:4]


def _comma(n):
    return f"{int(n.replace(',', '')):,}"


def says(message, betas=(), model=None, own=True, status=None):
    """The known phrases in a provider's message, in our words. `own`: it is the error's message field. -> [str]"""
    message, out = message[:_SCAN], []
    for rx, start, words, numbers in COUNTS:
        if not rx.search(message) or words == "over the token limit" and out:
            continue
        m = start.match(message.lstrip()) if own else None
        out.append(f"{words} ({numbers.format(*map(_comma, m.groups()))})" if m else words)
    for rx, phrase in PHRASES:
        if not rx.search(message) or status == 429 and phrase == "model not found":     # (a limit names the model it is for)
            continue
        names = (_names(BETA_NAME, betas, message) if "beta" in phrase
               else _names(MODEL_NAME, [model] if isinstance(model, str) else [], message) if "model" in phrase else [])
        out.append(phrase + (f" ({', '.join(names)})" if names else ""))
    return out


def describe(status, body, headers=None, model=None):
    """One line about a provider's error, safe to write anywhere. `headers`, `model`: this REQUEST's own. Never raises."""
    try:
        return _describe(status, body, headers, model)
    except Exception as e:                 # (a body nested too deep for the JSON reader, say)
        return f"status {status}, type unknown, {len(body or b'')} bytes, not read ({type(e).__name__})"


def _describe(status, body, headers, model):
    text = _text(body)
    kind, message, own = _fields(text)
    beta = next((str(v) for k, v in dict(headers or {}).items() if str(k).lower() == "anthropic-beta"), "")
    known = says(message, [b.strip() for b in beta.split(",") if b.strip()], model, own, status)
    if LOG_BODY and body_sink is not None:
        try:
            body_sink(f"[ERRBODY] FERRY_LOG_ERROR_BODY=1: status {status}: {text[:500]!r}")
        except Exception:
            pass
    return (f"status {status}, type {kind or 'unknown'}, {len(body or b'')} bytes, "
            + (f"says: {'; '.join(known)}" if known else f"message withheld, {len(message)} chars"))


def reason(status):
    """The standard phrase of a status code; the provider's own reason phrase is its text too."""
    return http.client.responses.get(status, "")


_DATE = r"[A-Z][a-z]{2}, \d{2} [A-Z][a-z]{2} \d{4} \d{2}:\d{2}:\d{2} GMT"
_ID = r"(?:req|gen|msg|chatcmpl)[_-][A-Za-z0-9-]{8,48}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{16,32}"
_HEADERS = [(re.compile(name), re.compile(value)) for name, value in (       # a known name -> what its value may look like
    (r"(?:x-)?request-id|x-generation-id", _ID), (r"cf-ray", r"[0-9a-f]{16}(?:-[A-Z]{3})?"),
    (r"retry-after", r"\d{1,6}|" + _DATE), (r"date", _DATE), (r"content-length", r"\d{1,12}"),
    (r"content-type", r"(?:application/(?:json|problem\+json|octet-stream)|text/(?:event-stream|plain|html))(?:; ?charset=[A-Za-z0-9-]{3,12})?"),
    (r"content-encoding", r"gzip|br|zstd|deflate|identity"), (r"transfer-encoding", r"chunked"), (r"connection", r"close|keep-alive"),
    (r"(?:anthropic|x)-ratelimit-(?:(?:requests|tokens|input-tokens|output-tokens|unified(?:-5h|-7d)?)-)?(?:limit|remaining|reset|status)",
     r"\d{1,12}(?:\.\d{1,6})?|\d{4}-\d\d-\d\dT[\d:.]{8,15}Z|allowed(?:_warning)?|rejected"))]


def headers_view(headers):
    """A provider's response headers for the debug log: the known names, a value only where it looks as that header's does,
    and how many others there were."""
    out, others = [], 0
    for k, v in headers:
        value = next((rx for name, rx in _HEADERS if name.fullmatch(k.lower())), None)
        if value is None:
            others += 1
        else:
            out.append(f"{k.lower()}: {v}" if value.fullmatch(v) else f"{k.lower()} (value withheld)")
    return ", ".join(out + ([f"{others} others"] if others else []))


def role_of(message):
    """A message's role as it may be written: a known one, or "other" (the field is the client's text)."""
    role = message.get("role") if isinstance(message, dict) else None
    return role if role in ("user", "assistant", "system") else "other"


def path_of(target):
    """A request target without its query string."""
    t = str(target or "")
    if not t.startswith("/") and "://" in t:
        t = "/" + t.split("://", 1)[1].partition("/")[2]
    return t.partition("?")[0].partition("#")[0]


_paths = {}                            # path -> (good until, "file", "dir" or "")
_hung = 0                              # lookups that never came back


def on_disk(path):
    """What an absolute path out of a request is: "file", "dir" or "" (neither, or it could not be told). The lookup runs
    beside the request, half a second at most: the name may point at a mount that hangs. A network name is not looked up."""
    global _hung
    now = time.monotonic()
    until, kind = _paths.get(path, (0, ""))
    if now < until:
        return kind
    there = []
    if os.path.isabs(path) and not path.startswith(("//", "\\\\")) and _hung < 3:
        t = threading.Thread(target=lambda: there.append(
            "file" if os.path.isfile(path) else "dir" if os.path.isdir(path) else ""), daemon=True)
        t.start()
        t.join(0.5)
        _hung += not there
    kind = there[0] if there else ""
    if len(_paths) > 4096:
        _paths.clear()
    _paths[path] = (float("inf") if kind else now + (30 if there else 60), kind)
    return kind


def path_shown(path):
    """A file's path as it may be written or shown. A path out of a request may be somebody's sentence, so it is named
    only if that file is on disk; else its length and a short hash, by which two lines can be compared."""
    if on_disk(path) == "file":
        return lead_context.shown(path)
    return (f"a path of {len(path)} characters that is not on disk "
            f"(#{hashlib.sha256(path.encode('utf-8', 'surrogatepass')).hexdigest()[:8]})")


def safe(e):
    """An exception as it may be written, `Class: text`. Its text only where the text cannot hold a provider's words: the
    system's errors (connection refused, timed out, a TLS failure), our own RuntimeErrors, and the errors of
    code that name types and attributes. A ValueError quotes what it could not read, an HTTP protocol error the line
    it did not understand: their class name only."""
    name = type(e).__name__
    if (isinstance(e, (OSError, RuntimeError, AttributeError, TypeError, NameError, ImportError))
            and not isinstance(e, gzip.BadGzipFile) and str(e)):
        return f"{name}: {e}"
    return name


def trace(e):
    """The traceback of an exception and of those behind it, each with safe() for its text."""
    out, seen = [], set()
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        out.append("".join(traceback.format_tb(e.__traceback__)) + safe(e))
        e = e.__cause__ if e.__cause__ is not None else (None if e.__suppress_context__ else e.__context__)
    return "\n-- while handling, or caused by --\n".join(out)
