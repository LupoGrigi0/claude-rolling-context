#!/usr/bin/env python3
"""U1 (stage 0): proxy/pagekey.py IS server.py's normaliser+hash, and the vectors pin it.

Zara's Observatory joins a page in the sidecar to a transcript line by its page
key. That join is only a join if the key she computes is the key the proxy
computed, for every byte Claude Code can send. So three things are measured
here, and each has a control that must FAIL:

  1. VECTORS: every message list in tests/fixtures/pagekey_vectors.json (recorded
     from server.py at master 2091138, BEFORE the extraction) hashes to its
     recorded value through BOTH entry points, pagekey.hash_messages() and
     server._hash_messages(), and page_keys() yields the recorded `<hash16>.<n>`.
     Control: a copy of pagekey.py with ONE planted change in the normaliser
     (cache_control kept; then: system-reminder kept) must fail vectors -- and
     each plant must fail at least one, which also proves the fixture covers
     that path. A third plant in hash_message (the role separator) fails too.
  2. IDENTITY: `server._hash_message is pagekey.hash_message` (and the other
     three names). Not equality -- identity. Two copies that agree today are a
     fork that disagrees the day one is edited.
     Control: a module built from the same source is `==`-equal on every vector
     and is NOT `is`-identical, so the identity check is a real discriminator.
  3. CONTRACT in the fixture: vectors the module docstring says must collide
     (cache_control present/absent, reminder present/absent, key order) are
     recorded equal; repeats are `.1 .2 .3`.

Stdlib only, offline. Run: python3 tests/test_pagekey.py
"""
import shutil
import atexit
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PROXY = REPO / "proxy"
FIXTURE = REPO / "tests" / "fixtures" / "pagekey_vectors.json"
sys.path.insert(0, str(PROXY))

# Keep the suite OUT of the production debug log and home: importing server.py
# installs a FileHandler at import time, so this must be set BEFORE the import.
_tmp = tempfile.mkdtemp(prefix="pagekey-test-")

def _keep_or_remove__tmp():
    """The temp root goes at exit; it is KEPT, path printed, only when a check failed
    (stage-0 review finding 10: every run left its mkdtemp root behind)."""
    if globals().get("failed", 1):      # a crash before the counters exist keeps the dir too
        print(f"(kept {_tmp} for inspection: {failed} failed)")
    else:
        shutil.rmtree(_tmp, ignore_errors=True)


atexit.register(_keep_or_remove__tmp)

os.environ.setdefault("ROLLING_CONTEXT_HOME", os.path.join(_tmp, "home"))
os.environ.setdefault("ROLLING_CONTEXT_LOG", os.path.join(_tmp, "debug.log"))

import pagekey  # noqa: E402

_spec = importlib.util.spec_from_file_location("srv", PROXY / "server.py")
server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(server)

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({ctx})" if ctx else ""))


def load_variant(name, source):
    """A fresh module object from `source` -- a vendored copy, planted or not."""
    spec = importlib.util.spec_from_loader(name, loader=None)
    mod = importlib.util.module_from_spec(spec)
    exec(compile(source, f"<{name}>", "exec"), mod.__dict__)
    return mod


def mismatches(mod):
    """-> names of vectors whose hashes `mod.hash_messages` gets wrong."""
    return [v["name"] for v in VECTORS if mod.hash_messages(v["messages"]) != v["hashes"]]


doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
VECTORS = doc["vectors"]
SOURCE = (PROXY / "pagekey.py").read_text(encoding="utf-8")

# ---------------------------------------------------------------------------
print("fixture:")
check(f"fixture has >= 12 vectors (has {len(VECTORS)})", len(VECTORS) >= 12)
check("every vector carries messages, hashes and keys of equal length",
      all(len(v["messages"]) == len(v["hashes"]) == len(v["keys"]) for v in VECTORS))
