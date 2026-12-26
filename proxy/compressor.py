"""
Rolling Context Compressor

When context exceeds trigger_tokens, compresses old messages down to target_tokens
of recent context + a dense chronological summary of everything before.

Two summarization modes:

1. NATIVE (default): clones the exact request Claude Code just sent — same
   model, system prompt, tools, and message history up to the cut point — and
   appends one user message asking for the summary. Because the request is
   byte-identical Claude Code session traffic, it passes Anthropic's
   subscription OAuth classification (issue #4), and because the prefix was
   just sent by the chat request, it's a prompt-cache read instead of full
   input cost.

2. FLATTENED: used when a custom summarizer is configured
   (ROLLING_CONTEXT_SUMMARIZER_URL / _KEY / _FORMAT). Flattens the
   conversation to text and sends a standalone request — Anthropic format or
   OpenAI chat-completions format, so any local model or third-party API
   works (Ollama, LM Studio, vLLM, OpenRouter, DeepSeek, ...).

Pure stdlib — no external dependencies.
"""

import copy
import gzip
import json
import os
import ssl
import threading
import logging
import http.client
from urllib.parse import urlparse

import endpoints
import upstream_errors

log = logging.getLogger("rolling-context.compressor")

# Resolve through endpoints so a custom upstream configured in settings.json is
# honoured here too. Reading os.environ alone sent every compaction to
# api.anthropic.com with the custom endpoint's key — a 401 on every attempt,
# so nothing ever got compressed (issue #5).
_default_summarizer_url = endpoints.load_upstream()
SUMMARIZER_URL_SET = bool(os.environ.get("ROLLING_CONTEXT_SUMMARIZER_URL"))
SUMMARIZER_BASE_URL = os.environ.get("ROLLING_CONTEXT_SUMMARIZER_URL") or _default_summarizer_url
SUMMARIZER_API_KEY = os.environ.get("ROLLING_CONTEXT_SUMMARIZER_KEY") or ""
# "anthropic" (default) or "openai" — openai speaks /v1/chat/completions
SUMMARIZER_FORMAT = (os.environ.get("ROLLING_CONTEXT_SUMMARIZER_FORMAT") or "anthropic").lower()
# Any custom summarizer config switches off native mode
NATIVE_MODE = not (SUMMARIZER_URL_SET or SUMMARIZER_API_KEY or SUMMARIZER_FORMAT != "anthropic")
# Third-party Anthropic-compatible endpoints (Z.ai/GLM, OpenRouter, …) accept
# the /v1/messages shape but not always every field Claude Code sends —
# cache_control breakpoints and tool_choice:none are the usual rejections. Keep
# native mode (it is still the cheapest path when it works) but fall back to a
# flattened summary rather than burning the whole compaction on one 400.
NATIVE_FALLBACK = not endpoints.is_anthropic(SUMMARIZER_BASE_URL)
LEGACY_DEFAULT_MODEL = "claude-haiku-4-5-20251001"
# Ferry curation mode: replace LLM summarization with deterministic
# curation (verbatim archive + pointer index + carry render). No LLM call.
# See proxy/curation.py and github.com/LupoGrigi0/ferry DESIGN-REV2.md.
CURATION_MODE = (os.environ.get("ROLLING_CONTEXT_CURATION") or "").lower()
# Never evict EVERYTHING: a mind with no recent turns cannot continue the work
# it was doing. This is the floor keep_ratio, used when the target is below the
# unevictable scaffolding and Ferry evicts as hard as it safely can.
MIN_KEEP_RATIO = float(os.environ.get("ROLLING_CONTEXT_MIN_KEEP") or "0.10")

ssl_ctx = ssl.create_default_context()

_parsed_summarizer = urlparse(SUMMARIZER_BASE_URL)
_SUMMARIZER_HOST = _parsed_summarizer.hostname
_SUMMARIZER_PORT = _parsed_summarizer.port
_SUMMARIZER_SCHEME = _parsed_summarizer.scheme
_SUMMARIZER_PATH = _parsed_summarizer.path or ""


def _summarizer_conn(timeout=600):
    """Create a connection to the summarizer server (same style as server.py)."""
    if _SUMMARIZER_SCHEME == "https":
        return http.client.HTTPSConnection(
            _SUMMARIZER_HOST,
            _SUMMARIZER_PORT or 443,
            context=ssl_ctx,
            timeout=timeout,
        )
    else:
        return http.client.HTTPConnection(
            _SUMMARIZER_HOST,
            _SUMMARIZER_PORT or 80,
            timeout=timeout,
        )


def _join_path(upstream_path: str, request_path: str) -> str:
    """Join upstream path with request path, handling edge cases."""
    if not upstream_path:
        return request_path
    if not request_path or request_path == "/":
        return upstream_path
    if upstream_path.endswith("/") and request_path.startswith("/"):
        return upstream_path[:-1] + request_path
    if not upstream_path.endswith("/") and not request_path.startswith("/"):
        return upstream_path + "/" + request_path
    return upstream_path + request_path

def _clean_headers(headers: dict) -> dict:
    """Drop hop-by-hop/stale headers case-insensitively. The passthrough
    headers keep Claude Code's original casing (e.g. Accept-Encoding), so
    plain dict assignment of 'accept-encoding' would DUPLICATE the header and
    the upstream would still gzip the response."""
    drop = ("accept-encoding", "content-length", "host", "transfer-encoding", "connection")
    return {k: v for k, v in headers.items() if k.lower() not in drop}


# The private index line's lead, as curation.py writes it (`- [private, N tokens] → ptr`).
# Duplicated rather than imported: compressor does not import curation at load time.
PRIVATE_SLUG_LEAD = "- [private, "

SUMMARY_MARKER = "[ROLLING_CONTEXT_SUMMARY]"
SUMMARY_END_MARKER = "[/ROLLING_CONTEXT_SUMMARY]"

SUMMARY_RULES = """RULES:
- Structure as a TIMELINE: use numbered steps showing what happened in order
- Preserve ALL file paths, function/class/variable names EXACTLY as written
- Preserve ALL technical decisions and WHY they were made
- Preserve ALL code changes: what file, what was changed, what the new code does
- Preserve ALL errors encountered and how they were resolved
- Preserve ALL user requests and instructions — what they asked for, what constraints they gave, what they said to do or NOT do
- Preserve user preferences, workflow choices, and recurring patterns (e.g. "always use X", "never do Y")
- Include key code snippets when they're central to understanding (keep them short)
- Do NOT editorialize or add commentary
- Be as DENSE as possible — every sentence should carry information

FORMAT:
## Active Goal
- [What the user is CURRENTLY asking for — their most recent request or focus]
- [Any constraints or rules the user has stated (do/don't do)]

## Previous Goals (completed or shifted away from)
- [Earlier goals that were finished or that the user moved on from — keep brief]

## Timeline
1. [First thing that happened]
2. [Second thing...]
...

## Current State
- [What's done, what's in progress, what's next]

## Key Details
- [File paths, configs, decisions that must not be forgotten]"""

# Native mode: appended as the final user message after the real conversation,
# like Claude Code's own /compact. Contains "context compressor" so test mocks
# can recognize summarization requests.
NATIVE_COMPACT_PROMPT = f"""Pause the current task. Act as a context compressor: produce a CHRONOLOGICAL, DENSE technical summary of the conversation above.

IMPORTANT: this compression request is NOT part of the conversation. Do not mention it in the summary, do not add it to the timeline, and do not treat it as the user's request. The Active Goal is the user's most recent REAL request from the conversation above — the task in progress continues after compression exactly where it left off, so summarize it as in-progress work, not as interrupted.

{SUMMARY_RULES}

If the conversation begins with a {SUMMARY_MARKER} block from an earlier compression, integrate it — keep all its details and extend the timeline with what happened since.

Write ONLY the chronological summary, nothing else."""

