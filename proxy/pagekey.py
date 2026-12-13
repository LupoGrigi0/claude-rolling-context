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

The hash is truncated to 16 hex characters (64 bits). That is master's
behaviour and the compression store's stored `original_hashes` depend on it,
so it is frozen; a change here is a change to every persisted match table.

Test vectors: tests/fixtures/pagekey_vectors.json, recorded from master
2091138 before this module existed; tests/test_pagekey.py checks every vector
through BOTH entry points and proves a planted change to the normaliser fails
them.
"""
import hashlib
import json
import re

__all__ = [
    "VOLATILE_TAGS_RE",
    "strip_volatile_tags",
    "normalize_content",
    "hash_message",
    "hash_messages",
    "page_keys",
]

VOLATILE_TAGS_RE = re.compile(
    r"<(?:system-reminder|local-command-caveat|local-command-stdout|"
    r"available-deferred-tools)>.*?</(?:system-reminder|local-command-caveat|"
    r"local-command-stdout|available-deferred-tools)>",
    re.DOTALL,
)


def strip_volatile_tags(text: str) -> str:
    """Strip Claude Code's dynamic tags that change between requests."""
    return VOLATILE_TAGS_RE.sub("", text)


def normalize_content(content):
    """Strip volatile metadata (cache_control, system-reminder) for stable hashing."""
    if isinstance(content, str):
        return strip_volatile_tags(content)
    if isinstance(content, list):
        result = []
        for block in content:
            if isinstance(block, dict):
                b = {}
                for k, v in block.items():
                    if k == "cache_control":
                        continue
                    if k == "content" and isinstance(v, (list, str)):
                        b[k] = normalize_content(v)
                    elif k == "text" and isinstance(v, str):
                        b[k] = strip_volatile_tags(v)
                    else:
                        b[k] = v
                result.append(b)
            else:
                result.append(block)
        return result
    return content


def hash_message(msg: dict) -> str:
    """Stable hash of a message, ignoring cache_control metadata."""
    role = msg.get("role", "")
    content = normalize_content(msg.get("content", ""))
    if not isinstance(content, str):
        content = json.dumps(content, sort_keys=True)
    raw = f"{role}:{content}"
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:16]


def hash_messages(messages: list) -> list:
    return [hash_message(m) for m in messages]


def page_keys(messages: list) -> list:
    """`<hash16>.<n>` per message, n = 1-based occurrence of that hash in `messages`.

    New in this module (nothing in server.py calls it yet); the hashes it is
    built from are master's.
    """
    counts = {}
    keys = []
    for h in hash_messages(messages):
        counts[h] = counts.get(h, 0) + 1
        keys.append(f"{h}.{counts[h]}")
    return keys