names = [v["name"] for v in VECTORS]
check("vector names are unique", len(set(names)) == len(names))
covered = {
    "string content": lambda v: any(isinstance(m.get("content"), str) and m.get("content") for m in v["messages"]),
    "list content with a text block": lambda v: _blocks(v, "text"),
    "tool_use block": lambda v: _blocks(v, "tool_use"),
    "tool_result block": lambda v: _blocks(v, "tool_result"),
    "image block": lambda v: _blocks(v, "image"),
    "cache_control present": lambda v: "cache_control" in json.dumps(v["messages"]),
    "system-reminder present": lambda v: "<system-reminder>" in json.dumps(v["messages"]),
    "local-command-stdout present": lambda v: "<local-command-stdout>" in json.dumps(v["messages"]),
    "non-ascii unicode": lambda v: any(ord(c) > 127 for c in json.dumps(v["messages"], ensure_ascii=False)),
    "empty content": lambda v: any(m.get("content") in ("", []) for m in v["messages"]),
    "thinking block": lambda v: _blocks(v, "thinking"),
    "redacted_thinking block": lambda v: _blocks(v, "redacted_thinking"),
    "repeated page (a key with .2)": lambda v: any(k.endswith(".2") for k in v["keys"]),
}


def _blocks(v, t):
    return any(isinstance(m.get("content"), list) and any(isinstance(b, dict) and b.get("type") == t
               for b in m["content"]) for m in v["messages"])


for what, pred in covered.items():
    check(f"fixture covers: {what}", any(pred(v) for v in VECTORS))

# ---------------------------------------------------------------------------
print("\nvectors through BOTH entry points:")
bad_pk = [v["name"] for v in VECTORS if pagekey.hash_messages(v["messages"]) != v["hashes"]]
bad_srv = [v["name"] for v in VECTORS if server._hash_messages(v["messages"]) != v["hashes"]]
bad_one = [v["name"] for v in VECTORS
           if [server._hash_message(m) for m in v["messages"]] != v["hashes"]]
bad_keys = [v["name"] for v in VECTORS if pagekey.page_keys(v["messages"]) != v["keys"]]
check(f"pagekey.hash_messages() reproduces all {len(VECTORS)} recorded vectors", not bad_pk, bad_pk)
check(f"server._hash_messages() reproduces all {len(VECTORS)} recorded vectors (master's values)",
      not bad_srv, bad_srv)
check("server._hash_message() per message agrees with the vectors", not bad_one, bad_one)
check("pagekey.page_keys() reproduces every recorded `<hash16>.<n>`", not bad_keys, bad_keys)
check("the version constant is 3 and is exported", pagekey.PAGE_KEY_VERSION == 3 and "PAGE_KEY_VERSION" in pagekey.__all__)
bad_leg = [v["name"] for v in VECTORS
           if pagekey.legacy_hashes(v["messages"], v["hashes"]) != v["legacy_hashes"]
           or pagekey.legacy_page_keys(v["messages"]) != v["legacy_keys"]
           or [pagekey.legacy_hash_message(m) for m in v["messages"]] != v["legacy_hashes"]]
check("legacy_hashes() / legacy_page_keys() reproduce every recorded version 1 value", not bad_leg, bad_leg)
bad_v2 = [v["name"] for v in VECTORS
          if pagekey.v2_hashes(v["messages"], v["hashes"]) != v["hashes_v2"]
          or pagekey.page_keys_v2(v["messages"]) != v["keys_v2"]
          or [pagekey.hash_message(m, 2) for m in v["messages"]] != v["hashes_v2"]
          or [pagekey.hash_message(m, 1) for m in v["messages"]] != v["legacy_hashes"]]
check("v2_hashes() / page_keys_v2() reproduce every recorded version 2 value", not bad_v2, bad_v2)
check("version 3 differs from 2 somewhere, and not everywhere",
      0 < sum(v["hashes_v2"] != v["hashes"] for v in VECTORS) < len(VECTORS))
check("versions 1 and 2 differ exactly in the vectors that carry a thinking block",
      {v["name"] for v in VECTORS if v["legacy_hashes"] != v["hashes_v2"]}
      == {v["name"] for v in VECTORS if any(pagekey.has_thinking(m) for m in v["messages"])} != set())
check("every recorded hash is 16 lowercase hex chars",
      all(len(h) == 16 and all(c in "0123456789abcdef" for c in h) for v in VECTORS for h in v["hashes"]))
check("pagekey.hash_messages(x) == server._hash_messages(x) on every vector (the U1 equation)",
      all(pagekey.hash_messages(v["messages"]) == server._hash_messages(v["messages"]) for v in VECTORS))
check("normalize_content agrees between the two names on every message",
      all(pagekey.normalize_content(m.get("content", "")) == server._normalize_content(m.get("content", ""))
          for v in VECTORS for m in v["messages"]))
