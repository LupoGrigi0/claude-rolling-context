#!/usr/bin/env python3
"""The cheaper ways to the same numbers (ship-card fix 9, 2026-12-25): each is compared with the code it
replaced, taken from history (the tree before the view file), never with a copy typed here.

  N  pages_chars(msgs), one json.dumps of the whole list minus brackets and separators, equals the sum of the
     old page_chars over the pages: unicode, escapes, lone surrogates, nested blocks, empty strings, lists and
     objects, null and absent content, numbers, images, and pages that do not serialise at all; every prefix of
     the list, and 200 shuffled samples (seeded). control: the same formula with one character per separator.
  H  _has, segment and pairs_adjacent, rewritten or cached, answer as the old ones on the same material.
  P  tags.json: the bytes persist() writes are what the old writer writes for the same state.
  D  resolve decides the same: tests/load/tags_timing.py's replay (a prefix, a ka-thunked set half swept, pins
     and priority groups) on both modules: the wire of every request, as positions in the raw history, the wire
     estimate and the op outcomes. control: a planted resolve that drops nothing is told apart.

In process, private temp root. The times themselves: tests/load/tags_timing.py. Hark, 2026-12-25.
"""
import importlib.util
import json
import random
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import _tags_proxy as tp  # noqa: E402
from _tags_s3 import Checker  # noqa: E402
import ferry_tags as ft  # noqa: E402


def module(path, name):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-speed-"))
tt = module(REPO / "tests" / "load" / "tags_timing.py", "tags_timing")

B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
loop = []
loop.append(loop)
PAGES = [
    {"role": "user", "content": "plain"}, {"role": "user", "content": ""}, {"role": "assistant", "content": []},
    {"role": "user", "content": None}, {"role": "user"}, {"role": "user", "content": {}}, {"role": "user", "content": [[]]},
    {"role": "user", "content": "quotes \" and \\ back\\slashes, tabs\t, newlines\r\n, nul \x00, del \x7f, </tag>"},
    {"role": "user", "content": "café, 测试, שלום, \U0001f6a2\U0001f600,    , ﻿"},
    {"role": "user", "content": "a lone surrogate \ud83d here"},
    {"role": "user", "content": ", ], [ and the separators themselves, \", \""},
    {"role": "assistant", "content": [{"type": "thinking", "thinking": "hé", "signature": "s="},
                                      {"type": "text", "text": ""},
                                      {"type": "tool_use", "id": "t1", "name": "Read",
                                       "input": {"a": {"b": [1, 2.5, -0.0, 1e300, True, None, {"c": []}]}, "ü": "\U0001f600"}}]},
    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": False,
                                  "content": [{"type": "text", "text": "x" * 5000}, {"type": "text", "text": ""}]},
                                 {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": B64}}]},
    {"role": "user", "content": [{"type": "text", "text": "cached", "cache_control": {"type": "ephemeral"}}, "a bare string", 7]},
    {"role": "user", "content": 42}, {"role": "user", "content": float("nan")},
]
BAD = [{"role": "user", "content": {1, 2}}, {"role": "user", "content": [{"type": "text", "text": b"bytes"}]},
       {"role": "user", "content": loop}, "not a page at all"]

