#!/usr/bin/env python3
"""Ferry tags, stage 2a: THE SPOOL, the CLI and the receipts (card T22, the T38 provenance half,
T30 for queued ops).

Each claim with a must-fail control that removes or plants the feature in a COPY of the
tree (tests/_tags_proxy.plant_tree), never by rewriting the module under test:

  S1  12 ops appended by `proxy/ferry_tag.py` (a subprocess, the test uid) -> every op
      command exits 0; consumed at the next full-history request; the spool truncated;
      each applied ONCE; tags.json's mtime is not touched by the CLI; the same 12 lines
      replayed are a no-op.          control: the op_id dedupe removed applies the replay
  S2  one receipt line and one `tag` row per op, matching op_ids; provenance DECLARED:
      `--proposed-by lupo --via hacs:<id>` -> by=declared:human:lupo; `--agreed-with
      lupo --via chat` -> agreed=declared:chat:lupo; every receipt `provenance:
      declared:...`.                 control: a planted `verified:` provenance fails
  S3  classify() (H1) never reads the spool: it is consumed in the separate locked step.
                                     control: consume planted inside classify truncates it
  S4  a spool with group/other bits (0644) is ignored WHOLE + alarm spool-untrusted.
                                     control: the trust check removed reads it
  S5  `status <op_id>` reads the five outcomes and exits 1 queued (before any request),
      0 applied, 3 refused, 2 failed, 4 store unreadable.
                                     controls: a status that reports a queued op as 0,
                                     and one that swallows an unreadable store
  S6  the CLI decides nothing but what it can see: `--seq`, an open `--ord 12-`, a set
      name with `/` exit 2 and write no spool line.
                                     control: a CLI that accepts any --ord writes the line
  S7  a kill between the sidecar persist and the spool ftruncate: the replayed ops are
      no-ops after a restart (applied_ops; a failed op from its receipt).
                                     control: the dedupe removed applies the replay twice
  S8  only a live FULL main request consumes: a SHORT request and a subagent's leave the
      ops queued.                    control: consume on any shape takes them
  S10 (review M4) an --ord op is stamped at queue time with the recorded history's page
      count and its start/end page keys; consumed on a /compact-rewritten history it
      FAILS (failed:history-changed, status 2, nothing pinned); on the same history
      grown it applies, the receipt's per-group fingerprint naming the group; an
      unstamped --ord line is never applied.
                                     control: the history check removed pins the summary
  S11 (review M2) with no flock on either side (Windows), a CLI append that lands inside
      the consume step after its read hit EOF goes into a NEW spool (the consumer
      renamed the old one to .consuming) and is applied at the next request.
                                     control: consuming in place (v1) loses it
  S12 (review S2) a spool that is a symlink (to a same-uid 0600 file) is ignored whole,
      alarmed, its target untouched, and the CLI will not append through it (exit 4);
      spool lines that are not ops are MOVED verbatim to tags.ops.rejected (0600).
                                     control: no O_NOFOLLOW / S_ISREG / rejected file
  S13 (review S3) with tags.receipts.jsonl unwritable a refused op stays in the spool
      (`status` exit 1, queued) and is decided again once it is writable (exit 3).
                                     control: the spool removed anyway -> status 2
  S14 (review S4) --proposed-by / --agreed-with / --via are one token each (the tag
      alphabet: no spaces, no '='): the CLI exits 2; a forged line written straight into
      the spool fails at consume (failed:bad-provenance), nothing applied; a plain op by
      the mind reads by=declared:mind.
                                     control: both checks planted out -> a `verified:` forgery
  S15 (card T22) the consume step and a concurrent curation's end-of-curation reconcile
      never sit in the sidecar-locked section together: an in-section counter (instance
      wrappers, the class untouched) peaks at 1.
                                     control: consume's `with self.lock` planted out -> 2
  S16 (card T22) a 0600 spool owned by ANOTHER uid is ignored whole + spool-untrusted (the
      module copy runs as a planted uid: the test uid cannot chown).
                                     control: the owner check planted out applies it
  S17 (card T22) the CLI opens the spool O_APPEND and fsyncs after the write, before the
      close; on disk the first line is the unchanged prefix after a second op.
                                     control: O_APPEND and fsync planted out of ferry_tag.py
  S18 (card T22) `--set NAME` resolves the set's members (pin --set applies to exactly
      them; an unknown set is failed:unknown-set). FINDING: `--line` and `--from-find` are
      queued and then failed:unsupported-selector (status 2) -- not working selectors yet.
                                     control: --set resolution planted out -> not applied
  S9  (real proxy) the kill switch leaves ops QUEUED: status exits 1, sha256(tags.json)
      and the spool unchanged, /health.tags.state off:kill-switch; flag removed -> the
      next request applies it (status 0, a tag row, a receipt) and the forwarded body is
      the client's.                  control: consume not gated on the decision takes it

In-process (proxy/ferry_tags.py driven directly, hashes from pagekey as server.py
computes them) where the claim is the module's; a REAL proxy (S9) where it is the
handler's. Private temp dirs, removed at exit unless a check failed. Hark, 2026-12-17.
Design v1 §3.7, §4 (H0, H1b), §5, §10, "The off switch".
"""
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import _tags_proxy as tp  # noqa: E402
import ferry_tags as ft  # noqa: E402
import metrics as mx  # noqa: E402
from pagekey import hash_messages  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:500]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-tags-spool-"))
PROCS = []
_n = [0]


def teardown():
    tp.stop_all(PROCS)
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


def load_ft(tree):
    """proxy/ferry_tags.py from a (planted) tree, under its own module name."""
    _n[0] += 1
    spec = importlib.util.spec_from_file_location(f"ferry_tags_plant_{_n[0]}", str(Path(tree) / "proxy" / "ferry_tags.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Rows:
    """A MetricsWriter stand-in: keeps (event, note) for every row."""

    def __init__(self):
        self.rows = []

    def row(self, event, session=None, stream=None, note="", **kw):
        self.rows.append((event, note))


def new_dir(name):
    d = root / name
    d.mkdir(parents=True)
    os.chmod(d, 0o700)
    return d


def tags(mod, d, block=None, **kw):
    alarms, rows = [], Rows()
    blk = {"enabled": True, "kill_switch": str(root / "no-such-flag")}
    blk.update(block or {})
    t = mod.Tags(blk, str(d), metrics=rows, tag_row=mx.tag_row, flush_seconds=0,
                 raise_alarm=lambda why, **k: alarms.append((why, k)), trigger=800000, target=600000, **kw)
    return t, alarms, rows


def cli(tree, d, *args):
    r = subprocess.run([sys.executable, str(Path(tree) / "proxy" / "ferry_tag.py"), "--data", str(d), *args],
                       capture_output=True, text=True, timeout=30)
    return tp.unasked(args, r.returncode, r.stdout + r.stderr)


def queue(tree, d, *args):
    rc, out = cli(tree, d, *args)
    return rc, tp.queued_id(out) if rc == 0 else None


def group(nonce, tool=False):
    if not tool:
        return [{"role": "user", "content": f"{nonce} a turn " + "x" * 200},
                {"role": "assistant", "content": [{"type": "text", "text": f"reply {nonce}"}]}]
    tid = f"toolu_{nonce}"
    return [{"role": "user", "content": f"{nonce} read it"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": tid, "name": "Read", "input": {"file_path": "/a"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": "body"}]},
            {"role": "assistant", "content": [{"type": "text", "text": "read"}]}]


HIST = []
for i in range(8):
    HIST += group(f"G{i}")
HIST += group("GT", tool=True) + [{"role": "user", "content": "the event"}]
HEAD = {"x-claude-code-session-id": "sess-spool"}
PL = {"model": "claude-opus-4-1", "stream": True, "tools": []}


def request(t, msgs=HIST, headers=HEAD, path="/v1/messages"):
    d = t.classify(msgs, hash_messages(msgs), path, headers, PL)
    return d, t.consume(d, PL)


def receipts(d):
    p = Path(d) / "tags.receipts.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def spool_bytes(d):
    p = Path(d) / "tags.ops.jsonl"
    return p.read_bytes() if p.exists() else None


def consuming_bytes(d):
    p = Path(d) / "tags.ops.jsonl.consuming"
    return p.read_bytes() if p.exists() else None


