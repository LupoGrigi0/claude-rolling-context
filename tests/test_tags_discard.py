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

In-process against proxy/ferry_tags.py (texts from the fixtures, tests/_tags_fixtures.py);
tools/reconcile-archive.py run as a subprocess on the private data root. mkdtemp root,
removed at exit unless a check failed. Hark, 2026-12-13.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
sys.path.insert(0, str(REPO / "hooks"))
import _tags_fixtures as fx  # noqa: E402
from _tags_fixtures import (ft, TAIL_VERSION, ring_group, ring_text, ring_body, slab, event, user, assistant,  # noqa: E402
                            turn, key_of, idx, on_wire, identity_ok)
import ferry_config as fc  # noqa: E402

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


def teardown():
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
    check("ferry_config accepts the same discard rule once it says why",
          fc.tags_error(json.dumps({"enabled": True, "rules": [{"name": "junk", "match": {"text_prefix": ["[junk]"]},
                                                              "policy": "discard", "found_markers": ["mail"],
                                                              "reply_max_chars": 200,
                                                              "why": "a junk banner, repeated by design"}]}),
                        800000, 600000) is None)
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

finally:
    teardown()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
