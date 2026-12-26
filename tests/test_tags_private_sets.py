#!/usr/bin/env python3
"""Ferry tags: `private` (stage 2b) under a stage-3 overlay (design §3.9, §6.1, §6.5, §6.6).

Any stage-3 overlay (a yeet, a set member's pointer, a pending set line, a discard match)
sends curation down archive_with_dedupe / _slugs_at. On the tree the 2b + stage-3 merge
produced, those ignored 2b's private flags: one UNRELATED yeet beside a private page, then
a curation, wrote the private page's gist into the prefix index (so proxy-state.json) and
its archive record without "private": true (the stage-3 reviewer's trial merge).

  P1  the reviewer's case: a private page + an unrelated yeet + a curation -> the beacon in
      the private page is in no file under FERRY_DATA but its archive records' content (each
      "private": true), not in proxy-state.json, on no wire; its lines read
      `[private, N tokens] → ptr`; the pointers resolve via bin/ferry-fetch to the pages.
  P2  a private page INSIDE a ka-thunked set: the set line carries no gist, the archive
      records ka-thunk wrote carry "private": true, the ka-thunk receipt counts it
      (private_n 1); a curation sweeping the withheld members writes `[private, ...]` for it
      (the reused pointer) and no gist anywhere; `re-thunk` maps it back in VERBATIM.
      DECISION (Hark, recorded in ferry_tags._reinsert_pins): that is allowed -- the mind's
      own content returning to the same upstream that already saw it.
  P3  a private page swept by curation while a set is OPEN (the private page auto-joins it;
      another member holds a pointer from an earlier ka-thunk / re-thunk): same guarantees.

CONTROLS: every claim is also run against the PRE-FIX tree, taken from HISTORY: the parent
of the first commit that taught _slugs_at the private flags (that parent is the merge
commit), never a branch name. The claim must FAIL there. A shallow clone that cannot name
that commit is COULD-NOT-LOOK (exit 3), never a silent pass.

A REAL proxy (python3 server.py) for every claim, against a recording stub upstream (port
0). Synthetic text only. Private temp dirs, removed at exit unless a check failed.
Hark, 2026-12-19.
"""
import json
import os
import secrets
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


root = Path(tempfile.mkdtemp(prefix="ferry-tags-private-sets-"))
PROCS = []
FIX_MARK = "def _slugs_at(self, turns, ptrs, private=None):"


def teardown():
    tp.stop_all(PROCS)
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


