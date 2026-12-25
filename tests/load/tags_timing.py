#!/usr/bin/env python3
"""What the tags layer costs per request, by stage, at 500, 1,500 and 3,700 pages: this tree against the
tree before the view file (from history), on the same histories. Not a suite: it prints, it judges nothing.

    python3 tests/load/tags_timing.py                       both trees, 500 1500 3700 pages, 25 requests each
    python3 tests/load/tags_timing.py --pages 3700 -n 60    another size, more requests
    python3 tests/load/tags_timing.py --profile 3700        cProfile of this tree's stages at that size
    python3 tests/load/tags_timing.py --before DIR          another checkout as the "before" tree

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
    a = ap.parse_args()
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