# Flattened mode: standalone prompt carrying the conversation as text.
SUMMARIZE_PROMPT = f"""You are a context compressor for an AI coding assistant conversation.

Your job: take the conversation below and produce a CHRONOLOGICAL, DENSE technical summary.

{SUMMARY_RULES}

{{existing_summary_section}}

CONVERSATION TO COMPRESS:
{{conversation}}

Write the chronological summary:"""




def scaffolding_chars(payload):
    """Characters in the parts of a request Ferry CANNOT evict.

    system prompt + tool definitions. This is the FLOOR, and until now it has
    only ever been ESTIMATED -- by subtracting a chars/4 guess about messages
    from the real token count, which runs high because markdown tokenises
    nearer 3.2 chars/token, and which told an operator on 2026-08-29 to raise
    a target above a number the same proxy then landed below.

    The payload has been sitting right here the whole time. `_count_breakpoints`
    has read `payload["system"]` and `payload["tools"]` since the day it was
    written; nobody thought to measure their size.

    Returns (system_chars, tools_chars, n_tools). Never raises: this feeds a
    diagnostic, and a diagnostic that can break the request path is not a
    diagnostic.
    """
    sys_chars = tool_chars = n_tools = 0
    try:
        system = payload.get("system") if payload else None
        if isinstance(system, str):
            sys_chars = len(system)
        elif isinstance(system, list):
            for b in system:
                if isinstance(b, dict):
                    sys_chars += len(str(b.get("text", "")))
                else:
                    sys_chars += len(str(b))
        for t in (payload.get("tools") if payload else None) or []:
            n_tools += 1
            # A tool definition is name + description + JSON schema, and the
            # schema is usually the bulk of it.
            tool_chars += len(json.dumps(t, ensure_ascii=False)) if isinstance(t, dict) else len(str(t))
    except Exception:
        pass
    return sys_chars, tool_chars, n_tools


