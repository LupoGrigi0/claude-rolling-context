#!/usr/bin/env python3
"""`seq` has ONE meaning: metrics.csv's row counter column (card U5; Zara §14.2).

Ferry's owner-local ordinal is `ord` in every file, row, receipt, readout and selector. This is
the grep that keeps it so.

  G  the SOURCES: proxy/*.py, tests/fixtures/ and docs/RUNBOOK.md. Every line carrying the word
     (seq, _seq, SEQ, --seq, next_seq, nextSeq; not "sequence") must be one of the uses named in ALLOWED:
     metrics.py (the row counter itself), RUNBOOK's sentence on the CSV's appended columns, and
     ferry_tag.py's usage text saying `--seq` is refused. Each allowance must still be in use
     (a stale one is a hole), and metrics.py's own tag fields do not carry it.
  L  the LIVE FILES of a real proxy that discarded a ring, applied an add, a pin, a ka-thunk and a
     yeet, and refused an op: no KEY of tags.json, tags.receipts.jsonl, /health.tags or a `tag`
     row's note is `seq` in any spelling, nor does the CLI print it (ls, sets, quota, receipts,
     status, health). The ordinals ARE there, as `next_ord` / `applied_at_ord` (so the grep looked
     at files that carry one). metrics.csv has exactly one `seq` column, gap-free.
  CONTROLS (must fail the claims): a tree whose ledger spells it `next_seq` is found by G in the
     source and by L in the live tags.json; a planted fixture line is found by G.

Private temp root, removed at exit unless a check failed. Hark, 2026-12-24.
"""
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
from _tags_s3 import Mind, Checker, work, user, asst, honest, table_group  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-naming-"))
PROCS = []
# `seq` in ANY spelling of an identifier (any case, any neighbours), except inside the English words built on
# "sequen" (sequence, SEQUENCE, subsequent, consequence). Nothing else in the sources contains the letters.
SEQ = re.compile(r"seq(?!uen)", re.I)
IS_SEQ = ("seq", "_seq", "SEQ", "--seq", '"seq"', "next_seq", "seqNo", "nextSeq", "seqnum", "SEQNO", "applied_at_seq", "SeqId")
NOT_SEQ = ("sequence", "A SEQUENCE of them", "Sequential", "subsequent", "consequently")
# (path, a regex the LINE must match): every legitimate use, by name. The row counter is metrics.csv's.
ALLOWED = [
    ("proxy/metrics.py", re.compile(r".")),                                       # the counter itself
    ("docs/RUNBOOK.md", re.compile(r"New columns are only ever APPENDED \(seq,")),   # the CSV's columns
    ("proxy/ferry_tag.py", re.compile(r"^\s+--seq, an open range")),              # the usage text: refused
]


def sources(tree):
    out = sorted((tree / "proxy").glob("*.py"))
    fxd = tree / "tests" / "fixtures"
    out += sorted(p for p in fxd.rglob("*") if p.is_file() and "__pycache__" not in p.parts) if fxd.is_dir() else []
    rb = tree / "docs" / "RUNBOOK.md"
    return out + ([rb] if rb.exists() else [])


def grep(tree):
    """-> (uses not allowed [(file, line, text)], allowances used)."""
    bad, used = [], set()
    for f in sources(tree):
        rel = f.relative_to(tree).as_posix()
        for i, ln in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if not SEQ.search(ln):
                continue
            k = next((j for j, (p, rx) in enumerate(ALLOWED) if p == rel and rx.search(ln)), None)
            if k is None:
                bad.append((rel, i, ln.strip()[:120]))
            else:
                used.add(k)
    return bad, used


def keys_of(v, path=""):
    """Every dict key of a JSON value, with its path."""
    if isinstance(v, dict):
        for k, x in v.items():
            yield f"{path}.{k}"
            yield from keys_of(x, f"{path}.{k}")
    elif isinstance(v, list):
        for x in v:
            yield from keys_of(x, path + "[]")


def seq_keys(v):
    return [k for k in keys_of(v) if SEQ.search(k.rsplit(".", 1)[-1])]


rec = tp.Recorder(tokens_for_body=honest)
BLOCK = fx.block_for(root, capacity_margin_tokens=1000, set_op_max_per_window=50)


def live(name, tree=REPO):
    m = Mind(root, name, BLOCK, rec, PROCS, tree=tree)
    m.hist = (work(3, "n0", 300) + fx.ring_group("n1") + fx.ring_group("n2") + table_group(1) + table_group(2)
              + table_group(3) + work(2, "n1", 300) + [user("go")])
    m.send()
    ids = [m.queue("add", "lore", "--grep", "TABLE-1 ")[0], m.queue("pin", "--grep", "TABLE-2 ")[0]]
    m.send()
    ids += [m.queue("ka-thunk", "lore")[0], m.queue("yeet", "--ord", "19-22")[0], m.queue("ka-thunk", "nosuch")[0]]
    m.hist += [asst("ok"), user("again")]
    m.send()
    tp.wait_until(lambda: len(m.tag_rows()) >= 6)
    o = {"side": m.side(), "receipts": m.receipts(), "health": tp.health(m.px.port).get("tags") or {},
         "status": [m.status(i)[0] for i in ids],
         "notes": [dict(p.split("=", 1) for p in (r.get("note") or "").split("; ") if "=" in p) for r in m.tag_rows()],
         "cli": {" ".join(a): m.cli(*a)[1] for a in (("ls",), ("sets",), ("quota",), ("receipts", "20"), ("health",),
                                                     ("status", ids[0]), ("set", "show", "lore"))},
         "rows": m.rows(), "header": (m.data / "metrics.csv").read_text(encoding="utf-8").splitlines()[0].split(",")}
    m.stop()
    return o


