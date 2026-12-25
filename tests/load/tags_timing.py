#!/usr/bin/env python3
"""What the tags layer costs per request, by stage, at 500, 1,500 and 3,700 pages: this tree against the
tree before the view file (from history), on the same histories. Not a suite: it prints, it judges nothing.

    python3 tests/load/tags_timing.py                       both trees, 500 1500 3700 pages, 25 requests each
    python3 tests/load/tags_timing.py --pages 3700 -n 60    another size, more requests
    python3 tests/load/tags_timing.py --profile 3700        cProfile of this tree's stages at that size
    python3 tests/load/tags_timing.py --before DIR          another checkout as the "before" tree
    python3 tests/load/tags_timing.py --records             the comparison of pages that carry a <system-reminder>
                                                            with their archived records: 1,400 hidden groups behind
                                                            60 MB of archive (--groups N --mb N), against the tree
                                                            before they were read once per request

In process, no proxy and no upstream: the module's four hook calls in the handler's order (classify, consume,
resolve, mark_seen) on a request parsed afresh from JSON each time, as the handler does. The history grows by
one turn per request; the first pages are behind a curated prefix; a ka-thunked set (half swept, half in the
tail), pins and priority groups are in play, so every stage has its work. Hashing the pages is the proxy's own
and is timed apart. Each tree runs in its own process, one after the other. The two trees must also DECIDE the
same: the wire each request ships, as positions in the raw history, is compared request by request, and so is
the wire's estimate.

Run it on a quiet box, pinned (taskset). Hark, 2026-12-25.
"""
import argparse
import importlib.util
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
STAGES = ("classify", "consume", "resolve", "mark_seen")
WARM = 3
TOOLS = [{"name": f"tool{i}", "description": "d", "input_schema": {"type": "object", "properties": {}}} for i in range(40)]


