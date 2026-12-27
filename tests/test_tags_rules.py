#!/usr/bin/env python3
"""Ferry tags, stage 1 RULES: rule #1 and the other three kinds, each claim with a planted control.

Card rows (21-SHIP-CARD-ferry-tags-v1.md, section B) and the brief's controls:
  T2   the ring rule's regex is DERIVED from the captured forwarded form (the module's
       compiled pattern equals one built here from ring_api_form.json; a typed literal
       does not); it matches the hacs and email bodies and the captured message with
       the versioned tail, for both wrapped kinds; it does NOT match six near-misses
       (web-bridge from-name, the sunrise ringer, an unwrapped ring, a ring with one
       appended human sentence, a different tail, a ring beside a tool_result) nor the
       preface-less form; a different tail is counted doorbell-ring-unrecognised-tail
       (one spelling), never removed, and three raise ring-tail-unrecognised naming the
       re-capture step; a fixture whose pattern disagrees with its own example builds
       no rule at all
       controls: a loose from-name regex matches the web-bridge ring; an optional tail
                 matches (and removes) the different-tail ring
  T3   removal deletes WHOLE recognised closed groups from the wire copy and nothing
       else: on the synthetic ring_session (7 rings, ring + hacs read, bundled,
       web-bridge, sunrise, 2 canaries, 2 launches, 2 plain keepalives, re-armed,
       two tools, a mid-turn ring beside a tool_result, the event a ring) exactly 9
       groups / 20 pages leave, the most recent instance of each kind stays (by
       identity and by page key), every wire element IS a raw element, server.py's
       _validate_tool_pairs drops zero, roles alternate, the final turn is untouched
       controls: a pair-only remover leaves the keepalive 4-group; a plant that
                 replaces a group with a short pair fails the identity check
  T32  a group that FOUND SOMETHING is not the kind: a second tool_use, a reply
       naming a found_marker, a reply over reply_max_chars; each stays, the kind
       count is unchanged, a `kept` tag row says why; the plain group beside them
       is still removed
       control: a matcher that ignores the reply removes the found-mail keepalive
  T33  two byte-identical copies in one message are the kind (copies: 2, one fire);
       two copies + a sentence, or two DIFFERENT ring bodies, are bundled: kept, uncounted
       control: an exact-single-prompt matcher leaves the double on the wire
  T34' the chassis kinds (the task's row name; card T3/T2 per-kind clauses): launch is
       plain (both variants; no wrapper; source_prefix null), canary is wrapped with
       the ring's source and tail; a launch text inside a wrapper, a canary body with
       no wrapper, a canary with an unknown tail, a launch whose reply re-arms are
       chassis-kind-unrecognised: kept, counted, alarmed after three; a web-bridge
       canary is unsourced; /health.rule_detail shows source_prefix PER KIND
       control: a wrapped launch rule (one source_prefix for all kinds) removes the
                wrapped launch text
  T2t  the third ring body (doorbell.py, Cairn): "[doorbell] telegram: ..." in the
       captured wrapper is the ring kind: two telegram rings, the older removed as a
       closed group, the most recent kept; a near-miss "[doorbell] sms: ..." is not
       matched (kept, counted only by the wrapped fallback doorbell-ring-unsourced).
       The channel list stays EXPLICIT.
       control: the OLD (hacs|email) pattern planted leaves both telegram rings on the wire

In-process against proxy/ferry_tags.py, the hashes from pagekey as server.py computes
them, server.py's own _validate_tool_pairs as the H2 validator. Texts are built from
the fixtures by substitution (tests/_tags_fixtures.py). Private mkdtemp root, removed
at exit unless a check failed. Hark, 2026-12-13.
"""
import copy
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import types
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
from _isolate import home_env  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
from _tags_fixtures import (ft, FORM, CHASSIS, CAPTURED, PREFACE, CLOSE, TAIL, TAIL_VERSION, LAUNCH_TEXTS,  # noqa: E402
                            ring_text, ring_body, ring_group, ring_read_group, ring_bundled_group,
                            ring_with_tool_result_group, canary_group, canary_text, launch_group,
                            keepalive_group, keepalive_rearmed_group, keepalive_double_group,
                            keepalive_found_mail_group, keepalive_two_tools_group, slab, event, user,
                            assistant, tool_use, turn, key_of, idx, on_wire, identity_ok, alternates)

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:400]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-tags-rules-"))


def teardown():
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


def make(name, cls=ft.Tags, block=None, **kw):
    return fx.make(root, name, cls, block, **kw)


# server.py's _validate_tool_pairs, the real H2 validator. Importing server.py installs a
# log handler and reads home, so both point at the private root before the import; no
# FERRY_TAGS_JSON, so the module constructs no tagger of its own.
_srv_home = root / "srv-home"
(_srv_home / ".claude").mkdir(parents=True)
for _k in ("FERRY_TAGS_JSON", "ROLLING_CONTEXT_CURATION", "FERRY_DATA"):
    os.environ.pop(_k, None)
os.environ.update(home_env(_srv_home), ROLLING_CONTEXT_HOME=str(root / "srv-rch"),
                  ROLLING_CONTEXT_LOG=str(root / "srv-debug.log"), CLAUDE_CONFIG_DIR=str(_srv_home / ".claude"),
                  FERRY_DATA=str(root / "srv-data"))
_spec = importlib.util.spec_from_file_location("ferry_server_rules", REPO / "proxy" / "server.py")
srv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srv)
VALIDATE = srv._validate_tool_pairs

UNREC, UNSOURCED, CHASSIS_UNREC = ft.UNRECOGNISED_TAIL, ft.UNSOURCED, ft.CHASSIS_UNRECOGNISED


def removed_pages(d):
    return sum(m["end"] - m["start"] for m in d.removed)


def kinds_counted(d, counter):
    return [k for c, k in d.counted if c == counter]


