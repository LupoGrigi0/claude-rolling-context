"""Tag names that look like a reserved word and are not one (2026-12-26).

`add Private ...`, `add privat ...`, `add private: ...` made a set of that name, and `status` said applied: a mind could
believe a page private that was not. The CLI refuses such a name before it queues anything, and the proxy refuses it
again. It is never corrected: only the mind knows whether it meant the word or a name of its own.
"""
import re
import unicodedata

NAME_MAX = 40                            # characters of a pin's name (`ferry_tag.py name`)
RESERVED = ("private", "pinned", "priority")
PREFIX = "synopsis-of"                   # reserved as `synopsis-of:NAME`
_SAME = {"pin": "pinned", "pins": "pinned", "pinning": "pinned", "unpin": "pinned", "unpinned": "pinned"}


def _bare(word):
    return re.sub(r"[^a-z0-9]", "", word.casefold())


def _distance(a, b, limit):
    """Edits (a letter more, less, other, or two swapped) between a and b; `limit` + 1 when there are more."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    before, row = None, list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        old, row = row, [i]
        for j, y in enumerate(b, 1):
            d = min(old[j] + 1, row[j - 1] + 1, old[j - 1] + (x != y))
            if before is not None and j > 1 and x == b[j - 2] and a[i - 2] == y:
                d = min(d, before[j - 2] + 1)
            row.append(d)
        before = old
    return row[-1]


def meant(name):
    """-> the reserved word `name` nearly is, or None (it is one of them exactly, or a name of its own)."""
    if not isinstance(name, str) or name in RESERVED or (name.startswith(PREFIX + ":") and len(name) > len(PREFIX) + 1):
        return None
    for word in {_bare(name), _bare(re.split(r"[:@+]", name, maxsplit=1)[0])}:
        if word in _SAME:
            return _SAME[word]
        for r in (*RESERVED, PREFIX):
            limit = 2 if len(r) >= 7 else 1
            if word and _distance(word, _bare(r), limit) <= limit:
                return r if r != PREFIX else PREFIX + ":NAME"
    return None


def name_fault(text):
    """Why `text` cannot be a pin's name, or None. A name is shown to people, in a page: refused, never changed."""
    if not isinstance(text, str) or not text.strip():
        return "a name needs at least one letter"
    if len(text) > NAME_MAX:
        return f"a name has at most {NAME_MAX} characters, this one has {len(text)}"
    if text != text.strip():
        return "a name does not begin or end with a space"
    if any(unicodedata.category(c)[0] == "C" or unicodedata.category(c) in ("Zl", "Zp") for c in text):
        return "a name is one line of plain characters (no control or invisible ones)"
    if set(text) & set("<>&\"'`\\"):
        return "a name has none of < > & \" ' ` \\"
    return None


def refusal(name, word):
    return (f"{name!r} is not the reserved tag `{word}`, only much like it: nothing was marked. If you meant `{word}`, type it exactly so. "
            f"If you want a name of your own, take one less like it.")
