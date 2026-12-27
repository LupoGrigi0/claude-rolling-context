#!/usr/bin/env python3
"""Ferry tags, stage 1 DISCARD: the one exception to LOSSLESS is legible (card T34, design §6.2).

Claims, each with a planted control:
  the record   on five nonce'd rings the FIRST instance to leave the wire is archived
               verbatim as an ordinary record and becomes the kind's `example` pointer;
               the later instances' bytes are NOT archived (discard_keep_bytes false by
               default); the kind record carries why / count (= fires incl. the resident)
               / fired[] / copies / bytes_discarded / resident_key / tail_version; the
               sidecar never carries the ring text; the archive's .batches ledger covers
               the example and tools/reconcile-archive.py is clean (exit 0)
               control: discard_keep_bytes: true writes the second nonce too
  the tag row  one `tag` row per instance that leaves the wire, op=discard, saying WHAT
               (kind, page key, chars) and WHY (the rule's why) with applied_ts and
               withheld_est like any applied change (U2), provenance rule:<kind>, plus
               a receipt per drop in the sidecar; a later request that drops more writes
               more rows and NOTHING to the archive or its ledger
               control: an optional-tail plant removes an unrecognised-tail ring WITHOUT
                        the kept row (silent discard: the brief's T34 control)
  the why      a `discard` kind that cannot say why is refused by ferry_config (a
               built-in with an empty why; a non-builtin discard rule with none); a
               block's why overrides the built-in's code default and reaches the row
               control: the planted no-validation ferry_config (T31's) is not repeated
                        here; the in-process refusal is asserted with the field named
  T34b (the claim, since stage 3)
               the RESIDENT instance of a discard kind swept by CURATION is discarded,
               never archived as a second record; nor are the removed instances or the
               example re-archived: curation skips every page whose key is a discard
               kind's (stage 3's page-key dedupe, design §3.9/§6.2), writing one `tag`
               discard row (swept=curation) for the resident and NO slug. On a real proxy
               (a low trigger, a stub upstream reporting input_tokens above it, one main
               request whose rings leave the wire, curation in the proxy's background
               thread) the archive is grepped for the nonces: c5 (resident) -> 0 records,
               c1 (the example) -> exactly 2 (the example itself), c2..c4 -> 0;
               tools/reconcile-archive.py exit 0; the kind record counts the resident's
               bytes as discarded and names no resident.
               control: the stage-1 behaviour, planted in a COPY of the tree (curation
                        handed no discard pages), re-archives them all: c5 -> 2, c1 -> 4
                        -> the claim FAILS (what this section asserted as the gap until
                        stage 3).

In-process against proxy/ferry_tags.py (texts from the fixtures, tests/_tags_fixtures.py);
tools/reconcile-archive.py run as a subprocess on the private data root; the T34b section
runs proxy/server.py as a subprocess against a stub upstream on a free port. mkdtemp root,
removed at exit unless a check failed. Hark, 2026-12-13.
"""
import csv
import hashlib
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
sys.path.insert(0, str(REPO / "hooks"))
import _tags_fixtures as fx  # noqa: E402
from _tags_fixtures import (ft, TAIL_VERSION, ring_group, ring_text, ring_body, slab, event, user, assistant, payload,  # noqa: E402
                            turn, key_of, idx, on_wire, identity_ok)
import ferry_config as fc  # noqa: E402
from _isolate import home_env  # noqa: E402
from _tags_proxy import plant_tree as fx_plant  # noqa: E402
import _tags_proxy as px  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:400]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-tags-discard-"))
PROCS = []      # every proxy the T34b section started; stopped on every exit path


def teardown():
    for p in PROCS:
        if p.poll() is None:
            p.terminate()
    for p in PROCS:
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


def make(name, cls=ft.Tags, block=None, **kw):
    return fx.make(root, name, cls, block, **kw)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def archive_lines(data):
    files = sorted((Path(data) / "archive").glob("archive_*.jsonl")) if (Path(data) / "archive").is_dir() else []
    return [ln for f in files for ln in f.read_text(encoding="utf-8").splitlines()]


def nonce_hits(data, nonce):
    """Archive records whose content carries the ring with this nonce (body ids or the reply)."""
    return sum(1 for ln in archive_lines(data) if f"(ids: {nonce})" in ln or f"Noted ({nonce})" in ln)