try:
    # =========================================================================================
    print("T2: the ring regex is derived from the captured forwarded form; six near-misses; the tail counter")
    # =========================================================================================
    t, data, rows, alarms = make("t2")
    rule = t.rules["doorbell-ring"]
    close_re = re.escape(CLOSE.lstrip("\n"))
    derived = ft.wrapper_regex(FORM, FORM["body_pattern"], close_re, "hacs-ringer-")
    check("the module's compiled ring prefix EQUALS one built here from ring_api_form.json "
          "(preface + open tag pattern with the kind's source_prefix + body pattern + close tag)",
          rule.prefix_re.pattern == derived.pattern, (rule.prefix_re.pattern[:120], derived.pattern[:120]))
    check("the pattern carries the fixture's own pieces verbatim: re.escape(preface), the body pattern, the close tag",
          re.escape(PREFACE) in rule.prefix_re.pattern and FORM["body_pattern"] in rule.prefix_re.pattern
          and close_re in rule.prefix_re.pattern)
    typed = re.compile(r'Another Claude session sent a message:\n<cross-session-message from="uds:[^"]+" '
                       r'from-name="hacs-ringer-[^"]+" from-mode="prompting">\n\[doorbell\] (hacs|email): [^\n]*\n'
                       r'</cross-session-message>\n')
    check("a typed literal of the same intent FAILS the equality check (the check has teeth)",
          typed.pattern != rule.prefix_re.pattern)
    check(f"the tails are the fixture's captured tails, version {TAIL_VERSION}; the kind's source_prefix is hacs-ringer-",
          rule.tails == ft.harness_tails(FORM) and rule.tails == [TAIL] and rule.tail_version == TAIL_VERSION
          and rule.source_prefix == "hacs-ringer-" and rule.wrapped)
    canary = t.rules["chassis-canary"]
    # match=True: hacs, email, the captured message itself; the canary with the same tail
    hits = {
        "hacs body + tail": rule.match_prompt(ring_text(ring_body("hacs", ids="4100"))),
        "email body + tail": rule.match_prompt(ring_text(ring_body("email", ids="4101", sender="lupo@smoothcurves.nexus"))),
        "the captured ring_captured.json message": rule.match_prompt(ft.strip_volatile_tags(CAPTURED["content"][0]["text"])),
        "canary body (wrapped, same source, same tail)": canary.match_prompt(canary_text("canary-amber-fox-4242")),
    }
    check("match=True x4: hacs, email, the captured message (ring); the wrapped canary -- each ('ok', 1 copy)",
          all(v == ("ok", 1) for v in hits.values()), hits)
    # the second tail: the fixture carries ONE captured tail today (the mid-turn variant is not
    # captured yet). The mechanism is checked with a labelled stand-in in a fixture COPY: both
    # listed tails match for both wrapped kinds, a third does not.
    STANDIN = "\nSTAND-IN second harness tail (not a capture; mechanism check only)."
    form2 = dict(FORM, harness_tails=[STANDIN])
    t2b, _, _, _ = make("t2-tails", api_form=form2)
    two = {"ring/tail1": t2b.rules["doorbell-ring"].match_prompt(ring_text(ring_body(ids="4102"))),
           "ring/tail2": t2b.rules["doorbell-ring"].match_prompt(ring_text(ring_body(ids="4103"), tail=STANDIN)),
           "canary/tail1": t2b.rules["chassis-canary"].match_prompt(canary_text("canary-blue-owl-1717")),
           "canary/tail2": t2b.rules["chassis-canary"].match_prompt(canary_text("canary-blue-owl-1718", tail=STANDIN)),
           "ring/tail3": t2b.rules["doorbell-ring"].match_prompt(ring_text(ring_body(ids="4104"), tail="\nA third tail."))}
    check("2 kinds x 2 fixture-listed tails match; a third tail is unrecognised (every tail comes from the fixture)",
          all(two[k] == ("ok", 1) for k in ("ring/tail1", "ring/tail2", "canary/tail1", "canary/tail2"))
          and two["ring/tail3"] == ("unrecognised-tail", 0), two)
    # the derivation proves itself: a fixture whose pattern disagrees with its example builds NO rule
    bad_form = dict(FORM, body_pattern=r"\[doorbell\] (hacs|email): \d+ new messages from [^\n]*\n")   # 'messages' vs 'message(s)'
    try:
        ft.Tags(fx.block_for(root), str(root / "t2-badform"), flush_seconds=0, api_form=bad_form)
        built = True
    except ValueError as e:
        built, err = False, str(e)
    check("a fixture whose body pattern does not read its own example: ValueError (no rule built; the proxy "
          "would run tags OFF), naming doorbell-ring", not built and "doorbell-ring" in err, built or err)

    # the six near-misses + the preface-less form, through the rule AND the classifier
    misses = {
        "web-bridge from-name": ring_group("nm1", from_name="web-bridge-7a"),
        "sunrise ringer": ring_group("nm2", from_name="sunrise-ringer"),
        "unwrapped ring (body only)": [user(ring_body(ids="nm3")), assistant("Noted (nm3).")],
        "ring + one appended human sentence": ring_bundled_group("nm4"),
        "a different tail": ring_group("nm5", tail="\nThis came from a peer session. Act on it."),
        "preface-less form": ring_group("nm7", preface=""),
    }
    verdicts = {k: rule.match_prompt(ft._text_only(g[0])) for k, g in misses.items()}
    check("rule.match_prompt: web-bridge, sunrise, unwrapped, preface-less -> no match; appended sentence -> bundled; "
          "different tail -> unrecognised-tail",
          verdicts["web-bridge from-name"] == (None, 0) and verdicts["sunrise ringer"] == (None, 0)
          and verdicts["unwrapped ring (body only)"] == (None, 0) and verdicts["preface-less form"] == (None, 0)
          and verdicts["ring + one appended human sentence"] == ("bundled", 0)
          and verdicts["a different tail"] == ("unrecognised-tail", 0), verdicts)
    mid = [user("run the check"), {"role": "assistant", "content": [tool_use("toolu_mid2", "Bash", command="true")]}]
    mid += ring_with_tool_result_group("nm6", "toolu_mid2")
    check("a ring beside a tool_result: the page is not text-only (_text_only None) and is never a group start",
          ft._text_only(mid[2]) is None and not ft._legal_start(mid[2]))
    raw = slab(2)
    for g in misses.values():
        raw += g
    raw += mid + ring_group("real1") + ring_group("real2") + event("go")
    d, wire = turn(t, raw, validate=VALIDATE)
    check("classifier on the seven near-misses + two real rings: 2 matches (the real ones), 1 removed, "
          f"wire = raw - 2 ({len(raw) - 2})",
          len(d.matches) == 2 and len(d.removed) == 1 and wire is not None and len(wire) == len(raw) - 2,
          (len(d.matches), len(d.removed), wire and len(wire)))
    check("every near-miss is still on the wire (by identity), the second real ring too; the first real ring is not",
          all(on_wire(wire, g[0]) for g in misses.values()) and on_wire(wire, mid[2]) and on_wire(wire, raw[-3])
          and not on_wire(wire, raw[-5]))
    check("counted: web-bridge + sunrise = 2 doorbell-ring-unsourced, the different tail = 1 "
          "doorbell-ring-unrecognised-tail; the bundled, unwrapped, preface-less, mid-turn rings count nothing",
          len(kinds_counted(d, UNSOURCED)) == 2 and len(kinds_counted(d, UNREC)) == 1 and len(d.counted) == 3
          and not d.kept, d.counted)
    check("ONE spelling of the counter: the module constant is 'doorbell-ring-unrecognised-tail' and the sidecar "
          "kind record uses it",
          UNREC == "doorbell-ring-unrecognised-tail" and t.state["kinds"].get(UNREC, {}).get("count") == 1
          and t.state["kinds"].get(UNSOURCED, {}).get("count") == 2, list(t.state["kinds"]))
    check("the unrecognised-tail ring: a `kept` tag row naming the counter and the page key; NO discard row for it",
          any(UNREC in r["note"] and f"key={key_of(raw, idx(raw, misses['a different tail'][0]))}" in r["note"]
              for r in rows.tags("kept"))
          and len(rows.tags("discard")) == 1, [r["note"][:120] for r in rows.of("tag")])

    # three unrecognised-tail rings -> counter 3, alarm ring-tail-unrecognised naming re-capture
    ta, _, rows_a, alarms_a = make("t2-alarm")
    odd = "\nThis came from another Claude session (new harness wording, v-next)."
    raw3 = slab(2) + ring_group("u1", tail=odd) + ring_group("u2", tail=odd) + ring_group("u3", tail=odd) + event("go")
    d3, w3 = turn(ta, raw3, validate=VALIDATE)
    check("three different-tail rings: nothing matched, nothing removed (wire None), counter count == 3",
          not d3.matches and w3 is None and ta.state["kinds"].get(UNREC, {}).get("count") == 3,
          (d3.matches, w3, ta.state["kinds"].get(UNREC)))
    al = [a for a in alarms_a.raised if a[0] == ft.RING_TAIL_ALARM]
    check("the alarm `ring-tail-unrecognised` raised once, counter named, count 3, the step says re-capture",
          len(al) == 1 and al[0][1].get("counter") == UNREC and al[0][1].get("count") == 3
          and "re-capture" in al[0][1].get("step", ""), alarms_a.raised)
    turn(ta, raw3, validate=VALIDATE)
    check("the identical request again: the counter stays 3 (pages not new), no second alarm",
          ta.state["kinds"][UNREC]["count"] == 3 and len([a for a in alarms_a.raised if a[0] == ft.RING_TAIL_ALARM]) == 1)

    # CONTROL 1: a loose from-name regex (any from-name) -- must FAIL (the web-bridge ring is removed)
    tc, _, _, _ = make("t2-loose")
    needle = 'hacs-ringer-[0-9a-f]{2}(-[0-9a-f]+)?'
    assert needle in FORM["open_tag_pattern"]
    loose_open = FORM["open_tag_pattern"].replace(needle, '[^"]+')
    tc.rules["doorbell-ring"].prefix_re = re.compile(re.escape(PREFACE) + loose_open + FORM["body_pattern"] + close_re)
    rawc = slab(2) + ring_group("wb1", from_name="web-bridge-7a") + ring_group("wb2", from_name="web-bridge-7a") + event("go")
    dc, wc = turn(tc, rawc, validate=VALIDATE)
    check("CONTROL (must fail the claim): the loose regex matches the web-bridge rings and removes one",
          len(dc.matches) == 2 and wc is not None and len(wc) == len(rawc) - 2, (len(dc.matches), wc and len(wc)))

    # CONTROL 2: an optional tail -- must FAIL (the different-tail ring matches and is removed)
    tc2, _, rows_c2, _ = make("t2-opttail")

    def planted_match_once(self, text):
        m = self.prefix_re.match(text)
        return (len(text), "ok") if m else (0, None)             # PLANTED: any tail is fine

    r2 = tc2.rules["doorbell-ring"]
    r2._match_once = types.MethodType(planted_match_once, r2)
    rawc2 = slab(2) + ring_group("ot1", tail=odd) + ring_group("ot2", tail=odd) + event("go")
    dc2, wc2 = turn(tc2, rawc2, validate=VALIDATE)
    check("CONTROL (must fail the claim): with an optional tail the different-tail ring is matched and REMOVED, "
          "no unrecognised-tail counter",
          len(dc2.matches) == 2 and wc2 is not None and len(wc2) == len(rawc2) - 2 and not dc2.counted
          and UNREC not in tc2.state["kinds"], (len(dc2.matches), wc2 and len(wc2), dc2.counted))

    # =========================================================================================
    print("T2 (sequential arrival): a ring that arrived as the EVENT is counted / kept on the NEXT request")
    # =========================================================================================
    # The production path: the ring arrives as the trailing event (never examined: the trailing
    # group is the event), its page is marked seen at H4; on the next request the group is closed
    # history but its page is no longer new. Counters and kept rows must be recorded once per
    # page key, like fires, or the rule goes dark with no alarm and a found-mail heartbeat leaves
    # no `kept` row (stage 1 review, high #1).
    def deliver_sequentially(t, groups, hist=None):
        """Each group arrives as the event (its first page alone, then page by page as the turn
        runs), then is closed history under the next event. -> (the last decision, the history)."""
        hist, d = list(hist if hist is not None else slab(3)), None  # 6 pages: FULL from the first request
        for g in groups:
            for cut in range(1, len(g), 2):                          # the turn in flight: user, +tool pair, ...
                d, _ = turn(t, hist + g[:cut], validate=VALIDATE)
            hist = hist + g
            d, _ = turn(t, hist + event("go"), validate=VALIDATE)   # closed history, pages already seen
        return d, hist

    ts, _, rows_s, alarms_s = make("t2-seq")
    g1 = ring_group("sq1", tail=odd)
    d_ev, _ = turn(ts, slab(3) + [g1[0]], validate=VALIDATE)
    check("event request: the different-tail ring is the trailing event: nothing counted, nothing recorded, page marked seen",
          not d_ev.counted and UNREC not in ts.state["kinds"] and 6 in d_ev.new_idx
          and ts.state["ledger"][d_ev.owner]["counts"].get(d_ev.hashes[-1]) == 1,
          (d_ev.counted, list(ts.state["kinds"])))
    d_h, _ = turn(ts, slab(3) + g1 + event("go"), validate=VALIDATE)
    ring_key = key_of(slab(3) + g1 + event("go"), 6)
    check("history request: the closed group is examined, its page is NOT new, yet doorbell-ring-unrecognised-tail count == 1",
          kinds_counted(d_h, UNREC) == [ring_key] and 6 not in d_h.new_idx
          and ts.state["kinds"].get(UNREC, {}).get("count") == 1 and ts.state["kinds"][UNREC]["keys"] == [ring_key],
          (d_h.counted, d_h.new_idx, ts.state["kinds"].get(UNREC)))
    check("one `kept` tag row naming the counter and the page key; no alarm yet",
          sum(UNREC in r["note"] and f"key={ring_key}" in r["note"] for r in rows_s.tags("kept")) == 1
          and not alarms_s.raised, [r["note"][:120] for r in rows_s.tags("kept")])
    turn(ts, slab(3) + g1 + event("go"), validate=VALIDATE)
    check("the identical history request again: count stays 1 (key already counted), still one kept row",
          ts.state["kinds"][UNREC]["count"] == 1 and len(rows_s.tags("kept")) == 1)
    d_3, hist3 = deliver_sequentially(ts, [ring_group("sq2", tail=odd), ring_group("sq3", tail=odd)], hist=slab(3) + g1)
    al_s = [a for a in alarms_s.raised if a[0] == ft.RING_TAIL_ALARM]
    check("two more rings delivered sequentially: count == 3, the alarm `ring-tail-unrecognised` raised once after the third, "
          "three kept rows", ts.state["kinds"][UNREC]["count"] == 3 and len(al_s) == 1 and al_s[0][1].get("counter") == UNREC
          and al_s[0][1].get("count") == 3 and len(rows_s.tags("kept")) == 3,
          (ts.state["kinds"][UNREC], alarms_s.raised))
    check("the last history request's d.counted names all three keys, each already in the counter's keys[]",
          sorted(kinds_counted(d_3, UNREC)) == sorted(ts.state["kinds"][UNREC]["keys"]) and len(d_3.counted) == 3,
          (d_3.counted, ts.state["kinds"][UNREC]["keys"]))

    # the found-mail keepalive, sequentially: prompt as the event, the two tool pairs in flight, then closed history
    tk, _, rows_k, _ = make("t2-seq-kept")
    ka = keepalive_found_mail_group()
    d_k, hist_k = deliver_sequentially(tk, [ka])
    ka_key = key_of(hist_k + event("go"), 6)
    check("found-mail keepalive delivered sequentially: d.kept names the reason, page not new, ONE kept row "
          "`kept: keepalive-check found something`, the kind record's kept[] has one timestamp, count 0",
          [(k, key) for k, key, _ in d_k.kept] == [("keepalive-check", ka_key)] and 6 not in d_k.new_idx
          and len([r for r in rows_k.tags("kept") if "kept: keepalive-check found something" in r["note"]
                   and f"key={ka_key}" in r["note"]]) == 1
          and len(tk.state["kinds"]["keepalive-check"]["kept"]) == 1 and tk.state["kinds"]["keepalive-check"]["count"] == 0
          and tk.state["kinds"]["keepalive-check"]["kept_keys"] == [ka_key],
          (d_k.kept, d_k.new_idx, [r["note"][:120] for r in rows_k.tags("kept")], tk.state["kinds"].get("keepalive-check")))
    turn(tk, hist_k + event("go"), validate=VALIDATE)
    check("the identical request again: still one kept row, one kept timestamp (key already kept)",
          len(rows_k.tags("kept")) == 1 and len(tk.state["kinds"]["keepalive-check"]["kept"]) == 1)

    # CONTROL: the OLD condition (record only when the group's page is NEW in this request) -- must FAIL:
    # the same sequential deliveries record nothing: no count, no alarm, no kept row.
    class OldCondition(ft.Tags):
        def _mark(self, d):
            new, saved = set(d.new_idx), (d.counted, d.kept)                               # PLANTED: the old gate
            d.counted = [(c, k) for c, k in d.counted if k and d.keys.index(k) in new]
            d.kept = [(kind, k, w) for kind, k, w in d.kept if k and d.keys.index(k) in new]
            try:
                return super()._mark(d)
            finally:
                d.counted, d.kept = saved                                                  # the decision reads as classified

    to, _, rows_o, alarms_o = make("t2-seq-old", cls=OldCondition)
    d_o, hist_o = deliver_sequentially(to, [ring_group("oq1", tail=odd), ring_group("oq2", tail=odd),
                                            ring_group("oq3", tail=odd), keepalive_found_mail_group()])
    check("CONTROL (must fail the claim): under the old new-page condition, three different-tail rings and a found-mail "
          "keepalive delivered sequentially record NOTHING: counter absent, alarms [], kept rows 0, though d.counted/d.kept name them",
          len(d_o.counted) == 3 and len(d_o.kept) == 1 and UNREC not in to.state["kinds"] and not alarms_o.raised
          and not rows_o.tags("kept") and not to.state["kinds"].get("keepalive-check", {}).get("kept"),
          (d_o.counted, d_o.kept, to.state["kinds"].get(UNREC), alarms_o.raised, len(rows_o.tags("kept"))))
    to2, _, rows_o2, alarms_o2 = make("t2-seq-old-fresh", cls=OldCondition)
    turn(to2, hist_o + event("go"), validate=VALIDATE)
    check("CONTROL is the old behaviour, not a broken plant: the same final history through a FRESH ledger in ONE request "
          "counts 3, alarms once, writes 4 kept rows",
          to2.state["kinds"].get(UNREC, {}).get("count") == 3
          and len([a for a in alarms_o2.raised if a[0] == ft.RING_TAIL_ALARM]) == 1 and len(rows_o2.tags("kept")) == 4,
          (to2.state["kinds"].get(UNREC), alarms_o2.raised, len(rows_o2.tags("kept"))))

    # =========================================================================================
    print("T3: whole closed groups only; the most recent instance of each kind stays; identity; zero drops")
    # =========================================================================================
    t, data, rows, alarms = make("t3")
    rings = [ring_group("h1"), ring_group("h2", "email"), ring_group("h3"), ring_group("h4", "email"),
             ring_group("h5"), ring_group("h6"), ring_group("h7")]
    rd, bn = ring_read_group("rd"), ring_bundled_group("bn")
    wb, sr = ring_group("wb", from_name="web-bridge-3f"), ring_group("sr", from_name="sunrise-ringer")
    can1, can2 = canary_group("canary-amber-fox-4242"), canary_group("canary-blue-owl-1717")
    la1, la2 = launch_group(0), launch_group(1)
    ka1, ka2 = keepalive_group(), keepalive_group()
    rearm, twotools = keepalive_rearmed_group(), keepalive_two_tools_group()
    midturn = [user("run the check"), {"role": "assistant", "content": [tool_use("toolu_mid", "Bash", command="true")]}]
    midturn += ring_with_tool_result_group("mid", "toolu_mid")
    final = event(ring_text(ring_body(ids="final")))
    raw = slab(3)
    for g in rings + [rd, bn, wb, sr, can1, can2, la1, la2, ka1, ka2, rearm, twotools, midturn, final]:
        raw += g
    d, wire = turn(t, raw, validate=VALIDATE)
    check("13 kind matches (7 rings, 2 canaries, 2 launches, 2 keepalives); 9 groups / 20 pages removed; "
          f"wire = raw - 20 ({len(raw) - 20})",
          len(d.matches) == 13 and len(d.removed) == 9 and removed_pages(d) == 20
          and wire is not None and len(wire) == len(raw) - 20,
          (len(d.matches), len(d.removed), removed_pages(d), wire and len(wire)))
    check("the most recent instance of EACH kind stays (by identity): h7, the second canary, the Windows launch, "
          "the second keepalive", all(on_wire(wire, g[0]) for g in (rings[6], can2, la2, ka2)))
    check("the earlier instances left: h1..h6, the first canary, the Linux launch, the first keepalive (whole groups: "
          "no page of a removed group is on the wire)",
          all(not on_wire(wire, p) for g in rings[:6] + [can1, la1, ka1] for p in g)
          and all(not on_wire(wire, raw[j]) for m in d.removed for j in range(m["start"], m["end"])))
    check("resident_key per kind in the sidecar == the page key of the instance left on the wire",
          all(t.state["kinds"][k]["resident_key"] == key_of(raw, idx(raw, g[0]))
              for k, g in (("doorbell-ring", rings[6]), ("chassis-canary", can2), ("chassis-launch", la2),
                           ("keepalive-check", ka2))),
          {k: t.state["kinds"][k]["resident_key"] for k in ft.BUILTIN_KINDS})
    check("never removed: ring + hacs read (reply used a tool), the bundled ring, web-bridge, sunrise, the re-armed "
          "keepalive, the two-tools keepalive, the mid-turn ring beside its tool_result, the event (a ring)",
          all(on_wire(wire, g[0]) for g in (rd, bn, wb, sr, rearm, twotools)) and on_wire(wire, midturn[2])
          and wire[-1] is raw[-1])
    check("every element of the wire IS an element of the raw list (nothing inserted, rewritten or synthesised)",
          identity_ok(wire, raw))
    check("server.py's _validate_tool_pairs drops zero (every tool_result's tool_use is on the wire)",
          len(VALIDATE(wire)) == len(wire), (len(VALIDATE(wire)), len(wire)))
    check("roles alternate on the wire; the raw list is untouched (its length and every page's content)",
          alternates(wire) and len(raw) == 6 + 14 + 4 + 2 + 2 + 2 + 4 + 4 + 8 + 6 + 4 + 4 + 1
          and raw[-1]["content"][0]["text"].startswith(PREFACE))
    kept_reasons = {k: why for k, _, why in d.kept}
    check("three `kept` reasons: ring reply used a tool; keepalive re-armed (run_in_background); a second tool",
          len(d.kept) == 3 and "reply used a tool" in kept_reasons.get("doorbell-ring", "")
          and any("re-armed" in w for k, _, w in d.kept if k == "keepalive-check")
          and any("second tool" in w for k, _, w in d.kept if k == "keepalive-check"), d.kept)
    check("web-bridge and sunrise counted doorbell-ring-unsourced (2), nothing else counted",
          len(kinds_counted(d, UNSOURCED)) == 2 and len(d.counted) == 2, d.counted)
    check("kind counts: doorbell-ring 7, chassis-canary 2, chassis-launch 2, keepalive-check 2 (fires include the resident)",
          {k: t.state["kinds"][k]["count"] for k in ft.BUILTIN_KINDS} == {"doorbell-ring": 7, "chassis-canary": 2,
                                                                          "chassis-launch": 2, "keepalive-check": 2},
          {k: t.state["kinds"][k]["count"] for k in ft.BUILTIN_KINDS})
    check("9 `tag` discard rows, one per removed group, each naming the kind and the page key",
          len(rows.tags("discard")) == 9
          and all(any(f"kind={m['kind']} key={m['key']}" in r["note"] for r in rows.tags("discard")) for m in d.removed))
    # the trailing group is never removed even when it is a closed ring with an assistant final turn
    raw_t = slab(2) + ring_group("ta") + ring_group("tb") + ring_group("tc")
    d_t, w_t = turn(t, raw_t, validate=VALIDATE)
    check("a request ending in an assistant turn: the trailing ring group (tc) is the event, never matched; "
          "tb is the resident, only ta leaves; the final turn is unchanged",
          len(d_t.matches) == 2 and len(d_t.removed) == 1 and w_t is not None and w_t[-1] is raw_t[-1]
          and on_wire(w_t, raw_t[-2]) and on_wire(w_t, raw_t[-4]) and not on_wire(w_t, raw_t[-6]),
          (len(d_t.matches), len(d_t.removed)))

    # CONTROL 1: a pair-only remover -- must FAIL (the first keepalive 4-group stays on the wire)
    class PairOnlyTags(ft.Tags):
        def resolve(self, d, current_messages, validate):
            d.matches = [m for m in d.matches if m["end"] - m["start"] == 2]   # PLANTED: pairs only
            return super().resolve(d, current_messages, validate)

    tc, _, _, _ = make("t3-pairs", PairOnlyTags)
    dc, wc = turn(tc, raw, validate=VALIDATE)
    check("CONTROL (must fail the claim): the pair-only remover leaves the first keepalive 4-group on the wire "
          "(16 pages removed, not 20)",
          wc is not None and on_wire(wc, ka1[0]) and len(wc) == len(raw) - 16, (wc and len(wc), on_wire(wc, ka1[0])))

    # CONTROL 2: "replace with a short pair" -- must FAIL the identity check
    class ReplacePairTags(ft.Tags):
        def resolve(self, d, current_messages, validate):
            wire = super().resolve(d, current_messages, validate)
            if wire is None:
                return None
            m = min(d.removed, key=lambda m: m["start"])
            before = current_messages[m["start"] - 1]                 # the page before the group (on the wire)
            at = next(k for k, w in enumerate(wire) if w is before) + 1
            return wire[:at] + [user("[a ring was here]"), assistant("ok")] + wire[at:]      # PLANTED

    tc2, _, _, _ = make("t3-replace", ReplacePairTags)
    dc2, wc2 = turn(tc2, raw, validate=VALIDATE)
    check("CONTROL (must fail the claim): the synthesised stand-in pair FAILS `every wire element is a raw element`",
          wc2 is not None and not identity_ok(wc2, raw) and alternates(wc2), (wc2 and len(wc2), identity_ok(wc2, raw)))

    # =========================================================================================
    print("T32: a group that found something is not the kind; it stays, uncounted, with a `kept` row")
    # =========================================================================================
    t, data, rows, alarms = make("t32")
    ka_plain1, ka_plain2 = keepalive_group(), keepalive_group()
    ka_mail = keepalive_found_mail_group()
    ka_mentions = keepalive_group(reply="Lupo's mail arrived, reading it")
    ka_long = keepalive_group(reply="Keepalive fresh. " + "Also, for the record, nothing else happened. " * 8)
    r_found = ring_group("rf", reply="You have 1 new message from Lupo; reading it now.")
    raw = slab(2) + ka_plain1 + ka_plain2 + ka_mail + ka_mentions + ka_long + ring_group("r1") + r_found + ring_group("r3") + event("go")
    d, wire = turn(t, raw, validate=VALIDATE)
    check("found-mail (stat then hacs read), mentions-mail, long reply, the ring that found a message: none matched, "
          "all four on the wire", not any(m["start"] == idx(raw, g[0]) for m in d.matches for g in (ka_mail, ka_mentions, ka_long, r_found))
          and all(on_wire(wire, g[0]) for g in (ka_mail, ka_mentions, ka_long, r_found)))
    check("the plain keepalive beside them IS removed (the rule still works): plain1 gone, plain2 resident; r1 gone, r3 resident; "
          f"wire = raw - 6 ({len(raw) - 6})",
          wire is not None and len(wire) == len(raw) - 6 and not on_wire(wire, ka_plain1[0]) and on_wire(wire, ka_plain2[0])
          and not on_wire(wire, raw[idx(raw, r_found[0]) - 2]) and on_wire(wire, raw[-3]), wire and len(wire))
    check("kind counts unchanged by the found ones: keepalive-check 2, doorbell-ring 2",
          t.state["kinds"]["keepalive-check"]["count"] == 2 and t.state["kinds"]["doorbell-ring"]["count"] == 2,
          {k: v.get("count") for k, v in t.state["kinds"].items()})
    reasons = sorted(why for _, _, why in d.kept)
    check("four `kept` reasons, each saying WHY: a second tool, reply mentions 'mail', reply > 240 chars, reply mentions 'new message'",
          len(d.kept) == 4 and any("second tool" in w for w in reasons) and any("mentions 'mail'" in w for w in reasons)
          and any("chars > 240" in w for w in reasons) and any("mentions 'new message'" in w for w in reasons), reasons)
    kept_rows = rows.tags("kept")
    check("four `tag` rows `kept: <kind> found something (<reason>)`, provenance rule:<kind>",
          len(kept_rows) == 4 and all("found something (" in r["note"] and "provenance=rule:" in r["note"] for r in kept_rows)
          and sum("kept: keepalive-check" in r["note"] for r in kept_rows) == 3
          and sum("kept: doorbell-ring" in r["note"] for r in kept_rows) == 1, [r["note"][:140] for r in kept_rows])
    check("the kind records carry the kept timestamps (3 keepalive, 1 ring)",
          len(t.state["kinds"]["keepalive-check"].get("kept", [])) == 3 and len(t.state["kinds"]["doorbell-ring"].get("kept", [])) == 1)
    turn(t, raw, validate=VALIDATE)
    check("the identical request again: counts still 2/2, still four kept rows (pages not new)",
          t.state["kinds"]["keepalive-check"]["count"] == 2 and t.state["kinds"]["doorbell-ring"]["count"] == 2
          and len(rows.tags("kept")) == 4)

    # CONTROL: a matcher that ignores the reply and the tool_result -- must FAIL (found-mail removed)
    tc, _, _, _ = make("t32-control")
    tc.rules["keepalive-check"].reply_ok = lambda messages, s, e: (True, None)          # PLANTED
    dc, wc = turn(tc, raw, validate=VALIDATE)
    check("CONTROL (must fail the claim): ignoring the reply, keepalive_found_mail is matched and REMOVED from the wire",
          wc is not None and not on_wire(wc, ka_mail[0]) and any(m["start"] == idx(raw, ka_mail[0]) for m in dc.removed),
          (wc and len(wc), on_wire(wc, ka_mail[0])))

    # =========================================================================================
    print("T33: two byte-identical copies in one message are the kind; two copies + text, or two bodies, are bundled")
    # =========================================================================================
    t, data, rows, alarms = make("t33")
    ka_double = keepalive_double_group()
    ka_plain = keepalive_group()
    ka_double_text = keepalive_double_group(extra="\nalso: what time is it?")
    RT = ring_text(ring_body(ids="dd"))
    ring_double = [user(RT + "\n" + RT), assistant("Noted twice (dd).")]
    ring_later = ring_group("later")
    ring_two_bodies = [user(ring_text(ring_body(ids="x1")) + "\n" + ring_text(ring_body("email", ids="x2"))),
                       assistant("Noted (x1, x2).")]
    raw = slab(2) + ka_double + ka_plain + ka_double_text + ring_double + ring_later + ring_two_bodies + event("go")
    d, wire = turn(t, raw, validate=VALIDATE)
    dbl = [m for m in d.matches if m["start"] == idx(raw, ka_double[0])]
    rdbl = [m for m in d.matches if m["start"] == idx(raw, ring_double[0])]
    check("the keepalive double matches with copies == 2 and leaves the wire (the plain one after it is resident)",
          len(dbl) == 1 and dbl[0]["copies"] == 2 and not on_wire(wire, ka_double[0]) and on_wire(wire, ka_plain[0]), dbl)
    check("the ring double matches with copies == 2 and leaves; the later ring is resident",
          len(rdbl) == 1 and rdbl[0]["copies"] == 2 and not on_wire(wire, ring_double[0]) and on_wire(wire, ring_later[0]), rdbl)
    check("kind records: keepalive-check count 2 / copies 3; doorbell-ring count 2 / copies 3 (one fire each for a double)",
          (t.state["kinds"]["keepalive-check"]["count"], t.state["kinds"]["keepalive-check"]["copies"]) == (2, 3)
          and (t.state["kinds"]["doorbell-ring"]["count"], t.state["kinds"]["doorbell-ring"]["copies"]) == (2, 3),
          {k: (v["count"], v["copies"]) for k, v in t.state["kinds"].items()})
    check("two copies + a sentence, and two DIFFERENT ring bodies: bundled -> on the wire, not matched, not counted, no kept row",
          on_wire(wire, ka_double_text[0]) and on_wire(wire, ring_two_bodies[0])
          and not any(m["start"] in (idx(raw, ka_double_text[0]), idx(raw, ring_two_bodies[0])) for m in d.matches)
          and not d.counted and not d.kept and not rows.tags("kept"), (d.counted, d.kept))
    check("the module reads both as 'bundled' (recognised + anything else)",
          t.rules["keepalive-check"].match_prompt(ft._text_only(ka_double_text[0])) == ("bundled", 0)
          and t.rules["doorbell-ring"].match_prompt(ft._text_only(ring_two_bodies[0])) == ("bundled", 0))
    check(f"wire = raw - 6 (a 4-group and a 2-group left; {len(raw) - 6}), identity holds, zero drops, alternation",
          wire is not None and len(wire) == len(raw) - 6 and identity_ok(wire, raw) and len(VALIDATE(wire)) == len(wire)
          and alternates(wire), wire and len(wire))

    # CONTROL: an exact-single-prompt matcher -- must FAIL (the double stays on the wire)
    tc, _, _, _ = make("t33-control")
    rk = tc.rules["keepalive-check"]
    rk.match_prompt = lambda text: ("ok", 1) if text in rk.exact_texts else (None, 0)       # PLANTED
    dc, wc = turn(tc, raw, validate=VALIDATE)
    check("CONTROL (must fail the claim): the exact-single matcher leaves the keepalive double on the wire, "
          "keepalive count 1",
          on_wire(wc, ka_double[0]) and tc.state["kinds"]["keepalive-check"]["count"] == 1,
          (on_wire(wc, ka_double[0]), tc.state["kinds"]["keepalive-check"].get("count")))

    # =========================================================================================
    print("T34': the chassis kinds; source_prefix is PER KIND; unrecognised chassis shapes are kept and counted")
    # =========================================================================================
    t, data, rows, alarms = make("t34")
    la_linux, la_win = launch_group(0), launch_group(1)
    la_rearm = launch_group(0, rearm=True)
    la_wrapped = [user(ring_text(body=LAUNCH_TEXTS[0])), assistant("Launched (wrapped).")]
    c1, c2 = canary_group("canary-amber-fox-4242"), canary_group("canary-blue-owl-1717")
    c_unwrapped = [user(canary_text("canary-green-elk-9001", wrapped=False)), assistant("canary-green-elk-9001")]
    c_webbridge = canary_group("canary-red-hen-3030", from_name="web-bridge-1")
    c_badtail = canary_group("canary-gold-ram-5050", tail="\nAn unknown harness tail.")
    raw = slab(2) + la_linux + la_win + la_rearm + la_wrapped + c1 + c2 + c_unwrapped + c_webbridge + c_badtail + event("go")
    d, wire = turn(t, raw, validate=VALIDATE)
    check("chassis-launch: both text variants are the kind (plain, no wrapper); the Linux one leaves, the Windows one is resident",
          [m["kind"] for m in d.matches if m["start"] in (idx(raw, la_linux[0]), idx(raw, la_win[0]))] == ["chassis-launch"] * 2
          and not on_wire(wire, la_linux[0]) and on_wire(wire, la_win[0]))
    check("chassis-canary: the wrapped body with the ring's source and tail is the kind; the first leaves, the second is resident",
          [m["kind"] for m in d.matches if m["start"] in (idx(raw, c1[0]), idx(raw, c2[0]))] == ["chassis-canary"] * 2
          and not on_wire(wire, c1[0]) and on_wire(wire, c2[0]))
    check(f"4 matches, 2 removed, wire = raw - 4 ({len(raw) - 4}); identity, zero drops, alternation",
          len(d.matches) == 4 and len(d.removed) == 2 and wire is not None and len(wire) == len(raw) - 4
          and identity_ok(wire, raw) and len(VALIDATE(wire)) == len(wire) and alternates(wire),
          (len(d.matches), len(d.removed), wire and len(wire)))
    check("a launch whose reply re-arms (Cairn's rewrite), a launch text INSIDE a wrapper, a canary body with NO wrapper, "
          "a canary with an unknown tail: all four on the wire, counted chassis-kind-unrecognised",
          all(on_wire(wire, g[0]) for g in (la_rearm, la_wrapped, c_unwrapped, c_badtail))
          and sorted(kinds_counted(d, CHASSIS_UNREC)) == sorted(key_of(raw, idx(raw, g[0]))
                                                                for g in (la_rearm, la_wrapped, c_unwrapped, c_badtail)),
          d.counted)
    check("a web-bridge canary is doorbell-ring-unsourced (not a chassis shape), on the wire",
          kinds_counted(d, UNSOURCED) == [key_of(raw, idx(raw, c_webbridge[0]))] and on_wire(wire, c_webbridge[0]))
    check("sidecar: chassis-kind-unrecognised count 4, the alarm raised (>= 3 in the window) naming that counter",
          t.state["kinds"][CHASSIS_UNREC]["count"] == 4
          and any(a[0] == ft.RING_TAIL_ALARM and a[1].get("counter") == CHASSIS_UNREC for a in alarms.raised),
          (t.state["kinds"].get(CHASSIS_UNREC), alarms.raised))
    det = t.health()["rule_detail"]
    check("/health.tags.rule_detail: source_prefix PER KIND -- ring and canary 'hacs-ringer-' (wrapped), launch and "
          "keepalive None (plain); keepalive reply_tools one-bash-stat; ring/canary tail_version from the fixture",
          det["doorbell-ring"]["source_prefix"] == "hacs-ringer-" and det["doorbell-ring"]["wrapped"]
          and det["chassis-canary"]["source_prefix"] == "hacs-ringer-" and det["chassis-canary"]["wrapped"]
          and det["chassis-launch"]["source_prefix"] is None and not det["chassis-launch"]["wrapped"]
          and det["keepalive-check"]["source_prefix"] is None and det["keepalive-check"]["reply_tools"] == "one-bash-stat"
          and det["doorbell-ring"]["tail_version"] == TAIL_VERSION == det["chassis-canary"]["tail_version"]
          and set(t.health()["rules"]) == set(ft.BUILTIN_KINDS), det)
    ch_bad = copy.deepcopy(CHASSIS)
    ch_bad["kinds"]["chassis-launch"]["wrapped"] = True
    try:
        ft.Tags(fx.block_for(root), str(root / "t34-badchassis"), flush_seconds=0, chassis=ch_bad)
        built = True
    except ValueError as e:
        built, err = False, str(e)
    check("a chassis fixture claiming a wrapper for the launch is refused (ValueError naming chassis-launch)",
          not built and "chassis-launch" in err, built or err)
    check("the keepalive prompt is the mind's exact text from the block (Forge C1): plain, no source_prefix, one-bash-stat",
          t.rules["keepalive-check"].exact_texts == [fx.KEEPALIVE["prompt"]] and not t.rules["keepalive-check"].wrapped
          and t.rules["keepalive-check"].source_prefix is None and t.rules["keepalive-check"].reply_tools == "one-bash-stat")
    tnk, _, _, _ = make("t34-nokeepalive", block={"enabled": True, "kill_switch": fx.block_for(root)["kill_switch"]})
    check("without a keepalive-check rule in the block the kind is not ruled: /health.rules lists three",
          set(tnk.health()["rules"]) == {"doorbell-ring", "chassis-canary", "chassis-launch"}, tnk.health()["rules"])

    # CONTROL: one source_prefix for all kinds (a WRAPPED launch rule) -- must FAIL (the wrapped launch is removed)
    tc, _, _, _ = make("t34-control")
    tc.rules["chassis-launch"] = ft.Rule("chassis-launch", wrapped=True, source_prefix="hacs-ringer-",      # PLANTED
                                         prefix_re=ft.wrapper_regex(FORM, re.escape(LAUNCH_TEXTS[0]) + "\n", close_re,
                                                                    "hacs-ringer-"),
                                         tails=ft.harness_tails(FORM))
    rawc = slab(2) + [user(ring_text(body=LAUNCH_TEXTS[0])), assistant("L1")] + [user(ring_text(body=LAUNCH_TEXTS[0])), assistant("L2")] + event("go")
    dc, wc = turn(tc, rawc, validate=VALIDATE)
    check("CONTROL (must fail the claim): a launch rule that shares the ring's wrapper matches the wrapped launch text "
          "and removes one",
          len(dc.matches) == 2 and wc is not None and len(wc) == len(rawc) - 2 and not dc.counted,
          (len(dc.matches), wc and len(wc), dc.counted))

    # =========================================================================================
    print("T2t: the third ring body (telegram) is the ring kind; an unknown channel (sms) is kept")
    # =========================================================================================
    # Cairn's exact body text, inside the captured preface / open tag / close tag / harness tail
    TG_BODY = ("[doorbell] telegram: 2 new message(s) from cairn-2001, lupo. "
               "Read with: read_message refs tg-1 tg-2. Answering is your choice.")
    SMS_BODY = TG_BODY.replace("[doorbell] telegram:", "[doorbell] sms:")
    check("the fixture's channel list is explicit: (hacs|email|telegram), no wildcard",
          "(hacs|email|telegram)" in FORM["body_pattern"] and "[a-z]" not in FORM["body_pattern"].split(":")[0])

    def tg_group(tag, body=TG_BODY):
        return [user(ring_text(body=body)), assistant(f"Noted ({tag}).")]

    tt, _, rows_t, _ = make("t2t")
    rt = tt.rules["doorbell-ring"]
    check("rule.match_prompt: the telegram ring -> ('ok', 1); the sms near-miss -> (None, 0)",
          rt.match_prompt(ring_text(body=TG_BODY)) == ("ok", 1) and rt.match_prompt(ring_text(body=SMS_BODY)) == (None, 0),
          (rt.match_prompt(ring_text(body=TG_BODY)), rt.match_prompt(ring_text(body=SMS_BODY))))
    tg1, tg2, sms1 = tg_group("tg1"), tg_group("tg2"), tg_group("sms1", SMS_BODY)
    hacs1 = ring_group("h1")
    rawt = slab(2) + tg1 + sms1 + tg2 + event("go")
    dt, wt = turn(tt, rawt, validate=VALIDATE)
    check(f"two telegram rings + one sms near-miss: 2 matches, 1 closed group removed, wire = raw - 2 ({len(rawt) - 2})",
          len(dt.matches) == 2 and len(dt.removed) == 1 and wt is not None and len(wt) == len(rawt) - 2
          and removed_pages(dt) == 2, (len(dt.matches), len(dt.removed), wt and len(wt)))
    check("the OLDER telegram ring left whole (both pages); the most recent stays (by identity and page key); "
          "the sms ring and its reply stay",
          not on_wire(wt, tg1[0]) and not on_wire(wt, tg1[1]) and on_wire(wt, tg2[0]) and on_wire(wt, tg2[1])
          and on_wire(wt, sms1[0]) and on_wire(wt, sms1[1])
          and tt.state["kinds"]["doorbell-ring"]["resident_key"] == key_of(rawt, idx(rawt, tg2[0])),
          tt.state["kinds"].get("doorbell-ring"))
    check("every wire element IS a raw element, roles alternate, _validate_tool_pairs dropped nothing",
          identity_ok(wt, rawt) and alternates(wt) and VALIDATE(list(wt)) == wt)
    check("the sms ring is kept and falls to the existing wrapped-but-unrecognised fallback (counted "
          "doorbell-ring-unsourced, never removed); one discard row: the older telegram ring",
          dt.counted == [(UNSOURCED, key_of(rawt, idx(rawt, sms1[0])))] and not dt.kept
          and len(rows_t.tags("discard")) == 1, (dt.counted, dt.kept))
    # the telegram and hacs rings are one kind: a hacs ring after a telegram ring removes the telegram one
    th, _, _, _ = make("t2t-mixed")
    rawm = slab(2) + tg1 + hacs1 + event("go")
    dm, wm = turn(th, rawm, validate=VALIDATE)
    check("telegram then hacs: one kind, the telegram group removed, the hacs ring (most recent) kept",
          len(dm.matches) == 2 and not on_wire(wm, tg1[0]) and on_wire(wm, hacs1[0]), (len(dm.matches), wm and len(wm)))

    # CONTROL: the OLD (hacs|email) pattern planted -- must FAIL the removal claim (nothing removed)
    OLD_BODY = r"\[doorbell\] (hacs|email): \d+ new message\(s\) from [^\n]*\n"
    assert OLD_BODY != FORM["body_pattern"] and OLD_BODY == FORM["body_pattern"].replace("|telegram", "")
    tco, _, _, _ = make("t2t-oldpattern")
    tco.rules["doorbell-ring"].prefix_re = ft.wrapper_regex(FORM, OLD_BODY, close_re, "hacs-ringer-")    # PLANTED
    dco, wco = turn(tco, rawt, validate=VALIDATE)
    old_removed = wco is not None and not on_wire(wco, tg1[0])
    check("CONTROL (must fail the claim): with the OLD pattern the older telegram ring is NOT removed "
          "(no match, wire None; all three wrapped rings fall to doorbell-ring-unsourced, never doorbell-ring)",
          not old_removed and not dco.matches and wco is None
          and [c for c, _ in dco.counted] == [UNSOURCED] * 3 and "doorbell-ring" not in tco.state["kinds"],
          (len(dco.matches), wco and len(wco), dco.counted))

    # =========================================================================================
    print("human bodies in a ringer wrapper never match (ntfy bridge, touchagrams)")
    # =========================================================================================
    # A human's words (Lupo) arrive wrapped exactly like a ring: same preface, open tag,
    # from-name hacs-ringer-xx, close tag, harness tail. Only the BODY differs. Whatever
    # pattern is ever loosened, these must stay on the wire. Synthetic text after the prefix.
    HUMAN_BODIES = {
        "ntfy bridge": "[ntfy from Lupo's phone] test note",
        "touch, auto": "[touch, auto] hello",
        "record, touch": "[record, touch] hi",
        "mouse": "[mouse] x",
    }
    KINDS_TO_TRY = ("doorbell-ring", "chassis-canary", "chassis-launch", "keepalive-check")

    def human_group(label, body, n):
        return [user(ring_text(body=f"{body} {n}")), assistant(f"Noted ({label} {n}).")]

    th_, _, rows_h, _ = make("human-bodies")
    for label, body in HUMAN_BODIES.items():
        txt = ring_text(body=body)
        verdicts = {k: th_.rules[k].match_prompt(txt) for k in KINDS_TO_TRY if k in th_.rules}
        check(f"[{label}] no rule matches the wrapped human body ({', '.join(verdicts)})",
              len(verdicts) == len(KINDS_TO_TRY) and all(v[0] != "ok" and v[1] == 0 for v in verdicts.values()),
              verdicts)
    for label, body in HUMAN_BODIES.items():
        for ch in ("hacs", "email", "telegram"):
            check(f"[{label}] is not a {ch} ring body",
                  not re.match(FORM["body_pattern"], body + "\n") and f"[doorbell] {ch}:" not in body)
    ga = {l: human_group(l, b, 1) for l, b in HUMAN_BODIES.items()}
    gb = {l: human_group(l, b, 2) for l, b in HUMAN_BODIES.items()}
    rawh = slab(2)
    for l in HUMAN_BODIES:
        rawh += ga[l] + gb[l]
    rawh += event("go")
    dh, wh = turn(th_, rawh, validate=VALIDATE)
    check("eight human groups (two of each body, each a text-only reply): no match, no removal, "
          "no discard row, wire None (the raw request goes through untouched)",
          not dh.matches and not dh.removed and wh is None and not rows_h.tags("discard"),
          (len(dh.matches), len(dh.removed), wh and len(wh), len(rows_h.tags("discard"))))
    check("the honest bucket: all eight wrapped human bodies counted under doorbell-ring-unsourced, "
          "one per page key, nothing kept or counted elsewhere",
          sorted(kinds_counted(dh, UNSOURCED)) == sorted(key_of(rawh, idx(rawh, g[0]))
                                                          for l in HUMAN_BODIES for g in (ga[l], gb[l]))
          and len(dh.counted) == 8 and not dh.kept, (dh.counted, dh.kept))
    check("the sidecar agrees: doorbell-ring-unsourced count == 8; no ring or chassis kind record exists",
          th_.state["kinds"].get(UNSOURCED, {}).get("count") == 8
          and not any(k in th_.state["kinds"] for k in KINDS_TO_TRY), list(th_.state["kinds"]))

    # CONTROL: the ring body pattern loosened to any bracketed prefix, planted in-process on a
    # separate tagger (the module is never edited). Must FAIL the claim: human groups are removed.
    LOOSE_BODY = r"\[[^\]]+\][^\n]*\n"
    tcl, _, rows_cl, _ = make("human-bodies-loose")
    tcl.rules["doorbell-ring"].prefix_re = ft.wrapper_regex(FORM, LOOSE_BODY, close_re, "hacs-ringer-")   # PLANTED
    dcl, wcl = turn(tcl, rawh, validate=VALIDATE)
    check("CONTROL (must fail the claim): with the body pattern loosened to any bracketed prefix the human "
          "bodies match the ring rule and human groups are REMOVED from the wire",
          len(dcl.matches) == 8 and wcl is not None and len(wcl) < len(rawh)
          and len(rows_cl.tags("discard")) >= 1, (len(dcl.matches), wcl and len(wcl), len(rows_cl.tags("discard"))))

    # =========================================================================================
    print("T3p/T3s/T3m: a PRIVATE ring is never removed; a SET MEMBER is never removed; a ring is never a member")
    # =========================================================================================
    # Card T3: "a pinned, private or open-set group ... never removed". The pinned half is
    # test_tags_pin.py S5b. Here the private and set halves, through the op path a mind uses
    # (proxy/ferry_tag.py appends to the spool; the module consumes it in the request's locked
    # step), in the handler's order: classify -> consume -> resolve -> mark_seen.
    import subprocess as _sp

    def cli_q(data, *args):
        r = _sp.run([sys.executable, str(REPO / "proxy" / "ferry_tag.py"), "--data", str(data), *args],
                    capture_output=True, text=True, timeout=30)
        import _tags_proxy as tpq
        rc_, out = tpq.unasked(args, r.returncode, r.stdout + r.stderr)
        return rc_, tpq.queued_id(out) if rc_ == 0 else None

    def rcpt(data, oid):
        pth = Path(data) / "tags.receipts.jsonl"
        rs = [json.loads(x) for x in pth.read_text(encoding="utf-8").splitlines() if x.strip()] if pth.exists() else []
        return [r for r in rs if r.get("op_id") == oid]

    def cturn(t, messages, session="sess-t3p"):
        hashes = fx.hash_messages(messages)
        hd = {"x-claude-code-session-id": session}
        pl = fx.payload(messages)
        d = t.classify(messages, hashes, "/v1/messages?beta=true", hd, pl)
        t.consume(d, pl)
        w = t.resolve(d, messages, VALIDATE) if d.live else None
        t.mark_seen(d, 200)
        return d, w

    def archive_text(data):
        ad = Path(data) / "archive"
        return "\n".join(f.read_text(encoding="utf-8") for f in sorted(ad.glob("archive_*.jsonl"))) if ad.is_dir() else ""

    # -- private ------------------------------------------------------------------------------
    gp = [ring_group(f"pv{i}") for i in (1, 2, 3)]
    rawp = slab(3) + gp[0] + gp[1] + gp[2] + slab(1, "z") + event("go")
    tp_, dp, _, _ = make("t3-private")
    rc, oid = cli_q(dp, "add", "private", "--grep", "(ids: pv1)")
    check("T3p setup: `ferry_tag.py add private --grep '(ids: pv1)'` queued (exit 0)", rc == 0 and oid, rc)
    d3p, w3p = cturn(tp_, rawp)
    check("T3p setup: the private op is APPLIED at this request (receipt outcome applied)",
          any(r.get("outcome") == "applied" for r in rcpt(dp, oid)), rcpt(dp, oid))
    check("T3p: the PRIVATE ring pv1 is still a kind match but STAYS on the wire; pv2 (not private) leaves; pv3 resident; "
          "wire = raw - 2; every wire element IS a raw element",
          any(m["start"] == idx(rawp, gp[0][0]) for m in d3p.matches) and w3p is not None
          and on_wire(w3p, gp[0][0]) and on_wire(w3p, gp[0][1]) and not on_wire(w3p, gp[1][0])
          and on_wire(w3p, gp[2][0]) and len(w3p) == len(rawp) - 2 and identity_ok(w3p, rawp),
          (w3p and len(w3p), [m["start"] for m in d3p.removed]))
    check("T3p: pv1 is never discarded: removed[] holds only pv2, and pv1's text is nowhere in the archive "
          "(the kind's example is pv2, not the private ring)",
          [m["start"] for m in d3p.removed] == [idx(rawp, gp[1][0])]
          and "(ids: pv1)" not in archive_text(dp) and "(ids: pv2)" in archive_text(dp),
          [m["start"] for m in d3p.removed])
    # CONTROL: the same op, the same request, on a tagger whose private precedence is planted away
    # (an in-process object; the module is not edited). Must FAIL T3p: pv1 leaves the wire.
    tpc, dpc, _, _ = make("t3-private-control")
    rcc, oidc = cli_q(dpc, "add", "private", "--grep", "(ids: pv1)")
    tpc._private_keys = lambda: set()                                                   # PLANTED
    dpcd, wpc = cturn(tpc, rawp)
    check("CONTROL (must FAIL T3p): with private's precedence planted away the private ring pv1 is REMOVED "
          "(and pv2), although the op applied",
          rcc == 0 and any(r.get("outcome") == "applied" for r in rcpt(dpc, oidc)) and wpc is not None
          and not on_wire(wpc, gp[0][0]) and len(wpc) == len(rawp) - 4, (wpc and len(wpc)))

    # -- sets: a ring is never a member (DESIGN §3.5 "kinds and sets never meet") -------------
    ts_, ds_, _, _ = make("t3-set-ring")
    base = slab(3) + event("start")
    cturn(ts_, base)
    rc, oid_open = cli_q(ds_, "set", "open", "play")
    opened = base[:-1] + [user("start"), assistant("opening play")]
    cturn(ts_, opened + event("go"))
    gr = [ring_group(f"sr{i}") for i in (1, 2)]
    play = [user(f"play {i}: the party walks " + "on " * 30) for i in range(2)]
    raws = opened + event("go") + [assistant("going"), play[0], assistant("they walk")] + gr[0] + [play[1], assistant("they rest")] + gr[1] + event("next")
    d3s, w3s = cturn(ts_, raws)
    st_play = (ts_.state.get("sets") or {}).get("play") or {}
    member_keys = {k for g in (st_play.get("groups") or {}).values() for k in g.get("keys", [])}
    check("T3s setup: `set open play` applied; the set is open and auto-tagged the play groups that arrived after it",
          st_play.get("state") == "open" and key_of(raws, idx(raws, play[0])) in member_keys
          and key_of(raws, idx(raws, play[1])) in member_keys, (rc, rcpt(ds_, oid_open), st_play.get("state"), len(member_keys)))
    check("T3s: a ring that arrives while a set is open is NOT a member (kinds and sets never meet, DESIGN §3.5) "
          "and the older one LEAVES the wire (sr1 removed, sr2 resident): an open set does not shield rings",
          key_of(raws, idx(raws, gr[0][0])) not in member_keys and key_of(raws, idx(raws, gr[1][0])) not in member_keys
          and w3s is not None and not on_wire(w3s, gr[0][0]) and on_wire(w3s, gr[1][0])
          and on_wire(w3s, play[0]) and on_wire(w3s, play[1]), (w3s and len(w3s)))
    # CONTROL for T3s: autotag planted to take kind groups too (in-process): sr1 becomes a member
    # and is then shielded -- the "open set shields every ring" behaviour the design forbids.
    tsc, dsc, _, _ = make("t3-set-ring-control")
    tsc._kind_starts = lambda d: set()                                                  # PLANTED
    cturn(tsc, base)
    cli_q(dsc, "set", "open", "play")
    cturn(tsc, opened + event("go"))
    _, wsc = cturn(tsc, raws)
    check("CONTROL (must FAIL T3s): with autotag planted to take kind groups the open set swallows sr1 and shields it "
          "(sr1 stays on the wire)", wsc is None or on_wire(wsc, gr[0][0]), (wsc and len(wsc)))

    # -- sets: a MEMBER is never removed by a removal rule (the precedence line itself) -------
    # The only way a kind-shaped group is a member: it joined while no rule recognised it (the
    # keepalive rule is per-mind config). Tagger A runs with NO keepalive rule, opens a set and
    # auto-tags three keepalive groups; tagger B (the keepalive rule configured) on the SAME
    # data dir then classifies them as the kind and must leave them on the wire.
    def member_run(name, plant=False):
        ta, da, _, _ = make(name, block=fx.block_for(root / name, rules=[]))
        b0 = slab(3) + event("start")
        cturn(ta, b0)
        cli_q(da, "set", "open", "chores")
        b1 = b0[:-1] + [user("start"), assistant("ok")]
        cturn(ta, b1 + event("go"))
        kas = [keepalive_group(), keepalive_group(), keepalive_group()]
        raw_m = b1 + event("go") + [assistant("going")] + kas[0] + kas[1] + kas[2] + event("next")
        cturn(ta, raw_m)
        mk = {k for st in (ta.state.get("sets") or {}).values() for g in (st.get("groups") or {}).values()
              for k in g.get("keys", [])}
        tb = ft.Tags(fx.block_for(root / name), str(da), metrics=fx.Rows(), tag_row=fx.mx.tag_row,
                     raise_alarm=fx.Alarms(), flush_seconds=0)
        if plant:
            tb._member_keys = lambda: set()                                             # PLANTED
        db_, wb_ = cturn(tb, raw_m)
        return kas, raw_m, mk, db_, wb_

    ka, raw_m, mk, db, wb = member_run("t3-member")
    check("T3m setup: under tagger A (no keepalive rule) the open set auto-tagged all three keepalive groups as members",
          all(key_of(raw_m, idx(raw_m, g[0])) in mk for g in ka), len(mk))
    check("T3m setup: under tagger B (keepalive rule configured) the three keepalives ARE kind matches",
          sum(1 for m in db.matches if m["kind"] == "keepalive-check") == 3, [m["kind"] for m in db.matches])
    check("T3m: a set MEMBER is never removed by a removal rule: all three member keepalives stay on the wire",
          not db.removed and (wb is None or all(on_wire(wb, g[0]) for g in ka)), (wb and len(wb), len(db.removed)))
    ka_c, raw_c, mk_c, db_c, wb_c = member_run("t3-member-control", plant=True)
    check("CONTROL (must FAIL T3m): with the member precedence planted away (an in-process object) tagger B removes "
          "the two older member keepalives (8 pages)",
          all(key_of(raw_c, idx(raw_c, g[0])) in mk_c for g in ka_c) and wb_c is not None
          and not on_wire(wb_c, ka_c[0][0]) and not on_wire(wb_c, ka_c[1][0]) and on_wire(wb_c, ka_c[2][0])
          and len(wb_c) == len(raw_c) - 8, (wb_c and len(wb_c)))

    # =========================================================================================
    print("T32c: after a FORCED CURATION every found-something group is archived like any turn and addressed by the index")
    # =========================================================================================
    # Card T32: a found-something group "is archived with a slug at curation like any turn, the
    # kind count is unchanged". A REAL proxy (tests/_tags_proxy), tags on, a recording stub that
    # reports input_tokens over the trigger for the full history, so the proxy curates in its
    # background thread. The found groups sit near the FRONT (curation sweeps the oldest third).
    # Then the next request: its first message is the stored prefix the mind reads; every
    # archive line holding a found group's page must fall inside a pointer of that index.
    import _tags_proxy as tpx
    T32_TRIGGER, T32_TARGET, T32_OVER = 100000, 60000, 150000
    T32_PROCS = []
    ka_p1, ka_p2 = keepalive_group(), keepalive_group()
    f_mail = keepalive_found_mail_group()                                  # "dinner at eight"
    f_ment = keepalive_group(reply="Pat's mail arrived (fx-ment), reading it")
    f_long = keepalive_group(reply="Keepalive fresh (fx-long). " + "Nothing else happened at all today. " * 9)
    f_read = ring_read_group("fx-read")                                    # the ring whose reply used a tool
    f_ring = ring_group("fx-ring", reply="You have 1 new message from Pat (fx-ring); reading it now.")
    FOUND = {"found-mail": (f_mail, "dinner at eight"), "mentions-mail": (f_ment, "(fx-ment)"),
             "long-reply": (f_long, "(fx-long)"), "ring+read": (f_read, "fx-read"), "ring-found": (f_ring, "fx-ring")}
    hist32 = (slab(3) + ka_p1 + f_mail + f_ment + f_long + f_read + f_ring + ka_p2
              + ring_group("fx-r1") + ring_group("fx-r2") + slab(200, "late", 100) + event("go"))
    PTR_RE = re.compile(r"→ (archive_\d{8}\.jsonl)#L(\d+)(?:-L(\d+))?")

    def t32_run(name, tree=REPO):
        rec = tpx.Recorder(tokens_for=lambda n: T32_OVER if n >= 100 else 1000)
        p = tpx.start_proxy(root, name, fx.block_for(root / name), rec.port, T32_PROCS, tree=tree,
                            trigger=T32_TRIGGER, target=T32_TARGET,
                            extra_env={"ROLLING_CONTEXT_MIN_INTERVAL": "0"})
        tpx.send(p.port, fx.payload(hist32), session="sess-t32c")
        curated = tpx.wait_until(lambda: any(r["event"] == "archive_write" for r in tpx.rows_of(p.data)), timeout=60)
        tpx.wait_until(lambda: any("swept=curation" in (r.get("note") or "") for r in tpx.rows_of(p.data)
                                   if r["event"] == "tag"), timeout=10)
        tpx.send(p.port, fx.payload(hist32 + [assistant("going"), user("again")]), session="sess-t32c")
        first = rec.last["messages"][0] if rec.last else {}
        index = first.get("content") if isinstance(first.get("content"), str) else ""
        ptrs = [(m.group(1), int(m.group(2)), int(m.group(3) or m.group(2))) for m in PTR_RE.finditer(index)]
        files = sorted((p.data / "archive").glob("archive_*.jsonl")) if (p.data / "archive").is_dir() else []
        lines = {f.name: f.read_text(encoding="utf-8").splitlines() for f in files}
        side = json.loads((p.data / "tags.json").read_text(encoding="utf-8")) if (p.data / "tags.json").exists() else {}
        out = {"curated": curated, "index": index, "ptrs": ptrs, "lines": lines, "side": side,
               "swept": [r["note"] for r in tpx.rows_of(p.data) if r["event"] == "tag" and "swept=curation" in r["note"]],
               "health": tpx.health(p.port).get("tags", {})}
        p.stop()
        return out

    def found_lines(o, text):
        return [(fn, i + 1) for fn, ls in o["lines"].items() for i, ln in enumerate(ls) if text in ln]

    def addressed(o, loc):
        return any(fn == loc[0] and a <= loc[1] <= b for fn, a, b in o["ptrs"])

    def t32c_claim(o):
        return (o["curated"] and all(found_lines(o, txt) and all(addressed(o, loc) for loc in found_lines(o, txt))
                                     for _, txt in FOUND.values()))

    try:
        o32 = t32_run("t32c")
        check("T32c setup: a real proxy, tags on; the full-history request tripped curation (an archive_write row) "
              "and the next request carries an index with pointers",
              o32["health"].get("state") == "on" and o32["curated"] and o32["ptrs"], (o32["curated"], len(o32["ptrs"])))
        for label, (g, txt) in FOUND.items():
            locs = found_lines(o32, txt)
            check(f"T32c [{label}]: archived like any turn (its text in {len(locs)} archive record(s)) and every one "
                  "of those records is addressed by a pointer in the index the mind reads",
                  locs and all(addressed(o32, loc) for loc in locs), (locs[:4], o32["ptrs"][:6]))
        k32 = o32["side"].get("kinds", {})
        check("T32c: the kind counts are unchanged by curation: keepalive-check 2 (the two plain ones), doorbell-ring 2 "
              "(fx-r1, fx-r2); a found group is never counted",
              k32.get("keepalive-check", {}).get("count") == 2 and k32.get("doorbell-ring", {}).get("count") == 2,
              {k: v.get("count") for k, v in k32.items()})
        check("T32c: no curation discard row names a found group (only kind residents are swept as discards)",
              not any(txt in n for n in o32["swept"] for _, txt in FOUND.values()) and len(o32["swept"]) <= 2, o32["swept"])
        check("T32c: the whole claim holds together", t32c_claim(o32))
        # CONTROL: a COPY of the tree whose matcher ignores the reply (found groups become the kind).
        tree32, prob32 = tpx.plant_tree(root, "plant-t32c", {"proxy/ferry_tags.py": [(
            "                    ok, why = rule.reply_ok(messages, s, e)\n",
            "                    ok, why = True, None  # PLANTED: the reply is ignored\n")]})
        oc32 = t32_run("t32c-plant", tree32) if not prob32 else None
        check("CONTROL (must FAIL T32c): through the planted copy the found groups are matched as the kind and their "
              "bytes discarded -- 'dinner at eight' is in the archive 0 times and the claim fails",
              not prob32 and oc32["curated"] and not found_lines(oc32, "dinner at eight") and not t32c_claim(oc32),
              (prob32, oc32 and {lb: len(found_lines(oc32, t)) for lb, (_, t) in FOUND.items()}))
    except tpx.CouldNotLook as e:
        check(f"T32c: COULD-NOT-LOOK ({e})", False)
    finally:
        tpx.stop_all(T32_PROCS)

finally:
    teardown()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
