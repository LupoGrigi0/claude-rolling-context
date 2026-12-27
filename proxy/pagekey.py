"""Page keys: the content-derived identity of one message in a Claude Code history.

THE SINGLE IMPLEMENTATION. server.py imports these functions under its old
private names (`_strip_volatile_tags`, `_normalize_content`, `_hash_message`,
`_hash_messages`); it does not keep a copy. `server._hash_message is
pagekey.hash_message` is asserted by tests/test_pagekey.py, so an outside
consumer (Zara's Observatory, ship card U1) that imports this module computes
exactly what the proxy computes for the same bytes -- a join, not a guess.
Stdlib only. Importing it has no side effects.

KEY FORMAT
----------
    hash16 = sha256(f"{role}:{content}".encode("utf-8", errors="replace")).hexdigest()[:16]
    key    = f"{hash16}.{n}"

where:

* `role` is `msg.get("role", "")` -- the role is part of the hash, so the same
  text as user and as assistant are different pages.
* `content` is `normalize_content(msg.get("content", ""))`, and then, if the
  result is not a `str`, `json.dumps(result, sort_keys=True)` with the stdlib
  defaults (`ensure_ascii=True`, separators `", "` / `": "`). A `str` is hashed
  as-is, never JSON-quoted; a list, dict, number, `None` go through json.dumps.
  A message with no `content` key hashes as `""`.
* `normalize_content` strips what Claude Code changes between requests without
  the page having changed (see VOLATILE_TAGS_RE and the function):
    - every `cache_control` key, at any block depth, is dropped;
    - every `thinking` and `redacted_thinking` block is dropped (2026-12-24).
      Between claude-opus-5-5 and claude-opus-5-6 Claude Code (2.1.353) strips
      the previous model's thinking from the whole history and sends it again
      on the way back: the page is the same page. That is the ONLY pair for
      which dropping thinking is enough. To other models it rewrites more (see
      OTHER MODELS below), and the keys of the rewritten pages change.
      A message that held only thinking hashes as an empty list, `[]`;
    - a user or system message that is a single plain text block is that text, as
      a string (version 3). THIS IS THE MEASURED REASON FOR VERSION 3: Claude Code
      sends the newest message as a list (cache_control needs a block) and the
      same message as a string on the next request, which renamed the page of the
      message just typed;
    - a text block that is ONLY such a tag (a reminder and nothing else) is left
      out when other content remains (version 3). A PRECAUTION: Claude Code
      dropping such a block from an old message is UNOBSERVED (as of 2026-12-25:
      10 sessions, about 640 request pairs, 2.1.353 and 2.1.285). If it does, the
      page keeps its name. When nothing else is left, one empty text block stays;
    - `<system-reminder>…</system-reminder>`, `<local-command-caveat>…</…>`,
      `<local-command-stdout>…</…>` and `<available-deferred-tools>…</…>`
      spans (non-greedy, DOTALL, closing tag required) are removed from string
      content and from every `text` field; a block's `content` field (string
      or list -- tool_result) is normalised recursively;
    - everything else (tool_use `input`, image `source`, `is_error`, unknown
      keys, non-dict list elements) passes through untouched, so block key
      order does not matter (sort_keys) but any other byte does.
* `n` is the 1-based ordinal of that `hash16` within the ONE message list the
  keys were computed over -- the raw full history Claude Code sent -- so
  byte-identical repeats (three keepalive prompts) get `.1`, `.2`, `.3` and
  never collide (DESIGN §2 "page key", Zara F8). `n` is a property of the list,
  not of the message: compute keys over the whole history, not over a slice.

The hash is truncated to 16 hex characters (64 bits).

VERSIONS. A change here is a change to every persisted match table and tag
store, so the older hashes stay computable:
    3  page_keys()         hash_messages()   now
    2  page_keys_v2()      v2_hashes()       2026-12-24: a lone text block was a list,
                                             reminder-only blocks left an empty block
    1  legacy_page_keys()  legacy_hashes()   before: thinking blocks were hashed too
For most messages all three are the same value. Stores written under 1 and 2 stay
supported: their chains still match, and are converted when they do.

A message with NOTHING but reminders keeps an empty form, as in version 2, and is
not dropped: every such message has one of BLANK_HASHES. They are still separate
pages (the ordinal), but they say nothing about which conversation this is, so a
chain of turns may not be recognised by them (server._anchored).

READING KEYS FROM OUTSIDE (the Observatory). For one full message list, look a
recorded key up in page_keys(messages) first, then page_keys_v2(messages), then
legacy_page_keys(messages). All are positional: index i of each list is message i.
`"page_keys": 3` in tags.json does not mean every key is version 3: a history not
seen since an upgrade keeps its older keys, listed under `unkeyed`.

OTHER MODELS (measured 2026-12-25; not handled, a decision for Crossing). To
sonnet-5 the `system` message at index 1 is reworded. To haiku-4-5, sonnet-4-6
and opus-4-6 every `system` message is folded away and messages[0] goes from 3
blocks to 9. A hash of a CANONICAL form (system messages skipped, a str as one
text block, text trimmed, empty blocks dropped, neighbours of one role joined)
would match across those (version 3 does the str part and no more), but then one canonical message is no longer one raw
message, and everything here assumes it is. It would need a raw-position map:
for each canonical message the span of raw messages it came from, on both sides.
The end of a match must be translated through it and must fall on a raw message
boundary on both sides, or the match refused. The same map must serve the stored
chain, the lineage (end position and digest), the page keys and their ordinals,
and the tag overlays, which place raw messages by identity. If it is wrong by
one: too far, and a message no curation saw leaves the wire and is in no archive;
too short, and a turn is sent twice, or the tail starts with a tool_result whose
tool_use is behind the prefix, and server._validate_tool_pairs then drops
everything before it, the prefix included. For tags, a private page joined to its
neighbour is no longer a page of its own: undecidable must mean private. And two
histories that differ only in system messages would become one. It would be one
more version of the key, with this one as another older form to convert.

Test vectors: tests/fixtures/pagekey_vectors.json, recorded from master
2091138 before this module existed, with `hashes_v2` / `keys_v2` and
`legacy_hashes` / `legacy_keys` beside the current ones;
tests/test_pagekey.py checks every vector
through BOTH entry points and proves a planted change to the normaliser fails
them.
"""
import hashlib
import json
import re

