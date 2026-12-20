#!/usr/bin/env python3
"""The proxy's memory is bounded: the CompressionStore holds at most MAX_STORED_COMPRESSIONS entries
and an entry keeps only the debug VIEW of the turns it evicted, not the turns.

THE FINDING (Forge's 4-hour thrash rig on Den, 2026-12-19: RSS 46 -> 264 MB, linear, ~2.2 KB/turn;
Hark's tracemalloc hunt, 2026-12-20). Every curation adds one CompressionStore entry and nothing
removed a resolved one. Each entry held its prefix (~55 KB) and `_debug_messages`, the parsed
message dicts of every turn that curation evicted (~90 KB), for the life of the process. With
tags on and off the growth was the same per stored entry; the seen-ledger is capped (20,000
hashes per owner) and was not the growing site.

WHAT THIS SUITE DRIVES. A real proxy (tags on) and a stub upstream that reports an honest token
count (chars of the body it got // 4 + a frame), so Ferry curates again and again and its
landings relieve. TURNS turns of ~1,200-char halves against trigger 8,000 / target 6,000 curate
every few turns. ROLLING_CONTEXT_MAX_STORED=BOUND makes the bound bite inside a short run.
  B1  the run curated more than 3 x BOUND times (the bound was exercised, not just never reached);
  B2  /health.test_store.entries <= BOUND at every sample, and proxy-state.json holds <= BOUND;
  B3  the store evicted (evicted > 0) and the newest prefix still lands: the last request rows
      are `injected` and the last upstream body starts with the curated summary;
  B4  the debug view holds at most 500 chars per message (the turns are 1,200 chars each);
  B5  every turn answered 200.
CONTROL (from HISTORY, the parent of the commit that brought MAX_STORED_COMPRESSIONS into
proxy/server.py, `git log -S`): the same drive, same env, and its /health.stored_compressions
grows past 3 x BOUND (the structure is unbounded there). If the control cannot be built the
verdict is COULD-NOT-LOOK (exit 3), never a pass.
Also: GET /health?test=tracemalloc is the ordinary /health unless BOTH FERRY_TEST_HOOKS=1 and
FERRY_TRACEMALLOC=1 (then it answers the allocation report).

Hark, 2026-12-20.
"""
import json, sys, tempfile, time, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _tags_proxy as tp  # noqa: E402

TURNS = 600
BOUND = 6
HALF = 1200
TRIGGER, TARGET = 8000, 6000
CLIENT_MAX_CHARS = 120000          # the client's own bound (drops oldest pairs), like the rig
ENV = {"ROLLING_CONTEXT_MIN_INTERVAL": "0", "ROLLING_CONTEXT_CYCLE_WINDOW": "1",
       "ROLLING_CONTEXT_MAX_CYCLES": "100000", "ROLLING_CONTEXT_MAX_STORED": str(BOUND),
       "FERRY_TEST_HOOKS": "1"}

PASSED, FAILED = 0, []


def check(label, ok, detail=""):
    global PASSED
    if ok:
        PASSED += 1
        print(f"  PASS {label}")
    else:
        FAILED.append(f"{label}: {detail}")
        print(f"  FAIL {label}: {detail}")


def chars(msgs):
    return sum(len(m["content"]) if isinstance(m["content"], str)
               else sum(len(b.get("text", "")) for b in m["content"] if isinstance(b, dict)) for m in msgs)