try:
    tree, sha, _i = tp.history_tree(root, "before", "VIEW_NAME", "proxy/ferry_tags.py")
    check(f"setup: the code before, from history ({sha[:10]}): it has page_chars and no pages_chars", tree is not None, sha)
    if tree is None:
        raise SystemExit(3)
    old = module(tree / "proxy" / "ferry_tags.py", "ferry_tags_before")
    check("setup: they are two modules", hasattr(old, "page_chars") and not hasattr(old, "pages_chars")
          and hasattr(ft, "pages_chars"))

    print("N the wire's size")

    def old_sum(ms):
        return sum(old.page_chars(m) for m in ms)
    wrong = [i for i in range(len(PAGES) + 1) if ft.pages_chars(PAGES[:i]) != old_sum(PAGES[:i])]
    check(f"pages_chars == the old sum on every prefix of {len(PAGES)} varied pages (the empty list included)", not wrong, wrong)
    one = [i for i, m in enumerate(PAGES) if ft.pages_chars([m]) != old.page_chars(m)]
    check("... and on each page alone", not one, one)
    rnd = random.Random(20261225)
    wrong = 0
    for _ in range(200):
        s = [rnd.choice(PAGES) for _ in range(rnd.randint(1, 60))]
        wrong += ft.pages_chars(s) != old_sum(s)
    check("... and on 200 seeded random mixes of 1 to 60 pages", wrong == 0, wrong)
    mixed = PAGES + BAD
    rnd.shuffle(mixed)
    check(f"with {len(BAD)} pages that do not serialise (a set, bytes, a loop, a page that is no object) it is still the old "
          "sum (they count 0)", ft.pages_chars(mixed) == old_sum(mixed) == old_sum(PAGES), (ft.pages_chars(mixed), old_sum(mixed)))
    check("CONTROL (must fail it): one character per separator is NOT the old sum",
          len(json.dumps([m.get("content", "") for m in PAGES], ensure_ascii=False)) - 2 - (len(PAGES) - 1) != old_sum(PAGES))

    print("H the page tests")
    kinds = ("text", "tool_use", "tool_result", "image", "thinking", None)
    check(f"_has answers as before on every page and {len(kinds)} block types",
          all(ft._has(m, k) == old._has(m, k) for m in PAGES for k in kinds))
    conv = [m for i in range(30) for m in tt.group(i)] + [{"role": "user", "content": "go"}]
    broken = [conv, conv[2:], conv[1:], conv[:7] + conv[8:], conv[:6] + conv[5:], [], PAGES]
    check("segment and pairs_adjacent answer as before on a whole history and on ones cut in the middle of a tool call",
          all(ft.segment(c) == old.segment(c) and ft.pairs_adjacent(c) == old.pairs_adjacent(c) for c in broken)
          and ft.pairs_adjacent(conv) and not ft.pairs_adjacent(conv[2:]))

    print("P the sidecar's bytes")

    # "The same state" is handed to both, the one a fresh store has today. A fresh store of the old module lacks one
    # key since 2026-12-24: `page_keys` (thinking left the page keys; the store says which form it holds).
    fresh, was = ft.Tags.fresh_state("cfg"), old.Tags.fresh_state("cfg")
    check("a fresh store differs from the old one by `page_keys: 2` and nothing else, order included",
          list(fresh) == list(was) + ["page_keys"] and fresh["page_keys"] == ft.PAGE_KEY_VERSION == 2
          and {k: v for k, v in fresh.items() if k != "page_keys"} == was, (list(fresh), list(was)))

    def written(mod, name):
        d = root / name
        d.mkdir()
        t = mod.Tags({"enabled": True, "kill_switch": str(root / "none")}, str(d), flush_seconds=0)
        mod._now = lambda: "2026-12-25T00:00:00Z"
        t.state = dict(json.loads(json.dumps(fresh)), config_hash=t.config_hash)
        t.state["kinds"] = {"k": {"why": "café \U0001f600 \"q\" \\ \n", "count": 2, "fired": [None, 1.5, {"from": ["a", "b"]}]}}
        t.state["bindings"] = {"0123456789abcdef.1": {"tags": [], "private": True}}
        t.flush()
        return (d / "tags.json").read_bytes()
    a, b = written(ft, "p-now"), written(old, "p-before")
    check(f"persist() writes the same bytes for the same state ({len(a)})", a == b and len(a) > 200, next(((i, a[max(0, i - 60):i + 60], b[max(0, i - 60):i + 60])
                                              for i in range(max(len(a), len(b))) if a[i:i + 1] != b[i:i + 1]), None))

    print("D what resolve decides")
    o = {}
    for name, mod in (("now", ft), ("before", old)):
        (root / f"d-{name}").mkdir()
        o[name] = tt.replay(mod, root / f"d-{name}", 240, 5)
    n, h = o["now"], o["before"]
    check(f"setup: the four ops applied in both ({n['outcomes']}); the wire of the last request is not the un-overlaid one: "
          "the set's tail half is withheld, evicted pins and priority groups ride after the prefix",
          sorted(n["outcomes"].values()) == ["applied"] * 4 and h["outcomes"] == n["outcomes"]
          and n["wires"][-1][:2] == [-1, -1] and n["wires"][-1][2] < n["wires"][-1][-1] and n["wires"][0] != n["wires"][-1],
          n["outcomes"])
    check(f"the wire of all {len(n['wires'])} requests is the same, page for page, and so is the wire estimate",
          n["wires"] == h["wires"] and n["est"] == h["est"] and n["est"][-1], (n["est"], h["est"]))

    class NoWithhold(ft.Tags):                            # PLANTED: a resolve that decides otherwise
        def _withhold(self, *a_):
            return None
    fake = type("m", (), {"Tags": NoWithhold, "hash_messages": staticmethod(ft.hash_messages)})
    (root / "d-plant").mkdir()
    c = tt.replay(fake, root / "d-plant", 240, 5)
    check("CONTROL (must fail it): a resolve that withholds nothing ships another wire, and the comparison sees it",
          c["wires"] != h["wires"] and c["est"] != h["est"])
except SystemExit:
    print("COULD-NOT-LOOK: no before-tree")
finally:
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