PAGE_KEY_VERSION = 3          # see VERSIONS above

__all__ = [
    "PAGE_KEY_VERSION",
    "BLANK_HASHES",
    "legacy_page_keys",
    "page_keys_v2",
    "v2_hashes",
    "VOLATILE_TAGS_RE",
    "strip_volatile_tags",
    "normalize_content",
    "hash_message",
    "hash_messages",
    "page_keys",
    "THINKING_TYPES",
    "has_thinking",
    "legacy_hash_message",
    "legacy_hashes",
]

VOLATILE_TAGS_RE = re.compile(
    r"<(?:system-reminder|local-command-caveat|local-command-stdout|"
    r"available-deferred-tools)>.*?</(?:system-reminder|local-command-caveat|"
    r"local-command-stdout|available-deferred-tools)>",
    re.DOTALL,
)


# Bound to the model that wrote them; Claude Code drops them when it sends the history to another.
THINKING_TYPES = ("thinking", "redacted_thinking")


def _is_thinking(block):
    return isinstance(block, dict) and block.get("type") in THINKING_TYPES


def strip_volatile_tags(text: str) -> str:
    """Strip Claude Code's dynamic tags that change between requests."""
    return VOLATILE_TAGS_RE.sub("", text)


def _only_reminders(block):
    """A text block that is nothing once its volatile tags are gone (and had some)."""
    if not isinstance(block, dict) or block.get("type") != "text" or not isinstance(block.get("text"), str):
        return False
    if not block["text"].lstrip().startswith("<"):
        return False
    rest = strip_volatile_tags(block["text"])
    return rest != block["text"] and not rest.strip()


def normalize_content(content, version=PAGE_KEY_VERSION):
    """Strip volatile metadata (cache_control, system-reminder, thinking blocks, blocks that are
    only a reminder) for stable hashing, as key version `version` does it (see VERSIONS above)."""
    if isinstance(content, str):
        return strip_volatile_tags(content)
    if isinstance(content, list):
        result, blank = [], False
        for block in content:
            if _is_thinking(block) and version >= 2:
                continue
            if version >= 3 and _only_reminders(block):
                blank = True
                continue
            if isinstance(block, dict):
                b = {}
                for k, v in block.items():
                    if k == "cache_control":
                        continue
                    if k == "content" and isinstance(v, (list, str)):
                        b[k] = normalize_content(v, version)
                    elif k == "text" and isinstance(v, str):
                        b[k] = strip_volatile_tags(v)
                    else:
                        b[k] = v
                result.append(b)
            else:
                result.append(block)
        if blank and not result:
            result.append({"type": "text", "text": ""})
        return result
    return content