TWELVE = [("add", "for:a", "--grep", "G0 a turn"), ("add", "for:a", "--grep", "G1 a turn"),
          ("add", "for:b", "--grep", "G2 a turn"), ("add", "for:b", "--ord", "7-8"),
          ("rm", "for:b", "--ord", "7-8"), ("pin", "--grep", "G4 a turn"), ("unpin", "--grep", "G4 a turn"),
          ("pin", "--ord", "17-18"),
          ("add", "dm", "--grep", "G5 a turn", "--proposed-by", "lupo", "--via", "hacs:msg-7"),
          ("add", "keep", "--grep", "G6 a turn", "--proposed-by", "mind", "--agreed-with", "lupo", "--via", "chat"),
          ("add", "for:c", "--ord", "1-2"), ("add", "for:c", "--grep", "GT read it")]

try:
    # =========================================================================================
    print("S1 + S2: twelve CLI ops, consumed once, receipts and tag rows paired, provenance declared")
    # =========================================================================================
    def s1_run(mod, name):
        d = new_dir(name)
        t, alarms, rows = tags(mod, d)
        request(t)                                         # a recorded view: --ord is checkable
        t.flush()                                          # tags.json exists before the CLI runs
        m0 = os.stat(d / "tags.json").st_mtime_ns
        q = [queue(REPO, d, *a) for a in TWELVE]
        m1 = os.stat(d / "tags.json").st_mtime_ns
        lines = spool_bytes(d)
        _, n1 = request(t)
        rc1 = receipts(d)
        side = json.loads((d / "tags.json").read_text(encoding="utf-8"))
        size_after = len(spool_bytes(d) or b"")
        with open(d / "tags.ops.jsonl", "ab") as f:        # the same 12 lines again: a replay
            f.write(lines)
        os.chmod(d / "tags.ops.jsonl", 0o600)              # as the CLI creates it
        _, n2 = request(t)
        return {"q": q, "m": (m0, m1), "n": (n1, n2), "rc1": rc1, "rc2": receipts(d), "side": side,
                "size_after": size_after, "size_after2": len(spool_bytes(d) or b""), "rows": rows.rows,
                "alarms": alarms}

    r1 = s1_run(ft, "s1")
    check("S1: every one of the 12 op commands exits 0 (queued) and prints its op_id",
          all(rc == 0 and oid for rc, oid in r1["q"]), r1["q"])
    check("S1: the CLI never touches tags.json (mtime unchanged by 12 CLI calls)", r1["m"][0] == r1["m"][1], r1["m"])
    check("S1: the next full-history request decides all 12; the spool is truncated to 0 bytes",
          r1["n"][0] == 12 and r1["size_after"] == 0, (r1["n"], r1["size_after"]))
    check("S1: all 12 applied, each op_id exactly once in the receipts and in applied_ops",
          len(r1["rc1"]) == 12 and all(x["outcome"] == "applied" for x in r1["rc1"])
          and sorted(x["op_id"] for x in r1["rc1"]) == sorted(o for _, o in r1["q"])
          and sorted(r1["side"]["applied_ops"]) == sorted(o for _, o in r1["q"]),
          [x["outcome"] for x in r1["rc1"]])
    check("S1: the effects are the ops' (for:a on G0/G1 pages, for:b added then removed, G4 pinned then "
          "unpinned, the tool group pinned by --ord)",
          sum("for:a" in b["tags"] for b in r1["side"]["bindings"].values()) == 4
          and sum("for:b" in b["tags"] for b in r1["side"]["bindings"].values()) == 2
          and sum("for:c" in b["tags"] for b in r1["side"]["bindings"].values()) == 6
          and len(r1["side"]["pins"]) == 1 and len(next(iter(r1["side"]["pins"].values()))["keys"]) == 4,
          (len(r1["side"]["pins"]), r1["side"]["bindings"]))
    check("S1: the same 12 lines replayed are a no-op (0 decided, no new receipt), the spool truncated again",
          r1["n"][1] == 0 and len(r1["rc2"]) == 12 and r1["size_after2"] == 0, (r1["n"], len(r1["rc2"])))
    tagrows = [n for e, n in r1["rows"] if e == "tag"]
    ids_rows = sorted(n.split("op_id=")[1].split(";")[0] for n in tagrows if "op_id=" in n)
    check("S2: one `tag` row per op, op_ids equal to the receipts' (12 and 12)",
          ids_rows == sorted(x["op_id"] for x in r1["rc1"]), (len(ids_rows), tagrows[:2]))
    hacs = [x for x in r1["rc1"] if x.get("tag") == "dm"]
    agreed = [x for x in r1["rc1"] if x.get("tag") == "keep"]
    check("S2: --proposed-by lupo --via hacs:msg-7 -> by=declared:human:lupo, provenance declared:hacs:msg-7:lupo",
          hacs and hacs[0]["by"] == "declared:human:lupo" and hacs[0]["provenance"] == "declared:hacs:msg-7:lupo",
          hacs)
    check("S2: --agreed-with lupo --via chat -> agreed=declared:chat:lupo (origin mind)",
          agreed and agreed[0]["agreed"] == "declared:chat:lupo" and agreed[0]["by"] == "declared:mind", agreed)
    check("S2: every receipt and every tag row says `declared:` (never verified)",
          all(x["provenance"].startswith("declared:") for x in r1["rc1"])
          and all("provenance=declared:" in n for n in tagrows), [x["provenance"] for x in r1["rc1"]][:3])
    check("S2: receipts hold no --grep text (target is `grep:<n> chars`)",
          not any("a turn" in json.dumps(x) for x in r1["rc1"]), [x["target"] for x in r1["rc1"]][:3])

    tree_dd, p1 = tp.plant_tree(root, "plant-nodedupe", {"proxy/ferry_tags.py": [(
        "            if oid in done or oid in self._terminal:\n                continue",
        "            if False:  # PLANTED: no op_id dedupe\n                continue")]})
    rp = s1_run(load_ft(tree_dd), "s1-plant")
    check("CONTROL (must FAIL S1): with the op_id dedupe removed the replay is applied again (24 receipts)",
          not p1 and rp["n"][1] == 12 and len(rp["rc2"]) == 24, (p1, rp["n"], len(rp["rc2"])))
    tree_ver, p2 = tp.plant_tree(root, "plant-verified", {"proxy/ferry_tags.py": [(
        "\"provenance\": f\"declared:{via}:{who or 'mind'}\"", "\"provenance\": f\"verified:{via}:{who or 'mind'}\"")]})
    rv = s1_run(load_ft(tree_ver), "s2-plant")
    check("CONTROL (must FAIL S2): a planted `verified:` provenance fails the exact declared: match",
          not p2 and not all(x["provenance"].startswith("declared:") for x in rv["rc1"]), (p2, rv["rc1"][:1]))

    # =========================================================================================
    print("S3: classify() never reads the spool; the separate locked step does")
    # =========================================================================================
    def s3_run(mod, name):
        d = new_dir(name)
        t, _a, _r = tags(mod, d)
        queue(REPO, d, "add", "x", "--grep", "G1 a turn")
        before = spool_bytes(d)
        t.classify(HIST, hash_messages(HIST), "/v1/messages", HEAD, PL)
        t.classify(HIST, hash_messages(HIST), "/v1/messages", HEAD, PL)
        mid = spool_bytes(d)
        rc_mid = receipts(d)
        request(t)
        return before, mid, rc_mid, spool_bytes(d)

    b, m, rcm, a = s3_run(ft, "s3")
    check("S3: two classify() calls leave the spool byte-identical and write no receipt",
          b and m == b and rcm == [], (len(b or b""), len(m or b""), rcm))
    check("S3: the consume step then takes it (spool empty)", not a, a)
    tree_cc, p3 = tp.plant_tree(root, "plant-consume-in-classify", {"proxy/ferry_tags.py": [(
        "            return self._classify(d, messages, hashes, path, headers, payload)",
        "            _d = self._classify(d, messages, hashes, path, headers, payload)\n"
        "            self.consume(_d, payload)  # PLANTED: consume inside classify\n"
        "            return _d")]})
    b, m, rcm, a = s3_run(load_ft(tree_cc), "s3-plant")
    check("CONTROL (must FAIL S3): consume planted inside classify() empties the spool during H1",
          not p3 and b and m != b, (p3, len(b or b""), len(m or b"")))

    # =========================================================================================
    print("S4: an untrusted spool (0644) is ignored whole, with the alarm spool-untrusted")
    # =========================================================================================
    def s4_run(mod, name):
        d = new_dir(name)
        t, alarms, _r = tags(mod, d)
        queue(REPO, d, "add", "x", "--grep", "G1 a turn")
        os.chmod(d / "tags.ops.jsonl", 0o644)
        before = spool_bytes(d)
        request(t)
        out = {"same": spool_bytes(d) == before, "receipts": receipts(d), "alarms": [w for w, _ in alarms]}
        if (d / "tags.ops.jsonl").exists():
            os.chmod(d / "tags.ops.jsonl", 0o600)
        request(t)
        out["after"] = receipts(d)
        return out

    if os.name == "nt":
        # Windows has no uid/mode bits: the trust check cannot refuse a spool there and
        # /health.tags.spool_trust says "unenforced" (review M3). Allow-listed in
        # run_all.ENV_BOUND_PARTIAL_WINDOWS; the rest of this suite still counts.
        print("  SKIP(env): S4, S11's POSIX flock half and S12's symlink half are POSIX uid/mode, flock and "
              "symlink checks; on Windows /health.tags.spool_trust reads unenforced -- UNMEASURED there, not passed")
    else:
        r4 = s4_run(ft, "s4")
        check("S4: 0644 -> the spool is not read (bytes unchanged, no receipt) and spool-untrusted is alarmed",
              r4["same"] and r4["receipts"] == [] and "spool-untrusted" in r4["alarms"], r4)
        check("S4: chmod 600 -> the next request applies it", [x["outcome"] for x in r4["after"]] == ["applied"],
              r4["after"])
        tree_tr, p4 = tp.plant_tree(root, "plant-notrust", {"proxy/ferry_tags.py": [(
            "                    why = self._untrusted(os.fstat(fd))\n",
            "                    why = None  # PLANTED: no trust check\n")]})
        r4p = s4_run(load_ft(tree_tr), "s4-plant")
        check("CONTROL (must FAIL S4): with the trust check removed the 0644 spool is read and applied",
              not p4 and not r4p["same"] and r4p["receipts"], (p4, r4p))

    # /health.tags names what the trust check can enforce on this OS (review M3).
    def s4_trust(mod, name):
        t, _a, _r = tags(mod, new_dir(name))
        here = t.health().get("spool_trust")
        real = os.name
        try:
            os.name = "nt"                                # what a Windows proxy reports
            nt = t.health().get("spool_trust")
        finally:
            os.name = real
        return here, nt

    here, nt = s4_trust(ft, "s4-trust")
    check("S4: /health.tags.spool_trust reads `enforced` on POSIX and `unenforced` on Windows (never a silent claim)",
          str(nt).startswith("unenforced") and (str(here).startswith("enforced") if os.name != "nt"
                                                else str(here).startswith("unenforced")), (here, nt))
    tree_st4, p4b = tp.plant_tree(root, "plant-trust-claim", {"proxy/ferry_tags.py": [(
        '        if os.name == "nt":\n            return "unenforced',
        '        if False:  # PLANTED: claims enforcement everywhere\n            return "unenforced')]})
    here_p, nt_p = s4_trust(load_ft(tree_st4), "s4-trust-plant")
    check("CONTROL (must FAIL S4 trust): a spool_trust that claims enforcement on Windows fails the claim",
          not p4b and not str(nt_p).startswith("unenforced"), (p4b, nt_p))

    # =========================================================================================
    print("S5: `status <op_id>`: queued 1, applied 0, refused 3, failed 2, store unreadable 4")
    # =========================================================================================
    def s5_run(tree, name):
        d = new_dir(name)
        t, _a, _r = tags(ft, d, block={"pin_budget_tokens": 10})
        _, o_app = queue(tree, d, "add", "x", "--grep", "G1 a turn")
        _, o_ref = queue(tree, d, "pin", "--grep", "G2 a turn")         # > 10 est: refused:budget
        _, o_fail = queue(tree, d, "add", "x", "--grep", "no such text anywhere")
        queued = cli(tree, d, "status", o_app)
        request(t)
        out = {"queued": queued, "applied": cli(tree, d, "status", o_app), "refused": cli(tree, d, "status", o_ref),
               "failed": cli(tree, d, "status", o_fail)}
        (d / "tags.json").write_text("{ not json", encoding="utf-8")
        out["unreadable"] = cli(tree, d, "status", o_app)
        return out

    r5 = s5_run(REPO, "s5")
    check("S5: before any request the op reads `queued` from the spool itself: exit 1",
          r5["queued"][0] == 1 and "queued" in r5["queued"][1], r5["queued"])
    check("S5: applied -> exit 0", r5["applied"][0] == 0 and '"outcome": "applied"' in r5["applied"][1], r5["applied"])
    check("S5: refused (pin past the cap) -> exit 3, refused:budget",
          r5["refused"][0] == 3 and "refused:budget" in r5["refused"][1], r5["refused"])
    check("S5: failed (no --grep match, decided by the proxy) -> exit 2, failed:no-match",
          r5["failed"][0] == 2 and "failed:no-match" in r5["failed"][1], r5["failed"])
    check("S5: tag store unreadable -> exit 4, COULD-NOT-LOOK (never a silent 0)",
          r5["unreadable"][0] == 4 and "COULD-NOT-LOOK" in r5["unreadable"][1], r5["unreadable"])
    tree_st, p5 = tp.plant_tree(root, "plant-status", {
        "proxy/ferry_tag.py": [("                            sys.exit(code or ST_QUEUED)",
                                "                            sys.exit(ST_APPLIED)  # PLANTED: queued reads as 0"),
                               ("        die(ST_UNREADABLE, f\"COULD-NOT-LOOK: tag store unreadable ({type(e).__name__}: {e})\")",
                                "        return {}  # PLANTED: an unreadable store reads as empty")]})
    r5p = s5_run(tree_st, "s5-plant")
    check("CONTROL (must FAIL S5): a status that reports a queued op as 0 fails the exit-1 claim",
          not p5 and r5p["queued"][0] == 0, (p5, r5p["queued"]))
    check("CONTROL (must FAIL S5): a status that swallows an unreadable store answers 0, not 4",
          not p5 and r5p["unreadable"][0] == 0, r5p["unreadable"])

    # =========================================================================================
    print("S6: the CLI refuses only what it can see (exit 2, no spool line)")
    # =========================================================================================
    def s6_run(tree, name):
        d = new_dir(name)
        request(tags(ft, d)[0])                            # a recorded view: --ord is checkable
        res = {k: cli(tree, d, *a) for k, a in (("seq", ("add", "x", "--seq", "3")),
                                                 ("open", ("pin", "--ord", "12-")),
                                                 ("slash", ("add", "x", "--set", "a/b")),
                                                 ("tagslash", ("add", "a/b", "--ord", "1")),
                                                 # review F7: removed, a pinned member always stays
                                                 ("except", ("ka-thunk", "s", "--except", "pinned")))}
        return res, spool_bytes(d)

    r6, sp6 = s6_run(REPO, "s6")
    check("S6: --seq, an open --ord 12-, a set name with '/', a tag with '/', `ka-thunk --except pinned` "
          "(removed: pinned members always stay resident) each exit 2",
          all(v[0] == 2 for v in r6.values()), {k: v[0] for k, v in r6.items()})
    check("S6: and not one spool line was written", sp6 is None, sp6)
    rc, _o = queue(REPO, root / "no-such-data-dir", "add", "x", "--ord", "1")
    check("S6: a missing data dir is `spool unwritable`: exit 4", rc == 4, rc)
    tree_ord, p6 = tp.plant_tree(root, "plant-ord", {"proxy/ferry_tag.py": [(
        'ORD_RE = re.compile(r"^[1-9][0-9]*(-[1-9][0-9]*)?$")', 'ORD_RE = re.compile(r".*")  # PLANTED')]})
    r6p, sp6p = s6_run(tree_ord, "s6-plant")
    check("CONTROL (must FAIL S6): a CLI that accepts any --ord queues `--ord 12-` (exit 0, a line written)",
          not p6 and r6p["open"][0] == 0 and sp6p, (p6, r6p["open"], sp6p))

    # =========================================================================================
    print("S7: a kill between the sidecar persist and the removal of the consumed spool: the replay is a no-op")
    # =========================================================================================
    def s7_run(mod, name):
        d = new_dir(name)
        t, _a, _r = tags(mod, d)
        _, o_ok = queue(REPO, d, "add", "x", "--grep", "G1 a turn")
        _, o_no = queue(REPO, d, "add", "x", "--grep", "nothing matches this")
        real = os.unlink

        def killed(path, *a, **k):                          # only there: a save removes its own old temp file first
            if str(path).endswith(".consuming"):
                raise RuntimeError("killed before the consumed spool is removed")
            return real(path, *a, **k)
        os.unlink = killed
        try:
            request(t)
        finally:
            os.unlink = real
        mid = {"spool": len(spool_bytes(d) or b"") + len(consuming_bytes(d) or b""), "receipts": len(receipts(d)),
               "applied": json.loads((d / "tags.json").read_text(encoding="utf-8")).get("applied_ops")}
        t2, _a2, _r2 = tags(mod, d)                         # a restart: state from disk
        request(t2)
        rc = receipts(d)
        side = json.loads((d / "tags.json").read_text(encoding="utf-8"))
        return {"mid": mid, "receipts": rc, "spool": (spool_bytes(d) or b"") + (consuming_bytes(d) or b""),
                "ok": o_ok, "no": o_no,
                "x_pages": sum("x" in b["tags"] for b in side["bindings"].values())}

    r7 = s7_run(ft, "s7")
    check("S7 setup: at the kill the sidecar holds the applied op, both receipts are written, the spool is intact",
          r7["mid"]["applied"] == [r7["ok"]] and r7["mid"]["receipts"] == 2 and r7["mid"]["spool"] > 0, r7["mid"])
    check("S7: after a restart the replayed spool decides nothing: still 2 receipts, one per op, spool emptied",
          len(r7["receipts"]) == 2 and sorted(x["op_id"] for x in r7["receipts"]) == sorted([r7["ok"], r7["no"]])
          and r7["spool"] == b"", ([x["outcome"] for x in r7["receipts"]], r7["spool"]))
    check("S7: the applied op's effect is there once (2 pages tagged x)", r7["x_pages"] == 2, r7["x_pages"])
    r7p = s7_run(load_ft(tree_dd), "s7-plant")
    check("CONTROL (must FAIL S7): with the dedupe removed the replay is decided again (4 receipts)",
          len(r7p["receipts"]) == 4, len(r7p["receipts"]))

    # =========================================================================================
    print("S8: only a live FULL main request consumes; SHORT and subagent requests leave ops queued")
    # =========================================================================================
    def s8_run(mod, name):
        d = new_dir(name)
        t, _a, _r = tags(mod, d)
        queue(REPO, d, "add", "x", "--grep", "G1 a turn")
        before = spool_bytes(d)
        request(t, msgs=HIST[:5])
        short_same = spool_bytes(d) == before
        request(t, headers={**HEAD, "x-claude-code-agent-id": "agent-1"})
        agent_same = spool_bytes(d) == before
        request(t, path="/v1/messages/count_tokens")
        probe_same = spool_bytes(d) == before
        request(t)
        return short_same, agent_same, probe_same, spool_bytes(d)

    s8 = s8_run(ft, "s8")
    check("S8: a SHORT request (5 messages), a subagent's request and a count_tokens probe leave the spool as it was",
          s8[:3] == (True, True, True), s8[:3])
    check("S8: main's next full-history request takes it", not s8[3], s8[3])
    tree_any, p8 = tp.plant_tree(root, "plant-anyshape", {"proxy/ferry_tags.py": [(
        '        if d is None or not d.live or d.shape != "FULL" or d.agent:\n            return None\n        self._warm_records(d)\n        try:\n            out = self._consume',
        '        if d is None or not d.live:  # PLANTED: any shape consumes\n            return None\n        self._warm_records(d)\n        try:\n            out = self._consume')]})
    s8p = s8_run(load_ft(tree_any), "s8-plant")
    check("CONTROL (must FAIL S8): consume on any shape takes the op on the SHORT request",
          not p8 and s8p[0] is False, (p8, s8p[:3]))

    # =========================================================================================
    print("S9 (real proxy): the kill switch leaves ops queued, the sidecar untouched; lifted -> applied")
    # =========================================================================================
    def s9_run(name, tree):
        rec = tp.Recorder()
        ks = root / name / "fleet" / "tags-kill-switch"
        ks.parent.mkdir(parents=True)
        px = tp.start_proxy(root, name, {"enabled": True, "kill_switch": str(ks)}, rec.port, PROCS, tree=tree)
        tp.send(px.port, {**PL, "messages": HIST}, session="sess-s9")
        tp.wait_until(lambda: (px.data / "tags.json").exists())
        rc, oid = queue(tree, px.data, "add", "for:s9", "--grep", "G3 a turn")
        ks.write_text("on\n", encoding="utf-8")
        sha0 = tp.sha(px.data / "tags.json")
        sp0 = spool_bytes(px.data)
        tp.send(px.port, {**PL, "messages": HIST}, session="sess-s9")
        out = {"rc": rc, "off": cli(tree, px.data, "status", oid), "state": tp.health(px.port)["tags"].get("state"),
               "sha_same": tp.sha(px.data / "tags.json") == sha0, "spool_same": spool_bytes(px.data) == sp0}
        ks.unlink()
        tp.send(px.port, {**PL, "messages": HIST}, session="sess-s9")
        out.update(on=cli(tree, px.data, "status", oid), spool=spool_bytes(px.data),
                   rows=[r["note"] for r in tp.rows_of(px.data) if r["event"] == "tag" and f"op_id={oid}" in r["note"]],
                   wire_is_client=rec.last["messages"] == HIST, receipts=receipts(px.data))
        px.stop()
        return out

    r9 = s9_run("s9", REPO)
    check("S9: the op command exits 0", r9["rc"] == 0, r9["rc"])
    check("S9: with the flag file present: status exits 1 (queued), /health.tags.state off:kill-switch",
          r9["off"][0] == 1 and r9["state"] == "off:kill-switch", (r9["off"], r9["state"]))
    check("S9: ... and sha256(tags.json) and the spool bytes are unchanged (nothing read, nothing refused)",
          r9["sha_same"] and r9["spool_same"], (r9["sha_same"], r9["spool_same"]))
    check("S9: flag removed -> the next request applies it: status exits 0, the spool is emptied",
          r9["on"][0] == 0 and not r9["spool"], (r9["on"], r9["spool"]))
    check("S9: exactly one `tag` row and one receipt line for the op, applied, provenance declared:cli:mind",
          len(r9["rows"]) == 1 and "applied" in r9["rows"][0] and "provenance=declared:cli:mind" in r9["rows"][0]
          and len(r9["receipts"]) == 1, (r9["rows"], r9["receipts"]))
    check("S9: an add op changes nothing on the wire: the stub received the client's messages",
          r9["wire_is_client"])
    tree_ug, p9 = tp.plant_tree(root, "plant-ungated", {
        "proxy/server.py": [("        if _tdec is not None and _tdec.live:\n            _tagger.consume(_tdec, payload)",
                             "        if _tdec is not None:  # PLANTED: consume not gated on the decision\n"
                             "            _tagger.consume(_tdec, payload)")],
        "proxy/ferry_tags.py": [('        if d is None or not d.live or d.shape != "FULL" or d.agent:\n            return None\n        self._warm_records(d)\n        try:\n            out = self._consume',
                                 '        if d is None:  # PLANTED\n            return None\n        self._warm_records(d)\n        try:\n            out = self._consume')]})
    r9p = s9_run("s9-plant", tree_ug)
    check("CONTROL (must FAIL S9): consume not gated on the decision reads the spool under the kill switch "
          "(the op is decided, status is not 1)",
          not p9 and r9p["off"][0] != 1 and not r9p["spool_same"], (p9, r9p["off"], r9p["spool_same"]))

    # =========================================================================================
    print("S10: an --ord op is stamped with its history; a rewritten history fails it (review M4)")
    # =========================================================================================
    def g10(n, c=200):
        return [{"role": "user", "content": f"{n} turn " + "x" * c},
                {"role": "assistant", "content": [{"type": "text", "text": f"r {n}"}]}]

    H10 = g10("DIARYREAD", 4000) + g10("chat1") + g10("chat2") + g10("chat3") + [{"role": "user", "content": "now"}]
    # Claude Code /compact rewrote the history: ords 1-2 are now the summary and its "ok".
    H10C = ([{"role": "user", "content": "This session is being continued from a previous conversation... SUMMARY "
              + "s" * 800}, {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}]
            + g10("chat3") + g10("chat4") + [{"role": "user", "content": "go"}])
    H10G = H10[:-1] + [{"role": "user", "content": "now"}, {"role": "assistant", "content": [{"type": "text", "text": "k"}]},
                       {"role": "user", "content": "next"}]

    def s10_run(mod, name, later):
        d = new_dir(name)
        t, _a, _r = tags(mod, d)
        request(t, msgs=H10)                               # the history the mind was shown
        rc, oid = queue(REPO, d, "pin", "--ord", "1-2")
        line = json.loads((spool_bytes(d) or b"{}").splitlines()[0]) if spool_bytes(d) else {}
        request(t, msgs=later)
        rcs = [x for x in receipts(d) if x["op_id"] == oid]
        side = json.loads((d / "tags.json").read_text(encoding="utf-8"))
        return {"rc": rc, "stamp": line.get("expect"), "receipt": rcs[-1] if rcs else None,
                "status": cli(REPO, d, "status", oid), "pins": side.get("pins") or {},
                "diary_key": ft.Tags.page_keys_of(hash_messages(H10))[0]}

    r10 = s10_run(ft, "s10", H10C)
    check("S10: the --ord op is stamped at queue time with the recorded history's page count and its start key",
          r10["rc"] == 0 and (r10["stamp"] or {}).get("n") == len(H10) and r10["stamp"].get("key") == r10["diary_key"],
          (r10["rc"], r10["stamp"]))
    check("S10: consumed on a /compact-rewritten history -> failed:history-changed, status exits 2, NOTHING pinned",
          (r10["receipt"] or {}).get("outcome", "").startswith("failed:history-changed")
          and r10["status"][0] == 2 and r10["pins"] == {}, (r10["receipt"], r10["status"][0], list(r10["pins"])))
    r10g = s10_run(ft, "s10-grown", H10G)
    fp = (r10g["receipt"] or {}).get("fp") or []
    check("S10: consumed on the same history grown by a turn -> applied to the diary read; the receipt's per-group "
          "fingerprint (page key, role, chars) names it",
          (r10g["receipt"] or {}).get("outcome") == "applied" and list(r10g["pins"]) == [r10g["diary_key"]]
          and fp == [{"key": r10g["diary_key"], "role": "user", "pages": 2,
                      "chars": sum(len(json.dumps(m["content"])) for m in H10[:2])}], (r10g["receipt"], fp))
    hand = new_dir("s10-unstamped")
    t10, _a, _r = tags(ft, hand)
    request(t10, msgs=H10)
    with open(hand / "tags.ops.jsonl", "a", encoding="utf-8") as f:          # an --ord line nobody stamped (hand-written)
        f.write(json.dumps({"op_id": "op-hand-1", "op": "pin", "selector": {"ord": "1-2"}, "via": "cli"}) + "\n")
    os.chmod(hand / "tags.ops.jsonl", 0o600)
    request(t10, msgs=H10)
    rh = [x for x in receipts(hand) if x["op_id"] == "op-hand-1"]
    check("S10: an unstamped --ord line is never applied (failed:history-changed, unverified)",
          rh and rh[-1]["outcome"].startswith("failed:history-changed (unverified"), rh)
    tree_m4, p10 = tp.plant_tree(root, "plant-m4", {"proxy/ferry_tags.py": [(
        "        why = self._history_changed(d, op)\n", "        why = None  # PLANTED: no history check\n")]})
    r10p = s10_run(load_ft(tree_m4), "s10-plant", H10C)
    check("CONTROL (must FAIL S10): with the history check removed the op pins the summary and its \"ok\"",
          not p10 and (r10p["receipt"] or {}).get("outcome") == "applied" and r10p["pins"]
          and r10p["diary_key"] not in r10p["pins"], (p10, r10p["receipt"], list(r10p["pins"])))

    # =========================================================================================
    print("S11: no flock (Windows): a CLI append racing the consume step is never lost (review M2)")
    # =========================================================================================
    def s11_run(mod, name):
        """The reviewer's winrace injection: fcntl None on BOTH sides; a CLI append fired
        from inside the consumer's read, after it hit EOF (before v1's ftruncate)."""
        spec = importlib.util.spec_from_file_location(f"ferry_tag_cli_{name}", str(REPO / "proxy" / "ferry_tag.py"))
        cli_m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli_m)
        cli_m.fcntl = None
        saved = mod._fcntl
        mod._fcntl = None
        d = new_dir(name)
        t, _a, _r = tags(mod, d)
        request(t)
        early = cli_m.queue(str(d), {"op": "add", "tag": "early", "selector": {"grep": "G0 a turn"}, "via": "cli"})
        real_read, late = mod.os.read, []

        def racing_read(fd, n):
            b = real_read(fd, n)
            if not b and not late:
                late.append(cli_m.queue(str(d), {"op": "add", "tag": "late", "selector": {"grep": "G1 a turn"},
                                                 "via": "cli"}))
            return b
        mod.os.read = racing_read
        try:
            request(t)
        finally:
            mod.os.read = real_read
        after_first = [x["op_id"] for x in receipts(d)]
        request(t)
        mod._fcntl = saved
        rc = receipts(d)
        return {"early": early, "late": late[0] if late else None, "after_first": after_first,
                "late_rc": [x["outcome"] for x in rc if late and x["op_id"] == late[0]],
                "status": cli(REPO, d, "status", late[0]) if late else None}

    r11 = s11_run(ft, "s11")
    check("S11 setup: the racing append fired inside the consume step, after its read hit EOF",
          r11["late"] is not None and r11["early"] in r11["after_first"], r11)
    check("S11: the racing op is NOT lost: applied on the next request (one receipt), status exits 0",
          r11["late_rc"] == ["applied"] and r11["status"][0] == 0, (r11["late_rc"], r11["status"]))
    tree_m2, p11 = tp.plant_tree(root, "plant-m2", {"proxy/ferry_tags.py": [(
        '        consuming = self.spool_path + ".consuming"\n',
        '        consuming = self.spool_path  # PLANTED: read in place, removed after (v1\'s truncate)\n')]})
    r11p = s11_run(load_ft(tree_m2), "s11-plant")
    check("CONTROL (must FAIL S11): consuming the spool in place loses the racing op (no receipt, status 2)",
          not p11 and r11p["late"] is not None and r11p["late_rc"] == [] and r11p["status"][0] == 2,
          (p11, r11p["late_rc"], r11p["status"]))

    def s11b_run(tree, name):
        """POSIX: a CLI waiting on the spool's flock while the consumer renames and removes
        it must re-open the path and write into the NEW spool (never the removed inode)."""
        import fcntl
        import time as _t
        d = new_dir(name)
        sp = d / "tags.ops.jsonl"
        fd = os.open(str(sp), os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)                   # the consumer holds the lock ...
        p = subprocess.Popen([sys.executable, str(Path(tree) / "proxy" / "ferry_tag.py"), "--data", str(d),
                              "add", "x", "--grep", "G1 a turn"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True)
        _t.sleep(1.0)                                    # ... the CLI has opened the spool and waits
        os.replace(str(sp), str(sp) + ".consuming")      # ... the consumer renames it, decides, removes it
        os.unlink(str(sp) + ".consuming")
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
        out = p.communicate(timeout=30)[0]
        oid = out.split()[1].rstrip(":") if out.startswith("queued ") else None
        return {"rc": p.returncode, "oid": oid, "spool": spool_bytes(d) or b""}

    if os.name != "nt":
        r11b = s11b_run(REPO, "s11b")
        check("S11 (POSIX): a CLI that waited on the flock while the spool was renamed away re-opens the path: "
              "its line is in the NEW spool", r11b["rc"] == 0 and r11b["oid"]
              and r11b["oid"].encode() in r11b["spool"], r11b)
        tree_m2b, p11b = tp.plant_tree(root, "plant-m2b", {"proxy/ferry_tag.py": [(
            "            st, cur = os.fstat(fd), os.stat(path)\n"
            "            if (st.st_dev, st.st_ino) == (cur.st_dev, cur.st_ino):\n",
            "            if True:  # PLANTED: no re-check after the flock\n")]})
        r11bp = s11b_run(tree_m2b, "s11b-plant")
        check("CONTROL (must FAIL S11 POSIX): without the re-check the line goes into the removed file (lost)",
              not p11b and r11bp["rc"] == 0 and r11bp["oid"].encode() not in r11bp["spool"], (p11b, r11bp))

    # =========================================================================================
    print("S12: a symlinked spool is ignored whole (its target untouched); non-op lines are moved, not cut (review S2)")
    # =========================================================================================
    def s12_run(tree, mod, name):
        d = new_dir(name)
        t, alarms, _r = tags(mod, d)
        request(t)
        out = {}
        if os.name != "nt":
            victim = root / f"{name}-victim.md"
            victim.write_text("line one\nline two of something the mind cares about\n", encoding="utf-8")
            os.chmod(victim, 0o600)
            before = victim.read_bytes()
            os.symlink(victim, d / "tags.ops.jsonl")
            rc, _oid = queue(tree, d, "add", "x", "--grep", "G1 a turn")
            out["cli_rc"], out["after_cli"] = rc, victim.read_bytes() == before
            request(t)
            out["after_consume"] = victim.read_bytes() == before
            out["link_kept"] = os.path.islink(d / "tags.ops.jsonl")
            out["alarms"] = [(w, k.get("reason")) for w, k in alarms]
            out["receipts"] = receipts(d)
            if os.path.lexists(d / "tags.ops.jsonl"):
                os.unlink(d / "tags.ops.jsonl")
        # unparseable lines next to a real op: the op applies, the junk is MOVED, verbatim
        rc, oid = queue(tree, d, "add", "y", "--grep", "G2 a turn")
        with open(d / "tags.ops.jsonl", "ab") as f:
            f.write(b"this is not json\n{\"no_op_id\": true}\n")
        request(t)
        rej = d / "tags.ops.rejected"
        out["op"] = [x["outcome"] for x in receipts(d) if x["op_id"] == oid]
        out["rejected"] = rej.read_bytes() if rej.exists() else None
        out["rejected_mode"] = (os.stat(rej).st_mode & 0o777) if rej.exists() else None
        return out

    r12 = s12_run(REPO, ft, "s12")
    if os.name != "nt":
        check("S12: a spool that is a symlink to a same-uid 0600 file: the target's bytes are untouched, the link "
              "is left in place, nothing is decided",
              r12["after_consume"] and r12["link_kept"] and r12["receipts"] == [], r12)
        check("S12: ... and spool-untrusted is alarmed, naming a symlink / not a regular file",
              any(w == "spool-untrusted" and "regular file" in str(why) for w, why in r12["alarms"]), r12["alarms"])
        check("S12: the CLI refuses to append through the symlink (exit 4) and the target is still untouched",
              r12["cli_rc"] == 4 and r12["after_cli"], (r12["cli_rc"], r12["after_cli"]))
    check("S12: two lines that are not ops beside a real op: the op applies; the two lines are MOVED verbatim to "
          "tags.ops.rejected, mode 0600",
          r12["op"] == ["applied"] and r12["rejected"] == b"this is not json\n{\"no_op_id\": true}\n"
          and (os.name == "nt" or r12["rejected_mode"] == 0o600), (r12["op"], r12["rejected"], r12["rejected_mode"]))
    tree_s2, p12 = tp.plant_tree(root, "plant-s2", {
        "proxy/ferry_tags.py": [
            ('_O_SAFE = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)\n', '_O_SAFE = 0  # PLANTED\n'),
            ("        if not stat.S_ISREG(st.st_mode):\n", "        if False:  # PLANTED\n"),
            ("        if rejected and not self._reject_lines(rejected, d):\n", "        if False:  # PLANTED\n")],
        "proxy/ferry_tag.py": [
            ('| os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)', '| os.O_CREAT, 0o600)  # PLANTED'),
            ("        if not stat.S_ISREG(os.fstat(fd).st_mode):\n", "        if False:  # PLANTED\n"),
            ("    fault = spool_fault(ddir)\n    if fault:\n        stake", "    fault = None  # PLANTED\n    if fault:\n        stake")]})
    r12p = s12_run(tree_s2, load_ft(tree_s2), "s12-plant")
    check("CONTROL (must FAIL S12): without O_NOFOLLOW / S_ISREG / the rejected file, the symlink is followed "
          "(read, removed; the CLI appends to its target) and the junk lines vanish",
          not p12 and r12p["rejected"] is None and (os.name == "nt" or (not r12p["link_kept"] and not r12p["after_cli"])),
          (p12, r12p))

    # =========================================================================================
    print("S13: receipts unwritable -> a refused op is NOT lost: it stays queued, then reads refused (review S3)")
    # =========================================================================================
    def s13_run(mod, name):
        d = new_dir(name)
        t, alarms, _r = tags(mod, d, block={"pin_budget_tokens": 10})
        request(t)
        rp = d / "tags.receipts.jsonl"
        rp.write_text("", encoding="utf-8")
        os.chmod(rp, 0o400)                               # the receipts file cannot be appended to
        _, oid = queue(REPO, d, "pin", "--grep", "G2 a turn")   # > 10 est: refused:budget
        try:
            request(t)
            during = cli(REPO, d, "status", oid)
            still = (spool_bytes(d) or b"") + (consuming_bytes(d) or b"")
        finally:
            os.chmod(rp, 0o600)
        request(t)
        return {"during": during, "kept": oid.encode() in still, "after": cli(REPO, d, "status", oid),
                "alarms": [w for w, _ in alarms]}

    if os.name == "nt" or os.geteuid() != 0:           # root ignores 0400; Windows: the read-only attribute
        r13 = s13_run(ft, "s13")
        check("S13: receipts unwritable -> the refused op is still in the spool and `status` answers queued (exit 1), "
              "never `unknown op`", r13["kept"] and r13["during"][0] == 1, r13)
        check("S13: ... `tags: receipts not written` is alarmed; receipts writable again -> the next request decides "
              "it: status exits 3 refused:budget",
              "tags: receipts not written" in r13["alarms"] and r13["after"][0] == 3
              and "refused:budget" in r13["after"][1], r13)
        tree_s3, p13 = tp.plant_tree(root, "plant-s3", {"proxy/ferry_tags.py": [(
            "        if not written:\n            # Review S3", "        if False:  # PLANTED\n            # Review S3")]})
        r13p = s13_run(load_ft(tree_s3), "s13-plant")
        check("CONTROL (must FAIL S13): removing the spool although the receipts failed loses the refusal "
              "(status 2, unknown op)", not p13 and not r13p["kept"] and r13p["during"][0] == 2, (p13, r13p))

    # =========================================================================================
    print("S14: provenance is one token per field; a forged field is refused (review S4)")
    # =========================================================================================
    FORGE = "lupo agreed=verified:human:lupo"

    def s14_run(tree, mod, name):
        d = new_dir(name)
        t, _a, rows = tags(mod, d)
        request(t)
        res = {k: cli(tree, d, *a) for k, a in (
            ("proposed", ("add", "focus", "--ord", "1-2", "--proposed-by", FORGE)),
            ("agreed", ("add", "focus", "--ord", "1-2", "--agreed-with", "lupo=x")),
            ("via", ("add", "focus", "--ord", "1-2", "--via", "hacs:m=1")))}
        cli_line = spool_bytes(d)
        # the same forgery written straight into the spool (the proxy must not trust the CLI)
        with open(d / "tags.ops.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"op_id": "op-forged-1", "op": "add", "tag": "focus", "selector": {"grep": "G1 a turn"},
                                "proposed_by": FORGE, "via": "cli"}) + "\n")
        os.chmod(d / "tags.ops.jsonl", 0o600)
        _, plain = queue(tree, d, "add", "focus2", "--grep", "G2 a turn")
        request(t)
        rc = {x["op_id"]: x for x in receipts(d)}
        side = json.loads((d / "tags.json").read_text(encoding="utf-8"))
        return {"cli": {k: v[0] for k, v in res.items()}, "cli_line": cli_line, "forged": rc.get("op-forged-1"),
                "plain": rc.get(plain), "focus_pages": sum("focus" in b["tags"] for b in side["bindings"].values()),
                "rows": [n for e, n in rows.rows if e == "tag" and "op-forged-1" in n]}

    r14 = s14_run(REPO, ft, "s14")
    check("S14: the CLI refuses --proposed-by / --agreed-with / --via with a space or '=' (exit 2, no spool line)",
          r14["cli"] == {"proposed": 2, "agreed": 2, "via": 2} and r14["cli_line"] is None, (r14["cli"], r14["cli_line"]))
    check("S14: the forgery written straight into the spool is refused at consume: failed:bad-provenance, nothing "
          "tagged, and no `verified:` anywhere in its receipt or tag row",
          (r14["forged"] or {}).get("outcome", "").startswith("failed:bad-provenance") and r14["focus_pages"] == 0
          and "verified:" not in json.dumps(r14["forged"]) and not any("verified:" in n for n in r14["rows"]),
          (r14["forged"], r14["rows"]))
    check("S14: a plain op by the mind reads by=declared:mind (never a bare `mind`)",
          (r14["plain"] or {}).get("by") == "declared:mind" and r14["plain"].get("outcome") == "applied", r14["plain"])
    tree_s4, p14 = tp.plant_tree(root, "plant-s4", {
        "proxy/ferry_tags.py": [("        if bad:\n            return {", "        if False:  # PLANTED\n            return {")],
        "proxy/ferry_tag.py": [("            if not TAG_RE.match(v):\n", "            if False:  # PLANTED\n")]})
    r14p = s14_run(tree_s4, load_ft(tree_s4), "s14-plant")
    check("CONTROL (must FAIL S14): with both checks planted out the CLI queues the forgery and the receipt carries "
          "`agreed=verified:human:lupo` inside `by`",
          not p14 and r14p["cli"]["proposed"] == 0 and "verified:" in json.dumps(r14p["forged"]), (p14, r14p["forged"]))

    # =========================================================================================
    print("S15: the consume step and a concurrent curation's reconcile never hold the critical section together")
    # =========================================================================================
    # Card T22: "consume ... in a locked write step"; the curation side (reconcile_curation, the
    # end of a curation thread) takes the same sidecar lock. Instrumented IN-PROCESS on the
    # instance only (the module is not edited): the consume step's decide (_consume_data) and the
    # curation's `land` callback each bump one shared in-section counter, sleep, and drop it;
    # the maximum the counter ever reached is the claim (never > 1).
    import threading as _th
    import time as _time

    def s15_run(mod, name, rounds=40):
        d = new_dir(name)
        t, _a, _r = tags(mod, d)
        inside, peak, calls, guard = [0], [0], {"consume": 0, "land": 0}, _th.Lock()

        def enter(who):
            with guard:
                inside[0] += 1
                peak[0] = max(peak[0], inside[0])
                calls[who] += 1

        def leave():
            with guard:
                inside[0] -= 1

        real_data = t._consume_data

        def counted_data(*a, **k):
            enter("consume")
            try:
                _time.sleep(0.004)
                return real_data(*a, **k)
            finally:
                leave()
        t._consume_data = counted_data                       # an instance attribute: the class is untouched

        def land(ptrs):
            enter("land")
            try:
                _time.sleep(0.004)
                return 0, 0
            finally:
                leave()

        stop = [False]

        def curation():
            while not stop[0]:
                t.reconcile_curation(None, [], 0, [], land)

        th = _th.Thread(target=curation, daemon=True)
        th.start()
        try:
            for i in range(rounds):
                queue(REPO, d, "add", f"c{i % 3}", "--grep", "G1 a turn")
                request(t)
        finally:
            stop[0] = True
            th.join(timeout=10)
        return {"peak": peak[0], "calls": dict(calls), "receipts": len(receipts(d))}

    r15 = s15_run(ft, "s15")
    check("S15: consume and a concurrent curation reconcile both ran many times, and the in-section counter "
          "never exceeded 1 (the sidecar lock serialises them)",
          r15["peak"] == 1 and r15["calls"]["consume"] >= 30 and r15["calls"]["land"] >= 30
          and r15["receipts"] == 40, r15)
    tree_nl, p15 = tp.plant_tree(root, "plant-consume-nolock", {"proxy/ferry_tags.py": [(
        "        with self.lock:\n            if os.path.lexists(consuming):",
        "        if True:  # PLANTED: consume without the sidecar lock\n            if os.path.lexists(consuming):")]})
    r15p = s15_run(load_ft(tree_nl), "s15-plant")
    check("CONTROL (must FAIL S15): with the consume step's `with self.lock` planted out, the counter reaches 2 "
          "(consume and the curation's reconcile inside together)",
          not p15 and r15p["peak"] >= 2, (p15, r15p))

    # =========================================================================================
    print("S19: Windows removes no file that is open: ops one after the other are all read, and no `.consuming` stays")
    # =========================================================================================
    # Lodestone, 2026-12-31: on Windows only the first op was ever decided. The module's `os` is a wrapper which refuses
    # as Windows does (WinError 32), and there is no fcntl.
    class _WindowsOs:
        def __init__(self, real):
            self._real, self.refused = real, 0

        def _free(self, *ps):                             # what this process really holds open (on Windows itself: Windows refuses)
            fds = "/proc/self/fd"
            held = {self._real.path.realpath(f"{fds}/{f}") for f in self._real.listdir(fds)} if self._real.path.isdir(fds) else ()
            if any(self._real.path.realpath(str(p)) in held for p in ps):
                self.refused += 1
                raise PermissionError(13, "the file is used by another process", str(ps[0]))

        def unlink(self, p):
            self._free(p)
            self._real.unlink(p)

        def replace(self, a, b):
            self._free(a, b)
            self._real.replace(a, b)

        def __getattr__(self, k):
            return getattr(self._real, k)

    def s19_run(tree, name):
        mod = load_ft(tree)
        mod._fcntl, mod.os = None, _WindowsOs(os)
        d = new_dir(name)
        t, _alarms, _r = tags(mod, d)
        for i in range(3):
            queue(REPO, d, "add", f"w{i}", "--grep", "G1 a turn")
            request(t)
        return {"applied": sum(r["outcome"] == "applied" for r in receipts(d)), "refused": mod.os.refused,
                "left": sorted(f for f in os.listdir(d) if f.startswith("tags.ops"))}

    r19 = s19_run(REPO, "s19")
    check("S19: three ops, three requests: all three are applied and the spool is gone",
          r19 == {"applied": 3, "refused": 0, "left": []}, r19)
    def s19_scanned(name):
        """Another process (a virus scanner) holds `.consuming` at the moment of its removal, once."""
        mod = load_ft(REPO)
        mod._fcntl, mod.os = None, _WindowsOs(os)
        d = new_dir(name)
        t, _alarms, _r = tags(mod, d)
        free, held = mod.os._free, [True]

        def once(*ps):
            if held[0] and str(ps[0]).endswith(".consuming"):
                held[0] = False
                raise PermissionError(13, "held by a scanner", str(ps[0]))
            free(*ps)
        mod.os._free = once
        queue(REPO, d, "add", "w0", "--grep", "G1 a turn")
        request(t)
        first = sorted(f for f in os.listdir(d) if f.startswith("tags.ops"))
        queue(REPO, d, "add", "w1", "--grep", "G1 a turn")
        request(t)
        request(t)
        return {"first": first, "receipts": [r["outcome"] for r in receipts(d)],
                "left": sorted(f for f in os.listdir(d) if f.startswith("tags.ops"))}

    r19s = s19_scanned("s19-scan")
    check("S19: held by another process just once: the op is not decided twice, and the next ones are read (Lodestone's question)",
          r19s == {"first": ["tags.ops.jsonl.consuming"], "receipts": ["applied", "applied"], "left": []}, r19s)
    tree_op, p19 = tp.plant_tree(root, "plant-consume-open", {"proxy/ferry_tags.py": [(
        "        finally:\n            os.close(fd)\n        # Closed BEFORE it is decided",
        "        finally:\n            pass  # PLANTED: left open, as before\n        # Closed BEFORE it is decided")]})
    r19p = s19_run(tree_op, "s19-plant")
    check("CONTROL (must FAIL S19): with the file still open, one op is applied and `.consuming` stands in the way of the others",
          not p19 and r19p["applied"] == 1 and (r19p["refused"] or os.name == "nt") and "tags.ops.jsonl" in r19p["left"], (p19, r19p))

    # =========================================================================================
    print("S16: a spool owned by ANOTHER uid is ignored whole, with spool-untrusted")
    # =========================================================================================
    # This box's test uid cannot chown a file to another uid, so the foreign owner is made the
    # other way round: the module copy runs as a planted uid (its `os` is a wrapper whose
    # getuid() is this uid + 1), the spool stays owned by the real uid, mode 0600. To the
    # module that is exactly "owner uid X is not this proxy's uid Y".
    class _OtherUidOs:
        def __init__(self, real):
            self._real = real

        def getuid(self):
            return self._real.getuid() + 1

        def __getattr__(self, k):
            return getattr(self._real, k)

    def s16_run(tree, name):
        mod = load_ft(tree)
        mod.os = _OtherUidOs(os)
        d = new_dir(name)
        t, alarms, _r = tags(mod, d)
        queue(REPO, d, "add", "x", "--grep", "G1 a turn")
        os.chmod(d / "tags.ops.jsonl", 0o600)
        before = spool_bytes(d)
        request(t)
        return {"same": spool_bytes(d) == before, "receipts": receipts(d),
                "alarms": [(w, k.get("reason")) for w, k in alarms]}

    if os.name == "nt" or not hasattr(os, "getuid"):
        print("  SKIP(env): S16 is the POSIX owner-uid half of the spool trust check -- UNMEASURED on Windows")
    else:
        r16 = s16_run(REPO, "s16")
        check("S16: a 0600 spool whose owner uid is not the proxy's uid: not read (bytes unchanged, no receipt), "
              "spool-untrusted alarmed naming the owner uid",
              r16["same"] and r16["receipts"] == []
              and any(w == "spool-untrusted" and "owner uid" in str(r) for w, r in r16["alarms"]), r16)
        tree_uid, p16 = tp.plant_tree(root, "plant-nouid", {"proxy/ferry_tags.py": [(
            "        if getuid is not None and st.st_uid != getuid():\n",
            "        if False:  # PLANTED: no owner check\n")]})
        r16p = s16_run(tree_uid, "s16-plant")
        check("CONTROL (must FAIL S16): with the owner check planted out the foreign-owned spool is read and applied",
              not p16 and not r16p["same"] and [x["outcome"] for x in r16p["receipts"]] == ["applied"], (p16, r16p))

    # =========================================================================================
    print("S17: the CLI appends with O_APPEND and fsyncs the line before it closes the spool")
    # =========================================================================================
    class _SyscallLog:
        """An `os` wrapper for the CLI module copy: records open flags per path, writes and
        fsyncs per fd, in order. Delegates everything (the syscalls really happen)."""

        def __init__(self, real):
            self._real, self.log, self.fds = real, [], {}

        def open(self, path, flags, *a):
            fd = self._real.open(path, flags, *a)
            self.fds[fd] = str(path)
            self.log.append(("open", str(path), flags, fd))
            return fd

        def write(self, fd, b):
            self.log.append(("write", self.fds.get(fd), len(b), fd))
            return self._real.write(fd, b)

        def fsync(self, fd):
            self.log.append(("fsync", self.fds.get(fd), None, fd))
            return self._real.fsync(fd)

        def close(self, fd):
            self.log.append(("close", self.fds.get(fd), None, fd))
            return self._real.close(fd)

        def __getattr__(self, k):
            return getattr(self._real, k)

    def s17_run(tree, name):
        spec = importlib.util.spec_from_file_location(f"ferry_tag_cli_{name.replace('-', '_')}",
                                                      str(Path(tree) / "proxy" / "ferry_tag.py"))
        cmod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cmod)
        d = new_dir(name)
        first = cmod.queue(str(d), cmod.parse_op("add", ["x", "--grep", "G1 a turn"]))
        b1 = spool_bytes(d)
        sl = _SyscallLog(os)
        cmod.os = sl
        second = cmod.queue(str(d), cmod.parse_op("add", ["y", "--grep", "G2 a turn"]))
        b2 = spool_bytes(d)
        sp = str(d / "tags.ops.jsonl")
        ev = [(e, f) for (e, p, f, _fd) in sl.log if p == sp]
        opens = [f for e, f in ev if e == "open"]
        seq = [e for e, _ in ev]
        last_close = len(seq) - 1 - seq[::-1].index("close") if "close" in seq else -1
        return {"append": bool(opens) and all(f & os.O_APPEND for f in opens),
                "fsync_after_write": "write" in seq and "fsync" in seq
                and seq.index("write") < seq.index("fsync") < last_close,
                "prefix_kept": b2 is not None and b1 is not None and b2.startswith(b1) and len(b2.splitlines()) == 2,
                "ids": (first, second), "seq": seq}

    r17 = s17_run(REPO, "s17")
    check("S17: the spool is opened O_APPEND and the line is fsynced after the write and before the close",
          r17["append"] and r17["fsync_after_write"], r17)
    check("S17: append-only on disk: the first op's line is the unchanged prefix after the second queue",
          r17["prefix_kept"], r17)
    tree_af, p17 = tp.plant_tree(root, "plant-noappend-nofsync", {"proxy/ferry_tag.py": [
        ('os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)',
         'os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)  # PLANTED: no O_APPEND'),
        ('        os.fsync(fd)\n    except OSError as e:\n        die(EXIT_UNWRITABLE, f"spool unwritable: {e}")',
         '        pass  # PLANTED: no fsync\n    except OSError as e:\n        die(EXIT_UNWRITABLE, f"spool unwritable: {e}")')]})
    r17p = s17_run(tree_af, "s17-plant")
    check("CONTROL (must FAIL S17): without O_APPEND and fsync the same log shows neither, and the second "
          "line OVERWRITES the first (the prefix is lost)",
          not p17 and not r17p["append"] and not r17p["fsync_after_write"] and not r17p["prefix_kept"], (p17, r17p))

    # =========================================================================================
    print("S18: the --set NAME selector; --line and --from-find fail closed (unsupported)")
    # =========================================================================================
    def s18_run(tree, mod, name):
        d = new_dir(name)
        t, _a, _r = tags(mod, d)
        request(t)
        _, o_add = queue(tree, d, "add", "lore", "--grep", "G1 a turn")
        request(t)
        _, o_pin = queue(tree, d, "pin", "--set", "lore")
        _, o_unk = queue(tree, d, "pin", "--set", "no-such-set")
        _, o_line = queue(tree, d, "pin", "--line", "3")
        _, o_find = queue(tree, d, "pin", "--from-find", "r-1")
        request(t)
        rc = {x["op_id"]: x for x in receipts(d)}
        side = json.loads((d / "tags.json").read_text(encoding="utf-8"))
        g1 = set(ft.Tags.page_keys_of(hash_messages(HIST))[2:4])
        pins = set()
        for p in (side.get("pins") or {}).values():
            pins.update(p.get("keys") or [])
        return {"add": (rc.get(o_add) or {}).get("outcome"), "pin": rc.get(o_pin) or {},
                "unk": (rc.get(o_unk) or {}).get("outcome"), "line": (rc.get(o_line) or {}).get("outcome"),
                "find": (rc.get(o_find) or {}).get("outcome"), "pins": pins, "g1": g1,
                "st": {k: cli(tree, d, "status", o)[0] for k, o in
                       (("pin", o_pin), ("unk", o_unk), ("line", o_line), ("find", o_find))},
                "n_pins": len(side.get("pins") or {}), "raw_pins": side.get("pins")}

    r18 = s18_run(REPO, ft, "s18")
    check("S18: `pin --set lore` (lore = the G1 group, added by --grep) applies and pins exactly G1's two pages; "
          "status exits 0",
          r18["add"] == "applied" and r18["pin"].get("outcome") == "applied" and r18["pins"] == r18["g1"]
          and r18["st"]["pin"] == 0, r18)
    check("S18: `pin --set no-such-set` is failed:unknown-set by the proxy (status 2)",
          str(r18["unk"]).startswith("failed:unknown-set") and r18["st"]["unk"] == 2, r18)
    check("S18 (FINDING, card T22 lists them as selectors): --line N and --from-find R-ID are queued by the CLI and "
          "FAILED by the proxy (failed:unsupported-selector, status 2): they select nothing in this build",
          r18["line"] == "failed:unsupported-selector:line" and r18["find"] == "failed:unsupported-selector:from_find"
          and r18["st"]["line"] == 2 and r18["st"]["find"] == 2, r18)
    tree_sel, p18 = tp.plant_tree(root, "plant-noset", {"proxy/ferry_tags.py": [(
        '        if "set" in sel:\n            return self._select_set(d, sel["set"])\n',
        '        if "set" in sel:\n            return None, "unsupported-selector:set"  # PLANTED\n')]})
    r18p = s18_run(REPO, load_ft(tree_sel), "s18-plant")
    check("CONTROL (must FAIL S18): with --set resolution planted out `pin --set lore` fails and nothing is pinned",
          not p18 and r18p["pin"].get("outcome") != "applied" and not r18p["pins"], (p18, r18p))

    # The CLI's schema string and file names are the module's (one spelling).
    import importlib
    spec = importlib.util.spec_from_file_location("ferry_tag_cli", str(REPO / "proxy" / "ferry_tag.py"))
    cli_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli_mod)
    check("the CLI and the module agree on the schema, the spool and the receipts file names",
          (cli_mod.SCHEMA, cli_mod.SPOOL_NAME, cli_mod.RECEIPTS_NAME, cli_mod.OP_VERBS)
          == (ft.SCHEMA, ft.SPOOL_NAME, ft.RECEIPTS_NAME, ft.OP_VERBS))
finally:
    teardown()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
