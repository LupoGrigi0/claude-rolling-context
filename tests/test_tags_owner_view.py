#!/usr/bin/env python3
"""Ferry tags, pin-rollout fix 1: ONE RECORDED VIEW PER OWNER (found by the real-API pin
test, T23(b) shape 2: `ferry_tag.py pin --last 1` failed `failed:history-changed`
"history has 7 pages, the op was counted in 9": the store kept ONE global view, and the
CLI stamped the op from the PREVIOUS session's history).

  V1  two sessions on one proxy, A (9 pages) and B (7 pages), A's request noted LAST.
      A CLI running in B (CLAUDE_CODE_SESSION_ID=B) stamps `pin --last 1` from B's view
      (the spool line's expect.owner is B's owner, expect.n == 7), never from A's. A
      request of A consumes first: the op stays queued (status 1), A's
      pins untouched. B's next request applies it to B's last group (status 0), the
      receipt's stamped_from names B's owner.
  V2  CLAUDE_CODE_SESSION_ID unset: the CLI says on stdout that it fell back to the most
      recent main owner, and the receipt's stamped_from says so too.
  V3  --owner OWNER stamps from that owner exactly; an unknown owner exits 2.
  V4  the SAME session changes its tool count between the stamp and its next request (a tool
      loaded, an MCP server up: another owner key, the same conversation): the op applies.
      control: the exact-owner rule (planted) leaves it queued for good.
  CONTROL from HISTORY (the parent of the commit that brought VIEWS_MAX into
  proxy/ferry_tags.py, git log -S; never a branch name): the same V1 run fails the claim.

A real proxy (python3 server.py), a recording stub upstream (port 0), private temp dirs
removed at exit unless a check failed. Hark, 2026-12-24.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:600]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-tags-owner-view-"))
PROCS = []
TOOLS = [{"name": "Bash", "description": "run", "input_schema": {"type": "object", "properties": {}}}]


def cli(tree, data, *args, session=None):
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
    if session:
        env["CLAUDE_CODE_SESSION_ID"] = session
    r = subprocess.run([sys.executable, str(Path(tree) / "proxy" / "ferry_tag.py"), "--data", str(data), *args],
                       capture_output=True, text=True, timeout=30, env=env)
    return r.returncode, r.stdout + r.stderr


def queue(tree, data, *args, session=None):
    rc, out = cli(tree, data, *args, session=session)
    oid = out.split()[1].rstrip(":") if rc == 0 and out.startswith("queued ") else None
    return rc, oid, out


def pair(tag, chars):
    return [{"role": "user", "content": f"{tag} " + ("lorem ipsum " * (chars // 12))},
            {"role": "assistant", "content": [{"type": "text", "text": f"ok {tag}"}]}]


def payload(msgs):
    return {"model": "claude-opus-4-1", "max_tokens": 64, "stream": True, "messages": msgs, "tools": TOOLS}


# A: 4 small closed pairs + the event = 9 pages. B: 2 small pairs, ONE BIG last pair + the event = 7.
HA = pair("a0", 300) + pair("a1", 300) + pair("a2", 300) + pair("a3", 300) + [{"role": "user", "content": "event a"}]
HB = pair("b0", 300) + pair("b1", 300) + pair("bLAST", 6000) + [{"role": "user", "content": "event b"}]
SA, SB = "sess-AAAAAAAA-aaaa", "sess-BBBBBBBB-bbbb"


def spool_lines(data):
    p = Path(data) / "tags.ops.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def store(data):
    p = Path(data) / "tags.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def v1_run(name, tree):
    rec = tp.Recorder()
    px = tp.start_proxy(root, name, {"enabled": True, "kill_switch": str(root / name / "ks"),
                                     "flush_seconds": 3600}, rec.port, PROCS, tree=tree)
    tp.send(px.port, payload(HB), session=SB)             # B noted ...
    tp.send(px.port, payload(HA), session=SA)             # ... then A: A is the most recent view
    rc, oid, out = queue(tree, px.data, "pin", "--last", "1", session=SB)
    line = (spool_lines(px.data) or [{}])[-1]
    tp.send(px.port, payload(HA), session=SA)             # A consumes first
    s_after_a = cli(tree, px.data, "status", oid) if oid else (None, "")
    pins_after_a = dict(store(px.data).get("pins") or {})
    tp.send(px.port, payload(HB + tp.ran(out, ("pin", "--last", "1"))), session=SB)    # then B, with the answer of its command
    s_after_b = cli(tree, px.data, "status", oid) if oid else (None, "")
    pins = store(px.data).get("pins") or {}
    views = tp.views_of(px.data)
    px.stop()
    return {"rc": rc, "oid": oid, "out": out, "line": line, "s_a": s_after_a, "pins_a": pins_after_a,
            "s_b": s_after_b, "pins": pins, "views": views, "px": px}


def big_pin(pins):
    """The B-last pair is the only group over 4,000 chars."""
    return [p for p in pins.values() if int(p.get("chars") or 0) > 4000 and len(p.get("keys") or []) == 2]


def v1_claim(r):
    ex = r["line"].get("expect") or {}
    return (r["rc"] == 0 and str(ex.get("owner") or "").startswith(SB + "|") and ex.get("n") == len(HB)
            and r["s_a"][0] == 1 and not r["pins_a"]
            and r["s_b"][0] == 0 and len(r["pins"]) == 1 and len(big_pin(r["pins"])) == 1)


try:
    print("V1 two sessions: pin --last 1 in the second applies to the second's last group")
    r = v1_run("v1", REPO)
    ex = r["line"].get("expect") or {}
    check("V1: the pin command exits 0 (queued)", r["rc"] == 0 and r["oid"], r["out"])
    check("V1: the views are per owner: `views` (tags.view.json) holds A's AND B's owner",
          any(k.startswith(SA + "|") for k in r["views"]) and any(k.startswith(SB + "|") for k in r["views"]),
          list(r["views"]))
    check(f"V1: the op is stamped from B's view (expect.owner is B's, n == {len(HB)}), never A's ({len(HA)})",
          str(ex.get("owner") or "").startswith(SB + "|") and ex.get("n") == len(HB), ex)
    check("V1: the stamp says how the owner was chosen (this session, CLAUDE_CODE_SESSION_ID)",
          "this session" in str(ex.get("owner_from")), ex)
    check("V1: a request of A consumes first: the op stays QUEUED (status 1), nothing pinned",
          r["s_a"][0] == 1 and "pending" in r["s_a"][1] and not r["pins_a"], (r["s_a"], r["pins_a"]))
    check("V1: B's next request applies it (status 0, no history-changed)",
          r["s_b"][0] == 0 and '"outcome": "applied"' in r["s_b"][1], r["s_b"])
    check("V1: exactly one pin, on B's last group (the one pair over 4,000 chars)",
          len(r["pins"]) == 1 and len(big_pin(r["pins"])) == 1, r["pins"])
    check("V1: the applied receipt's stamped_from names B's owner",
          f"{SB}|" in r["s_b"][1] and "stamped_from" in r["s_b"][1], r["s_b"])

    print("V2 CLAUDE_CODE_SESSION_ID unset: the fallback is said, on stdout and in the receipt")
    rec = tp.Recorder()
    px = tp.start_proxy(root, "v2", {"enabled": True, "kill_switch": str(root / "v2" / "ks"),
                                     "flush_seconds": 3600}, rec.port, PROCS)
    tp.send(px.port, payload(HB), session=SB)
    rc, oid, out = queue(REPO, px.data, "pin", "--last", "1", session=None)
    ex2 = (spool_lines(px.data) or [{}])[-1].get("expect") or {}
    check("V2: queued, and stdout says it fell back to the most recent main owner",
          rc == 0 and "most recent main owner" in out and "CLAUDE_CODE_SESSION_ID unset" in out, out)
    tp.send(px.port, payload(HB), session=SB)
    s = cli(REPO, px.data, "status", oid)
    check("V2: applied at B (the only owner), the receipt's stamped_from says most recent main owner",
          s[0] == 0 and "most recent main owner" in s[1], s)
    rc_s, _o, out_s = queue(REPO, px.data, "pin", "--last", "1", session="sess-NEVER-seen")
    check("V2: a session Ferry has no history for: exit 2, nothing queued (until 2026-12-27: counted in ANOTHER conversation, with a note)",
          rc_s == 2 and "no history for this session" in out_s and not spool_lines(px.data), out_s)

    print("V3 --owner")
    owner_b = next(k for k in tp.views_of(px.data) if k.startswith(SB + "|"))
    rc3, oid3, out3 = queue(REPO, px.data, "pin", "--ord", "1-2", "--owner", owner_b, session="sess-other")
    ex3 = (spool_lines(px.data) or [{}])[-1].get("expect") or {}
    check("V3: --owner stamps from that owner exactly, no fallback note",
          rc3 == 0 and ex3.get("owner") == owner_b and ex3.get("owner_from") == "--owner" and "note:" not in out3,
          (out3, ex3))
    rc4, out4 = cli(REPO, px.data, "pin", "--ord", "1-2", "--owner", "nobody|-|x", session=SB)
    check("V3: an --owner Ferry has no view for exits 2 (malformed), nothing queued",
          rc4 == 2 and "no history for that owner" in out4, (rc4, out4))
    px.stop()

    print("V4 the same session, another tool count: not stranded")

    def v4_run(name, tree):
        rec4 = tp.Recorder()
        p4 = tp.start_proxy(root, name, {"enabled": True, "kill_switch": str(root / name / "ks"),
                                         "flush_seconds": 3600}, rec4.port, PROCS, tree=tree)
        tp.send(p4.port, payload(HB), session=SB)
        _rc, o4, out4_ = queue(tree, p4.data, "pin", "--last", "1", session=SB)
        more = dict(payload(HB + tp.ran(out4_, ("pin", "--last", "1"))), tools=TOOLS + [dict(TOOLS[0], name="Read")])
        for _ in range(2):
            tp.send(p4.port, more, session=SB)
        st4 = cli(tree, p4.data, "status", o4)
        pins4 = store(p4.data).get("pins") or {}
        p4.stop()
        return st4, pins4

    s4, pins4 = v4_run("v4", REPO)
    check("V4: applied (status 0) on B's last group although the tool count changed",
          s4[0] == 0 and len(big_pin(pins4)) == 1, (s4, pins4))
    tree4, prob4 = tp.plant_tree(root, "plant-exact", {"proxy/ferry_tags.py": [(
        "        return bool(d.main) or Tags._history_changed(d, op) is None\n",
        "        return False  # PLANTED: the exact owner key only\n")]})
    s4p, pins4p = v4_run("v4-plant", tree4)
    check("CONTROL (must FAIL V4): matching the exact owner key strands the op (status 1, nothing pinned)",
          not prob4 and s4p[0] == 1 and not pins4p, (prob4, s4p, pins4p))

    print("CONTROL from HISTORY: the tree before per-owner views")
    htree, hsha = tp.history_tree_before(root, "before-views", "VIEWS_MAX", "proxy/ferry_tags.py")
    check("CONTROL setup: a before-tree from history (git log -S VIEWS_MAX, its parent)", htree is not None, hsha)
    if htree is not None:
        print(f"  (control tree: {hsha})")
        rc_ = v1_run("v1-hist", htree)
        check("CONTROL (must FAIL V1): the global view stamps the op from A's history and it does not land "
              "on B's last group", not v1_claim(rc_),
              (rc_["line"].get("expect"), rc_["s_a"], rc_["s_b"], rc_["pins"]))
finally:
    tp.stop_all(PROCS)
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)
print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
