#!/usr/bin/env python3
"""Ferry tags STAGE 4 `minimal`, the adversarial review's event and loop findings (2026-12-19).

GOVERNING RULE: a human's words must NEVER reach a minimal body. When in doubt, FULL context.
Each section below is one finding, tested on a REAL proxy against the recording stub; each has a
CONTROL taken from HISTORY (the parent of the fix's commit, found with git log -S on a needle the
fix introduced; HEAD while the fix is uncommitted), which must FAIL the claim. Human text is
synthetic; Claude Code's injected blocks are their literal tag names, as data.

  B1  the event is matched on its RAW text: a <system-reminder>, <local-command-stdout> or
      <local-command-caveat> block beside the keepalive prompt (in its text block or as a block of
      its own), or any other non-empty block, is FULL with a tag row naming what (never the text);
      the plain prompt, and two byte-identical copies, stay minimal.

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
from _tags_min import tp, Mind, Checker, honest, u, ub, a, KA, HUMAN, NEEDLE  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-min-review-"))
PROCS = []
KS = root / "fleet" / "tags-kill-switch"
rec = tp.Recorder(tokens_for_body=honest)


def teardown():
    tp.stop_all(PROCS)
    if check.failed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


def mind(name, tree=REPO, **kw):
    m = Mind(root, name, T.block(KS, **kw), rec, PROCS, tree=tree)
    st = T.setup(m)
    return m, st


# =============================================================================================
# B1: the event on its RAW text
# =============================================================================================
B1_CASES = [
    ("E1 a <system-reminder> carrying a human's message inside the event's text block",
     lambda: u(KA + T.reminder(HUMAN)), "<system-reminder>"),
    ("E1b the same reminder after a newline", lambda: u(KA + "\n" + T.reminder(HUMAN)), "<system-reminder>"),
    ("E2 a <system-reminder> as its own text block beside the event",
     lambda: ub(KA, T.reminder(HUMAN)), "<system-reminder>"),
    ("E2b a <local-command-stdout> block beside the event",
     lambda: ub(KA, f"<local-command-stdout>{HUMAN}</local-command-stdout>"), "<local-command-stdout>"),
    ("E2c a <local-command-caveat> block beside the event",
     lambda: ub(f"<local-command-caveat>{HUMAN}</local-command-caveat>", KA), "<local-command-caveat>"),
    ("E3 a plain human text block beside the event", lambda: ub(KA, HUMAN), "other text beside it"),
]


def b1_run(m, label_prefix=""):
    out = {}
    for i, (label, page, _why) in enumerate(B1_CASES):
        m.hist += [page()]
        g = T.send(m)
        out[label] = (T.is_minimal(g, m), T.on_body(g, NEEDLE), g and g["n"], len(m.hist))
        T.close(m, f"b1-{i}")
    return out


def b1():
    print("B1: the event is matched on its RAW text; anything beside the prompt is FULL")
    m, st = mind("b1")
    check("B1 setup: the working set op applied (status 0)", st == 0, st)
    m.hist += [u(KA)]
    g = T.send(m)
    check("B1: the plain keepalive prompt is still answered MINIMAL (GUIDE + the event: 3 messages)",
          g is not None and g["n"] == 3, g and g["n"])
    T.close(m, "b1-plain")
    m.hist += [u(KA + "\n" + KA)]
    g = T.send(m)
    check("B1: two byte-identical copies in one block are still the event (minimal, 3 messages)",
          g is not None and g["n"] == 3, g and g["n"])
    T.close(m, "b1-two")
    m.hist += [ub(KA, KA)]
    g = T.send(m)
    check("B1: two byte-identical copies as two text blocks are still the event (minimal, 3 messages)",
          g is not None and g["n"] == 3, g and g["n"])
    T.close(m, "b1-two-blocks")
    n_rows0 = len(T.min_notes(m))
    res = b1_run(m)
    for (label, _p, why) in B1_CASES:
        mini, leak, n, full = res[label]
        check(f"B1 {label}: FULL ({n} of {full} messages), the human's words reach no minimal body",
              not mini and n == full, res[label])
    notes = T.min_notes(m)[n_rows0:]
    for (label, _p, why) in B1_CASES:
        check(f"B1 {label.split(' ')[0]}: a tag row `not minimal: the event page carries more than the fixed body "
              f"({why}...); FULL`",
              any("not minimal: the event page carries more than the fixed body" in n and why in n for n in notes),
              notes[-6:])
    check("B1: no tag row carries the human's text (it names what, never the content)",
          not any(NEEDLE in n for n in T.min_notes(m)), [n for n in T.min_notes(m) if NEEDLE in n][:1])
    m.stop()

    htree, hsha = T.before(root, "before-b1", "def _classify_event(self, msg):", "proxy/ferry_tags.py")
    check("B1 control setup: the tree before the fix, from history (git log -S `_classify_event`, its parent)",
          htree is not None, hsha)
    if htree is not None:
        mh, st = mind("b1-history", tree=htree)
        res = b1_run(mh)
        leaked = [lbl.split(" ")[0] for lbl, (mini, leak, _n, _f) in res.items() if mini and leak]
        check(f"CONTROL (must fail the claim): on {hsha[:10]} the reminder/local-command cases ship MINIMAL with "
              f"the human's words on the body (E1, E2, E2b, E2c)", {"E1", "E2", "E2b", "E2c"} <= set(leaked),
              res)
        mh.stop()


try:
    try:
        b1()
    except tp.CouldNotLook as e:
        print(f"COULD-NOT-LOOK: {e}")
        teardown()
        sys.exit(3)
finally:
    teardown()

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