def drive(root, name, tree, extra_env=None):
    """-> dict of what the run measured (from the receiver and the proxy, never the driver)."""
    rec = tp.Recorder(tokens_for_body=lambda msgs: chars(msgs) // 4 + 1500)
    procs = []
    out = {"max_entries": 0, "max_stored": 0, "fails": 0, "samples": []}
    try:
        px = tp.start_proxy(root, name, {"enabled": True}, rec.port, procs, tree=tree,
                            trigger=TRIGGER, target=TARGET, extra_env=dict(ENV, **(extra_env or {})))
        hist = []
        for t in range(TURNS):
            hist.append({"role": "user", "content": (f"turn {t}: " + "lorem ipsum dolor " * 80)[:HALF]})
            hist.append({"role": "assistant", "content": [{"type": "text", "text": (f"reply {t} " + "sit amet " * 160)[:HALF]}]})
            while chars(hist) > CLIENT_MAX_CHARS:
                del hist[:2]
            pl = {"model": "claude-opus-5-5", "max_tokens": 8, "stream": True, "system": "s",
                  "tools": [{"name": "t", "description": "d", "input_schema": {"type": "object"}}],
                  "messages": hist}
            try:
                tp.send(px.port, pl, session="rss-bound")
            except Exception as e:
                out["fails"] += 1
                out["first_fail"] = f"turn {t}: {e}"
                break
            if t % 50 == 49 or t == TURNS - 1:
                h = tp.health(px.port)
                st = h.get("test_store") or {}
                out["max_stored"] = max(out["max_stored"], h.get("stored_compressions", 0))
                out["max_entries"] = max(out["max_entries"], st.get("entries", 0))
                out["samples"].append((t + 1, h.get("stored_compressions"), st.get("debug_msgs"), st.get("debug_chars")))
        time.sleep(0.5)
        h = tp.health(px.port)
        out["health"] = h
        rows = tp.rows_of(px.data)
        out["curations"] = sum(1 for r in rows if r["event"] == "curation")
        reqs = [r for r in rows if r["event"] == "request"]
        out["last_injected"] = sum(1 for r in reqs[-5:] if "injected" in (r.get("note") or ""))
        ps = px.data / "proxy-state.json"
        out["state_entries"] = len(json.loads(ps.read_text())) if ps.exists() else 0
        last = rec.last["messages"] if rec.last else []
        c0 = last[0].get("content") if last else None
        out["last_has_summary"] = isinstance(c0, str) and "[ROLLING_CONTEXT_SUMMARY]" in c0
        tm = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{px.port}/health?test=tracemalloc", timeout=10).read())
        out["tm_plain_health"] = "status" in tm and "top" not in tm
    finally:
        tp.stop_all(procs)
    return out


def main():
    root = Path(tempfile.mkdtemp(prefix="rss-bound-"))
    print(f"== fixed tree (this checkout), BOUND={BOUND}, {TURNS} turns ==")
    a = drive(root, "fixed", tp.REPO)
    print("   samples (turns, stored, debug msgs, debug chars):", a["samples"][-4:])
    st = a["health"].get("test_store") or {}
    check("B5 every turn answered 200", a["fails"] == 0, a.get("first_fail"))
    check(f"B1 curated more than 3 x BOUND times ({a['curations']})", a["curations"] > 3 * BOUND, a["curations"])
    check(f"B2 stored entries <= {BOUND} at every sample (max {a['max_stored']} /health, {a['max_entries']} test_store)",
          0 < a["max_stored"] <= BOUND and a["max_entries"] <= BOUND, (a["max_stored"], a["max_entries"]))
    check(f"B2 proxy-state.json holds <= {BOUND} entries ({a['state_entries']})", 0 < a["state_entries"] <= BOUND, a["state_entries"])
    check(f"B3 the bound evicted ({st.get('evicted')}) and the newest prefix still lands "
          f"(last 5 request rows injected: {a['last_injected']}; last upstream body starts with the summary: {a['last_has_summary']})",
          (st.get("evicted") or 0) > 0 and a["last_injected"] >= 4 and a["last_has_summary"], st)
    dm, dc = st.get("debug_msgs") or 0, st.get("debug_chars") or 0
    check(f"B4 the debug view holds <= 500 chars per message ({dc} chars over {dm} messages; turns are {HALF} chars)",
          dm > 0 and dc <= 500 * dm, (dm, dc))
    check("GET /health?test=tracemalloc is the plain /health without FERRY_TRACEMALLOC=1", a["tm_plain_health"])

    # The instrument itself answers with both env vars (a short run).
    procs = []
    try:
        rec = tp.Recorder()
        px = tp.start_proxy(root, "tm", {"enabled": True}, rec.port, procs,
                            extra_env={"FERRY_TEST_HOOKS": "1", "FERRY_TRACEMALLOC": "1"})
        r1 = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{px.port}/health?test=tracemalloc", timeout=30).read())
        r2 = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{px.port}/health?test=tracemalloc", timeout=30).read())
        check("with FERRY_TEST_HOOKS=1 FERRY_TRACEMALLOC=1 the report answers (top 40 sites; the 2nd call diffs the 1st)",
              r1.get("first_call") is True and r2.get("first_call") is False and 0 < len(r1.get("top", [])) <= 40
              and "diff" in r2, {k: r1.get(k) for k in ("first_call", "traced_kb")})
    finally:
        tp.stop_all(procs)

    print("== CONTROL: the parent of the fix, from history ==")
    tree, sha = tp.history_tree_before(root, "before", "MAX_STORED_COMPRESSIONS", "proxy/server.py")
    if tree is None:
        print(f"COULD-NOT-LOOK: no control tree ({sha})")
        print(f"\n{PASSED} passed, {len(FAILED) + 1} failed")
        sys.exit(3)
    b = drive(root, "before", tree)
    print(f"   control tree {sha[:10]}; samples (turns, stored):", [s[:2] for s in b["samples"][-4:]])
    check(f"CONTROL the parent's store grows past 3 x BOUND under the same drive (max stored {b['max_stored']}, "
          f"{b['curations']} curations)", b["fails"] == 0 and b["max_stored"] > 3 * BOUND, (b["max_stored"], b.get("first_fail")))

    print(f"\n{PASSED} passed, {len(FAILED)} failed")
    for f in FAILED:
        print("  FAIL", f)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