try:
    print("G the sources: every `seq` is the metrics row counter")
    check(f"the pattern catches a second use in any spelling ({len(IS_SEQ)} tried) and no English word ({len(NOT_SEQ)} tried)",
          all(SEQ.search(x) for x in IS_SEQ) and not any(SEQ.search(x) for x in NOT_SEQ),
          [x for x in IS_SEQ if not SEQ.search(x)] + [x for x in NOT_SEQ if SEQ.search(x)])
    bad, used = grep(REPO)
    n = len(sources(REPO))
    check(f"no `seq` outside the named uses in {n} source files (proxy/, tests/fixtures/, docs/RUNBOOK.md)",
          not bad and n > 15, bad)
    check("every allowance is still in use (none is a stale hole)", used == set(range(len(ALLOWED))),
          [ALLOWED[i][0] for i in set(range(len(ALLOWED))) - used])
    sys.path.insert(0, str(REPO / "proxy"))
    import metrics as mx  # noqa: E402
    check("metrics.py: the column is in the CSV header once and is no field of a `tag` row (which carries applied_at_ord)",
          mx.HEADER.count("seq") == 1 and not [f for f in mx.TAG_FIELDS if SEQ.search(f)]
          and "applied_at_ord" in mx.TAG_FIELDS, mx.TAG_FIELDS)

    print("L the live files of a real proxy")
    o = live("live")
    check("setup: a ring was discarded; add, pin, ka-thunk and yeet applied, an unknown set failed (0, 0, 0, 0, 2): five "
          "receipts to look at", o["status"] == [0, 0, 0, 0, 2] and len(o["receipts"]) == 5
          and any(x.get("op") == "discard" for x in o["notes"]), (o["status"], len(o["receipts"])))
    check("tags.json: no key spells `seq`; the ordinal is `next_ord`", not seq_keys(o["side"])
          and any(k.endswith(".next_ord") for k in keys_of(o["side"])), seq_keys(o["side"]))
    check("tags.receipts.jsonl: no key spells `seq`; the applied ones carry `applied_at_ord`",
          not seq_keys(o["receipts"]) and sum(1 for r in o["receipts"] if r.get("applied_at_ord")) == 4,
          seq_keys(o["receipts"]))
    check("/health.tags: no key spells `seq`", o["health"].get("state") == "on" and not seq_keys(o["health"]),
          seq_keys(o["health"]))
    check(f"`tag` rows ({len(o['notes'])}): no note field spells `seq`; `applied_at_ord` is there",
          not seq_keys(o["notes"]) and any("applied_at_ord" in x for x in o["notes"]), seq_keys(o["notes"]))
    hits = {k: v[:200] for k, v in o["cli"].items() if SEQ.search(v)}
    check(f"ferry_tag.py prints no `seq` ({', '.join(o['cli'])})", not hits and all(len(v) > 10 for v in o["cli"].values()),
          hits or {k: v[:60] for k, v in o["cli"].items()})
    nums = [int(r["seq"]) for r in o["rows"]]
    check("the one legitimate use: metrics.csv has exactly one `seq` column, the row counter, gap-free",
          o["header"].count("seq") == 1 and nums == list(range(1, len(nums) + 1)), nums[:5])

    print("CONTROLS")
    tree, prob = tp.plant_tree(root, "plant-seq", {"proxy/ferry_tags.py": [
        ('rec = {"head": None, "last_full_n": 0, "next_ord": 1, "counts": {}}',
         'rec = {"head": None, "last_full_n": 0, "next_seq": 1, "counts": {}}'),
        ('rec["next_ord"] = rec.get("next_ord", 1) + len(d.new_idx)',
         'rec["next_seq"] = rec.get("next_seq", 1) + len(d.new_idx)')]})
    (tree / "docs").mkdir()
    shutil.copy(REPO / "docs" / "RUNBOOK.md", tree / "docs" / "RUNBOOK.md")
    b0, _ = grep(tree)
    (tree / "tests" / "fixtures" / "tags" / "planted.json").write_text('{"seq": 7}\n', encoding="utf-8")
    b1, _ = grep(tree)
    check("CONTROL (must fail G): an ordinal spelled `next_seq` in ferry_tags.py is found (2 lines), and a fixture's "
          "`seq` key is found", not prob and len(b0) == 2 and all(f == "proxy/ferry_tags.py" for f, _i, _t in b0)
          and len(b1) == 3 and b1[-1][0].endswith("planted.json"), (prob, b0, b1))
    oc = live("plant", tree)
    check("CONTROL (must fail L): the same plant's live tags.json is caught by the key scan (`next_seq`)",
          [k for k in seq_keys(oc["side"]) if k.endswith(".next_seq")], seq_keys(oc["side"]))
finally:
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