def load(tree, name="ferry_tags_timed"):
    """proxy/ferry_tags.py of `tree`, with that tree's own proxy/ first on the path."""
    sys.path.insert(0, str(Path(tree) / "proxy"))
    spec = importlib.util.spec_from_file_location(name, str(Path(tree) / "proxy" / "ferry_tags.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def group(i, mark="", chars=1200):
    tid = f"toolu_{i:06d}"
    return [{"role": "user", "content": f"turn {i}: what does the map say?"},
            {"role": "assistant", "content": [{"type": "text", "text": "reading"},
                                              {"type": "tool_use", "id": tid, "name": "Read",
                                               "input": {"file_path": f"/srv/table-{i}.md"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid,
                                          "content": f"T{i} {mark} " + "the goblin rolls a d20 " * (chars // 23)}]},
            {"role": "assistant", "content": [{"type": "text", "text": f"the party learns secret {i}"}]}]


def validate(messages):
    """server._validate_tool_pairs, without its log line."""
    ids, start = set(), 0
    for i, msg in enumerate(messages):
        c = msg.get("content", "")
        for b in c if isinstance(c, list) else []:
            if isinstance(b, dict) and b.get("type") == "tool_use":
                ids.add(b.get("id", ""))
            elif isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id", "") not in ids:
                start = i + 1
    return messages[start:]


def wire_est(t):
    """The estimate the last overlay recorded, in either tree."""
    ov = getattr(t, "_overlays", None)
    return (list(ov.values())[-1] if ov else (t.state.get("overlay_view") or {})).get("wire_est")


def replay(mod, data, pages, n, chars=1200, on_request=None):
    """n requests of a history that starts at `pages` pages. -> {"ms": {stage: [...]}, "hash": [...],
    "wires": [[positions in the raw history, -1 for a prefix page]...], "est": [...], "outcomes": {op: outcome}}."""
    groups = max(12, pages // 4)
    cut = groups * 2 // 5                                          # groups [0, cut) are behind the prefix
    third = max(1, groups // 40)
    marks = {}
    for k in range(3):
        marks[1 + k * 2] = marks[cut + 1 + k] = "PINNED"           # three pins evicted, three resident
    for k in range(2):
        marks[8 + k * 2] = "PRIO"
    for k in range(third):
        marks[cut - 1 - k] = marks[cut + 6 + k] = "THUNK"          # the set: half swept, half in the tail
    hist = [m for i in range(groups) for m in group(i, marks.get(i, ""), chars)]
    summary = "=== ARCHIVED TURNS ===\n" + "\n".join(
        f"- [user] turn {i}: what does the map say? → archive_20200101.jsonl#L{i + 1}" for i in range(min(cut * 4, 400)))
    prefix = [{"role": "user", "content": summary}, {"role": "assistant", "content": "I have my carried context."}]
    block = {"enabled": True, "kill_switch": str(Path(data) / "no-switch"), "set_op_max_per_window": 1000}
    t = mod.Tags(block, str(data), trigger=2000000, target=1500000)
    head = {"x-claude-code-session-id": "sess-timing"}
    ops = [{"op": "pin", "selector": {"grep": "PINNED"}}, {"op": "add", "tag": "priority", "selector": {"grep": "PRIO"}},
           {"op": "add", "tag": "lore", "selector": {"grep": "THUNK"}}, {"op": "ka-thunk", "set": "lore"}]
    out = {"ms": {s: [] for s in STAGES}, "hash": [], "wires": [], "est": []}
    for r in range(n + WARM):
        if r == 1:
            p = Path(data) / "tags.ops.jsonl"
            p.write_text("".join(json.dumps(dict(o, op_id=f"op-timing-{i}", via="cli")) + "\n" for i, o in enumerate(ops)),
                         encoding="utf-8")
            os.chmod(p, 0o600)
        hist = hist + group(900000 + r, chars=200)
        body = json.dumps({"model": "claude-opus-5-5", "stream": True, "tools": TOOLS, "system": "sys",
                           "messages": hist + [{"role": "user", "content": f"go {r}"}]})
        payload = json.loads(body)
        msgs = payload["messages"]
        t0 = time.perf_counter()
        hashes = mod.hash_messages(msgs)
        t1 = time.perf_counter()
        d = t.classify(msgs, hashes, "/v1/messages", head, payload)
        t2 = time.perf_counter()
        t.consume(d, payload)
        t3 = time.perf_counter()
        cur = prefix + msgs[cut * 4:]
        t4 = time.perf_counter()
        wire = t.resolve(d, cur, validate)
        t5 = time.perf_counter()
        t.mark_seen(d, 200)
        t6 = time.perf_counter()
        if r >= WARM:
            for s, a, b in (("classify", t1, t2), ("consume", t2, t3), ("resolve", t4, t5), ("mark_seen", t5, t6)):
                out["ms"][s].append((b - a) * 1000)
            out["hash"].append((t1 - t0) * 1000)
        at = {id(m): i for i, m in enumerate(msgs)}
        out["wires"].append([at.get(id(m), -1) for m in (wire if wire is not None else cur)])
        out["est"].append(wire_est(t))
        if on_request is not None:
            on_request(r, t)
    rc = Path(data) / "tags.receipts.jsonl"
    out["outcomes"] = {x["op_id"]: x["outcome"] for x in map(json.loads, rc.read_text(encoding="utf-8").splitlines())} \
        if rc.exists() else {}
    out["bytes"] = {f: (Path(data) / f).stat().st_size for f in ("tags.json", "tags.view.json") if (Path(data) / f).exists()}
    return out


class TimedLock:
    """The layer's RLock, noting the longest time it was held (outermost entry to exit)."""

    def __init__(self, lock):
        self.lock, self.depth, self.t0, self.longest = lock, 0, 0.0, 0.0

    def __enter__(self):
        self.lock.acquire()
        self.depth += 1
        if self.depth == 1:
            self.t0 = time.perf_counter()
        return self

    def __exit__(self, *_a):
        self.depth -= 1
        if self.depth == 0:
            self.longest = max(self.longest, time.perf_counter() - self.t0)
        self.lock.release()


def records(mod, data, groups, mb):
    """`groups` hidden groups, each with a reminder in its first page, archived behind `mb` MB of other
    records. -> [(what, consume ms, resolve ms, longest lock hold ms, messages on the wire)]."""
    arch = Path(data) / "archive"
    arch.mkdir()
    day = time.strftime("%Y%m%d", time.gmtime())
    line = json.dumps({"role": "user", "content": "f" * 4000}) + "\n"
    with open(arch / f"archive_{day}.jsonl", "w", encoding="utf-8") as f:
        for _ in range(mb * (1 << 20) // len(line)):
            f.write(line)

    def pair(i):
        r = "<system-reminder>todo</system-reminder>" if i < groups else ""
        return [{"role": "user", "content": [{"type": "text", "text": f"turn {i} {'RECSET' if i < groups else ''} " + "x" * 2500 + r}]},
                {"role": "assistant", "content": [{"type": "text", "text": f"reply {i}"}]}]
    hist = [m for i in range(groups + 5) for m in pair(i)]
    block = {"enabled": True, "kill_switch": str(Path(data) / "no-switch"), "set_op_max_per_window": 1000}
    out, state = [], {}

    def start():
        state["t"] = mod.Tags(block, str(data), trigger=2000000, target=1500000)
        state["t"].lock = TimedLock(state["t"].lock)

    def req(what, op=None):
        nonlocal hist
        t = state["t"]
        if op:
            p = Path(data) / "tags.ops.jsonl"
            p.write_text(json.dumps(dict(op, op_id=f"op-rec-{len(out)}", via="cli")) + "\n", encoding="utf-8")
            os.chmod(p, 0o600)
        pl = json.loads(json.dumps({"model": "claude-opus-5-5", "stream": True, "tools": TOOLS, "system": "sys",
                                    "messages": hist + [{"role": "user", "content": f"go {len(out)}"}]}))
        msgs = pl["messages"]
        d = t.classify(msgs, mod.hash_messages(msgs), "/v1/messages", {"x-claude-code-session-id": "sess-rec"}, pl)
        t.lock.longest = 0.0
        t0 = time.perf_counter()
        t.consume(d, pl)
        t1 = time.perf_counter()
        wire = t.resolve(d, msgs, validate)
        t2 = time.perf_counter()
        out.append((what, (t1 - t0) * 1000, (t2 - t1) * 1000, t.lock.longest * 1000, len(wire if wire is not None else msgs)))
        t.mark_seen(d, 200)
        hist = hist + msgs[-1:] + [{"role": "assistant", "content": "ok"}]
    start()
    req("a first request")
    req("add the set", {"op": "add", "tag": "rec", "selector": {"grep": "RECSET"}})
    req("ka-thunk it", {"op": "ka-thunk", "set": "rec"})
    req("the next one")
    start()
    req("first after a restart")
    req("the next one")
    req("the next one")
    path = next(arch.glob("archive_*.jsonl"))
    size = path.stat().st_size >> 20
    path.rename(path.with_suffix(".away"))
    start()
    req("archive file missing: first")
    req("archive file missing: next")
    return out, size


def child_records(tree, groups, mb):
    mod = load(tree)
    with tempfile.TemporaryDirectory(prefix="ferry-tags-records-") as d:
        rows, size = records(mod, d, groups, mb)
        print(json.dumps({"rows": rows, "mb": size}))


def main_records(a):
    root = Path(tempfile.mkdtemp(prefix="ferry-tags-timing-trees-"))
    try:
        before = a.before
        if before is None:
            sys.path.insert(0, str(REPO / "tests"))
            import _tags_proxy as tp
            before, _sha, _i = tp.history_tree(root, "before", "_warm_records", "proxy/ferry_tags.py")
            if before is None:
                print("NO VERDICT: no before-tree from history")
                return 3
        for label, tree in (("before", before), ("after", REPO)):
            try:
                r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--records-child", str(tree), "--groups",
                                    str(a.groups), "--mb", str(a.mb)], capture_output=True, text=True, encoding="utf-8", timeout=900)
            except subprocess.TimeoutExpired:
                print(f"{label}: not done after 900 s")
                continue
            if r.returncode != 0:
                print(f"NO VERDICT: the {label} run failed: {r.stderr[-1500:]}")
                return 3
            got = json.loads(r.stdout.splitlines()[-1])
            print(f"{label}: {a.groups} groups with a reminder, archive {got['mb']} MB")
            print(f"  {'request':<30} {'consume ms':>11} {'resolve ms':>11} {'longest lock ms':>16} {'on the wire':>12}")
            for what, c, s, lk, n in got["rows"]:
                print(f"  {what:<30} {c:>11.1f} {s:>11.1f} {lk:>16.1f} {n:>12}")
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


def child(tree, pages, n, chars, profile):
    mod = load(tree)
    res = {}
    for pg in pages:
        with tempfile.TemporaryDirectory(prefix="ferry-tags-timing-") as d:
            if profile:
                import cProfile
                import pstats
                pr = cProfile.Profile()
                pr.enable()
                replay(mod, d, pg, n, chars)
                pr.disable()
                pstats.Stats(pr).sort_stats("cumulative").print_stats("ferry_tags|json|tags_timing", 40)
            else:
                res[pg] = replay(mod, d, pg, n, chars)
    if not profile:
        print(json.dumps(res))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, nargs="+", default=[500, 1500, 3700])
    ap.add_argument("-n", type=int, default=25, help="measured requests per size")
    ap.add_argument("--chars", type=int, default=1200, help="characters of one tool result")
    ap.add_argument("--before", default=None)
    ap.add_argument("--profile", type=int, default=None, metavar="PAGES")
    ap.add_argument("--child", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--records", action="store_true", help="time the archived-record comparison instead")
    ap.add_argument("--groups", type=int, default=1400)
    ap.add_argument("--mb", type=int, default=60)
    ap.add_argument("--records-child", default=None, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.records_child:
        child_records(a.records_child, a.groups, a.mb)
        return 0
    if a.records:
        return main_records(a)
    if a.child:
        child(a.child, a.pages, a.n, a.chars, False)
        return 0
    if a.profile:
        child(str(REPO), [a.profile], a.n, a.chars, True)
        return 0
    root = Path(tempfile.mkdtemp(prefix="ferry-tags-timing-trees-"))
    try:
        before, what = a.before, a.before
        if before is None:
            sys.path.insert(0, str(REPO / "tests"))
            import _tags_proxy as tp
            before, sha, _i = tp.history_tree(root, "before", "VIEW_NAME", "proxy/ferry_tags.py")
            what = f"{sha[:10]} (before the view file)"
            if before is None:
                print("NO VERDICT: no before-tree from history")
                return 3
        got = {}
        for label, tree in (("before", before), ("after", REPO)):
            r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--child", str(tree), "--pages",
                                *map(str, a.pages), "-n", str(a.n), "--chars", str(a.chars)],
                               capture_output=True, text=True, encoding="utf-8", timeout=1800)
            if r.returncode != 0:
                print(f"NO VERDICT: the {label} run failed: {r.stderr[-1500:]}")
                return 3
            got[label] = json.loads(r.stdout.splitlines()[-1])
        print(f"before = {what}; after = this tree; {a.n} requests per size, ms per request: median (p90)")
        print(f"{'pages':>6} {'stage':>10} {'before':>16} {'after':>16}")
        same = True
        for pg in map(str, a.pages):
            b, c = got["before"][pg], got["after"][pg]
            rows = [(s, b["ms"][s], c["ms"][s]) for s in STAGES]
            rows.append(("tags total", *([sum(x) for x in zip(*(g["ms"][s] for s in STAGES))] for g in (b, c))))
            rows.append(("(hashing)", b["hash"], c["hash"]))
            for name, x, y in rows:
                cell = [f"{statistics.median(v):8.2f} ({sorted(v)[int(len(v) * 0.9)]:.1f})" for v in (x, y)]
                print(f"{pg:>6} {name:>10} {cell[0]:>16} {cell[1]:>16}")
            ok = b["wires"] == c["wires"] and b["est"] == c["est"] and b["outcomes"] == c["outcomes"]
            same &= ok
            print(f"{'':>6} decisions: {'the same wire, estimate and op outcomes on every request' if ok else 'DIFFERENT'} "
                  f"({sorted(set(c['outcomes'].values()))}); files {b['bytes']} -> {c['bytes']}")
        return 0 if same else 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
