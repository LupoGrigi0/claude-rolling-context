#!/usr/bin/env python3
"""T6 on the WIRE, both upstream shapes: a SHORT request is forwarded as received and
nothing is marked, whether the upstream speaks Anthropic or OpenRouter.

The card's UNBUILT clause (21-SHIP-CARD row T6): both shapes were exercised only as
"with / without a `system` key" in-process; no fake upstream of either shape existed.
Here a REAL proxy (tags on) per shape talks to tests/_tags_stub.ShapedStub:

  anthropic   usage in message_start; deltas of 1-2 messages WITH a system key
  openrouter  null usage in message_start, input_tokens in message_delta; deltas of
              1-2 messages with NO system key at all (Forge, 12-10)

For each shape:
  * n = 1, 2 and 5 (the n=5 delta carries two closed rings, so a rule WOULD match):
    the stub receives exactly the messages sent, in order; /health.tags.owners stays 0
    (nothing marked seen); one `gate` row for the n=5 request only;
  * then a FULL 13-message history with three rings under the same shape: two rings
    leave the wire and the owner is marked (the layer is live, the shape is not why
    the SHORT requests passed).

CONTROL (must fail the claim), in a COPY of the tree (tests/_tags_proxy.plant_tree):
ferry_tags.py's SHORT_FLOOR planted from 6 to 1 -> the n=5 delta loses a ring on the
wire under both shapes.

The truncated-resend half of T6's UNBUILT list is in test_tags_core.py ("T6 truncated
resend"). Private temp root, removed at exit unless a check failed. Hark, 2026-12-19.
"""
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
from _tags_fixtures import ring_group, slab, event, payload, block_for  # noqa: E402
import _tags_proxy as px  # noqa: E402
from _tags_stub import ShapedStub  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:400]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-tags-t6-"))
PROCS = []


def teardown():
    px.stop_all(PROCS)
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


BLOCK = block_for(root)
FULL = slab(3) + ring_group("f1") + ring_group("f2") + ring_group("f3") + event("go")      # 13
DELTAS = {1: event("delta one"),
          2: [{"role": "assistant", "content": [{"type": "text", "text": "ok"}]}] + event("delta two"),
          5: ring_group("d1") + ring_group("d2") + event("delta five")}


def gate_rows(data):
    return [r for r in px.rows_of(data) if r["event"] == "gate" and "short request" in (r.get("note") or "")]


def run_shape(shape, tree=REPO, tag=""):
    stub = ShapedStub(shape)
    name = f"{shape}{tag}"
    p = px.start_proxy(root, name, BLOCK, stub.port, PROCS, tree=tree)
    st = px.health(p.port)["tags"].get("state")
    if st != "on":
        raise px.CouldNotLook(f"{name}: /health.tags.state is {st!r}")
    system = shape == "anthropic"
    out = {"deltas": {}}
    for n, msgs in DELTAS.items():
        px.send(p.port, payload(msgs, system=system), session=f"sess-{name}")
        g = stub.last
        out["deltas"][n] = (g["n"], g["messages"] == msgs, g["has_system"])
    time.sleep(0.5)
    out["owners_short"] = px.health(p.port)["tags"].get("owners")
    out["gates"] = len(gate_rows(p.data))
    px.send(p.port, payload(FULL, system=system), session=f"sess-{name}")
    out["full_n"] = stub.last["n"]
    time.sleep(0.5)
    out["owners_full"] = px.health(p.port)["tags"].get("owners")
    p.stop()
    return out


try:
    for shape in ("anthropic", "openrouter"):
        print(f"shape {shape}: SHORT deltas forwarded as received, nothing marked; FULL still overlaid")
        try:
            o = run_shape(shape)
        except px.CouldNotLook as e:
            print(f"COULD-NOT-LOOK: {e}"); teardown(); sys.exit(3)
        sysword = "with" if shape == "anthropic" else "with NO"
        check(f"{shape}: n=1, 2, 5 ({sysword} `system` key): the stub received exactly the messages sent, in order",
              all(got_n == n and same and has_sys == (shape == "anthropic") for n, (got_n, same, has_sys) in o["deltas"].items()),
              o["deltas"])
        check(f"{shape}: after the three SHORT requests /health.tags.owners == 0 (nothing marked seen)",
              o["owners_short"] == 0, o["owners_short"])
        check(f"{shape}: exactly one `gate` row (the n=5 delta, where a rule WOULD have matched)", o["gates"] == 1, o["gates"])
        check(f"{shape}: the FULL 13-message history under the same shape: 9 reach the stub (two ring groups, 4 pages, removed), "
              "1 owner marked", o["full_n"] == 9 and o["owners_full"] == 1, (o["full_n"], o["owners_full"]))

    FLOOR = "SHORT_FLOOR = 6 "
    tree, problems = px.plant_tree(root, "plant-floor", {"proxy/ferry_tags.py": [(FLOOR, "SHORT_FLOOR = 1 ")]})
    check("control setup: the SHORT_FLOOR line occurs exactly once in ferry_tags.py (the plant took)", not problems, problems)
    if not problems:
        for shape in ("anthropic", "openrouter"):
            oc = run_shape(shape, tree=tree, tag="-ctl")
            check(f"CONTROL (must fail the claim), {shape}: with SHORT_FLOOR planted to 1 the n=5 delta reaches the stub "
                  "with a ring removed (3 of 5)", oc["deltas"][5][0] == 3, oc["deltas"])
finally:
    teardown()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