# ---- pages (synthetic) ----------------------------------------------------------------------
def plain(n, tag, chars=560):
    out = []
    for i in range(n):
        out.append({"role": "user", "content": f"{tag}{i} " + ("lorem ipsum " * (chars // 12))})
        out.append({"role": "assistant", "content": [{"type": "text", "text": f"ok {tag}{i}"}]})
    return out


def payload(msgs):
    return {"model": "claude-opus-4-1", "max_tokens": 64, "stream": True, "messages": msgs}


def asst(t):
    return {"role": "assistant", "content": [{"type": "text", "text": t}]}


def user(t):
    return {"role": "user", "content": t}


BEACON = "BEACON" + secrets.token_hex(8)
PRIV = [user(f"{BEACON} the game master's notes for tonight PRIVSEL SETSEL " + "q" * 240),
        asst(f"{BEACON} noted, kept to myself")]
YEETP = [user("a throwaway scratch page YEETSEL " + "y" * 200), asst("scratch done")]
MEMB = [user("the shared map of the dungeon MEMBSEL SETSEL " + "m" * 240), asst("map noted")]

TRIG, TARG = 10000, 6000
FLAG = {"over": False}


def toks(msgs):
    if not FLAG["over"]:
        return 1000
    return max(TRIG + 500, len(json.dumps(msgs)) // 4)


rec = tp.Recorder(tokens_for_body=toks)
KS = str(root / "fleet" / "tags-kill-switch")
BLOCK = {"enabled": True, "kill_switch": KS, "capacity_margin_tokens": 1000, "alarm_rearm_seconds": 300,
         "set_op_max_per_window": 50}
ENV = {"ROLLING_CONTEXT_MIN_INTERVAL": "0", "ROLLING_CONTEXT_MAX_CYCLES": "50", "FERRY_INDEX_DETAIL_LINES": "5000"}


# ---- the mind's side ------------------------------------------------------------------------
class Run:
    def __init__(self, name, tree):
        self.tree, self.name, self.S = Path(tree), name, f"sess-{name}"
        self.px = tp.start_proxy(root, name, BLOCK, rec.port, PROCS, tree=tree, trigger=TRIG, target=TARG,
                                 extra_env=ENV)
        self.data = self.px.data

    def send(self, hist):
        tp.send(self.px.port, payload(hist), session=self.S)
        return rec.last["messages"]

    def op(self, hist, *args):
        """Queue one op from "the Bash tool", consume it with the next request. -> (status rc, receipt)."""
        r = subprocess.run([sys.executable, str(self.tree / "proxy" / "ferry_tag.py"), "--data", str(self.data),
                            *args], capture_output=True, text=True, timeout=30)
        out = r.stdout + r.stderr
        oid = out.split()[1].rstrip(":") if r.returncode == 0 and out.startswith("queued ") else None
        self.send(hist)
        if oid is None:
            return None, {"raw": out}
        s = subprocess.run([sys.executable, str(self.tree / "proxy" / "ferry_tag.py"), "--data", str(self.data),
                            "status", oid], capture_output=True, text=True, timeout=30)
        try:
            return s.returncode, json.loads(next(x for x in s.stdout.splitlines() if x.startswith("{")))
        except (ValueError, IndexError):
            return s.returncode, {"raw": s.stdout + s.stderr}

    def curations(self):
        return len([r for r in tp.rows_of(self.data) if r["event"] == "archive_write"])

    def curate(self, hist):
        before = self.curations()
        FLAG["over"] = True
        try:
            tp.send(self.px.port, payload(hist), session=self.S)
            return tp.wait_until(lambda: self.curations() > before, timeout=60)
        finally:
            FLAG["over"] = False

    def side(self):
        try:
            return json.loads((self.data / "tags.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def state_text(self):
        p = self.data / "proxy-state.json"
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def records(self, needle):
        out = []
        for f in sorted((self.data / "archive").glob("archive_*.jsonl")):
            for ln in f.read_text(encoding="utf-8").split("\n"):
                if needle in ln:
                    try:
                        out.append(json.loads(ln))
                    except ValueError:
                        out.append({"unparseable": ln[:80]})
        return out

    def fetch(self, ptr):
        r = subprocess.run([sys.executable, str(REPO / "bin" / "ferry-fetch"), "--json", ptr],
                           capture_output=True, text=True, env=dict(os.environ, FERRY_DATA=str(self.data)))
        try:
            x = json.loads(r.stdout)[0]
            return {"role": x["role"], "content": x["content"]}
        except Exception:
            return None

    def stop(self):
        self.px.stop()


def leaks(data, needle):
    """Every place under FERRY_DATA `needle` is found that is NOT the content of an archive
    record carrying "private": true (or "unknown")."""
    out = []
    for dp, _dn, fns in os.walk(data):
        for fn in fns:
            p = Path(dp) / fn
            b = p.read_bytes()
            if needle.encode() not in b:
                continue
            if p.parent.name == "archive" and fn.startswith("archive_") and fn.endswith(".jsonl"):
                for ln in b.decode("utf-8").split("\n"):
                    if needle not in ln:
                        continue
                    try:
                        r = json.loads(ln)
                    except ValueError:
                        out.append((fn, "unparseable line"))
                        continue
                    if needle in json.dumps({k: v for k, v in r.items() if k != "content"}):
                        out.append((fn, "outside content"))
                    elif r.get("private") not in (True, "unknown"):
                        out.append((fn, f"record with private: {r.get('private')!r}"))
            else:
                out.append((str(p.relative_to(data)), "not the archive"))
    return out


def summary_of(msgs):
    c = msgs[0].get("content") if msgs else None
    return c if isinstance(c, str) and "→ archive_" in c else ""


def private_lines(s):
    return [ln for ln in s.splitlines() if ln.startswith("- [private, ") and "→ archive_" in ln]


def find_run(wire, group):
    for i in range(len(wire) - len(group) + 1):
        if wire[i:i + len(group)] == group:
            return i
    return None


def page_tokens(m):
    return len(json.dumps(m.get("content", ""), ensure_ascii=False)) // 4


# ---- the scenarios --------------------------------------------------------------------------
def p1(name, tree):
    """private page + an UNRELATED yeet + a curation."""
    r = Run(name, tree)
    hist = plain(2, "a") + PRIV + YEETP + plain(16, "b") + [user("event")]
    r.send(hist)
    st_priv = r.op(hist, "add", "private", "--grep", "PRIVSEL")
    st_yeet = r.op(hist, "yeet", "--grep", "YEETSEL")
    curated = r.curate(hist)
    h2 = hist + [asst("r1"), user("next 1")]
    w2 = r.send(h2)
    h3 = h2 + [asst("r2"), user("next 2")]
    w3 = r.send(h3)
    out = {"priv": st_priv, "yeet": st_yeet, "curated": curated, "summary": summary_of(w3),
           "on_wire": BEACON in json.dumps([w2, w3]), "in_state": BEACON in r.state_text(),
           "leaks": leaks(r.data, BEACON), "records": r.records(BEACON)}
    out["fetched"] = [r.fetch(ln.rsplit("→ ", 1)[1].strip()) for ln in private_lines(out["summary"])]
    r.stop()
    return out


def p1_claim(o):
    return (o["curated"] and not o["on_wire"] and not o["in_state"] and not o["leaks"]
            and len(o["records"]) == 2 and all(x.get("private") is True for x in o["records"])
            and len(private_lines(o["summary"])) == 2 and BEACON not in o["summary"])


def p2(name, tree):
    """a private page INSIDE a ka-thunked set; curation sweeps the withheld members; re-thunk."""
    r = Run(name, tree)
    hist = plain(2, "a") + PRIV + MEMB + plain(16, "b") + [user("event")]
    r.send(hist)
    st_priv = r.op(hist, "add", "private", "--grep", "PRIVSEL")
    st_add = r.op(hist, "add", "dnd", "--grep", "SETSEL")
    st_kt = r.op(hist, "ka-thunk", "dnd")
    after_kt = {"pending": list(r.side().get("pending_slugs") or []), "records": r.records(BEACON),
                "leaks": leaks(r.data, BEACON)}
    curated = r.curate(hist)
    h2 = hist + [asst("r1"), user("next 1")]
    w2 = r.send(h2)
    summary = summary_of(w2)
    in_state = BEACON in r.state_text()
    leaks_cur = leaks(r.data, BEACON)
    h3 = h2 + [asst("r2"), user("next 2")]
    st_rt = r.op(h3, "re-thunk", "dnd")
    w_rt = rec.last["messages"]
    out = {"priv": st_priv, "add": st_add, "kt": st_kt, "after_kt": after_kt, "curated": curated,
           "summary": summary, "on_wire_before_rethunk": BEACON in json.dumps(w2), "in_state": in_state,
           "leaks": leaks_cur, "records": r.records(BEACON), "rt": st_rt,
           "rethunk_at": find_run(w_rt, PRIV), "memb_at": find_run(w_rt, MEMB),
           "in_state_after_rt": BEACON in r.state_text(), "leaks_after_rt": leaks(r.data, BEACON)}
    out["fetched"] = [r.fetch(ln.rsplit("→ ", 1)[1].strip()) for ln in private_lines(summary)]
    r.stop()
    return out


def p2_claim(o):
    return (o["curated"] and o["kt"][0] == 0 and o["kt"][1].get("private_n") == 1
            and not any(BEACON in s for s in o["after_kt"]["pending"])
            and len(o["after_kt"]["records"]) == 2
            and all(x.get("private") is True for x in o["after_kt"]["records"])
            and not o["on_wire_before_rethunk"] and not o["in_state"] and not o["leaks"]
            and len(private_lines(o["summary"])) == 2 and BEACON not in o["summary"]
            and o["rt"][0] == 0 and o["rethunk_at"] is not None
            and not o["in_state_after_rt"] and not o["leaks_after_rt"])


def p3(name, tree):
    """a private page swept by curation while a set is OPEN."""
    r = Run(name, tree)
    hist = plain(2, "a") + MEMB + plain(1, "c") + [user("go")]
    r.send(hist)
    st_add = r.op(hist, "add", "notes", "--grep", "MEMBSEL")
    st_kt = r.op(hist, "ka-thunk", "notes")
    st_rt = r.op(hist, "re-thunk", "notes")
    st_open = r.op(hist, "set", "open", "notes")
    hist = hist + [asst("going on")] + PRIV + plain(16, "b") + [user("event")]
    r.send(hist)
    st_priv = r.op(hist, "add", "private", "--grep", "PRIVSEL")
    side = r.side()
    nset = (side.get("sets") or {}).get("notes") or {}
    curated = r.curate(hist)
    h2 = hist + [asst("r1"), user("next 1")]
    w2 = r.send(h2)
    h3 = h2 + [asst("r2"), user("next 2")]
    w3 = r.send(h3)
    out = {"add": st_add, "kt": st_kt, "rt": st_rt, "open": st_open, "priv": st_priv,
           "set_state": nset.get("state"), "set_groups": len(nset.get("groups") or {}),
           "curated": curated, "summary": summary_of(w3), "on_wire": BEACON in json.dumps([w2, w3]),
           "in_state": BEACON in r.state_text(), "leaks": leaks(r.data, BEACON), "records": r.records(BEACON)}
    out["fetched"] = [r.fetch(ln.rsplit("→ ", 1)[1].strip()) for ln in private_lines(out["summary"])]
    r.stop()
    return out


def p3_claim(o):
    return (o["curated"] and o["set_state"] == "open" and not o["on_wire"] and not o["in_state"]
            and not o["leaks"] and len(o["records"]) == 2 and all(x.get("private") is True for x in o["records"])
            and len(private_lines(o["summary"])) == 2 and BEACON not in o["summary"])


# ---- the pre-fix tree, from HISTORY ---------------------------------------------------------
def prefix_tree():
    """-> (tree, commit) or exit 3. The parent of the first commit that put FIX_MARK into
    proxy/curation.py; its proxy/*.py written over a copy of this tree."""
    first = subprocess.run(["git", "-C", str(REPO), "log", "--reverse", f"-S{FIX_MARK}", "--format=%H", "--",
                            "proxy/curation.py"], capture_output=True, text=True)
    intro = (first.stdout.split() or [""])[0]
    if not intro:
        print("COULD-NOT-LOOK: no commit introducing the private-aware _slugs_at in this checkout's history "
              "(shallow clone?)")
        teardown()
        sys.exit(3)
    pre = f"{intro}^1"
    names = subprocess.run(["git", "-C", str(REPO), "ls-tree", "--name-only", pre, "proxy/"],
                           capture_output=True, text=True).stdout.split()
    tree, _ = tp.plant_tree(root, "prefix-tree")
    bad = []
    for n in names:
        if not n.endswith(".py"):
            continue
        s = subprocess.run(["git", "-C", str(REPO), "show", f"{pre}:{n}"], capture_output=True, text=True)
        if s.returncode != 0:
            bad.append(n)
            continue
        (tree / n).write_text(s.stdout, encoding="utf-8")
    cur = (tree / "proxy" / "curation.py").read_text(encoding="utf-8")
    check(f"control setup: the pre-fix tree is {intro[:7]}^1 from history, every proxy/*.py read, and its "
          f"curation.py lacks the fix", not bad and names and FIX_MARK not in cur, bad)
    return tree, intro


try:
    print("P1 private page + an unrelated yeet + curation (the stage-3 reviewer's case)")
    o = p1("p1", REPO)
    check("P1 setup: `add private` and `yeet` applied (status 0), a curation ran",
          o["priv"][0] == 0 and o["yeet"][0] == 0 and o["curated"], (o["priv"], o["yeet"], o["curated"]))
    check("P1: the private pages are indexed `[private, N tokens] → ptr`, N = chars/4 of each page",
          [ln.split(" tokens]")[0] for ln in private_lines(o["summary"])]
          == [f"- [private, {page_tokens(m)}" for m in PRIV], private_lines(o["summary"]))
    check("P1: each private pointer resolves via bin/ferry-fetch to the page itself", o["fetched"] == PRIV,
          o["fetched"])
    check("P1: both archive records of the private page carry \"private\": true",
          len(o["records"]) == 2 and all(x.get("private") is True for x in o["records"]),
          [x.get("private") for x in o["records"]])
    check("P1: no gist anywhere: not in the prefix, not on any wire, not in proxy-state.json, not in any file "
          "under FERRY_DATA but the private records' content", p1_claim(o),
          (o["on_wire"], o["in_state"], o["leaks"]))

    print("\nP2 a private page INSIDE a ka-thunked set; curation; re-thunk")
    o = p2("p2", REPO)
    check("P2 setup: add private, add dnd (2 groups), ka-thunk applied; a curation ran",
          o["priv"][0] == 0 and o["add"][0] == 0 and o["kt"][0] == 0 and o["curated"],
          (o["priv"], o["add"], o["kt"][1].get("outcome"), o["curated"]))
    check("P2: the ka-thunk receipt counts the private group (private_n 1)", o["kt"][1].get("private_n") == 1,
          o["kt"][1].get("private_n"))
    check("P2: the set line carries no gist; the records ka-thunk wrote carry \"private\": true",
          o["after_kt"]["pending"] and not any(BEACON in s for s in o["after_kt"]["pending"])
          and len(o["after_kt"]["records"]) == 2
          and all(x.get("private") is True for x in o["after_kt"]["records"]),
          (o["after_kt"]["pending"], [x.get("private") for x in o["after_kt"]["records"]]))
    check("P2: the curation that swept the withheld members wrote `[private, N tokens] → <ka-thunk's pointer>` "
          "and no gist: not in the prefix, proxy-state.json or any file but the private records",
          len(private_lines(o["summary"])) == 2 and BEACON not in o["summary"] and not o["in_state"]
          and not o["leaks"] and o["fetched"] == PRIV, (private_lines(o["summary"]), o["leaks"]))
    check("P2 DECISION: `re-thunk dnd` maps the private page back in VERBATIM (the mind's own content, same "
          "upstream); still no gist in proxy-state.json or any file",
          o["rt"][0] == 0 and o["rethunk_at"] is not None and o["memb_at"] is not None
          and not o["in_state_after_rt"] and not o["leaks_after_rt"],
          (o["rt"][1].get("outcome"), o["rt"][1].get("landed"), o["rethunk_at"], o["leaks_after_rt"]))
    check("P2: the whole claim", p2_claim(o))

    print("\nP3 a private page swept by curation while a set is open")
    o = p3("p3", REPO)
    check("P3 setup: add / ka-thunk / re-thunk / set open / add private applied; the set is open and the "
          "private page auto-joined it; a curation ran",
          all(x[0] == 0 for x in (o["add"], o["kt"], o["rt"], o["open"], o["priv"]))
          and o["set_state"] == "open" and o["set_groups"] >= 2 and o["curated"],
          ([x[1].get("outcome") for x in (o["add"], o["kt"], o["rt"], o["open"], o["priv"])],
           o["set_state"], o["set_groups"], o["curated"]))
    check("P3: `[private, N tokens] → ptr` for both pages, resolving to them; records \"private\": true",
          len(private_lines(o["summary"])) == 2 and o["fetched"] == PRIV and len(o["records"]) == 2
          and all(x.get("private") is True for x in o["records"]),
          (private_lines(o["summary"]), [x.get("private") for x in o["records"]]))
    check("P3: no gist anywhere (prefix, wire, proxy-state.json, any file but the private records)", p3_claim(o),
          (o["on_wire"], o["in_state"], o["leaks"]))

    print("\nCONTROLS: the same three claims against the PRE-FIX tree (from history) must FAIL")
    tree, intro = prefix_tree()
    c1 = p1("p1-pre", tree)
    check(f"CONTROL P1 on {intro[:7]}^1: the claim FAILS (a curation ran, and the gist leaked or the record "
          f"lost its private flag)", c1["curated"] and not p1_claim(c1),
          (c1["curated"], c1["in_state"], c1["leaks"][:3]))
    c2 = p2("p2-pre", tree)
    check(f"CONTROL P2 on {intro[:7]}^1: the claim FAILS", c2["curated"] and not p2_claim(c2),
          (c2["curated"], c2["kt"][1].get("private_n"), c2["in_state"], c2["leaks"][:3]))
    c3 = p3("p3-pre", tree)
    check(f"CONTROL P3 on {intro[:7]}^1: the claim FAILS", c3["curated"] and not p3_claim(c3),
          (c3["curated"], c3["in_state"], c3["leaks"][:3]))
    print(f"  (pre-fix evidence: P1 in_state={c1['in_state']} leaks={c1['leaks'][:2]}; "
          f"P2 private_n={c2['kt'][1].get('private_n')} in_state={c2['in_state']} leaks={c2['leaks'][:2]}; "
          f"P3 in_state={c3['in_state']} leaks={c3['leaks'][:2]})")
except tp.CouldNotLook as e:
    print(f"COULD-NOT-LOOK: {e}")
    teardown()
    sys.exit(3)
finally:
    pass

teardown()
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