def hash_message(msg: dict, version=PAGE_KEY_VERSION) -> str:
    """Stable hash of a message, ignoring what Claude Code changes without the page changing."""
    role = msg.get("role", "")
    content = normalize_content(msg.get("content", ""), version)
    if (version >= 3 and role != "assistant" and isinstance(content, list) and len(content) == 1
            and isinstance(content[0], dict) and set(content[0]) == {"type", "text"}
            and content[0]["type"] == "text" and isinstance(content[0]["text"], str)):
        content = content[0]["text"]
    if not isinstance(content, str):
        content = json.dumps(content, sort_keys=True)
    raw = f"{role}:{content}"
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:16]


class Hashes(list):
    """The hashes of one message list. It remembers what the older versions made of the SAME list (_older): one request asks four times,
    and each time some thousand pages were read again (2026-12-27, card T26). It holds no message: a stored chain can keep such a list
    for days."""
    __slots__ = ("older",)


def hash_messages(messages: list) -> list:
    return Hashes(hash_message(m) for m in messages)


# What a message with nothing in it but reminders (or thinking) hashes to: see VERSIONS above.
BLANK_HASHES = frozenset(hash_message({"role": role, "content": c}) for role in ("user", "assistant", "system")
                         for c in ("", [], [{"type": "text", "text": ""}]))


def has_thinking(msg) -> bool:
    """The message carries a thinking block: its version 1 hash is unlike any other's."""
    c = msg.get("content") if isinstance(msg, dict) else None
    return isinstance(c, list) and any(_is_thinking(b) for b in c)


def _may_differ(msg):
    """-> (can the version 2 hash be another than today's, can the version 1 hash, is it one text and nothing else: then those two are the same)."""
    c = msg.get("content") if isinstance(msg, dict) else None
    if not isinstance(c, list):
        return False, False, False
    lone = len(c) == 1 and isinstance(c[0], dict) and c[0].get("type") == "text"
    v2 = ((lone and msg.get("role") != "assistant")
          or any(_only_reminders(b) or (isinstance(b, dict) and isinstance(b.get("content"), list)
                                        and any(_only_reminders(x) for x in b["content"])) for b in c))
    return v2, v2 or has_thinking(msg), lone and "content" not in c[0]


def _older(messages, hashes, version):
    """`hashes` as `version` (1 or 2) computed them, or `hashes` itself when no message differs."""
    known = getattr(hashes, "older", None)
    if known is None or known[0] != id(messages):
        out = {1: None, 2: None}                          # None: the same as today's (never `hashes` itself: that would be a cycle)
        for i, m in enumerate(messages):
            v2, v1, lone = _may_differ(m)
            if not v1:
                continue
            h2 = hash_message(m, 2) if v2 else hashes[i]
            h1 = h2 if lone else hash_message(m, 1)       # (thinking can also stand inside a tool's result)
            for v, h in ((2, h2), (1, h1)):
                if h != hashes[i]:
                    if out[v] is None:
                        out[v] = list(hashes)
                    out[v][i] = h
        known = (id(messages), out)
        if isinstance(hashes, Hashes):
            hashes.older = known
    return hashes if known[1][version] is None else known[1][version]


def legacy_hash_message(msg: dict) -> str:
    """The version 1 hash (thinking blocks included)."""
    return hash_message(msg, 1)


def legacy_hashes(messages: list, hashes: list) -> list:
    """`hashes` (hash_messages(messages)) as version 1 computed them; `hashes` itself when no
    message differs. Only the messages that can differ are hashed again."""
    return _older(messages, hashes, 1)


def v2_hashes(messages: list, hashes: list) -> list:
    """The same for version 2."""
    return _older(messages, hashes, 2)


def page_keys(messages: list) -> list:
    """`<hash16>.<n>` per message, n = 1-based occurrence of that hash in `messages`."""
    return _numbered(hash_messages(messages))


def legacy_page_keys(messages: list) -> list:
    """The version 1 keys of the same messages (thinking blocks in the hash)."""
    return _numbered(legacy_hashes(messages, hash_messages(messages)))


def page_keys_v2(messages: list) -> list:
    """The version 2 keys of the same messages."""
    return _numbered(v2_hashes(messages, hash_messages(messages)))


def _numbered(hashes):
    counts = {}
    keys = []
    for h in hashes:
        counts[h] = counts.get(h, 0) + 1
        keys.append(f"{h}.{counts[h]}")
    return keys
