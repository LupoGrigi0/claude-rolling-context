#!/usr/bin/env python3
"""Clauses of the ship card (21-SHIP-CARD-ferry-tags-v1.md) that no other suite checked (Hark, 2026-12-27).

  T2   the e-mail ring, in the form Claude Code really forwarded (tests/fixtures/tags/ring_email_captured.json): the kind, on the wire of
       a real proxy; with one sentence of a human's appended, not. Three rings with a tail Ferry does not know: `ring-tail-unrecognised` in
       /health and in status.json, not only in the module.
  T23a placement, on a longest-common-prefix model of the prompt cache (Hark's model, not the API's), against the same conversation with
       no tags: when a ring arrives the one before it leaves, and everything after THAT place is written to the cache again.
         rings one after another (an idle mind): at most 1.2 x one ring group more than without tags, as the card says;
         work between two rings (a busy mind): the ring AND all that work. The card's bound does not hold there, and this says so.

Controls: a plant each; for T23a the same conversation without tags. Private temp root. Run: python3 tests/test_tags_card_rows.py
"""
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
from _tags_s3 import Checker, Mind, asst, honest, user, work  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-card-rows-"))
PROCS, LAST = [], {"body": ""}
BLOCK = {"enabled": True, "kill_switch": str(root / "no-switch")}
EMAIL = json.loads((REPO / "tests" / "fixtures" / "tags" / "ring_email_captured.json").read_text(encoding="utf-8"))["text"]


def events(parsed, _path):
    """An honest upstream with a prefix cache: what this body shares with the one before is cache_read."""
    msgs = parsed.get("messages") or []
    body = json.dumps(msgs)
    n = len(os.path.commonprefix([body, LAST["body"]]))
    LAST["body"] = body
    total = honest(msgs)
    read = max(0, total - (len(body) - n) // 4)           # (what is not shared is written; the frame is always shared)
    return [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "m", "content": [],
             "usage": {"input_tokens": total - read, "output_tokens": 1, "cache_read_input_tokens": read}}},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}}, {"type": "message_stop"}]


rec = tp.Recorder(events_for=events)


def emails(name, tree=REPO):
    """Three e-mail rings; the second has a human's sentence behind it. -> which of them are on the wire."""
    m = Mind(root, name, BLOCK, rec, PROCS, tree=tree)
    texts = [EMAIL.replace("1700000000", f"170000000{i}") for i in range(3)]
    texts[1] += "\nAnd please answer him today."
    m.hist = work(3, "w") + [x for t in texts for x in (user(t), asst("Noted."))] + [user("go")]
    w = json.dumps(m.send())
    kinds = tp.health(m.px.port)["tags"]["kinds"]
    m.stop()
    return [f"170000000{i}" in w for i in range(3)], kinds.get("doorbell-ring")


def tail(name, tree=REPO):
    m = Mind(root, name, BLOCK, rec, PROCS, tree=tree)
    odd = "\nThis came from another Claude session (wording of a later version)."
    m.hist = work(3, "w") + [x for i in range(3) for x in fx.ring_group(f"odd{i}", tail=odd)] + [user("go")]
    w = json.dumps(m.send())
    tp.wait_until(lambda: (tp.health(m.px.port).get("alarm") or {}).get("alarm"), timeout=3)      # (counted once the answer is relayed)
    st = json.loads((m.data / "status.json").read_text(encoding="utf-8")) if (m.data / "status.json").exists() else {}
    o = {"on the wire": [f"odd{i}" in w for i in range(3)], "health": (tp.health(m.px.port).get("alarm") or {}).get("alarm"), "status.json": (st.get("ok"), st.get("alarm")),
         "step": "re-capture" in str(st.get("step"))}
    m.stop()
    return o