def reconcile(data_root):
    r = subprocess.run([sys.executable, str(REPO / "tools" / "reconcile-archive.py"), "--data", str(data_root)],
                       capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def fields(note):
    return dict(kv.split("=", 1) for kv in note.split("; ") if "=" in kv)


try:
    # =========================================================================================
    print("the record: one verbatim example, later bytes dropped, the kind record, reconcile clean")
    # =========================================================================================
    mind = root / "d1" / "mindA"                       # reconcile-archive reads <data>/<mind>/archive
    t, data, rows, alarms = make("d1/mindA")
    groups = [ring_group(f"n{i}") for i in range(1, 6)]
    raw = slab(3)
    for g in groups:
        raw += g
    raw += event("go")
    d, wire = turn(t, raw)
    k = t.state["kinds"]["doorbell-ring"]
    check("five rings: 4 leave the wire (n1..n4), n5 is the resident; wire = raw - 8; identity holds",
          wire is not None and len(wire) == len(raw) - 8 and len(d.removed) == 4 and on_wire(wire, groups[4][0])
          and all(not on_wire(wire, g[0]) for g in groups[:4]) and identity_ok(wire, raw),
          (wire and len(wire), len(d.removed)))
    day = time.strftime("%Y%m%d", time.gmtime())
    check("the kind's `example` pointer names today's archive file and lines 1-2 (the first instance, both records)",
          k.get("example") == f"archive_{day}.jsonl#L1-L2", k.get("example"))
    check("the archive holds the FIRST ring's nonce once per record (user + reply = 2 lines) and nothing else: "
          "n2, n3, n4 (dropped) and n5 (resident) -> 0 lines each; 2 lines in all",
          nonce_hits(data, "n1") == 2 and all(nonce_hits(data, n) == 0 for n in ("n2", "n3", "n4", "n5"))
          and len(archive_lines(data)) == 2, {n: nonce_hits(data, n) for n in ("n1", "n2", "n3", "n4", "n5")})
    ex_recs = [json.loads(ln) for ln in archive_lines(data)]
    check("the example records are ORDINARY archive records {role, content, archived_ts}, content verbatim "
          "(the ring text byte-for-byte, the reply), no slug, no gist",
          [r["role"] for r in ex_recs] == ["user", "assistant"]
          and ex_recs[0]["content"] == groups[0][0]["content"] and ex_recs[1]["content"] == groups[0][1]["content"]
          and all(set(r) == {"role", "content", "archived_ts"} for r in ex_recs), ex_recs and list(ex_recs[0]))
    dropped_chars = sum(ft.page_chars(p) for g in groups[1:4] for p in g)
    check("kind record: why (the code default), count 5 (fires incl. the resident), fired[] x5, copies 5, "
          f"bytes_discarded == chars of n2+n3+n4 ({dropped_chars}), resident_key == n5's page key, tail_version",
          k["why"] == ft.DEFAULT_WHY["doorbell-ring"] and k["count"] == 5 and len(k["fired"]) == 5 and k["copies"] == 5
          and k["bytes_discarded"] == dropped_chars and k["resident_key"] == key_of(raw, idx(raw, groups[4][0]))
          and k["tail_version"] == TAIL_VERSION and sorted(k["left"]) == sorted(key_of(raw, idx(raw, g[0])) for g in groups[:4]),
          {x: k.get(x) for x in ("why", "count", "copies", "bytes_discarded", "resident_key", "tail_version")})
    side = (data / "tags.json").read_bytes()
    check("the sidecar never carries the ring text: no '(ids: n', no 'Noted (', no '[doorbell]' in tags.json",
          b"(ids: n" not in side and b"Noted (" not in side and b"[doorbell]" not in side)
    led = data / "archive" / f"archive_{day}.jsonl.batches"
    check("the archive's .batches ledger has exactly ONE entry, covering L1-L2, sha256 over the two records, by tags-example",
          led.exists() and len(led.read_text().splitlines()) == 1
          and (lambda b: b["first"] == 1 and b["last"] == 2 and b["by"] == "tags-example:doorbell-ring"
               and b["sha256"] == ft.Tags.batch_digest([{"role": r["role"], "content": r["content"]} for r in ex_recs]))(
              json.loads(led.read_text().splitlines()[0])), led.exists() and led.read_text()[:200])
    code, out = reconcile(root / "d1")
    check("tools/reconcile-archive.py --data <root>: exit 0, RECONCILED, 0 gaps (a discard is not a pointer: no hole)",
          code == 0 and "RECONCILED" in out and "GAPS:     0" in out, (code, out[-400:]))

    # CONTROL: discard_keep_bytes: true -- the "later bytes not archived" assertion must FAIL
    tk, dk, _, _ = make("d1-keep/mindK", block=fx.block_for(root, discard_keep_bytes=True))
    turn(tk, raw)
    check("CONTROL (must fail the claim): with discard_keep_bytes: true the second nonce (n2) IS archived "
          "(and n3, n4; n5 the resident still not)",
          nonce_hits(dk, "n1") == 2 and nonce_hits(dk, "n2") == 2 and nonce_hits(dk, "n4") == 2 and nonce_hits(dk, "n5") == 0
          and len(archive_lines(dk)) == 8, {n: nonce_hits(dk, n) for n in ("n1", "n2", "n3", "n4", "n5")})
    code_k, out_k = reconcile(root / "d1-keep")
    check("with keep_bytes every archived instance is ledgered too: reconcile exit 0", code_k == 0, out_k[-300:])

    # =========================================================================================
    print("the tag row: WHAT and WHY per drop; receipts; a later request archives nothing more")
    # =========================================================================================
    drows = rows.tags("discard")
    check("4 `tag` rows op=discard == 4 removed instances", len(drows) == 4 and len(d.removed) == 4, len(drows))
    parsed = [fields(r["note"]) for r in drows]
    check("every row: op=discard, owner, applied_ts (the request's), withheld_est (chars // 4), provenance rule:doorbell-ring",
          all(f.get("op") == "discard" and f.get("owner") == d.owner and f.get("applied_ts") == d.ts
              and f.get("provenance") == "rule:doorbell-ring" and f.get("withheld_est", "").isdigit() for f in parsed),
          parsed[:1])
    outcomes = [f["outcome"] for f in parsed]
    check("every outcome says WHAT: 'applied kind=doorbell-ring key=<page key> chars=<n>' -- the four keys are n1..n4's, "
          "the chars each group's",
          all(re.match(r"applied kind=doorbell-ring key=[0-9a-f]{16}\.\d+ chars=\d+ ", o) for o in outcomes)
          and sorted(re.search(r"key=(\S+)", o).group(1) for o in outcomes)
          == sorted(key_of(raw, idx(raw, g[0])) for g in groups[:4])
          and all(int(re.search(r"chars=(\d+)", o).group(1)) == sum(ft.page_chars(p) for p in g)
                  for o, g in zip(outcomes, groups[:4])), outcomes[:2])
    check("every outcome says WHY (the rule's why, verbatim) and points at the example",
          all(f"why={ft.DEFAULT_WHY['doorbell-ring']}" in o and f"example={k['example']}" in o for o in outcomes), outcomes[:1])
    check("withheld_est == chars // 4 on each row",
          all(int(f["withheld_est"]) == int(re.search(r"chars=(\d+)", f["outcome"]).group(1)) // 4 for f in parsed))
    rc = [r for r in t.state["receipts"] if r.get("op") == "discard"]
    check("4 discard receipts in the sidecar, each with kind, key, chars, why, outcome applied, applied_ts, an id",
          len(rc) == 4 and all(r["kind"] == "doorbell-ring" and r["why"] == ft.DEFAULT_WHY["doorbell-ring"]
                               and r["outcome"] == "applied" and r["applied_ts"] == d.ts and r["id"].startswith("r-")
                               and r["chars"] > 0 for r in rc), rc[:1])
    # a later request: two more rings arrive; n5 and n6 now leave, n7 is resident; the archive is untouched
    arch_sha, led_sha = sha(data / "archive" / f"archive_{day}.jsonl"), sha(led)
    raw2 = raw + [assistant("k")] + ring_group("n6") + ring_group("n7") + event("more")
    d2, wire2 = turn(t, raw2)
    check("the later request: n1..n6 off the wire (n5 and n6 newly: 2 more discard rows, 6 in all), n7 resident; count 7",
          len(d2.removed) == 6 and len(rows.tags("discard")) == 6 and t.state["kinds"]["doorbell-ring"]["count"] == 7
          and on_wire(wire2, raw2[-3]) and not on_wire(wire2, raw2[-5]) and len(wire2) == len(raw2) - 12,
          (len(d2.removed), len(rows.tags("discard")), t.state["kinds"]["doorbell-ring"].get("count")))
    check("the archive file and its .batches ledger are byte-identical after the discards (nothing archived, no ledger line); "
          "bytes_discarded grew; reconcile still exit 0",
          sha(data / "archive" / f"archive_{day}.jsonl") == arch_sha and sha(led) == led_sha
          and t.state["kinds"]["doorbell-ring"]["bytes_discarded"] > dropped_chars and reconcile(root / "d1")[0] == 0
          and all(nonce_hits(data, n) == 0 for n in ("n5", "n6", "n7")))
    check("the two new rows carry the new request's applied_ts and the same why",
          all(fields(r["note"]).get("applied_ts") == d2.ts and ft.DEFAULT_WHY["doorbell-ring"] in r["note"]
              for r in rows.tags("discard")[4:]))
    # an unrecognised-tail ring in the same owner: never discarded, no discard row, a kept row says why
    odd = "\nThis came from another Claude session (new harness wording)."
    raw3 = raw2 + [assistant("k2")] + ring_group("u1", tail=odd) + event("next")
    d3, wire3 = turn(t, raw3)
    check("an unrecognised-tail ring: not matched, on the wire, counted (kept row 'not recognised, FULL'), "
          "still 6 discard rows",
          not any(m["start"] == idx(raw3, raw3[-3]) for m in d3.matches) and on_wire(wire3 or raw3, raw3[-3])
          and any(ft.UNRECOGNISED_TAIL in r["note"] and "not recognised, FULL" in r["note"] for r in rows.tags("kept"))
          and len(rows.tags("discard")) == 6, [r["note"][:100] for r in rows.tags("kept")])

    # CONTROL: an optional-tail plant removes the unrecognised-tail ring silently -- must FAIL
    tc, dc, rows_c, _ = make("d2-silent/mindC")

    def planted_match_once(self, text):
        m = self.prefix_re.match(text)
        return (len(text), "ok") if m else (0, None)             # PLANTED: any tail

    rr = tc.rules["doorbell-ring"]
    rr._match_once = types.MethodType(planted_match_once, rr)
    rawc = slab(2) + ring_group("s1", tail=odd) + ring_group("s2", tail=odd) + event("go")
    dcn, wc = turn(tc, rawc)
    check("CONTROL (must fail the claim): the unrecognised-tail ring is removed with a discard row and NO kept row "
          "(a silent discard)",
          wc is not None and len(wc) == len(rawc) - 2 and len(rows_c.tags("discard")) == 1 and not rows_c.tags("kept")
          and ft.UNRECOGNISED_TAIL not in tc.state["kinds"], (wc and len(wc), len(rows_c.tags("discard"))))

    # =========================================================================================
    print("the why: a kind that cannot say why cannot discard; a block's why reaches the row")
    # =========================================================================================
    e1 = fc.tags_error(json.dumps({"enabled": True, "rules": [{"name": "doorbell-ring", "kind": "builtin", "why": ""}]}),
                       800000, 600000)
    e2 = fc.tags_error(json.dumps({"enabled": True, "rules": [{"name": "junk", "match": {"text_prefix": ["[junk]"]},
                                                              "policy": "discard", "found_markers": ["mail"],
                                                              "reply_max_chars": 200}]}), 800000, 600000)
    check("ferry_config refuses a built-in with an empty why (tags.rules[doorbell-ring].why) and a discard rule with "
          "no why (tags.rules[junk].why)",
          e1 and e1[0] == "tags.rules[doorbell-ring].why" and e2 and e2[0] == "tags.rules[junk].why", (e1, e2))
    e3 = fc.tags_error(json.dumps({"enabled": True, "rules": [{"name": "junk", "match": {"text_prefix": ["[junk]"]},
                                                              "policy": "discard", "found_markers": ["mail"],
                                                              "reply_max_chars": 200,
                                                              "why": "a junk banner, repeated by design"}]}),
                       800000, 600000)
    check("the same discard rule once it says why passes every field check: its only refusal is that this Ferry "
          "does not act on a non-builtin discard rule (tags.rules[junk].match.text_prefix, not implemented)",
          e3 is not None and e3[0] == "tags.rules[junk].match.text_prefix"
          and e3[1].startswith("not implemented in this Ferry: "), e3)
    MYWHY = "Hark's own words: the doorbell repeats itself and the archive needs one copy"
    tw, dw, rows_w, _ = make("d3-why/mindW", block=fx.block_for(root, rules=[{"name": "doorbell-ring", "kind": "builtin", "why": MYWHY},
                                                                              {"name": "keepalive-check", "prompt": fx.KEEPALIVE["prompt"]}]))
    turn(tw, raw)
    check("a block's why overrides the code default: the kind record, every discard row and every receipt carry it verbatim",
          tw.state["kinds"]["doorbell-ring"]["why"] == MYWHY
          and len(rows_w.tags("discard")) == 4 and all(f"why={MYWHY}" in r["note"] for r in rows_w.tags("discard"))
          and all(r["why"] == MYWHY for r in tw.state["receipts"] if r.get("op") == "discard"),
          (tw.state["kinds"]["doorbell-ring"].get("why"), rows_w.tags("discard")[:1]))
    check("the built-in default why is a sentence that says what the junk is (never empty) for all four kinds",
          all(isinstance(ft.DEFAULT_WHY.get(k), str) and len(ft.DEFAULT_WHY[k]) > 20 for k in ft.BUILTIN_KINDS))

    # =========================================================================================
    print("G2: a ring kind's fire records WHO the ring named (channel + senders, as stated); old sidecars load")
    # =========================================================================================
    def g2_run(name):
        """Two removed rings (hacs from lupo; telegram from cairn-2001, lupo), a resident hacs
        ring from hark, two keepalive groups (a non-ring kind). -> (tags, decision, rows)."""
        tg, _, rows_g, _ = make(name)
        rawg = (slab(3) + ring_group("g1", channel="hacs", sender="lupo")
                + ring_group("g2", channel="telegram", sender="cairn-2001, lupo")
                + fx.keepalive_group() + fx.keepalive_group() + ring_group("g3") + event("go"))
        dg, _ = turn(tg, rawg)
        return tg, dg, rows_g

    def g2_claims(tg, dg, rows_g):
        fired = tg.state["kinds"].get("doorbell-ring", {}).get("fired", [])
        outs = [fields(r["note"])["outcome"] for r in rows_g.tags("discard")
                if "kind=doorbell-ring" in r["note"]]
        froms = sorted((re.search(r" from=(.*?) why=", o) or re.match(r"()", "")).group(1) for o in outs)
        return {
            "fires": fired == [{"ts": dg.ts, "channel": "hacs", "from": ["lupo"]},
                               {"ts": dg.ts, "channel": "telegram", "from": ["cairn-2001", "lupo"]},
                               {"ts": dg.ts, "channel": "hacs", "from": [fx.CAPTURED_SENDER]}],
            "rows": len(outs) == 2 and froms == ["cairn-2001, lupo", "lupo"]
                    and any("channel=hacs from=lupo why=" in o for o in outs)
                    and any("channel=telegram from=cairn-2001, lupo why=" in o for o in outs),
            "fired": fired, "outs": outs}

    tg, dg, rows_g = g2_run("g2/mindG")
    cg = g2_claims(tg, dg, rows_g)
    check("the kind record's fire entries carry channel and from exactly as the rings state them: "
          "{ts, channel: hacs, from: [lupo]}, {ts, telegram, [cairn-2001, lupo]}, the resident {ts, hacs, [hark]}",
          cg["fires"], cg["fired"])
    check("each discard tag row carries channel= and from=<senders> (verbatim, ', '-joined): from=lupo, "
          "from=cairn-2001, lupo", cg["rows"], cg["outs"])
    kk = tg.state["kinds"].get("keepalive-check", {})
    check("a non-ring kind (keepalive-check) is unchanged: fired[] holds plain timestamps, its row has no from=",
          kk.get("count") == 2 and kk.get("fired") == [dg.ts, dg.ts]
          and all("from=" not in r["note"] for r in rows_g.tags("discard") if "kind=keepalive-check" in r["note"]),
          (kk.get("fired"), [r["note"][:120] for r in rows_g.tags("discard")]))
    check("the sidecar on disk carries the senders (tags.json round-trips the dict entries)",
          json.loads((Path(tg.data_dir) / "tags.json").read_text())["kinds"]["doorbell-ring"]["fired"] == cg["fired"])

    # an OLD sidecar (fired[] of plain timestamps, one null) loads, and a new fire appends in the new shape
    old_dir = root / "g2-old" / "mindO"
    old_dir.mkdir(parents=True)
    st = ft.Tags.fresh_state("x")
    old_fired = ["2026-12-01T00:00:00Z", None, "2026-12-02T00:00:00Z"]
    rec = {"example": None, "why": ft.DEFAULT_WHY["doorbell-ring"], "count": 3, "copies": 3, "bytes_discarded": 0,
           "fired": list(old_fired), "resident_key": None, "tail_version": TAIL_VERSION, "left": [], "counted": [],
           "kept": [], "kept_keys": []}
    st["kinds"]["doorbell-ring"] = rec
    (old_dir / "tags.json").write_text(json.dumps(st), encoding="utf-8")
    to, _, _, alarms_o = make("g2-old/mindO")
    check("an old-format sidecar loads: tags not off, no sidecar alarm, fired[] still the plain timestamps",
          to.off is None and not alarms_o.raised
          and to.state["kinds"]["doorbell-ring"]["fired"] == old_fired, (to.off, to.state["kinds"].get("doorbell-ring")))
    do, _ = turn(to, slab(3) + ring_group("o1", channel="telegram", sender="lupo") + ring_group("o2") + event("go"))
    fo = to.state["kinds"]["doorbell-ring"]["fired"]
    check("a new fire on the old record appends in the NEW shape after the old entries; count 3 -> 5; "
          "fire_ts/fire_entry read both shapes",
          fo[:3] == old_fired and fo[3] == {"ts": do.ts, "channel": "telegram", "from": ["lupo"]}
          and fo[4] == {"ts": do.ts, "channel": "hacs", "from": [fx.CAPTURED_SENDER]}
          and to.state["kinds"]["doorbell-ring"]["count"] == 5
          and [ft.fire_ts(e) for e in fo] == old_fired + [do.ts, do.ts]
          and ft.fire_entry(fo[0]) == {"ts": old_fired[0], "channel": None, "from": None}, fo)
    to2, _, _, _ = make("g2-old/mindO")
    check("the mixed list (old plain + new dict entries) persists and reloads as-is",
          to2.off is None and to2.state["kinds"]["doorbell-ring"]["fired"] == fo, to2.off)

    # CONTROL: the old record writer (no ring kinds: plain timestamp, no sender in the row) must FAIL
    saved = ft.RING_KINDS
    ft.RING_KINDS = ()                                          # PLANTED: the pre-G2 writer
    try:
        tp, dp, rows_p = g2_run("g2-planted/mindP")
        cp = g2_claims(tp, dp, rows_p)
    finally:
        ft.RING_KINDS = saved
    check("CONTROL (must fail the claim): the old writer records plain timestamps and rows without from= -- "
          "the fire-entry claim and the from= claim both fail on it",
          not cp["fires"] and not cp["rows"] and cp["fired"] == [dp.ts] * 3
          and all(" from=" not in o for o in cp["outs"]), cp)

    # =========================================================================================
    print("T34b the resident ring swept by curation is discarded, never archived twice")
    # =========================================================================================
    # A stub upstream that reports input_tokens ABOVE the trigger for the full history
    # (>= 100 messages) and 1k for anything shorter, as SSE. The proxy curates in a
    # background thread after the response; the archive is read once its row lands.
    TRIGGER, TARGET, OVER = 100000, 60000, 150000
    STUB_GOT = []            # (n_messages) per POST, as the stub received them

    class Stub(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            msgs = json.loads(self.rfile.read(n)).get("messages", [])
            STUB_GOT.append(len(msgs))
            toks = OVER if len(msgs) >= 100 else 1000
            ev = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "m",
                   "content": [], "usage": {"input_tokens": toks, "output_tokens": 1}}},
                  {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
                  {"type": "message_stop"}]
            body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    stub = HTTPServer(("127.0.0.1", 0), Stub)
    UP = stub.server_port
    threading.Thread(target=stub.serve_forever, daemon=True).start()

    def free_port():
        sk = socket.socket()
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
        sk.close()
        return port

    def start_proxy(name, tags_block, tree=REPO):
        pdata = root / name / "ferry-data"
        pdata.mkdir(parents=True, exist_ok=True)
        phome = root / name / "home"
        (phome / ".claude").mkdir(parents=True, exist_ok=True)
        port = free_port()
        (phome / "preferences.json").write_text(json.dumps(
            {"instanceId": name, "ferry": {"port": port, "trigger": TRIGGER, "target": TARGET}}))
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("ROLLING_CONTEXT_", "FERRY_", "ANTHROPIC_")) and k != "CLAUDE_CONFIG_DIR"}
        env.update(home_env(phome), CLAUDE_CONFIG_DIR=str(phome / ".claude"), FERRY_DATA=str(pdata),
                   ROLLING_CONTEXT_CURATION="ferry", ROLLING_CONTEXT_PORT=str(port),
                   ROLLING_CONTEXT_UPSTREAM=f"http://127.0.0.1:{UP}", ROLLING_CONTEXT_TRIGGER=str(TRIGGER),
                   ROLLING_CONTEXT_TARGET=str(TARGET), ROLLING_CONTEXT_LOG=str(root / name / "debug.log"),
                   ROLLING_CONTEXT_HOME=str(root / name / "rch"), FERRY_TAGS_JSON=json.dumps(tags_block))
        logf = open(root / name / "proxy.log", "a")
        proc = subprocess.Popen([sys.executable, "server.py"], cwd=str(Path(tree) / "proxy"), env=env,
                                stdout=logf, stderr=subprocess.STDOUT)
        PROCS.append(proc)
        for _ in range(80):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1)
                return proc, port, pdata
            except Exception:
                if proc.poll() is not None:
                    break
                time.sleep(0.25)
        print(f"COULD-NOT-LOOK: proxy {name} never answered /health")
        teardown()
        sys.exit(3)

    def send(port, pl, session="sess-t34b"):
        req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/messages?beta=true", data=json.dumps(pl).encode(),
                                     headers={"Content-Type": "application/json", "x-api-key": "t",
                                              "X-Claude-Code-Session-Id": session}, method="POST")
        return urllib.request.urlopen(req, timeout=60).read()

    def rows_of(pdata):
        pth = pdata / "metrics.csv"
        return list(csv.DictReader(open(pth, encoding="utf-8"))) if pth.exists() else []

    def wait_until(pred, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            if pred():
                return True
            time.sleep(0.1)
        return pred()

    # Five nonce'd rings near the FRONT of a long slab: curation keeps the newest
    # ~(target/trigger) of the chars, so the first third -- the rings -- is what it sweeps.
    groups_b = [ring_group(f"c{i}") for i in range(1, 6)]
    hist = slab(3)
    for g in groups_b:
        hist += g
    hist += slab(200, "late", 100) + event("go")
    RAW_N = len(hist)

    def h2_discards(pdata):
        return [r for r in rows_of(pdata) if r["event"] == "tag" and "op=discard" in r["note"]
                and "swept=curation" not in r["note"]]

    def t34b_run(name, tree=REPO):
        STUB_GOT.clear()
        blk = fx.block_for(root / name)
        proc, port, pdata = start_proxy(name, blk, tree)
        hb = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=10).read())
        send(port, payload(hist))
        h2 = wait_until(lambda: (pdata / "tags.json").exists()
                        and "doorbell-ring" in json.loads((pdata / "tags.json").read_text(encoding="utf-8")).get("kinds", {})
                        and len(h2_discards(pdata)) == 4)
        curated = wait_until(lambda: any(r["event"] == "archive_write" for r in rows_of(pdata)), timeout=60)
        # after_curation runs in the curation thread right after compress(): give its row a moment
        wait_until(lambda: any("swept=curation" in r["note"] for r in rows_of(pdata) if r["event"] == "tag"), timeout=10)
        out = {"health": hb, "got": STUB_GOT[-1:], "h2": h2, "curated": curated,
               "plan": any(r["event"] == "plan" for r in rows_of(pdata)),
               "hits": {n: nonce_hits(pdata, n) for n in ("c1", "c2", "c3", "c4", "c5")},
               "swept": [r["note"] for r in rows_of(pdata) if r["event"] == "tag" and "swept=curation" in r["note"]],
               "kind": json.loads((pdata / "tags.json").read_text(encoding="utf-8"))["kinds"].get("doorbell-ring", {}),
               "aw": [r["note"] for r in rows_of(pdata) if r["event"] == "archive_write"],
               "reconcile": reconcile(root / name), "data": pdata}
        proc.terminate()
        proc.wait(timeout=10)
        return out

    def t34b_claim(o):
        k = o["kind"]
        c5_key = key_of(hist, idx(hist, groups_b[4][0]))
        return (o["curated"] and o["hits"]["c5"] == 0 and o["hits"]["c1"] == 2
                and all(o["hits"][n] == 0 for n in ("c2", "c3", "c4"))
                and len(o["swept"]) == 1 and f"key={c5_key}" in o["swept"][0]
                and k.get("count") == 5 and k.get("resident_key") is None
                and k.get("bytes_discarded") == sum(ft.page_chars(pg) for g in groups_b[1:] for pg in g)
                and str(k.get("example", "")).endswith("#L1-L2") and o["reconcile"][0] == 0)

    ob = t34b_run("t34b")
    check(f"T34b setup: a real proxy, tags on, trigger {TRIGGER:,} / target {TARGET:,}; the stub reports {OVER:,} "
          f"input_tokens for the full history",
          ob["health"].get("tags", {}).get("state") == "on", ob["health"].get("tags"))
    check(f"T34b setup: the turn's body reached the stub with c1..c4 removed and c5 resident ({RAW_N} -> {RAW_N - 8} "
          "messages); 4 discard rows at H2; the kind's example is c1 at L1-L2",
          ob["got"] == [RAW_N - 8] and ob["h2"] and str(ob["kind"].get("example", "")).endswith("#L1-L2"),
          (ob["got"], ob["kind"]))
    check("T34b setup: the same request tripped curation (an `archive_write` row and a `plan` row landed)",
          ob["curated"] and ob["plan"], ob["aw"])
    check("T34b: after curation the RESIDENT c5 is in the archive 0 times (discarded, not archived as a second copy); "
          "the example c1 stays at exactly 2 lines (itself); the removed c2..c4 are not re-archived (0 each)",
          ob["curated"] and ob["hits"]["c5"] == 0 and ob["hits"]["c1"] == 2
          and all(ob["hits"][n] == 0 for n in ("c2", "c3", "c4")), (ob["hits"], ob["aw"]))
    c5_key = key_of(hist, idx(hist, groups_b[4][0]))
    check("T34b: ONE `tag` discard row for the sweep (swept=curation), naming the resident's page key and the why",
          len(ob["swept"]) == 1 and f"key={c5_key}" in ob["swept"][0] and "why=" in ob["swept"][0], ob["swept"])
    check("T34b: the kind record after the sweep: count 5, bytes_discarded = c2..c5's bytes, no resident instance, "
          "example still L1-L2", t34b_claim(ob) or (ob["kind"].get("count") == 5 and ob["kind"].get("resident_key") is None
                                                     and ob["kind"].get("bytes_discarded") == sum(
                                                         ft.page_chars(pg) for g in groups_b[1:] for pg in g)),
          ob["kind"])
    check("T34b: tools/reconcile-archive.py is clean (exit 0): every archive line a batch covers, no gap",
          ob["reconcile"][0] == 0, ob["reconcile"])
    check("T34b: the whole claim holds together", t34b_claim(ob), (ob["hits"], ob["swept"], ob["kind"]))
    # CONTROL: the stage-1 behaviour (curation knows no discard kind), planted in a copy.
    tree_gap, prob = fx_plant(root, "plant-t34b-gap", {"proxy/ferry_tags.py": [(
        '                    pmap[id(raw[i])] = ("discard", m["kind"], m["key"], m["chars"])',
        '                    pass  # PLANTED: curation is handed no discard page (stage 1)')]})
    og = t34b_run("t34b-gap", tree_gap)
    check("CONTROL (must FAIL T34b): with curation handed no discard page the sweep archives the resident c5 "
          "(2 lines), re-archives the example c1 (4) and c2..c4 (2 each) -- the claim fails",
          not prob and og["curated"] and not t34b_claim(og) and og["hits"]["c5"] == 2 and og["hits"]["c1"] == 4
          and all(og["hits"][n] == 2 for n in ("c2", "c3", "c4")), (prob, og["hits"]))

    # =========================================================================================
    print("T34a resident_key: the kind record names the instance LEFT on the wire (a control in a copy of the tree)")
    # =========================================================================================
    # The record section above asserts resident_key == n5's page key inside one compound check.
    # Its own control: a COPY of proxy/ferry_tags.py (tests/_tags_proxy.plant_tree) where the
    # record names the last REMOVED instance instead of the resident, loaded in-process under
    # another module name; the module under test is not edited.
    import importlib.util as _ilu
    rk_tree, rk_prob = fx_plant(root, "plant-resident-key", {"proxy/ferry_tags.py": [(
        'k["resident_key"] = resident[m["kind"]]["key"]',
        'k["resident_key"] = m["key"]  # PLANTED: names the removed instance, not the resident')]})
    rk_spec = _ilu.spec_from_file_location("ferry_tags_planted_rk", rk_tree / "proxy" / "ferry_tags.py")
    ft_rk = _ilu.module_from_spec(rk_spec)
    rk_spec.loader.exec_module(ft_rk)
    t_rk, d_rk, _, _ = make("rk-real/mind")
    turn(t_rk, raw)
    n5_key = key_of(raw, idx(raw, groups[4][0]))
    check("resident_key == the page key of n5, the instance LEFT on the wire (not any removed n1..n4)",
          t_rk.state["kinds"]["doorbell-ring"]["resident_key"] == n5_key
          and n5_key not in t_rk.state["kinds"]["doorbell-ring"]["left"],
          t_rk.state["kinds"]["doorbell-ring"].get("resident_key"))
    t_rkp = ft_rk.Tags(fx.block_for(root), str(root / "rk-plant"), metrics=fx.Rows(), tag_row=fx.mx.tag_row,
                       raise_alarm=fx.Alarms(), flush_seconds=0)
    _, w_rkp = turn(t_rkp, raw)
    check("CONTROL (must FAIL the resident_key clause): through the planted copy the record names n4 (a REMOVED "
          "instance), not n5, while the wire is the same",
          not rk_prob and t_rkp.state["kinds"]["doorbell-ring"]["resident_key"] == key_of(raw, idx(raw, groups[3][0]))
          and t_rkp.state["kinds"]["doorbell-ring"]["resident_key"] != n5_key
          and w_rkp is not None and len(w_rkp) == len(raw) - 8, (rk_prob, t_rkp.state["kinds"]["doorbell-ring"].get("resident_key")))

    # =========================================================================================
    print("T34a yeet-policy kind: REFUSED -- this Ferry has no yeet-policy kind, so ferry_config says so")
    # =========================================================================================
    # Card T34a: "A yeet-policy kind archives every instance with a slug (stage 2)". The module
    # does not build one (proxy/ferry_tags.py build_rules: built-ins and keepalive-check only),
    # so a `policy: yeet` rule is REFUSED by ferry_config, never accepted and silently ignored
    # (was a printed FINDING). The proxy given the block leaves that rule out, says so (alarm, /health
    # bad_rules), and runs the rest (2026-12-27; tags off as a whole before). Control from HISTORY: the parent of the commit that brought
    # TAGS_NOT_IMPLEMENTED into hooks/ferry_config.py (git log -S) accepts the block, and a proxy
    # from that tree runs tags ON with the rule deciding nothing.
    yblk = fx.block_for(root, rules=[fx.block_for(root)["rules"][0],
                                     {"name": "junk-yeet", "policy": "yeet",
                                      "match": {"text_prefix": ["[synthetic-junk]"]}}])
    YWHY = "not implemented in this Ferry: rules[junk-yeet] policy yeet (would be silently ignored)"
    yerr = fc.tags_error(json.dumps(yblk), 800000, 600000)
    check("ferry_config REFUSES the block, naming tags.rules[junk-yeet].policy with the not-implemented reason",
          yerr == ("tags.rules[junk-yeet].policy", YWHY), yerr)
    t_y, d_y, rows_y, _ = make("yeet-kind/mind", block=yblk)
    check("why refusing is right: the module itself builds no `junk-yeet` rule (it would decide nothing)",
          "junk-yeet" not in t_y.rules, list(t_y.rules))
    rec_y = px.Recorder()
    try:
        py = px.start_proxy(root, "yeet-proxy", yblk, rec_y.port, PROCS)
        hy = px.health(py.port)
        raw_y = slab(3) + ring_group("yr1") + ring_group("yr2") + event("go")
        px.send(py.port, payload(raw_y), session="sess-yeet")
        al_y = [r for r in px.rows_of(py.data) if r["event"] == "alarm" and "rule(s) left out" in r["note"]]
        check("the proxy given that block leaves the rule out: tags on, bad_rules and an alarm (row and /health) name it, "
              "and the other rules work (the older ring is removed)",
              hy["tags"].get("state") == "on" and YWHY in "".join(hy["tags"].get("bad_rules") or [])
              and (hy.get("alarm") or {}).get("kind") == "tags-rule" and "junk-yeet" in json.dumps(hy.get("alarm"))
              and al_y and rec_y.last and rec_y.last["n"] < len(raw_y),
              (hy["tags"], hy.get("alarm"), al_y[:1], rec_y.last and rec_y.last["n"]))
        py.stop()
    except px.CouldNotLook as e:
        check("the proxy given the yeet block answered /health", False, e)
    htree, hsha, hintro = px.history_tree(root, "hist-pre-ni", "TAGS_NOT_IMPLEMENTED", "hooks/ferry_config.py")
    check(f"control setup: pre-fix tree from history = {hsha[:7]} (parent of {hintro[:7] or '?'}, the commit "
          f"`git log -S TAGS_NOT_IMPLEMENTED -- hooks/ferry_config.py` names)",
          htree is not None and "TAGS_NOT_IMPLEMENTED" not in (htree / "hooks" / "ferry_config.py").read_text(encoding="utf-8"),
          (hsha, hintro))
    if htree is not None:
        spec_h = importlib.util.spec_from_file_location("fc_hist_pre_ni", htree / "hooks" / "ferry_config.py")
        fc_h = importlib.util.module_from_spec(spec_h)
        spec_h.loader.exec_module(fc_h)
        check("CONTROL (must FAIL the claim): the pre-fix ferry_config ACCEPTS the yeet block (None)",
              fc_h.tags_error(json.dumps(yblk), 800000, 600000) is None)
        try:
            ph = px.start_proxy(root, "yeet-proxy-hist", yblk, rec_y.port, PROCS, tree=htree)
            check("CONTROL (must FAIL the claim): a proxy from the pre-fix tree runs the block with tags ON, no alarm "
                  "(the yeet rule silently ignored)",
                  px.health(ph.port)["tags"].get("state") == "on" and not px.health(ph.port).get("alarm"),
                  px.health(ph.port)["tags"])
            ph.stop()
        except px.CouldNotLook as e:
            check("CONTROL: the pre-fix proxy answered /health", False, e)