def effective_unevictable(real_token_count, msg_chars, observed_floor=None):
    """How many tokens of this request Ferry CANNOT evict.

    Two sources, and we take the smaller.

    THE ESTIMATE, `real_token_count - msg_chars/4`, is what shipped first and
    it runs HIGH. chars/4 underestimates tokens for markdown prose (measured
    nearer 3.2 chars/token), and because msg_tokens is a SUBTRAHEND the error
    arrives with its sign flipped: too few message tokens becomes too much
    unevictable scaffolding.

        An estimate used as a subtrahend inherits its error with the sign
        flipped.

    THE BOUND is a measurement. Ferry sees the real token count on every
    request, and context = floor + messages with messages never negative, so

        floor <= the smallest context ever observed

    On 2026-08-28 the estimate claimed ~104,780 and told the operator to raise
    the target above it. The same proxy then landed a curation at 97,486. You
    cannot land below a floor, so the estimate was provably wrong -- and its
    advice was backwards: a higher target evicts LESS.

    The bound can only ever be too LOOSE (never too low), and the estimate has
    been proven to run high, so min() is the safe combination. With no
    observation yet, behaviour is exactly what it was before.
    """
    msg_tokens = max(1, msg_chars // 4)
    est = max(0, real_token_count - msg_tokens)
    # Reject junk rather than letting a 0 or None pin the floor at zero and
    # silently disable this: blank is not zero, here as everywhere.
    if isinstance(observed_floor, int) and observed_floor > 0:
        return min(est, observed_floor)
    return est


CPT_MIN, CPT_MAX = 1.5, 6.0   # plausible chars/token for text + code


def measured_split(real_token_count, msg_chars, payload, observed_floor=None):
    """-> (msg_tokens, unevictable, source). F2: size the bite on a MEASURED ruler.

    The usage total is measured; so are the characters of every part of the
    request. Their ratio is THIS request's chars-per-token, so split the real
    total in proportion to characters: messages vs scaffolding (system + tools).
    That assumes only that the ratio is roughly uniform across the request --
    far weaker than assuming it is 4 for everyone.

    Why it replaces chars/4 (Zara-c207, first production curation, 2026-11-26):
    her request was 1,409,284 message chars at 816,522 tokens. chars/4 said the
    messages were 352k, so "unevictable" was 464k -- but her WHOLE context after
    curation was 391k. Real ratio there ~2.7 chars/token; the keep budget
    collapsed and she landed ~210k under target.

    The observed floor (a measurement: context can never go below it) still
    caps the result. Falls back to effective_unevictable() when the payload is
    unavailable, and says which source it used.
    """
    sc, tc, _ = scaffolding_chars(payload)
    total = sc + tc + msg_chars
    ratio = total / real_token_count if real_token_count else 0
    # PLAUSIBILITY BAND (Forge's review, 2026-11-26). The ratio is only a ruler
    # if this request carries what the usage counts. An in-turn request holds
    # 1-2 messages while usage reports the whole server-held context (Zara: 904
    # chars at 816,746 tokens = 0.001 chars/token), and images, documents and
    # thinking count in usage but not in these chars. Outside the band, the
    # "measurement" is measuring the wrong thing: fall back, and say so.
    if real_token_count and total > 0 and (sc + tc) > 0 and not (CPT_MIN <= ratio <= CPT_MAX):
        msg_tokens = max(1, msg_chars // 4)
        return (msg_tokens, effective_unevictable(real_token_count, msg_chars, observed_floor),
                f"ESTIMATED from chars/4: measured {ratio:.3f} chars/token is outside "
                f"{CPT_MIN}-{CPT_MAX} (incremental request, or images/thinking dominate)")
    if real_token_count and total > 0 and (sc + tc) > 0:
        msg_tokens = max(1, int(real_token_count * msg_chars / total))
        unevictable = max(0, real_token_count - msg_tokens)
        source = f"measured: {total / real_token_count:.2f} chars/token on this request"
        if isinstance(observed_floor, int) and 0 < observed_floor < unevictable:
            unevictable, source = observed_floor, "measured: smallest context observed"
        return msg_tokens, unevictable, source
    msg_tokens = max(1, msg_chars // 4)
    return (msg_tokens, effective_unevictable(real_token_count, msg_chars, observed_floor),
            "ESTIMATED from chars/4 (no scaffolding measurement)")


class RollingCompressor:
    def __init__(
        self,
        trigger_tokens: int = 80000,
        target_tokens: int = 40000,
        summarizer_model: str = "",
    ):
        self.trigger_tokens = trigger_tokens
        self.target_tokens = target_tokens
        # Empty = native mode uses the session's own model (prompt-cache hit);
        # flattened mode falls back to LEGACY_DEFAULT_MODEL.
        self.summarizer_model = summarizer_model
        self.compression_count = 0
        self.total_tokens_saved = 0
        self._counting, self._shared = threading.Lock(), None

    def for_one_curation(self):
        """A copy for ONE curation. compress() leaves what it found on the object (last_batch, the plan's
        numbers, released_map_in, recurate_impossible; its producer's last_dedupe), and the caller reads
        it after the call. Two curations may run at once (server.py, the two lanes): on a shared object
        the first would read the second's. The dangerous one is last_batch, which says at which archive
        line each evicted page stands: a page made private meanwhile would get the other conversation's
        pointer, and its own line would keep its words. The counters stay the shared object's."""
        with self._counting:
            if CURATION_MODE == "ferry" and not hasattr(self, "_curation_producer"):
                from curation import FerryCurationProducer
                self._curation_producer = FerryCurationProducer()
            one = copy.copy(self)
            one._shared = self
            if hasattr(self, "_curation_producer"):
                one._curation_producer = self._curation_producer.for_one_curation()
        return one

    def _count_one(self, saved=0):
        """-> the number of this curation, counted on the shared object."""
        at = self._shared or self
        with at._counting:
            at.compression_count += 1
            at.total_tokens_saved += saved
            return at.compression_count

    def _count_chars(self, messages: list) -> int:
        """Count total characters across all messages."""
        total_chars = 0
        for msg in messages:
            content = msg.get("content", "")
            if isinstance(content, str):
                total_chars += len(content)
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, dict):
                        if block.get("type") == "text":
                            total_chars += len(block.get("text", ""))
                        elif block.get("type") == "tool_use":
                            total_chars += len(json.dumps(block.get("input", {})))
                        elif block.get("type") == "tool_result":
                            c = block.get("content", "")
                            if isinstance(c, str):
                                total_chars += len(c)
                            elif isinstance(c, list):
                                for sub in c:
                                    if isinstance(sub, dict):
                                        total_chars += len(sub.get("text", ""))
        return total_chars

    def _raw_char_cut(self, messages: list, keep_ratio: float):
        """Where the char-proportional cut lands BEFORE the forward walk.

        Diagnostic only (§21.4) -- mirrors _find_keep_index's arithmetic exactly
        and stops at the point the walk begins. Kept separate so the real path
        is untouched: a diagnostic that changes what it measures is worthless.
        """
        if len(messages) <= 4:
            return 0
        total_chars = self._count_chars(messages)
        target_chars = int(total_chars * keep_ratio)
        accumulated = 0
        for i in range(len(messages) - 1, -1, -1):
            msg_chars = self._count_chars([messages[i]])
            if accumulated + msg_chars > target_chars:
                return i + 1
            accumulated += msg_chars
        return 0

    def _find_keep_index(self, messages: list, keep_ratio: float, skip=None, lead: dict = None) -> int:
        """Find the cut point: keep the last keep_ratio fraction of content.

        `skip` (ferry-tags §3.9): indices of PINNED pages. They ride the wire
        whichever side of the cut they fall (resident, or re-inserted after the
        ack), so they are not evictable content: neither the total nor the
        accumulation counts them. Empty/None -> exactly the old arithmetic.
        `lead`: {index: chars} of a message that stay on the wire after eviction (its
        CLAUDE.md text, which Ferry carries): not evictable content either."""
        if len(messages) <= 4:
            return 0
        skip = skip or ()
        lead = lead or {}
        max_idx = len(messages) - 4
        total_chars = self._count_chars([m for k, m in enumerate(messages) if k not in skip]) - sum(lead.values())
        target_chars = int(total_chars * keep_ratio)
        accumulated = 0
        for i in range(len(messages) - 1, -1, -1):
            msg_chars = 0 if i in skip else self._count_chars([messages[i]]) - lead.get(i, 0)
            if accumulated + msg_chars > target_chars:
                for j in range(i + 1, len(messages)):
                    if messages[j].get("role") == "user":
                        if not self._has_tool_result(messages[j]):
                            return min(j, max_idx)
                return min(i + 1, max_idx)
            accumulated += msg_chars
        return 0

    def _safe_cut(self, messages: list, cut: int, floor: int) -> int:
        """Walk cut back to a boundary where messages[cut:] is a valid start.

        Two rules, both enforced by the real API:
        - messages[cut] must be a plain 'user' message (no tool_result). If it's
          an assistant, a tool_result, or a 'system' directive, the injected
          prefix [summary(user), ack(assistant)] can't legally precede it — a
          system message in particular must sit between a user turn and a
          following assistant turn (user, system, assistant), so it can never
          be the first kept message.
        - messages[cut-1] (last summarized) must carry no tool_use, or its
          tool_results would be orphaned in the kept half.
        """
        def legal(i):
            if i <= 0 or i >= len(messages):
                return False
            m = messages[i]
            return (m.get("role") == "user"
                    and not self._has_tool_result(m)
                    and not self._has_tool_use(messages[i - 1]))

        # BACKWARD first: it keeps MORE than the target asked for, which is the
        # conservative direction — we evict less than requested, never more.
        back = cut
        while back > floor:
            if legal(back):
                return back
            back -= 1

        # Nothing legal going back. Historically this returned `floor`, the
        # caller saw keep_from_idx <= start_idx, logged "Not enough old
        # messages to compress", and passed through — i.e. FERRY SILENTLY DID
        # NOTHING.
        #
        # That is not a rare corner. Tool-dense work (read a file, run a
        # command, edit, repeat) produces long unbroken runs of
        # tool_use/tool_result with no plain user turn between them, so the
        # backward walk can cross the entire conversation without finding a
        # single legal boundary. Observed live 2026-08-25: three peer
        # instances doing real project work hit the 30k trigger five times
        # between them and evicted NOTHING; one reached 129,278 tokens on a
        # 30,000 trigger while Ferry watched.
        #
        # So: FERRY DEGRADED TO A NO-OP EXACTLY UNDER THE TRAFFIC THAT NEEDS
        # IT MOST — and said so only in an INFO line nobody was reading.
        #
        # Searching FORWARD keeps LESS than the target, i.e. evicts MORE than
        # asked. That is the right way to be wrong: overshooting the target
        # costs some recent context, undershooting to zero costs the entire
        # mechanism.
        fwd = cut + 1
        while fwd < len(messages) - 1:      # never keep zero messages
            if legal(fwd):
                log.info(
                    f"No legal cut between {floor} and {cut} (unbroken "
                    f"tool-call run); searching forward found {fwd}. Keeping "
                    f"LESS than target rather than curating nothing.")
                return fwd
            fwd += 1

        # Still nothing INTACT. Try a REPAIRABLE boundary at the target, then
        # walking back: a cut where the first kept message is a tool_result
        # whose tool_use we can carry forward verbatim in the ack. This is
        # what makes curation possible at all inside an autonomous tool run.
        rep = cut
        while rep > floor:
            if self._orphaned_tool_uses(messages, rep):
                log.info(
                    f"No intact cut point anywhere; cutting at {rep} and "
                    f"REPAIRING the boundary — carrying "
                    f"{len(self._orphaned_tool_uses(messages, rep))} tool_use "
                    f"block(s) forward verbatim so the kept tool_results stay "
                    f"legal. This is the agentic-traffic path.")
                return rep
            rep -= 1

        # Genuinely nowhere legal to cut in either direction. Say so loudly:
        # the caller will pass through, and a silent pass-through is how this
        # went unnoticed in the first place.
        log.warning(
            f"[FERRY] NO legal cut point exists in either direction "
            f"({len(messages)} messages, floor={floor}, target cut={cut}). "
            f"Curation cannot run on this conversation shape — context will "
            f"keep growing. This is a real gap, not a quiet no-op.")
        return floor

    def _private_cut(self, messages: list, cut: int, floor: int, every: bool, idx: set) -> int:
        """`cut` unless the ack would carry a tool_use out of a PRIVATE turn (messages[cut-1]
        in `idx`, or `every`: privacy unknown, fail closed). Then the nearest cut below it
        that is intact (legal) or repairable from a non-private turn; `floor` (curate
        nothing this cycle, said in the log) when there is none."""
        def carries_private(c):
            return bool(self._orphaned_tool_uses(messages, c)) and (every or (c - 1) in idx)

        if not carries_private(cut):
            return cut
        for c in range(cut - 1, floor, -1):
            m = messages[c]
            intact = (m.get("role") == "user" and not self._has_tool_result(m)
                      and not self._has_tool_use(messages[c - 1]))
            if intact or (self._orphaned_tool_uses(messages, c) and not carries_private(c)):
                log.info(f"[CUTDIAG] private: the cut at {cut} would carry a private turn's tool_use "
                         f"into the ack; moved back to {c} (keeps MORE)")
                return c
        log.warning(f"[FERRY] private: every cut at or below {cut} would carry a private turn's "
                    f"tool_use into the stored prefix; nothing curated this cycle")
        return floor

    def _first_clean_cut(self, messages: list, floor: int, every: bool, idx: set) -> int:
        """private-recurate (review F3): the lowest cut c in (floor, len - 1) where messages[c:] is
        a legal start that carries no private tool_use: intact (a plain user turn after a turn with
        no tool_use), or repairable with a tool_use NOT from a private turn (messages[c-1] not in
        `idx`; `every`: privacy unknown, none is). `floor` when there is none: then, and only then,
        a forced re-curation is impossible."""
        for c in range(floor + 1, len(messages) - 1):
            m = messages[c]
            if (m.get("role") == "user" and not self._has_tool_result(m)
                    and not self._has_tool_use(messages[c - 1])):
                return c
            if self._orphaned_tool_uses(messages, c) and not (every or (c - 1) in idx):
                return c
        return floor

    def _orphaned_tool_uses(self, messages: list, cut: int):
        """tool_use blocks the FIRST KEPT message still needs, verbatim.

        A tool_result may only follow the assistant turn that issued its
        tool_use. Cut between them and the API rejects the whole request —
        which is why _safe_cut hunts for a boundary where that never happens.

        In agentic traffic that boundary does not exist. The "user" turns ARE
        tool_results; the only plain user turns are the human's, and an
        autonomous run has none. Observed live: 164 messages, ZERO legal cut
        points, curation impossible.

        So instead of hunting for an intact boundary, REPAIR the one we want:
        carry the needed tool_use blocks forward into the injected ack. They
        are copied byte-for-byte out of the evicted assistant turn — we hold
        those bytes — so nothing here is fabricated and the reconstructability
        invariant is untouched.

        Returns [] when no repair is needed, None when repair is impossible
        (a tool_result whose tool_use is not in the immediately preceding
        message — a shape we should never emit, and must not paper over).
        """
        if cut <= 0 or cut >= len(messages):
            return None
        need = []
        content = messages[cut].get("content")
        if isinstance(content, list):
            need = [b.get("tool_use_id") for b in content
                    if isinstance(b, dict) and b.get("type") == "tool_result"]
        need = [i for i in need if i]
        if not need:
            return []
        prev = messages[cut - 1]
        if prev.get("role") != "assistant":
            return None
        prev_content = prev.get("content")
        if not isinstance(prev_content, list):
            return None
        have = {b.get("id"): b for b in prev_content
                if isinstance(b, dict) and b.get("type") == "tool_use"}
        if not all(i in have for i in need):
            return None            # cannot repair honestly; refuse
        return [have[i] for i in need]

    def _has_tool_use(self, message: dict) -> bool:
        content = message.get("content", "")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    return True
        return False

    def _has_tool_result(self, message: dict) -> bool:
        content = message.get("content", "")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    return True
        return False

    def _has_summary(self, messages: list) -> bool:
        if not messages:
            return False
        content = messages[0].get("content", "")
        if isinstance(content, str):
            return SUMMARY_MARKER in content
        return False

    def _extract_summary(self, messages: list) -> str:
        if not self._has_summary(messages):
            return ""
        content = messages[0].get("content", "")
        if isinstance(content, str) and SUMMARY_MARKER in content:
            start = content.find(SUMMARY_MARKER) + len(SUMMARY_MARKER)
            end = content.find(SUMMARY_END_MARKER)
            if end > start:
                return content[start:end].strip()
        return ""

    def _messages_to_text(self, messages: list) -> str:
        parts = []
        for msg in messages:
            role = msg.get("role", "unknown")
            content = msg.get("content", "")
            if isinstance(content, str):
                text = content
            elif isinstance(content, list):
                text_parts = []
                for block in content:
                    if isinstance(block, dict):
                        if block.get("type") == "text":
                            text_parts.append(block.get("text", ""))
                        elif block.get("type") == "tool_use":
                            name = block.get("name", "?")
                            inp = json.dumps(block.get("input", {}))
                            if len(inp) > 500:
                                inp = inp[:400] + "...[truncated]"
                            text_parts.append(f"[Tool: {name}({inp})]")
                        elif block.get("type") == "tool_result":
                            c = block.get("content", "")
                            if isinstance(c, str):
                                text_parts.append(f"[Result: {c[:1000]}]")
                            elif isinstance(c, list):
                                for sub in c:
                                    if isinstance(sub, dict):
                                        text_parts.append(f"[Result: {sub.get('text', '')[:1000]}]")
                text = "\n".join(text_parts)
            else:
                text = str(content)

            if len(text) > 4000:
                text = text[:3000] + "\n...[truncated]...\n" + text[-1000:]
            parts.append(f"**{role}**: {text}")
        return "\n\n".join(parts)

    # ------------------------------------------------------------------
    # Native mode: clone the session's own request, append "compact this"
    # ------------------------------------------------------------------

    def _count_breakpoints(self, payload: dict, convo: list) -> int:
        """Count cache_control breakpoints across system, tools, and convo."""
        count = 0
        system = payload.get("system")
        if isinstance(system, list):
            for block in system:
                if isinstance(block, dict) and "cache_control" in block:
                    count += 1
        for tool in payload.get("tools") or []:
            if isinstance(tool, dict) and "cache_control" in tool:
                count += 1
        for msg in convo:
            content = msg.get("content", "")
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and "cache_control" in block:
                        count += 1
        return count

    def _summarize_native(self, payload: dict, messages: list, cut: int, auth_headers: dict) -> str:
        """Send the session's own request shape with a compact instruction.

        The conversation prefix is identical to what Claude Code just sent, so
        upstream serves it from the prompt cache, and subscription OAuth
        classification sees genuine Claude Code session traffic.
        """
        convo = list(messages[:cut])

        # Place a cache breakpoint on the last conversation message (budget
        # permitting, max 4 per request) so the lookup reads the deepest
        # cache entry created by earlier chat requests.
        if convo and self._count_breakpoints(payload, convo) < 4:
            last = copy.deepcopy(convo[-1])
            c = last.get("content")
            if isinstance(c, str):
                last["content"] = [{
                    "type": "text",
                    "text": c,
                    "cache_control": {"type": "ephemeral"},
                }]
            elif isinstance(c, list) and c and isinstance(c[-1], dict):
                c[-1]["cache_control"] = {"type": "ephemeral"}
            convo[-1] = last

        model = self.summarizer_model or payload.get("model", LEGACY_DEFAULT_MODEL)
        max_tokens = 16000
        body = {
            "model": model,
            "max_tokens": max_tokens,
            "stream": True,
            "messages": convo + [{"role": "user", "content": NATIVE_COMPACT_PROMPT}],
        }
        for key in ("system", "tools", "metadata"):
            if payload.get(key) is not None:
                body[key] = payload[key]
        if body.get("tools"):
            # The summary must be text — without this the model may answer
            # the cloned request with a tool_use and the summary comes back empty
            body["tool_choice"] = {"type": "none"}
        thinking = payload.get("thinking")
        if isinstance(thinking, dict) and thinking.get("type") == "enabled":
            body["thinking"] = thinking
            body["max_tokens"] = max(max_tokens, int(thinking.get("budget_tokens", 0)) + 4000)

        req_body = json.dumps(body).encode()
        headers = _clean_headers(auth_headers)
        headers["content-length"] = str(len(req_body))
        headers["accept-encoding"] = "identity"

        summarizer_path = _join_path(_SUMMARIZER_PATH, "/v1/messages")
        log.info(
            f"Native compaction request -> {SUMMARIZER_BASE_URL} "
            f"model={model} messages={len(body['messages'])} ({len(req_body):,} bytes)"
        )

        conn = _summarizer_conn()
        conn.request("POST", summarizer_path, body=req_body, headers=headers)
        resp = conn.getresponse()
        resp_body = resp.read()
        conn.close()
        if resp_body[:2] == b"\x1f\x8b":  # upstream gzipped despite identity
            resp_body = gzip.decompress(resp_body)

        if resp.status != 200:
            raise upstream_errors.SummarizerError(
                f"the summarizer answered {upstream_errors.describe(resp.status, resp_body, headers, model)}")

        parts = []
        for line in resp_body.decode("utf-8", errors="replace").split("\n"):
            if not line.startswith("data: "):
                continue
            try:
                data = json.loads(line[6:])
            except json.JSONDecodeError:
                continue
            evt = data.get("type", "")
            if evt == "message_start":
                usage = data.get("message", {}).get("usage", {})
                log.info(
                    f"Native compaction usage: input={usage.get('input_tokens', 0):,} "
                    f"cache_read={usage.get('cache_read_input_tokens', 0):,} "
                    f"cache_write={usage.get('cache_creation_input_tokens', 0):,}"
                )
            elif evt == "content_block_delta":
                delta = data.get("delta", {})
                if delta.get("type") == "text_delta":
                    parts.append(delta.get("text", ""))
            elif evt == "error":
                raise upstream_errors.SummarizerError(
                    f"the summarizer's stream ended in an error: "
                    f"{upstream_errors.describe(resp.status, line[6:].encode(), headers, model)}")
        summary = "".join(parts).strip()
        if not summary:
            raise upstream_errors.SummarizerError(f"the summarizer returned no text ({len(resp_body)} bytes)")
        return summary

    # ------------------------------------------------------------------
    # Flattened mode: standalone request to a custom summarizer
    # ------------------------------------------------------------------

    def _summarize_flattened(self, prompt: str, auth_headers: dict,
                             model_override: str = "") -> str:
        summary_max_tokens = 16000
        # LEGACY_DEFAULT_MODEL is a Claude model name — meaningless to a
        # third-party endpoint, so callers there pass the session's own model.
        model = self.summarizer_model or model_override or LEGACY_DEFAULT_MODEL

        if SUMMARIZER_FORMAT == "openai":
            if not self.summarizer_model:
                raise RuntimeError(
                    "ROLLING_CONTEXT_SUMMARIZER_FORMAT=openai requires "
                    "ROLLING_CONTEXT_MODEL to name the summarizer model"
                )
            path = _join_path(_SUMMARIZER_PATH, "/v1/chat/completions")
            req_body = json.dumps({
                "model": model,
                "max_tokens": summary_max_tokens,
                "messages": [{"role": "user", "content": prompt}],
            }).encode()
            headers = {"content-type": "application/json"}
            if SUMMARIZER_API_KEY:
                headers["authorization"] = f"Bearer {SUMMARIZER_API_KEY}"
        else:
            path = _join_path(_SUMMARIZER_PATH, "/v1/messages")
            req_body = json.dumps({
                "model": model,
                "max_tokens": summary_max_tokens,
                "messages": [{"role": "user", "content": prompt}],
            }).encode()
            if SUMMARIZER_API_KEY:
                headers = {
                    "content-type": "application/json",
                    "anthropic-version": "2023-06-01",
                    "x-api-key": SUMMARIZER_API_KEY,
                }
            else:
                headers = _clean_headers(auth_headers)
        headers["content-length"] = str(len(req_body))
        headers["accept-encoding"] = "identity"

        log.info(
            f"Compression request -> {SUMMARIZER_BASE_URL} path={path} "
            f"format={SUMMARIZER_FORMAT} model={model}"
        )

        conn = _summarizer_conn(timeout=120)
        conn.request("POST", path, body=req_body, headers=headers)
        resp = conn.getresponse()
        resp_body = resp.read()
        conn.close()
        if resp_body[:2] == b"\x1f\x8b":  # upstream gzipped despite identity
            resp_body = gzip.decompress(resp_body)

        if resp.status != 200:
            raise upstream_errors.SummarizerError(
                f"the summarizer answered {upstream_errors.describe(resp.status, resp_body, headers, model)}")
        data = json.loads(resp_body)

        if SUMMARIZER_FORMAT == "openai":
            return data["choices"][0]["message"]["content"]
        return data["content"][0]["text"]

    # ------------------------------------------------------------------
    # PRIVATE pages never reach a summarizer (Lupo decided, 2026-12-19;
    # Crossing's and Forge's recommendation). Every non-ferry mode -- native,
    # native-falling-back-to-flattened, flattened anthropic, flattened openai --
    # sends evicted page text to a model. A page the tags module records as
    # private, and (fail closed) every evicted page when privacy could not be
    # decided ({"all": True}: an unreadable or missing store, an exception), is
    # replaced in the summarizer's input by `[private, N tokens] → ptr`, the
    # line ferry mode writes, and the page itself goes to the verbatim archive
    # (record "private": true / "unknown") so the pointer resolves with
    # ferry-fetch. The decision is stage 2b's (server._curation_private ->
    # ferry_tags.readonly_private / Tags.curation_private); nothing here decides
    # privacy. No decision -> this is never called: master's bytes.
    # ------------------------------------------------------------------

    PRIVATE_SECTION = ("PRIVATE PAGES (never summarized; their text is in the archive, "
                       "reachable by pointer with ferry-fetch):")

    @staticmethod
    def _private_standin(msg: dict, line: str) -> dict:
        """A page's stand-in in the summarizer's input: the line, and nothing derived from
        the page: NO tool_use and NO tool_result block (a tool NAME can itself name a
        person). Plain text only; the paired block on the other side goes to text too
        (_mask_private_for_summarizer), so the native request stays valid."""
        role = msg.get("role", "user")
        if not isinstance(msg.get("content"), list):
            return {"role": role, "content": line}
        return {"role": role, "content": [{"type": "text", "text": line}]}

    WITHHELD_PAIR = "[tool call withheld: its pair is a private page]"

    @staticmethod
    def _tool_ids(msg: dict) -> set:
        c = msg.get("content")
        ids = set()
        if isinstance(c, list):
            for b in c:
                if isinstance(b, dict):
                    if b.get("type") == "tool_use" and b.get("id") is not None:
                        ids.add(b["id"])
                    elif b.get("type") == "tool_result" and b.get("tool_use_id") is not None:
                        ids.add(b["tool_use_id"])
        return ids

    def _mask_private_for_summarizer(self, messages: list, start_idx: int, cut: int,
                                     private: dict):
        """-> (messages for the summarizer, the private lines). Every evicted page
        (messages[start_idx:cut]) that is private -- or, with private["all"], every evicted
        page -- is archived verbatim and replaced by its stand-in. Raises when the archive
        refuses the write: no pointer we could trust, so no summarizer call this cycle (the
        caller's failure path; the page is never sent instead)."""
        every = bool(private.get("all"))
        idx = set(private.get("idx") or ())
        targets = [i for i in range(start_idx, cut) if every or i in idx]
        if not targets:
            return messages, []
        from curation import FerryCurationProducer, private_slug, _page_tokens
        if not hasattr(self, "_private_archiver"):
            self._private_archiver = FerryCurationProducer()
        flags = [True if i in idx else "unknown" for i in targets]
        archived = self._private_archiver._archive_turns([messages[i] for i in targets],
                                                         private=flags)
        if archived is None:
            raise RuntimeError("private: the archive refused the write; no summarizer call "
                               "this cycle (a private page is never sent instead)")
        fname, first = archived[0], archived[1]
        out, lines = list(messages), []
        for k, i in enumerate(targets):
            line = private_slug(_page_tokens(messages[i].get("content", "")), f"{fname}#L{first + k}")
            lines.append(line)
            out[i] = self._private_standin(messages[i], line)
        # PAIRS: privacy wins. A tool_use or tool_result elsewhere in the sent range whose
        # partner is on a private page goes to text with it (no orphan either way).
        ids = set()
        for i in targets:
            ids |= self._tool_ids(messages[i])
        if ids:
            tset = set(targets)
            for j in range(min(cut, len(out))):
                if j in tset or not (self._tool_ids(out[j]) & ids):
                    continue
                blocks = []
                for b in out[j]["content"]:
                    if isinstance(b, dict) and (
                            (b.get("type") == "tool_use" and b.get("id") in ids)
                            or (b.get("type") == "tool_result" and b.get("tool_use_id") in ids)):
                        b = {"type": "text", "text": self.WITHHELD_PAIR}
                    blocks.append(b)
                out[j] = {**out[j], "content": blocks}
        log.warning(f"[PRIVATE] {len(targets)} evicted page(s) withheld from the summarizer "
                    f"({'fail closed: privacy undecided' if every else 'private'}); archived "
                    f"{fname}#L{first}-L{first + len(targets) - 1}")
        return out, lines

    # ------------------------------------------------------------------

    def compress(self, messages: list, auth_headers: dict, real_token_count: int = None,
                 observed_floor: int = None,
                 payload: dict = None, pinned: dict = None, private: dict = None,
                 lead: dict = None) -> list:
        """Compress messages using rolling summarization (synchronous).

        Returns the compressed message list, or None when there is nothing
        worth compressing (callers must not build a compression entry then).
        `self.last_batch`: the archive batch this call wrote (ferry mode), else None."""
        self.last_batch = None
        self.recurate_impossible = False   # private-recurate: no legal cut carries no private tool_use
        # THE DENOMINATOR BUG (found 2026-08-26 by instrumenting rather than
        # guessing; DESIGN-REV2 §23).
        #
        # `target / real_token_count` divides by the WHOLE REQUEST -- system
        # prompt, tool definitions, and messages -- but the ratio is then
        # applied to `messages` ALONE. On a live fairy the split was:
        #
        #     forwarded payload  639,962 bytes -> 170,224 tokens  (3.76 ch/tok)
        #     messages only      231,867 chars ->  ~57,966 tokens  (36%)
        #     system + tools                    -> ~112,258 tokens (UNEVICTABLE)
        #
        # So Ferry computed keep_ratio = 140,000/170,224 = 82.2% and kept 82% of
        # the messages, when reaching a 140,000 target actually required keeping
        # (140,000 - 112,258)/57,966 = 47.9% of them. It kept nearly TWICE what
        # it should, every cycle, on every instance -- which is why evictions ran
        # at half the intended size, why the estimate-vs-actual gap was negative
        # on every cycle, and why two different instances with different work
        # both stalled at a floor of ~134,000.
        #
        # Subtract the unevictable scaffolding from BOTH sides before dividing.
        # PINS (ferry-tags §3.9, §6.4; review M1, 2026-12-17). `pinned` =
        # {"idx": indices of pinned pages resident in `messages`, "extra_chars":
        # chars of pinned pages ON THE WIRE but not in `messages` (re-inserted
        # after the ack by the overlay)}. A pinned page is on the wire after this
        # curation whichever side of the cut it falls, so it is UNEVICTABLE: the
        # plan sizes the bite on the evictable rest and `planned_landing` counts
        # the pins. Without this the first curation after a pin near the cap
        # landed the pin's size above plan (80k/60k, pin 19,165 -> 79,376 on a
        # 75,000 ceiling). None / empty -> exactly the old arithmetic.
        # THE CARRIED CLAUDE.md (lead_context.py). Claude Code sends it at the head of user
        # messages; the proxy puts the latest copies in front of the injected prefix on every
        # request, so it is frame: on the wire before and after this curation. `lead` =
        # {"inside": {index: chars still inside `messages`}, "extra": chars on the wire (in the
        # usage total) but not in `messages`}. None -> exactly the old arithmetic.
        _lead_in = dict((lead or {}).get("inside") or {})
        _lead_extra = int((lead or {}).get("extra") or 0)
        self.planned_pinned = 0
        self.planned_index = 0             # the new prefix's own size, est (T19; added to planned_landing below)
        self.released_map_in = []
        _pin_idx = set((pinned or {}).get("idx") or ())
        _pin_extra = int((pinned or {}).get("extra_chars") or 0)
        # THE OVERLAY (ferry-tags §3.9 item 1, stage 3). `hidden_idx`: pages of
        # `messages` the wire does NOT carry (a ka-thunked / yeeted set's withheld
        # members, removed discard instances): they cost nothing on the wire, so
        # neither the ruler nor the keep walk counts them. `mapped_in`: re-thunked
        # members re-inserted after the ack, [(label, chars)] oldest first; their
        # chars are inside extra_chars (unevictable like the pins) and they are the
        # FIRST thing released when the plan cannot reach target with them counted
        # (lossless: they are archived). Absent -> exactly the 2a arithmetic.
        _hid_idx = set((pinned or {}).get("hidden_idx") or ())
        _map_in = [(lbl, int(c)) for (lbl, c) in ((pinned or {}).get("mapped_in") or [])]
        for _i in _pin_idx | _hid_idx:
            _lead_in.pop(_i, None)           # already counted whole, as pinned or hidden
        _lead_chars = _lead_extra + sum(_lead_in.values())
        _lead_tokens = 0
        if real_token_count and real_token_count > 0:
            msg_chars = self._count_chars(messages)
            _pin_chars = _pin_extra + self._count_chars(
                [messages[i] for i in sorted(_pin_idx) if 0 <= i < len(messages)])
            _hid_chars = self._count_chars(
                [messages[i] for i in sorted(_hid_idx) if 0 <= i < len(messages)]) if _hid_idx else 0
            # The wire carries the re-inserted pins: they are in the usage total,
            # so they belong in the character ruler too (§3.9 msg_chars_wire);
            # hidden pages are not on the wire, so they leave it.
            msg_chars_wire = msg_chars - _hid_chars + _pin_extra + _lead_extra
            msg_tokens, unevictable, _split_src = measured_split(
                real_token_count, msg_chars_wire, payload, observed_floor)
            pinned_tokens = (int(msg_tokens * _pin_chars / msg_chars_wire)
                             if _pin_chars and msg_chars_wire else 0)
            _ratio = msg_tokens / msg_chars_wire if msg_chars_wire else 0
            if _lead_chars:
                _lead_tokens = int(_lead_chars * _ratio)
                msg_tokens = max(1, msg_tokens - _lead_tokens)
                unevictable += _lead_tokens
                log.info(f"[PLAN] carried CLAUDE.md ~{_lead_tokens:,} tokens ({_lead_chars:,} chars) "
                         f"counted as unevictable")
            # Mapped-in members are released (oldest first) while the plan, with
            # them counted, cannot keep even MIN_KEEP_RATIO of the rest under target.
            if _map_in:
                while _map_in and (unevictable + pinned_tokens
                                   + int(max(1, msg_tokens - pinned_tokens) * MIN_KEEP_RATIO)
                                   > self.target_tokens):
                    lbl, c = _map_in.pop(0)
                    t = int(c * _ratio)
                    pinned_tokens = max(0, pinned_tokens - t)
                    msg_tokens = max(1, msg_tokens - t)
                    self.released_map_in.append(lbl)
                if self.released_map_in:
                    log.info(f"[PLAN] released {len(self.released_map_in)} mapped-in group(s) "
                             f"back to pointers before evicting any raw page (lossless)")
            self.planned_pinned = pinned_tokens
            if pinned_tokens:
                log.info(f"[PLAN] pinned ~{pinned_tokens:,} tokens ({_pin_chars:,} chars, "
                         f"{len(_pin_idx)} resident page(s) + {_pin_extra:,} re-inserted chars) "
                         f"counted as unevictable")
                msg_tokens = max(1, msg_tokens - pinned_tokens)
                unevictable += pinned_tokens

            # MEASURED FLOOR, reported alongside the estimate so the two can be
            # compared on live traffic instead of argued about.
            #
            # The estimate is `real_tokens - msg_chars/4`, and it inherits the
            # chars/4 error WITH ITS SIGN FLIPPED because it is a subtrahend.
            # This is a PROPORTION instead: scaffolding's share of the request's
            # characters, applied to the request's real token count. It does not
            # assume chars-per-token is 4 -- it only assumes the ratio is roughly
            # uniform across system, tools and messages, which is a far weaker
            # assumption and one that does not drift with content type.
            #
            # Logged, never acted on yet. It has to be watched on live traffic
            # before anything depends on it: the last floor number I trusted
            # without that pinned keep_ratio at 100% and stopped a mind
            # evicting anything at all.
            try:
                _sc, _tc, _nt = scaffolding_chars(payload)
                _total = _sc + _tc + msg_chars
                if _total > 0 and real_token_count:
                    _measured = int(real_token_count * (_sc + _tc) / _total)
                    _scaff = unevictable - self.planned_pinned - _lead_tokens   # scaffolding alone
                    log.info(
                        f"[FLOOR] measured scaffolding {_measured:,} tok "
                        f"(system {_sc:,} ch + {_nt} tools {_tc:,} ch of "
                        f"{_total:,} total) vs ESTIMATED {_scaff:,} tok "
                        f"-- difference {_scaff - _measured:+,}")
            except Exception as _e:
                log.debug(f"[FLOOR] unavailable: {_e}")
            allowed = self.target_tokens - unevictable
            if allowed <= 0:
                # The target is BELOW the unevictable floor: no amount of
                # eviction can reach it. Say so with the number the operator
                # needs -- but KEEP COMPRESSING, as hard as is safe.
                #
                # The first version of this refused outright (`return None`) and
                # was wrong in a way I had already fixed once today: refusing
                # means context grows without bound to the model's hard limit,
                # which is exactly the deadlock the thrash lockout had at 08:44Z.
                # Declining to act is not the safe direction when the thing you
                # decline is the only thing that reduces context.
                #
                # Evict maximally and let the thrash detector judge convergence.
                # That is its job, it already exists, and it reports honestly.
                # Say WHICH SOURCE the number came from. This warning tells an
                # operator to change a production setting, and on 2026-08-28 it
                # did so on the strength of a chars/4 subtraction that was
                # ~7,000 too high -- advice that would have made things worse.
                # A number that drives an action must carry its provenance.
                _src = _split_src
                log.warning(
                    f"TARGET UNREACHABLE: unevictable scaffolding is "
                    f"~{unevictable:,} tokens ({_src}), at or above the target "
                    f"of {self.target_tokens:,}. Even evicting every message "
                    f"leaves ~{unevictable:,}. Consider raising "
                    f"ROLLING_CONTEXT_TARGET above {unevictable:,} (and the "
                    f"trigger above that). Evicting as much as possible "
                    f"meanwhile."
                )
                allowed = max(1, int(msg_tokens * MIN_KEEP_RATIO))
            keep_ratio = min(1.0, max(MIN_KEEP_RATIO, allowed / msg_tokens))
            # PLANNED landing, logged so it can be set against the ACTUAL one
            # (the next injected request's usage) -- two numbers, never one.
            self.planned_landing = unevictable + int(msg_tokens * keep_ratio)
            log.info(f"[PLAN] planned landing ~{self.planned_landing:,} tokens "
                     f"(unevictable {unevictable:,} [{_split_src}] + kept "
                     f"{int(msg_tokens * keep_ratio):,})")
            log.info(
                f"Keep ratio: {keep_ratio:.1%} "
                f"(target={self.target_tokens:,} - unevictable~{unevictable:,} "
                f"= {allowed:,} allowed / messages~{msg_tokens:,}) "
                f"[was {self.target_tokens/real_token_count:.1%} under the "
                f"pre-2026-08-26 whole-request denominator]"
            )
        else:
            # Fallback: keep half (conservative)
            keep_ratio = 0.5
            log.info(f"Keep ratio: {keep_ratio:.1%} (fallback, no real token count)")

        keep_from_idx = self._find_keep_index(messages, keep_ratio, skip=(_pin_idx | _hid_idx),
                                              lead=_lead_in)

        # WHY THE TARGET IS MISSED, INSTRUMENTED RATHER THAN ARGUED (§21.4).
        # Observed 2026-08-26: keep_ratio is a steady ~66% (evict ~34%, ~51k
        # tokens) while actual evictions run 19-29k. Ferry moves about HALF what
        # it intends, every cycle, and two mechanisms could do that:
        #   (a) _find_keep_index computes a char-proportional cut and then WALKS
        #       FORWARD to the next plain user turn -- which in agentic traffic
        #       exists only where the human spoke, so the walk can be long and
        #       always keeps MORE than intended.
        #   (b) keep_ratio is derived from TOKENS and applied to CHARS. Any
        #       non-uniformity (JSON tool_results are char-dense) skews it.
        # These are distinguishable by logging where the char-proportional cut
        # WOULD have landed versus where the walk actually put it. Log both;
        # decide from data. Twice tonight I picked the interesting explanation
        # and was wrong.
        try:
            _raw = self._raw_char_cut(messages, keep_ratio)
            _tot = self._count_chars(messages)
            _kept_raw = self._count_chars(messages[_raw:]) if _raw is not None else -1
            _kept_act = self._count_chars(messages[keep_from_idx:])
            log.info(
                f"[CUTDIAG] char-proportional idx={_raw} -> would keep "
                f"{_kept_raw:,} chars ({(_kept_raw/_tot if _tot else 0):.1%}); "
                f"after forward-walk idx={keep_from_idx} keeps {_kept_act:,} "
                f"({(_kept_act/_tot if _tot else 0):.1%}); "
                f"walk moved {keep_from_idx - (_raw if _raw is not None else keep_from_idx)} messages")
        except Exception as _e:      # diagnostics must never break a curation
            log.debug(f"[CUTDIAG] unavailable: {_e}")

        has_existing_summary = self._has_summary(messages)
        start_idx = 2 if has_existing_summary else 0

        _pre_safe = keep_from_idx
        keep_from_idx = self._safe_cut(messages, keep_from_idx, start_idx)
        if keep_from_idx != _pre_safe:
            log.info(f"[CUTDIAG] _safe_cut moved the boundary "
                     f"{_pre_safe} -> {keep_from_idx} "
                     f"({'backward: keeps MORE' if keep_from_idx < _pre_safe else 'forward: keeps LESS'}); "
                     f"start_idx={start_idx} (prefix messages are unevictable)")

        # PRIVATE (ferry-tags §6.6, stage 2b). A repaired boundary carries tool_use blocks
        # VERBATIM from the last evicted assistant turn into the ack, i.e. into the stored
        # prefix. If that turn is private (or privacy is unknown: "all", fail closed) its
        # text would live in the prefix, so the cut walks back to one that carries nothing
        # private (keeps MORE). None -> exactly the old cut.
        if private and CURATION_MODE == "ferry" and (private.get("all") or private.get("idx")):
            keep_from_idx = self._private_cut(messages, keep_from_idx, start_idx,
                                              bool(private.get("all")), set(private.get("idx") or ()))

        # PRIVATE-RECURATE (ferry-tags, late private after promotion; review F3). `private["recurate"]`:
        # this is the FORCED re-curation of the raw history after a page whose tool_use a promoted
        # stored ack carries was made private. It needs no cap of its own: _private_cut above
        # already walks a cut that would carry a private turn's tool_use back to one that carries
        # none, and normal planning decides the rest (a forward legal cut that carries no private
        # tool_use is fine; a cap re-inflated the prefix and made a curable case "impossible").
        # When planning leaves nothing (it found no cut, or every cut at or below it carries a
        # private tool_use), the lowest clean cut above the floor is taken; none anywhere ->
        # `recurate_impossible` (the caller alarms, once, and never retries).
        if (private or {}).get("recurate") and keep_from_idx <= start_idx:
            _c = self._first_clean_cut(messages, start_idx, bool(private.get("all")),
                                       set(private.get("idx") or ()))
            if _c <= start_idx:
                self.recurate_impossible = True
                log.warning(f"[FERRY] private-recurate: no legal cut above the floor {start_idx} carries no "
                            f"private tool_use ({len(messages)} messages); nothing curated")
                return None
            log.info(f"[CUTDIAG] private-recurate: planning left no cut; the lowest clean cut is {_c} "
                     f"(keeps LESS than planned, carries nothing private)")
            keep_from_idx = _c

        if keep_from_idx <= start_idx:
            log.info("Not enough old messages to compress, passing through")
            return None

        recent_messages = messages[keep_from_idx:]

        if CURATION_MODE == "ferry":
            # Deterministic curation — no LLM. Same envelope/markers, so
            # store keying and rolling merge work unchanged.
            from curation import (FerryCurationProducer,
                                  CURATION_FRAMING_USER, CURATION_FRAMING_ACK)
            if not hasattr(self, "_curation_producer"):
                self._curation_producer = FerryCurationProducer()
            existing_payload = (self._extract_summary(messages)
                                if has_existing_summary else "")
            # Tags (§3.9 item 2): page-key dedupe and the pending set lines, only
            # when the tags layer handed them over; otherwise the call is unchanged.
            _pkw = {"private": private} if private else {}
            if (pinned or {}).get("pointer_of"):
                _pmap = pinned["pointer_of"]
                _pkw["pointer_of"] = lambda t: _pmap.get(id(t))
            if (pinned or {}).get("pending_slugs"):
                _pkw["pending_slugs"] = list(pinned["pending_slugs"])
            new_summary = self._curation_producer.produce(
                messages, start_idx, keep_from_idx, existing_payload,
                # The REAL upstream token count that tripped the trigger —
                # the producer cannot know it (it only sees messages), and
                # without it a curation row has no x on the token curve, so
                # the cliff floats free of the climb that caused it. None
                # when upstream never told us: blank, never a guess.
                real_tokens=real_token_count or None, **_pkw)
            self.last_batch = getattr(self._curation_producer, "last_batch", None)
            if not new_summary:
                log.info("Nothing to curate")
                return None
            summary_message = {
                "role": "user",
                "content": (f"{SUMMARY_MARKER}\n{new_summary}\n"
                            f"{SUMMARY_END_MARKER}\n\n{CURATION_FRAMING_USER}"),
            }
            # Repair the boundary if the first kept message needs it. The
            # ack becomes [text, tool_use...] so the tool_results that follow
            # it remain legal. Blocks are verbatim from the evicted turn.
            carried = self._orphaned_tool_uses(messages, keep_from_idx) or []
            if carried:
                ack_message = {
                    "role": "assistant",
                    "content": [{"type": "text", "text": CURATION_FRAMING_ACK}]
                               + carried,
                }
                log.info(f"Boundary repaired: carried {len(carried)} tool_use "
                         f"block(s) into the ack (verbatim).")
            else:
                ack_message = {"role": "assistant",
                               "content": CURATION_FRAMING_ACK}
            # THE PLAN COUNTS WHAT CURATION ITSELF WRITES (card T19, 2026-12-25). planned_landing was
            # the scaffolding plus the tail it meant to keep: nothing for the prefix this very call
            # just built -- one index line per evicted turn, the lines carried forward from the
            # prefix it replaces, the carry -- so a cycle that evicted 1,400 short turns landed some
            # 30k tokens "over plan" with nothing wrong, set hidden or not. The prefix is known here,
            # so it is measured, not predicted: chars/4 (an index line is ~115 characters and was
            # measured at ~29 tokens, see INDEX_DETAIL_LINES in curation.py; the request's own ratio
            # runs higher, from its JSON and code). ONLY THE REPORTED NUMBER changes: the cut above
            # was made before this and still aims the kept tail at the target, so a landing is
            # target + index by design. Whether the cut should leave room for it is a decision for
            # the core's owner (Crossing), not made here.
            if real_token_count and real_token_count > 0:
                self.planned_index = self._count_chars([summary_message, ack_message]) // 4
                self.planned_landing += self.planned_index
                log.info(f"[PLAN] + the new prefix (index and carry) ~{self.planned_index:,}: planned "
                         f"landing ~{self.planned_landing:,}")
            compressed = [summary_message, ack_message] + recent_messages
            log.info(
                f"Curation #{self._count_one()}: "
                f"{self._count_chars(messages):,} -> "
                f"{self._count_chars(compressed):,} chars (deterministic)")
            return compressed

        # PRIVATE (see _mask_private_for_summarizer): what the summarizer sees. No
        # decision -> `to_summarizer` IS `messages` and nothing below changes.
        to_summarizer, private_lines = messages, []
        if private and (private.get("all") or private.get("idx")):
            to_summarizer, private_lines = self._mask_private_for_summarizer(
                messages, start_idx, keep_from_idx, private)
        prior_private = ([ln for ln in self._extract_summary(messages).splitlines()
                          if ln.startswith(PRIVATE_SLUG_LEAD)]
                         if has_existing_summary else [])

        use_native = NATIVE_MODE and payload is not None
        if use_native:
            try:
                new_summary = self._summarize_native(
                    payload, to_summarizer, keep_from_idx, auth_headers)
            except Exception as e:
                if not NATIVE_FALLBACK:
                    raise
                # A third-party endpoint that choked on the cloned request
                # shape. One flattened retry beats a 300s cooldown and a
                # session that never compresses at all.
                log.warning(
                    f"Native compaction failed against {SUMMARIZER_BASE_URL} "
                    f"({upstream_errors.safe(e)}); retrying flattened"
                )
                use_native = False
        if not use_native:
            existing_summary = self._extract_summary(messages) if has_existing_summary else ""
            to_compress = to_summarizer[start_idx:keep_from_idx]
            if not to_compress:
                log.info("Nothing to compress")
                return None
            conversation_text = self._messages_to_text(to_compress)
            existing_section = ""
            if existing_summary:
                existing_section = (
                    "EXISTING ROLLING SUMMARY FROM PREVIOUS COMPRESSIONS "
                    "(integrate this timeline with the new conversation below — "
                    "keep all details, extend the timeline):\n"
                    f"{existing_summary}\n\n"
                )
            prompt = SUMMARIZE_PROMPT.format(
                existing_summary_section=existing_section,
                conversation=conversation_text,
            )
            log.info(
                f"Summarizing {keep_from_idx - start_idx} messages "
                f"({len(conversation_text):,} chars, flattened)..."
            )
            session_model = (payload or {}).get("model", "") if NATIVE_FALLBACK else ""
            new_summary = self._summarize_flattened(
                prompt, auth_headers, model_override=session_model)

        log.info(f"Summary generated: {len(new_summary):,} chars")
        if private_lines or prior_private:
            # The private pages' place in the prefix, deterministic (never left to the
            # model to copy): this cycle's lines and every earlier cycle's, carried forward.
            _seen, _keep = set(), []
            for ln in prior_private + private_lines:
                if ln not in _seen:
                    _seen.add(ln)
                    _keep.append(ln)
            new_summary = (f"{new_summary}\n\n{self.PRIVATE_SECTION}\n" + "\n".join(_keep))

        summary_message = {
            "role": "user",
            "content": (
                f"{SUMMARY_MARKER}\n"
                f"{new_summary}\n"
                f"{SUMMARY_END_MARKER}\n\n"
                "The above is a chronological summary of our earlier conversation. "
                "All file paths, decisions, and code changes are preserved. "
                "Continue from where we left off."
            ),
        }
        ack_message = {
            "role": "assistant",
            "content": (
                "I have the full context from our previous conversation — "
                "the timeline, all files modified, decisions made, and current state. "
                "Continuing from where we left off."
            ),
        }

        compressed = [summary_message, ack_message] + recent_messages

        original_chars = self._count_chars(messages)
        compressed_chars = self._count_chars(compressed)
        summary_chars = len(new_summary)
        recent_chars = self._count_chars(recent_messages)
        if real_token_count:
            reduction = compressed_chars / original_chars if original_chars > 0 else 0
            estimated_output_tokens = int(real_token_count * reduction)
            number = self._count_one(real_token_count - estimated_output_tokens)
            log.info(
                f"Compression #{number}: "
                f"~{real_token_count:,} -> ~{estimated_output_tokens:,} real tokens "
                f"({reduction:.0%} of original, "
                f"summary={summary_chars:,} chars, recent={recent_chars:,} chars)"
            )
        else:
            number = self._count_one((original_chars - compressed_chars) // 2)
            log.info(
                f"Compression #{number}: "
                f"{original_chars:,} -> {compressed_chars:,} chars "
                f"(summary={summary_chars:,}, recent={recent_chars:,})"
            )

        return compressed
