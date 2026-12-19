#!/usr/bin/env python3
r"""Ferry tags STAGE 4 `minimal`, the adversarial review's plumbing findings (2026-12-19).

Each section is one finding, tested on a REAL proxy against the recording stub, with a CONTROL
taken from HISTORY (the parent of the fix's commit, found with git log -S on a needle the fix
introduced; HEAD while uncommitted), which must FAIL the claim.

  S1  a non-Claude model behind a non-Anthropic upstream: the RAW retry after a minimal 400 and
      the T11(a) raw fallback after an overlaid 400 carry NO cache_control (the strip runs again
      on what ships after the swap).
  S2  the strip pops cache_control only at a system block, a tool's top level, a message content
      block (and a tool_result's own content blocks); never inside a tool's input_schema or a
      tool_use's input (a property or argument of that name is the mind's data).
  S6  a minimal request never lowers the observed floor (ROLLING_CONTEXT_OBSERVED_FLOOR=1): its
      count is the event's selection, not the conversation (/health.observed_floor).
  S4  minimal receipts are appended to tags.receipts.jsonl too (chosen over making `receipts`
      merge the sidecar ring: the file is the one record the CLI reads), so `ferry_tag.py
      receipts` shows them.
  S3  the produced-on:minimal label store is bounded: the last `minimal_label_max` per owner
      (default 200; 3 here), the oldest GC'd from its binding.
  N1  T11(a)'s second 400 (overlaid, then raw) alarms "once on the overlaid body, once raw", not
      "once raw, once curated" (nothing was curated).
  N2  a minimal rule whose context names no set is warned about at start-up.

Ports: the stub on 0, proxies on free ports. Private temp root, removed unless a check failed.
Prints "N passed, M failed". Hark, 2026-12-19.
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_min as T  # noqa: E402
from _tags_min import tp, fx, Mind, Checker, honest, u, a, KA, work  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-min-plumbing-"))
PROCS = []
KS = root / "fleet" / "tags-kill-switch"
rec = tp.Recorder(tokens_for_body=honest)
PLAIN_400 = b'{"type":"error","error":{"type":"invalid_request_error","message":"thinking signature invalid"}}'
GLM = "z-ai/glm-4.6"
CC = {"type": "ephemeral"}


def teardown():
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


# =============================================================================================
# S1: the strip runs again after the swap to raw, in both retries
# =============================================================================================
def or_events(parsed, path):
    toks = len(json.dumps(parsed)) // 4
    return [{"type": "message_start", "message": {"id": "g", "type": "message", "role": "assistant", "model": GLM,
             "content": [], "usage": {"input_tokens": None, "output_tokens": None}}},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"input_tokens": toks, "output_tokens": 2}},
            {"type": "message_stop"}]


def acc(t):
    return {"role": "assistant", "content": [{"type": "text", "text": t, "cache_control": dict(CC)}]}


def pl_glm(h):
    return {"model": GLM, "max_tokens": 16, "stream": True, "tools": fx.TOOLS_MAIN, "messages": h,
            "system": [{"type": "text", "text": "You are a mind.", "cache_control": dict(CC)}]}


def s1_run(name, tree=REPO):
    r = tp.Recorder(events_for=or_events)
    m = Mind(root, name, T.block(KS), r, PROCS, tree=tree)
    m.hist = work(4, "w", 600) + T.GUIDE + work(2, "x", 600) + [u("tag")]
    T.send(m, pl=pl_glm(m.hist))
    m.queue("add", "for:heartbeat", "--grep", "PILOTS-GUIDE")
    m.hist += [a("q"), u("carry")]
    T.send(m, pl=pl_glm(m.hist))
    m.hist += [acc("ok, carrying on (Claude Code's second marker sits on this page)")]
    m.hist += [u(KA)]
    r.statuses[:] = [(400, PLAIN_400)]
    b = len(r.got)
    T.send(m, pl=pl_glm(m.hist))
    got_min = [g for g in r.got[b:] if "count_tokens" not in g["path"]]
    r.statuses.clear()
    m.hist += [a("fresh"), u("work")]
    T.send(m, pl=pl_glm(m.hist))
    m.hist += [a("ok")]
    # T11(a): an overlaid body (an older ring removed; its reply carries a marker) 400s, curation
    # cannot shrink this history, the raw fallback ships.
    ring = fx.ring_group("q1")
    ring[1] = acc("Noted (q1).")
    m.hist += ring + fx.ring_group("q2") + [u("go")]
    r.statuses[:] = [(400, PLAIN_400)]
    b = len(r.got)
    T.send(m, pl=pl_glm(m.hist))
    got_ov = [g for g in r.got[b:] if "count_tokens" not in g["path"]]
    r.statuses.clear()
    m.stop()
    r.server.shutdown()
    return got_min, got_ov, len(m.hist)


def s1():
    print("S1: the non-Anthropic strip runs again on both raw retries")
    got_min, got_ov, n = s1_run("s1")
    check("S1 setup: minimal 400 -> the stub saw the minimal body (3) then the raw retry (whole history)",
          len(got_min) == 2 and got_min[0]["n"] == 3 and got_min[1]["n"] > 3, [g["n"] for g in got_min])
    check("S1: the raw retry after the minimal 400 carries NO cache_control (non-Claude model)",
          len(got_min) == 2 and b"cache_control" not in got_min[1]["raw"],
          got_min and got_min[-1]["raw"].count(b"cache_control"))
    check("S1 setup: T11(a): the overlaid body (ring removed) then exactly one raw retry",
          len(got_ov) == 2 and got_ov[1]["n"] == got_ov[0]["n"] + 2, [g["n"] for g in got_ov])
    check("S1: the T11(a) raw fallback carries NO cache_control", len(got_ov) == 2 and b"cache_control" not in got_ov[1]["raw"],
          got_ov and got_ov[-1]["raw"].count(b"cache_control"))
    htree, hsha = T.before(root, "before-s1", "(raw retry)\")", "proxy/server.py")
    check("S1 control setup: the tree before the fix, from history", htree is not None, hsha)
    if htree is not None:
        hm, ho, _ = s1_run("s1-history", htree)
        check(f"CONTROL (must fail the claim): on {hsha[:10]} both raw retries carry cache_control to the non-Claude model",
              len(hm) == 2 and b"cache_control" in hm[1]["raw"] and len(ho) == 2 and b"cache_control" in ho[1]["raw"],
              ([g["raw"].count(b"cache_control") for g in hm], [g["raw"].count(b"cache_control") for g in ho]))


# =============================================================================================
# S2: the scrub stays at the marker's own levels
# =============================================================================================
CFG_TOOL = {"name": "Cfg", "description": "set a header", "cache_control": dict(CC),
            "input_schema": {"type": "object", "properties": {"cache_control": {"type": "string"}, "x": {"type": "string"}},
                             "required": ["cache_control"]}}


def s2_run(name, tree=REPO):
    r = tp.Recorder(events_for=or_events)
    m = Mind(root, name, T.block(KS), r, PROCS, tree=tree)
    hist = work(4, "w", 300) + [
        u("set the header"),
        {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_cfg", "name": "Cfg",
                                           "input": {"cache_control": "no-store", "x": "1"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_cfg",
                                      "content": [{"type": "text", "text": "done", "cache_control": dict(CC)}]}]},
        acc("set it"), {"role": "user", "content": [{"type": "text", "text": "next", "cache_control": dict(CC)}]}]
    pl = pl_glm(hist)
    pl["tools"] = fx.TOOLS_MAIN + [CFG_TOOL]
    m.hist = hist
    g = T.send(m, pl=pl)
    m.stop()
    r.server.shutdown()
    p = g["payload"]
    tool = next(t for t in p["tools"] if t["name"] == "Cfg")
    use = next(b for x in p["messages"] for b in (x["content"] if isinstance(x["content"], list) else [])
               if b.get("type") == "tool_use")
    return {"schema_prop": "cache_control" in tool["input_schema"]["properties"],
            "required": tool["input_schema"].get("required"),
            "tool_marker": "cache_control" in tool, "use_input": use["input"],
            "markers_left": g["raw"].count(b'"ephemeral"')}


def s2():
    print("S2: the non-Anthropic scrub never reaches into tool schemas or tool_use inputs")
    res = s2_run("s2")
    check("S2: the tool's input_schema keeps its `cache_control` property (and `required` names it)",
          res["schema_prop"] and res["required"] == ["cache_control"], res)
    check("S2: the history's tool_use input keeps its `cache_control` argument", res["use_input"] == {"cache_control": "no-store", "x": "1"},
          res)
    check("S2: every MARKER is gone (system block, the tool's top level, message blocks, the tool_result's own "
          "block)", not res["tool_marker"] and res["markers_left"] == 0, res)
    htree, hsha = T.before(root, "before-s2", "def _pop_marker(b):", "proxy/server.py")
    check("S2 control setup: the tree before the fix, from history", htree is not None, hsha)
    if htree is not None:
        hr = s2_run("s2-history", htree)
        check(f"CONTROL (must fail the claim): on {hsha[:10]} the schema property and the tool_use argument are "
              f"removed", not hr["schema_prop"] and "cache_control" not in hr["use_input"], hr)


# =============================================================================================
# S6: the observed floor ignores a minimal request
# =============================================================================================
def s6_run(name, tree=REPO):
    r = tp.Recorder(tokens_for_body=lambda msgs: 3000 if len(msgs) <= 3 else 50000)
    m = Mind(root, name, T.block(KS), r, PROCS, tree=tree, env={"ROLLING_CONTEXT_OBSERVED_FLOOR": "1"})
    T.setup(m)
    f0 = tp.health(m.px.port).get("observed_floor")
    m.hist += [u(KA)]
    g = T.send(m)
    f1 = tp.health(m.px.port).get("observed_floor")
    m.stop()
    r.server.shutdown()
    return f0, f1, g and g["n"]


def s6():
    print("S6: a minimal request never lowers the observed floor")
    f0, f1, n = s6_run("s6")
    check("S6 setup: the main requests (50,000 reported) set the floor to 50,000; the heartbeat went out minimal (3)",
          f0 == 50000 and n == 3, (f0, n))
    check("S6: after the minimal heartbeat (3,000 reported) the floor is still 50,000", f1 == 50000, f1)
    htree, hsha = T.before(root, "before-s6", "OBSERVED_FLOOR_ON and not estimated and not _is_min", "proxy/server.py")
    check("S6 control setup: the tree before the fix, from history", htree is not None, hsha)
    if htree is not None:
        h0, h1, hn = s6_run("s6-history", htree)
        check(f"CONTROL (must fail the claim): on {hsha[:10]} the minimal heartbeat drives the floor to 3,000",
              h0 == 50000 and hn == 3 and h1 == 3000, (h0, h1, hn))


# =============================================================================================
# S4: minimal receipts in tags.receipts.jsonl
# =============================================================================================
def s4_run(name, tree=REPO):
    m = Mind(root, name, T.block(KS), rec, PROCS, tree=tree)
    T.setup(m)
    m.hist += [u(KA)]
    T.send(m)
    m.hist += [T.use("toolu_s4", "hacs read 42"), T.result("toolu_s4", T.MAIL)]
    T.send(m)
    T.close(m, "s4")
    rc, out = m.cli("receipts", "200")
    rows = []
    for ln in out.splitlines():
        try:
            rows.append(json.loads(ln))
        except ValueError:
            pass
    m.stop()
    return rc, [r.get("outcome") for r in rows if r.get("op") == "minimal"], out


def s4():
    print("S4: `ferry_tag.py receipts` shows the minimal receipts")
    rc, outs, out = s4_run("s4")
    check("S4: `receipts` (exit 0) lists `applied: answered on minimal context` and `minimal: broke out on "
          "Bash:command`", rc == 0 and "applied: answered on minimal context" in outs
          and "minimal: broke out on Bash:command" in outs, (rc, outs))
    check("S4: no content in those lines (the mail is not in the receipts)", T.MAIL not in out, out[-300:])
    htree, hsha = T.before(root, "before-s4", "def _min_receipt(self, **r):", "proxy/ferry_tags.py")
    check("S4 control setup: the tree before the fix, from history", htree is not None, hsha)
    if htree is not None:
        hrc, houts, _ = s4_run("s4-history", htree)
        check(f"CONTROL (must fail the claim): on {hsha[:10]} `receipts` shows no minimal receipt", not houts,
              (hrc, houts))


# =============================================================================================
# S3: the label store is bounded
# =============================================================================================
def labelled(m):
    return [k for k, b in (m.side().get("bindings") or {}).items()
            if any(t.startswith("produced-on:minimal:") for t in (b.get("tags") or []))]


def s3_run(name, tree=REPO):
    m = Mind(root, name, T.block(KS, minimal_label_max=3), rec, PROCS, tree=tree)
    T.setup(m)
    produced = []
    for k in range(4):
        m.hist += [u(KA)]
        T.send(m)
        m.hist += [T.use(f"toolu_s3_{k}"), T.result(f"toolu_s3_{k}")]
        produced.append(len(m.hist) - 2)
        T.send(m)
        produced.append(len(m.hist))
        T.close(m, f"s3-{k}")
    import ferry_tags as ft
    from pagekey import hash_messages
    ks = ft.Tags.page_keys_of(hash_messages(m.hist))
    out = (labelled(m), [ks[i] for i in produced])
    m.stop()
    return out


def s3():
    print("S3: the produced-on:minimal label store is bounded per owner")
    got, produced = s3_run("s3")
    check("S3: 8 pages were produced on minimal context (4 heartbeats x event + step), 3 labels are kept "
          "(minimal_label_max 3), and they are the NEWEST 3", len(got) == 3 and set(got) == set(produced[-3:]),
          (len(got), len(produced)))
    htree, hsha = T.before(root, "before-s3", "def _label_gc(self, owner, key):", "proxy/ferry_tags.py")
    check("S3 control setup: the tree before the fix, from history", htree is not None, hsha)
    if htree is not None:
        hg, hp = s3_run("s3-history", htree)
        check(f"CONTROL (must fail the claim): on {hsha[:10]} all 8 labels stay (unbounded)",
              len(hg) == 8 and set(hg) == set(hp), (len(hg), len(hp)))


# =============================================================================================
# N1: the T11(a) second-400 alarm says which two bodies
# =============================================================================================
def n1_run(name, tree=REPO):
    m = Mind(root, name, T.block(KS), rec, PROCS, tree=tree)
    m.hist = work(3, "q", 600) + fx.ring_group("q1") + fx.ring_group("q2") + work(1, "q2", 600) + [u("go")]
    rec.statuses[:] = [(400, PLAIN_400), (400, PLAIN_400)]
    b = len(rec.got)
    T.send(m)
    ns = [g["n"] for g in rec.got[b:] if "count_tokens" not in g["path"]]
    rec.statuses.clear()
    tp.wait_until(lambda: any("TWICE" in (r.get("note") or "") for r in m.rows("alarm")), timeout=5)
    notes = [r.get("note") or "" for r in m.rows("alarm") if "TWICE" in (r.get("note") or "")]
    m.stop()
    return ns, notes, len(m.hist)


def n1():
    print("N1: the T11(a) second-400 alarm names the overlaid body and the raw one")
    ns, notes, n = n1_run("n1")
    check("N1 setup: the overlaid body (ring removed) then the raw fallback, both answered 400",
          ns == [n - 2, n], ns)
    check("N1: the alarm says `once on the overlaid body, once raw (the overlay was dropped; nothing curated)`",
          any("once on the overlaid body, once raw" in x for x in notes) and not any("once curated" in x for x in notes),
          notes)
    htree, hsha = T.before(root, "before-n1", "once on the overlaid body, once raw", "proxy/server.py")
    check("N1 control setup: the tree before the fix, from history", htree is not None, hsha)
    if htree is not None:
        _hn, hnotes, _ = n1_run("n1-history", htree)
        check(f"CONTROL (must fail the claim): on {hsha[:10]} the alarm says `once raw, once curated`",
              any("once raw, once curated" in x for x in hnotes), hnotes)


# =============================================================================================
# N2: a start-up warning for a minimal rule with no context set
# =============================================================================================
def n2_run(name, tree=REPO):
    m = Mind(root, name, T.block(KS, rules=[T.KEEP, dict(T.HB, context=[])]), rec, PROCS, tree=tree)
    state = (tp.health(m.px.port).get("tags") or {}).get("state")
    m.stop()
    logs = ""
    for f in ("debug.log", "proxy.log"):
        p = root / name / f
        if p.exists():
            logs += p.read_text(encoding="utf-8", errors="replace")
    return logs, state


def n2():
    print("N2: a minimal rule whose context names no set is warned about at start-up")
    logs, state = n2_run("n2")
    check("N2: tags are on and the proxy logs `minimal rule heartbeat: its context names no set` at start-up",
          state == "on" and "minimal rule heartbeat: its context names no set" in logs, (state, logs[-400:]))
    htree, hsha = T.before(root, "before-n2", "its context names no set", "proxy/ferry_tags.py")
    check("N2 control setup: the tree before the fix, from history", htree is not None, hsha)
    if htree is not None:
        hl, hstate = n2_run("n2-history", htree)
        check(f"CONTROL (must fail the claim): on {hsha[:10]} tags are on and nothing is logged at start-up",
              hstate == "on" and "context names no set" not in hl, (hstate, hl[-300:]))


try:
    try:
        s1()
        s2()
        s6()
        s4()
        s3()
        n1()
        n2()
    except tp.CouldNotLook as e:
        print(f"COULD-NOT-LOOK: {e}")
        teardown()
        sys.exit(3)
finally:
    teardown()

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