check("hashing does not mutate the input (the proxy forwards these objects)",
      all(json.dumps(v["messages"], sort_keys=True) == json.dumps(
          (lambda ms: (pagekey.hash_messages(ms), ms)[1])(json.loads(json.dumps(v["messages"]))), sort_keys=True)
          for v in VECTORS))

# ---------------------------------------------------------------------------
print("\nidentity (not a copy):")
check("server._hash_message is pagekey.hash_message", server._hash_message is pagekey.hash_message)
check("server._hash_messages is pagekey.hash_messages", server._hash_messages is pagekey.hash_messages)
check("server._normalize_content is pagekey.normalize_content",
      server._normalize_content is pagekey.normalize_content)
check("server._strip_volatile_tags is pagekey.strip_volatile_tags",
      server._strip_volatile_tags is pagekey.strip_volatile_tags)
check("server.py no longer defines its own _normalize_content / _hash_message",
      "def _normalize_content" not in (PROXY / "server.py").read_text(encoding="utf-8")
      and "def _hash_message" not in (PROXY / "server.py").read_text(encoding="utf-8"))
vendored = load_variant("pagekey_vendored", SOURCE)
check("control: a vendored copy of the same source is ==-equal on every vector ...",
      not mismatches(vendored))
check("control: ... and is NOT `is`-identical, so the identity check discriminates copy from import",
      vendored.hash_message is not pagekey.hash_message)

# ---------------------------------------------------------------------------
print("\ncontract recorded in the fixture:")
by = {v["name"]: v for v in VECTORS}
for group in doc["equal_groups"]:
    first = by[group[0]]["hashes"]
    check(f"equal group {group[0]}: {len(group)} spellings hash identically "
          f"({', '.join(group[1:])})", all(by[n]["hashes"] == first for n in group))
rep = by["repeats_heartbeat"]
check("repeats: byte-identical pages share hash16 and take .1 .2 .3",
      rep["hashes"][0] == rep["hashes"][2] == rep["hashes"][4]
      and [k.rsplit(".", 1)[1] for k in rep["keys"]] == ["1", "1", "2", "2", "3"])
check("role is part of the key: same text as user and assistant differ",
      by["str_user"]["hashes"] != by["str_assistant"]["hashes"])
check("an unclosed <system-reminder> is NOT stripped (close tag required)",
      by["str_unclosed_reminder"]["hashes"] != by["str_user"]["hashes"])

# ---------------------------------------------------------------------------
print("\ncontrols: a planted change to the normaliser must make the vectors FAIL")
plants = {
    "cache_control kept (not dropped)":
        ('if k == "cache_control":\n                        continue',
         'if k == "cache_control__planted":\n                        continue'),
    "system-reminder no longer stripped":
        ("system-reminder|local-command-caveat|local-command-stdout|\"\n    r\"available-deferred-tools)>.*?</",
         "planted-reminder|local-command-caveat|local-command-stdout|\"\n    r\"available-deferred-tools)>.*?</"),
    "thinking blocks hashed again":
        ("if _is_thinking(block) and version >= 2:", "if False:"),
    "a block that is only a reminder kept as an empty one":
        ("if version >= 3 and _only_reminders(block):", "if False:"),
    "a lone text block hashed as a list again":
        ("if (version >= 3 and role != \"assistant\"", "if (False and role != \"assistant\""),
    "role separator changed in hash_message":
        ('raw = f"{role}:{content}"', 'raw = f"{role}|{content}"'),
}
for what, (old, new) in plants.items():
    # The anchor must be in the live source exactly once: if the normaliser was
    # edited so it is not, that is a FAIL with a reason, never a crash (a crash
    # prints no summary line and run_all.py would read it as NO-VERDICT).
    if SOURCE.count(old) != 1:
        check(f"control: plant anchor for '{what}' present exactly once in proxy/pagekey.py",
              False, f"found {SOURCE.count(old)} times -- the normaliser changed; re-record or re-anchor")
        continue
    planted = load_variant("pagekey_planted", SOURCE.replace(old, new))
    bad = mismatches(planted)
    check(f"control: {what} -> {len(bad)} of {len(VECTORS)} vectors FAIL (must be > 0)", len(bad) > 0)
    # ...and the planted module is a working module otherwise (so the failures are the plant's).
    check(f"control: ... planted module still runs end to end ({what})",
          isinstance(planted.page_keys(VECTORS[0]["messages"]), list))

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