finally:
    teardown()

# G2 parser: the senders end at the doorbell's own fixed tail ". Read with: ", never at prose
# punctuation in a name a human controls (Forge, PR #12 review: "Dr. Paula Tobar" parsed as "Dr").
# Synthetic names and example addresses only: this repo is public. Body forms from doorbell.py.
print("G2 parser: senders bounded by the doorbell's fixed tail, not by punctuation in a display name")
G2P = [
    ("hacs one", "[doorbell] hacs: 1 new message(s) from hark. Read with: hacs read <id>  (ids: 1). Reply with: hacs send <to> <subject> <body>. Answering is your choice.", ("hacs", ["hark"])),
    ("hacs two", "[doorbell] hacs: 2 new message(s) from crossing-2d23, waketest-8bc1. Read with: hacs read <id>  (ids: 1 2). Answering is your choice.", ("hacs", ["crossing-2d23", "waketest-8bc1"])),
    ("telegram", "[doorbell] telegram: 2 new message(s) from cairn-2001, lupo. Read with: read_message refs tg-1 tg-2. Answering is your choice.", ("telegram", ["cairn-2001", "lupo"])),
    ("email, dotted address", "[doorbell] email: 1 new message(s) from first.last.10.5@example.com. Read with: cat /m/<file>  (files: a.eml). Answering is your choice.", ("email", ["first.last.10.5@example.com"])),
    ("email, 'Dr.' display name", "[doorbell] email: 1 new message(s) from Dr. Ana Example <ana@example.org>. Read with: cat /m/<file>  (files: b.eml). Answering is your choice.", ("email", ["Dr. Ana Example <ana@example.org>"])),
    ("email, 'Sra.' + a second sender", "[doorbell] email: 2 new message(s) from Sra. Rosa Ejemplo <rosa@example.cl>, first.last@example.com. Read with: cat /m/<file>  (files: c.eml d.eml). Answering is your choice.", ("email", ["Sra. Rosa Ejemplo <rosa@example.cl>", "first.last@example.com"])),
]
for label, body, want in G2P:
    got = ft.ring_sender(body)
    check(f"ring_sender, {label}: {want[1]}", got == want, got)
# Control: the pre-fix end rule (the first ". <Capital>") on the same display name gives "Dr", so the
# check above would FAIL on the old parser.
_old = re.compile(r"\[doorbell\] ([^:\s]+): \d+ new message\(s\) from (?:([^\n]+?)\. (?=[A-Z])|([^\n]*?)\.?(?:\n|$))")
_m = _old.search(G2P[4][1])
check("CONTROL: the old punctuation end rule cuts 'Dr. Ana Example <...>' to 'Dr' (the claim above would fail)",
      _m is not None and (_m.group(2) or _m.group(3)) == "Dr", _m and _m.groups())

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