def rings(name, between, tags, tree=REPO):
    """Work, a ring, `between` turns of work, another ring, and two requests after it. -> the tokens those two wrote to the cache (what they
    sent less cache_read, from the metrics rows), and the sizes. (A ring leaves when the one after it is a finished turn.)"""
    m = Mind(root, name, BLOCK if tags else None, rec, PROCS, tree=tree, trigger=800000, target=600000)
    LAST["body"] = ""
    r1, r2 = fx.ring_group("first"), fx.ring_group("second")
    mid = work(between, "mid", 4000) if between else []
    base = work(12, "w", 2000) + r1 + mid
    for h in (base + [r2[0]], base + r2 + [user("go on")], base + r2 + [user("go on"), asst("k"), user("again")]):
        m.hist = h
        m.send()
    rows = m.rows("request")
    m.stop()
    new = [int(r["context_tokens"]) - int(re.search(r"cache_read=(\d+)", r["note"])[1]) for r in rows]
    size = lambda ms: sum(len(json.dumps(x["content"], ensure_ascii=False)) for x in ms) // 4  # noqa: E731
    return {"written after the ring": sum(new[1:]), "ring": size(r1), "between": size(mid)}


try:
    print("T2")
    got, n = emails("email")
    check("T2: e-mail rings as Claude Code forwarded them: the first leaves the wire, the last stays, the one with a human's sentence behind it stays; two counted",
          got == [False, True, True] and n == 2, (got, n))
    plant, prob = tp.plant_tree(root, "no-email", {"tests/fixtures/tags/ring_api_form.json": [('"body_pattern": "\\\\[doorbell\\\\] (hacs|email|telegram)', '"body_pattern": "\\\\[doorbell\\\\] (hacs|telegram)')]})
    got, n = emails("email-plant", plant)
    check("CONTROL (must FAIL it): a rule whose body pattern does not know e-mail leaves all three", not prob and got == [True] * 3, (prob, got, n))
    o = tail("tail")
    check("T2: three rings with an unknown tail: all on the wire; `ring-tail-unrecognised` in /health.alarm and in status.json (ok:false), and the step says re-capture",
          o == {"on the wire": [True] * 3, "health": "ring-tail-unrecognised", "status.json": (False, "ring-tail-unrecognised"), "step": True}, o)
    plant, prob = tp.plant_tree(root, "no-tail-alarm", {"proxy/ferry_tags.py": [("                    self._alarm(RING_TAIL_ALARM, kind=", "                    (lambda *a, **k: None)(RING_TAIL_ALARM, kind=")]})
    o = tail("tail-plant", plant)
    check("CONTROL (must FAIL it): without the call nothing is raised", not prob and o["health"] is None and o["status.json"][0] is not False, (prob, o))

    print("T23a")
    idle, idle0 = rings("idle", 0, True), rings("idle-off", 0, False)
    extra = idle["written after the ring"] - idle0["written after the ring"]
    check(f"T23a, an idle mind: the ring that leaves costs {extra} tokens written again, at most 1.2 x the ring group ({idle['ring']})", 0 <= extra <= 1.2 * idle["ring"], (idle, idle0))
    busy, busy0 = rings("busy", 6, True), rings("busy-off", 6, False)
    extra = busy["written after the ring"] - busy0["written after the ring"]
    check(f"T23a, a busy mind: {extra} tokens written again: the ring's place and ALL work since ({busy['between']}); the card's 1.2 x a ring ({busy['ring']}) does not hold here",
          0.8 * busy["between"] <= extra <= 1.2 * (busy["between"] + busy["ring"]) and extra > 10 * busy["ring"], (busy, busy0))
    none = rings("busy-again", 6, False)
    check("CONTROL: without tags the same conversation writes nothing again (the measure sees the ring's place, not the turns)",
          abs(none["written after the ring"] - busy0["written after the ring"]) < 20 and busy0["written after the ring"] < busy["between"] / 10, (none, busy0))
except tp.CouldNotLook as e:
    print(f"COULD-NOT-LOOK: {e}")
    check("the proxies came up", False, e)
finally:
    tp.stop_all(PROCS)
    if check.failed or not check.passed:
        print(f"(kept {root} for inspection: {check.failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed or not check.passed else 0)
