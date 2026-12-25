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
      Claude Code strips the previous model's thinking from the whole history
      when a session changes model (`--model`, `--fallback-model`) and sends it
      again when the session returns to that model: the page is the same page.
      A message that held only thinking hashes as an empty list, `[]`;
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

LEGACY HASHES. Until 2026-12-24 the hash covered thinking blocks, and every
match table and tag store written before then holds hashes made that way. A
change here is a change to every persisted match table, so the old hash stays
computable: `legacy_hashes()` / `legacy_hash_message()`. The two differ ONLY
for a message that carries a thinking block; for every other message they are
the same value.

READING KEYS FROM OUTSIDE (the Observatory). `PAGE_KEY_VERSION` is 2: keys as
page_keys() makes them now. Version 1 is legacy_page_keys(). tags.json says
`"page_keys": 2` once a Ferry of this version has re-keyed it, but it can hold
version 1 keys after that: a page is re-keyed when a request carries it with its
thinking, and a history not seen since the upgrade is still version 1. So for
one full message list, look a recorded key up in page_keys(messages) first and
then in legacy_page_keys(messages). Both are positional: index i of either list
is message i.

Test vectors: tests/fixtures/pagekey_vectors.json, recorded from master
2091138 before this module existed (the thinking vectors were added with the
change above; no older vector carried a thinking block, so none changed);
tests/test_pagekey.py checks every vector
through BOTH entry points and proves a planted change to the normaliser fails
them.
"""
import hashlib
import json
import re

PAGE_KEY_VERSION = 2          # 1: thinking blocks in the hash (until 2026-12-24); 2: not

__all__ = [
    "PAGE_KEY_VERSION",
    "legacy_page_keys",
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


# Bound to the model that wrote them; Claude Code drops them at a model change.
THINKING_TYPES = ("thinking", "redacted_thinking")


def _is_thinking(block):
    return isinstance(block, dict) and block.get("type") in THINKING_TYPES


def strip_volatile_tags(text: str) -> str:
    """Strip Claude Code's dynamic tags that change between requests."""
    return VOLATILE_TAGS_RE.sub("", text)


def normalize_content(content, keep_thinking=False):
    """Strip volatile metadata (cache_control, system-reminder, thinking blocks) for stable
    hashing. `keep_thinking`: the legacy form (see LEGACY HASHES above)."""
    if isinstance(content, str):
        return strip_volatile_tags(content)
    if isinstance(content, list):
        result = []
        for block in content:
            if _is_thinking(block) and not keep_thinking:
                continue
            if isinstance(block, dict):
                b = {}
                for k, v in block.items():
                    if k == "cache_control":
                        continue
                    if k == "content" and isinstance(v, (list, str)):
                        b[k] = normalize_content(v, keep_thinking)
                    elif k == "text" and isinstance(v, str):
                        b[k] = strip_volatile_tags(v)
                    else:
                        b[k] = v
                result.append(b)
            else:
                result.append(block)
        return result
    return content


def hash_message(msg: dict, keep_thinking=False) -> str:
    """Stable hash of a message, ignoring cache_control metadata and thinking blocks."""
    role = msg.get("role", "")
    content = normalize_content(msg.get("content", ""), keep_thinking)
    if not isinstance(content, str):
        content = json.dumps(content, sort_keys=True)
    raw = f"{role}:{content}"
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:16]


def hash_messages(messages: list) -> list:
    return [hash_message(m) for m in messages]


def has_thinking(msg) -> bool:
    """The message carries a thinking block: the only case where the legacy hash differs."""
    c = msg.get("content") if isinstance(msg, dict) else None
    return isinstance(c, list) and any(_is_thinking(b) for b in c)


def legacy_hash_message(msg: dict) -> str:
    """The hash as it was before thinking blocks were ignored."""
    return hash_message(msg, keep_thinking=True)


def legacy_hashes(messages: list, hashes: list) -> list:
    """`hashes` (hash_messages(messages)) as the old code computed them. Only messages that
    carry thinking are hashed again; `hashes` itself comes back when none does."""
    at = [i for i, m in enumerate(messages) if has_thinking(m)]
    if not at:
        return hashes
    out = list(hashes)
    for i in at:
        out[i] = legacy_hash_message(messages[i])
    return out


def page_keys(messages: list) -> list:
    """`<hash16>.<n>` per message, n = 1-based occurrence of that hash in `messages`."""
    return _numbered(hash_messages(messages))


def legacy_page_keys(messages: list) -> list:
    """The version 1 keys of the same messages (thinking blocks in the hash)."""
    return _numbered(legacy_hashes(messages, hash_messages(messages)))


def _numbered(hashes):
    counts = {}
    keys = []
    for h in hashes:
        counts[h] = counts.get(h, 0) + 1
        keys.append(f"{h}.{counts[h]}")
    return keys
