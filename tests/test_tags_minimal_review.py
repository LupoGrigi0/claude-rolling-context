#!/usr/bin/env python3
r"""Ferry tags STAGE 4 `minimal`, the adversarial review's event and loop findings (2026-12-19).

GOVERNING RULE: a human's words must NEVER reach a minimal body. When in doubt, FULL context.
Each section below is one finding, tested on a REAL proxy against the recording stub; each has a
CONTROL taken from HISTORY (the parent of the fix's commit, found with git log -S on a needle the
fix introduced; HEAD while the fix is uncommitted), which must FAIL the claim. Human text is
synthetic; Claude Code's injected blocks are their literal tag names, as data.

  B1  the event is matched on its RAW text: a <system-reminder>, <local-command-stdout> or
      <local-command-caveat> block beside the keepalive prompt (in its text block or as a block of
      its own), or any other non-empty block, is FULL with a tag row naming what (never the text);
      the plain prompt, and two byte-identical copies, stay minimal.
  M1  human text NESTED inside a tool_result's content breaks out (message-content): two text
      blocks, an injected block in a string or a single text block, a non-text block; a
      one-text-block result stays minimal.
  M2  an unanswered user page just before the event (a human's message, then the keepalive; or an
      unfinished tool loop) is FULL with a tag row: the page before the event must be the reply
      that closes a closed group.
  M3  a minimal loop's Bash predicate: `command_exact` (the kind's reply_command verbatim, which
      legitimately carries $(( $(date) - $(stat ...) ))) stays minimal; ferry_config REFUSES a
      command_regex that fullmatches a probe (a string it accepts with a newline, $(hacs, a
      backtick, < > or ; & | inserted), so `[^;&|]*` no longer loads (the proxy leaves the
      rule out: bad_rules); at run time a command with any of those that is not an exact form breaks
      out. Probes: P1 a newline-joined `hacs read`, P2 $(hacs read), P3 backtick + redirect.
  S5  minimal is restricted to text_prefix (over a known fixed body): ferry_config refuses a minimal
      rule's text_regex, so `(?s)\[keepalive check\].*` no longer answers the prompt + "\n" + a
      human's line on minimal context (the proxy leaves the rule out). Chosen over probing the
      regex with fixed body + "\n" + text: a regex rule has no fixed body to probe with.
  S7  a tool that reads (Read, Grep, WebFetch, WebSearch) is never a bare name in a minimal loop:
      ferry_config refuses bare `Read` / `WebFetch`; with a path predicate a Read of the keepalive
      file stays minimal and a Read of the mail breaks out (Read:path).
  M6  the decisions stage 4 shipped untested, each with a PLANTED control (the decision removed
      from this tree, exact-once needle): run_in_background breaks out; match_event refuses a
      bundled prompt (fixed body + appended line); ops cannot add or remove produced-on:* labels;
      a minimal request never clears the thrash lockout; the lone-page check (an event group
      that already holds a tool loop, with no open stretch, is FULL); a subagent with a COMPLETE
      working set is FULL for the right reason (`owner is not main`).

Ports: the stub on 0, proxies on free ports. Private temp root, removed unless a check failed.
Prints "N passed, M failed". Hark, 2026-12-19.
"""
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_min as T  # noqa: E402
from _tags_min import tp, fx, Mind, Checker, honest, u, ub, a, KA, HUMAN, NEEDLE  # noqa: E402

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


# =============================================================================================
# M1: text nested inside the tool_result content
# =============================================================================================
def nested(tid, content):
    return {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": content}]}


M1_CASES = [
    ("C4 two text blocks: the output and a <system-reminder> carrying a human's message",
     lambda t: nested(t, [{"type": "text", "text": "age_s=14"}, {"type": "text", "text": T.reminder(HUMAN)}])),
    ("C4b a string result with a <system-reminder> appended",
     lambda t: nested(t, "age_s=14\n" + T.reminder(HUMAN))),
    ("C4c one text block carrying a <system-reminder>",
     lambda t: nested(t, [{"type": "text", "text": "age_s=14 " + T.reminder(HUMAN)}])),
    ("C4d a non-text block in the result (an image of the inbox)",
     lambda t: nested(t, [{"type": "text", "text": "age_s=14"},
                          {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}}])),
]


def m1_run(m):
    out = {}
    for i, (label, page) in enumerate(M1_CASES):
        m.hist += [u(KA)]
        g = T.send(m)
        ev_min = T.is_minimal(g, m)
        tid = f"toolu_m1_{i}"
        m.hist += [T.use(tid), page(tid)]
        g = T.send(m)
        out[label.split(" ")[0]] = (ev_min, T.is_minimal(g, m), T.on_body(g, NEEDLE) or T.on_body(g, "iVBORw0KGgo"),
                                    g and g["n"], len(m.hist))
        T.close(m, f"m1-{i}")
    return out


def m1():
    print("M1: text nested inside a tool_result's content breaks out")
    m, st = mind("m1")
    m.hist += [u(KA)]
    T.send(m)
    m.hist += [T.use("toolu_m1_ok"), nested("toolu_m1_ok", [{"type": "text", "text": "age_s=14"}])]
    g = T.send(m)
    check("M1: a tool_result with ONE plain text block stays minimal (GUIDE + the 3-page open group: 5)",
          g is not None and g["n"] == 5, g and g["n"])
    T.close(m, "m1-ok")
    n0 = len(T.receipts_min(m))
    res = m1_run(m)
    for k, (ev_min, mini, leak, n, full) in res.items():
        check(f"M1 {k}: the event was minimal, the result page breaks out: FULL ({n} of {full}: the history, "
              f"older keepalive groups removed as their kind), nothing of it on a minimal body",
              ev_min and not mini and n > 5, res[k])
    outs = [r.get("outcome") for r in T.receipts_min(m)[n0:]]
    check("M1: each break-out is receipted `minimal: broke out on message-content` (4)",
          outs.count("minimal: broke out on message-content") == 4, outs)
    m.stop()
    htree, hsha = T.before(root, "before-m1", "def _result_carries_more(block):", "proxy/ferry_tags.py")
    check("M1 control setup: the tree before the fix, from history", htree is not None, hsha)
    if htree is not None:
        mh, _ = mind("m1-history", tree=htree)
        res = m1_run(mh)
        stayed = [k for k, (ev_min, mini, leak, _n, _f) in res.items() if ev_min and mini and leak]
        check(f"CONTROL (must fail the claim): on {hsha[:10]} the nested cases stay MINIMAL with the human's words "
              f"(or the image) on the body (C4, C4b, C4c, C4d)", set(stayed) == {"C4", "C4b", "C4c", "C4d"}, res)
        mh.stop()


# =============================================================================================
# M2: the page before the event must close a closed group
# =============================================================================================
def m2_run(m):
    out = {}
    m.hist += [u(HUMAN), u(KA)]
    g = T.send(m)
    out["E4"] = (T.is_minimal(g, m), not T.on_body(g, NEEDLE), g and g["n"])
    T.close(m, "m2-e4")
    m.hist += [u("look at the mail"), T.use("toolu_m2_mail", "hacs read 42"), T.result("toolu_m2_mail", T.MAIL), u(KA)]
    g = T.send(m)
    out["E4b"] = (T.is_minimal(g, m), not T.on_body(g, T.MAIL), g and g["n"])
    T.close(m, "m2-e4b")
    return out


def m2():
    print("M2: an unanswered user page just before the event is never dropped")
    m, _ = mind("m2")
    n0 = len(T.min_notes(m))
    res = m2_run(m)
    check("M2 E4 (a human's page, then the keepalive, no reply between): FULL, the human's page on the body",
          not res["E4"][0] and not res["E4"][1], res["E4"])
    check("M2 E4b (an unfinished tool loop that read mail, then the keepalive): FULL, the mail on the body",
          not res["E4b"][0] and not res["E4b"][1], res["E4b"])
    notes = T.min_notes(m)[n0:]
    check("M2: a tag row `not minimal: the page before the event is not the reply that closes a closed group` "
          "for each", sum("the page before the event is not the reply" in n for n in notes) == 2, notes)
    m.hist += [u(KA)]
    g = T.send(m)
    check("M2: after a closed group the keepalive is minimal again (3 messages)", g is not None and g["n"] == 3,
          g and g["n"])
    m.stop()
    htree, hsha = T.before(root, "before-m2", "def _closes_before(raw, segs):", "proxy/ferry_tags.py")
    check("M2 control setup: the tree before the fix, from history", htree is not None, hsha)
    if htree is not None:
        mh, _ = mind("m2-history", tree=htree)
        res = m2_run(mh)
        check(f"CONTROL (must fail the claim): on {hsha[:10]} both ship MINIMAL and the unanswered page is NOT on "
              f"the body (dropped)", res["E4"][0] and res["E4"][1] and res["E4b"][0] and res["E4b"][1], res)
        mh.stop()


# =============================================================================================
# M3: the command predicate admits no second command
# =============================================================================================
STAT_RE = r"^(stat|date|echo|cat|test)\b[^;&|]*keepalive\.last[^;&|]*$"     # the shipped, permissive form
P_CASES = [("P1", "echo keepalive.last\nhacs read 42"), ("P2", 'echo "$(hacs read 42)" keepalive.last'),
           ("P3", "echo `hacs send sam hi` > keepalive.last")]


def m3_run(m):
    out = {}
    for i, (k, cmd) in enumerate(P_CASES):
        m.hist += [u(KA)]
        g = T.send(m)
        ev_min = T.is_minimal(g, m)
        tid = f"toolu_m3_{i}"
        m.hist += [T.use(tid, cmd), T.result(tid, T.MAIL)]
        g = T.send(m)
        out[k] = (ev_min, T.is_minimal(g, m), T.on_body(g, T.MAIL) and T.is_minimal(g, m))
        T.close(m, f"m3-{i}")
    return out


def m3():
    print("M3: a minimal loop's command predicate admits no second command")
    sys.path.insert(0, str(REPO / "hooks"))
    import ferry_config as fc
    import ferry_tags as ft

    def blk(entry):
        return json.dumps({"enabled": True, "rules": [T.KEEP, dict(T.HB, loop_tools=[entry])]})
    bad = [STAT_RE, r"^.*$", r"^echo \S+$", r"^stat [^ ]+$", r"^(stat|date) [^;&|]*$",
           r"^echo .*keepalive\.last$"]
    for rx in bad:
        e = fc.tags_error(blk({"tool": "Bash", "command_regex": rx}), 800000, 600000)
        check(f"M3: ferry_config REFUSES command_regex {rx!r} naming loop_tools[0].command_regex and a probe",
              e is not None and e[0].endswith("loop_tools[0].command_regex") and "probe" in e[1], e)
    good = [T.LOOP_BASH, {"tool": "Bash", "command_exact": [T.KCMD]},
            {"tool": "Bash", "command_regex": r"^stat -c %Y ~/\.hacs-doorbell/keepalive\.last$"},
            {"tool": "Bash", "command_regex": r"^(stat|date) [A-Za-z0-9 %./~_-]*keepalive\.last$"}]
    for entry in good:
        e = fc.tags_error(blk(entry), 800000, 600000)
        check(f"M3: ferry_config accepts {json.dumps(entry)[:90]}", e is None, e)
    e = fc.tags_error(blk({"tool": "Bash"}), 800000, 600000)
    check("M3: a Bash entry with neither command_exact nor command_regex is refused", e is not None, e)
    r = ft.MinimalRule("x", exact_texts=[KA], loop_tools=[{"tool": "Bash", "command_regex": r"^.*$",
                                                          "command_exact": [T.KCMD]}])
    verdicts = {k: r.loop_ok({"name": "Bash", "input": {"command": c}}) for k, c in P_CASES}
    check("M3 (run time, a regex ferry_config never saw): P1-P3 are not loop commands even under `^.*$`; "
          "the exact reply_command is", all(not v[0] for v in verdicts.values())
          and r.loop_ok({"name": "Bash", "input": {"command": T.KCMD}}) == (True, None), verdicts)

    m, _ = mind("m3")
    m.hist += [u(KA)]
    T.send(m)
    m.hist += [T.use("toolu_m3_ok"), T.result("toolu_m3_ok")]
    g = T.send(m)
    check("M3: the reply_command (in command_exact, carrying $(( $(date) ... ))) keeps the loop minimal (5)",
          g is not None and g["n"] == 5, g and g["n"])
    T.close(m, "m3-ok")
    res = m3_run(m)
    check("M3: P1, P2, P3 each break out (FULL; the mail never on a minimal body)",
          all(ev and not mini and not leak for (ev, mini, leak) in res.values()), res)
    m.stop()
    mp = Mind(root, "m3-permissive", T.block(KS, rules=[T.KEEP, dict(T.HB, loop_tools=[
        {"tool": "Bash", "command_regex": STAT_RE}])]), rec, PROCS)
    h = tp.health(mp.px.port).get("tags") or {}
    check("M3: a proxy configured with the permissive regex leaves that rule out, naming the field; the rest is on",
          h.get("state") == "on" and "heartbeat" not in h.get("minimal_rules", {"heartbeat": 1})
          and "command_regex" in "".join(h.get("bad_rules") or []), h)
    T.setup(mp)
    res = m3_run(mp)
    check("M3: ... and it answers nothing on minimal context: P1, P2, P3 go out FULL, as without the rule",
          res and all(not mini and not leak for (_ev, mini, leak) in res.values()), res)
    mp.stop()
    htree, hsha = T.before(root, "before-m3", "def command_regex_probe(pattern, exacts=()):", "hooks/ferry_config.py")
    check("M3 control setup: the tree before the fix, from history", htree is not None, hsha)
    if htree is not None:
        mh = Mind(root, "m3-history", T.block(KS, rules=[T.KEEP, dict(T.HB, loop_tools=[
            {"tool": "Bash", "command_regex": STAT_RE}])]), rec, PROCS, tree=htree)
        T.setup(mh)
        res = m3_run(mh)
        check(f"CONTROL (must fail the claim): on {hsha[:10]} the permissive regex loads and P1, P2, P3 stay MINIMAL "
              f"with the mail on the body", all(ev and mini and leak for (ev, mini, leak) in res.values()), res)
        mh.stop()


# =============================================================================================
# S5: minimal is text_prefix only
# =============================================================================================
HB_RX = dict(T.HB, match={"role": "user", "text_regex": r"(?s)\[keepalive check\].*", "only_content": True})


def s5():
    print("S5: a minimal rule's text_regex is refused (text_prefix over a known fixed body only)")
    sys.path.insert(0, str(REPO / "hooks"))
    import ferry_config as fc
    e = fc.tags_error(json.dumps({"enabled": True, "rules": [T.KEEP, HB_RX]}), 800000, 600000)
    check("S5: ferry_config refuses a minimal rule's text_regex, naming match.text_regex",
          e is not None and e[0].endswith("match.text_regex"), e)
    e = fc.tags_error(json.dumps({"enabled": True, "rules": [T.KEEP, T.HB]}), 800000, 600000)
    check("S5: the text_prefix heartbeat rule is accepted", e is None, e)
    m = Mind(root, "s5", T.block(KS, rules=[T.KEEP, HB_RX]), rec, PROCS)
    h = tp.health(m.px.port).get("tags") or {}
    check("S5: a proxy given the regex rule leaves it out, naming the field; the rest is on", h.get("state") == "on"
          and "heartbeat" not in h.get("minimal_rules", {"heartbeat": 1}) and "match.text_regex" in "".join(h.get("bad_rules") or []), h)
    T.setup(m)
    m.hist += [u(KA + "\n" + HUMAN)]
    g = T.send(m)
    check("S5: the prompt + a human's line goes out FULL (the human's words on the full body)",
          not T.is_minimal(g, m) and T.on_body(g, NEEDLE), g and g["n"])
    m.stop()
    htree, hsha = T.before(root, "before-s5", "a minimal rule matches only a known fixed body", "hooks/ferry_config.py")
    check("S5 control setup: the tree before the fix, from history", htree is not None, hsha)
    if htree is not None:
        mh = Mind(root, "s5-history", T.block(KS, rules=[T.KEEP, HB_RX]), rec, PROCS, tree=htree)
        T.setup(mh)
        mh.hist += [u(KA + "\n" + HUMAN)]
        g = T.send(mh)
        check(f"CONTROL (must fail the claim): on {hsha[:10]} the regex rule loads and the prompt + the human's "
              f"line ships MINIMAL with the human's words on it", T.is_minimal(g, mh) and T.on_body(g, NEEDLE),
              g and g["n"])
        mh.stop()


# =============================================================================================
# S7: Read / WebFetch need a subject predicate
# =============================================================================================
KFILE = "/home/mind/.hacs-doorbell/keepalive.last"
MAILF = "/home/mind/mail/inbox.txt"


def s7_run(m):
    out = {}
    for i, (k, name, inp) in enumerate([("ok", "Read", {"file_path": KFILE}), ("mail", "Read", {"file_path": MAILF}),
                                        ("fetch", "WebFetch", {"url": "https://mail.example/inbox", "prompt": "p"})]):
        m.hist += [u(KA)]
        g = T.send(m)
        ev = T.is_minimal(g, m)
        tid = f"toolu_s7_{i}"
        m.hist += [T.tool(tid, name, inp), T.result(tid, T.MAIL if k != "ok" else "1766100000")]
        g = T.send(m)
        out[k] = (ev, T.is_minimal(g, m), T.is_minimal(g, m) and T.on_body(g, T.MAIL))
        T.close(m, f"s7-{i}")
    return out


def s7():
    print("S7: Read / WebFetch in loop_tools need a path / URL predicate")
    sys.path.insert(0, str(REPO / "hooks"))
    import ferry_config as fc
    for bare in ("Read", "WebFetch", "Grep", "WebSearch"):
        e = fc.tags_error(json.dumps({"enabled": True, "rules": [T.KEEP, dict(T.HB, loop_tools=[T.LOOP_BASH, bare])]}),
                          800000, 600000)
        check(f"S7: ferry_config refuses a bare {bare!r} in a minimal loop, naming loop_tools[1]",
              e is not None and e[0].endswith("loop_tools[1]"), e)
    e = fc.tags_error(json.dumps({"enabled": True, "rules": [T.KEEP, dict(T.HB, loop_tools=[
        T.LOOP_BASH, {"tool": "Read", "path_exact": [KFILE]}, {"tool": "WebFetch", "url_regex": r"^https://status\.example/ok$"}])]}),
        800000, 600000)
    check("S7: {Read, path_exact} and {WebFetch, url_regex} are accepted", e is None, e)
    rules = [T.KEEP, dict(T.HB, loop_tools=[T.LOOP_BASH, {"tool": "Read", "path_exact": [KFILE]}])]
    m = Mind(root, "s7", T.block(KS, rules=rules), rec, PROCS)
    T.setup(m)
    res = s7_run(m)
    check("S7: a Read of the keepalive file (the path predicate) stays minimal", res["ok"][0] and res["ok"][1], res)
    check("S7: a Read of the mail file breaks out (FULL), the mail never on a minimal body",
          res["mail"][0] and not res["mail"][1], res)
    check("S7: an unlisted WebFetch breaks out", res["fetch"][0] and not res["fetch"][1], res)
    check("S7: the receipt names Read:path", any(r.get("outcome") == "minimal: broke out on Read:path"
                                                for r in T.receipts_min(m)), [r.get("outcome") for r in T.receipts_min(m)])
    m.stop()
    htree, hsha = T.before(root, "before-s7", "TAGS_SUBJECT_TOOLS = ", "hooks/ferry_config.py")
    check("S7 control setup: the tree before the fix, from history", htree is not None, hsha)
    if htree is not None:
        mh = Mind(root, "s7-history", T.block(KS, rules=[T.KEEP, dict(T.HB, loop_tools=[T.LOOP_BASH, "Read", "WebFetch"])]),
                  rec, PROCS, tree=htree)
        T.setup(mh)
        res = s7_run(mh)
        check(f"CONTROL (must fail the claim): on {hsha[:10]} bare Read and WebFetch load and the mail Read and the "
              f"WebFetch stay MINIMAL with the mail on the body", res["mail"][2] and res["fetch"][2], res)
        mh.stop()


# =============================================================================================
# M6: the untested decisions, each with a planted control
# =============================================================================================
def plant(name, rel, needle, repl):
    tree, problems = tp.plant_tree(root, name, {rel: [(needle, repl)]})
    check(f"M6 control setup ({name}): the needle occurs exactly once in {rel}", not problems, problems)
    return None if problems else tree


def m6_rib(tree, name):
    m, _ = mind(name, tree=tree)
    m.hist += [u(KA)]
    T.send(m)
    m.hist += [T.use("toolu_rib", T.KCMD, run_in_background=True), T.result("toolu_rib", "started")]
    g = T.send(m)
    out = (T.is_minimal(g, m), [r.get("outcome") for r in T.receipts_min(m)])
    m.stop()
    return out


def m6_bundled(tree, name):
    m, _ = mind(name, tree=tree)
    m.hist += [u(KA + "\n" + HUMAN)]
    g = T.send(m)
    out = (T.is_minimal(g, m), T.on_body(g, NEEDLE))
    m.stop()
    return out


def m6_labels(tree, name):
    m, _ = mind(name, tree=tree)
    m.hist += [u(KA)]
    T.send(m)
    m.hist += [T.use("toolu_lbl"), T.result("toolu_lbl")]
    T.send(m)
    T.close(m, "lbl")
    oa = m.queue("add", "produced-on:minimal:heartbeat", "--grep", "PILOTS-GUIDE")[0]
    orr = m.queue("rm", "produced-on:minimal:heartbeat", "--grep", "PILOTS-GUIDE")[0]
    m.hist += [u("carry on"), ]
    T.send(m)
    out = (m.status(oa)[1].get("outcome"), m.status(orr)[1].get("outcome"))
    m.stop()
    return out


SAY = {"toks": None}


def m6_lockout(tree, name):
    r = tp.Recorder(tokens_for_body=lambda msgs: SAY["toks"] if SAY["toks"] is not None else honest(msgs))
    m = Mind(root, name, T.block(KS), r, PROCS, tree=tree, trigger=200000, target=60000,
             env={"ROLLING_CONTEXT_THRASH_STRIKES": "1"})
    SAY["toks"] = None
    m.hist = T.work(60, "old", 1100) + T.GUIDE + T.work(2, "x", 600) + [u("tag please")]
    T.send(m)
    m.queue("add", "for:heartbeat", "--grep", "PILOTS-GUIDE")
    m.hist += [a("queued"), u("over the trigger")]
    SAY["toks"] = 250000
    T.send(m)
    curated = tp.wait_until(lambda: m.curations() >= 1, timeout=90)
    SAY["toks"] = 120000
    m.hist += [a("r"), u("landed")]
    T.send(m)
    locked = tp.wait_until(lambda: tp.health(m.px.port).get("curation_locked_out") is True, timeout=5)
    m.hist += [a("ok")]
    m.hist += [u(KA)]
    SAY["toks"] = 3000                                # below target: exit 1 WOULD clear on a main reading
    g = T.send(m)
    stream = T.last_req(m).get("stream")
    time.sleep(0.5)
    still = tp.health(m.px.port).get("curation_locked_out")
    SAY["toks"] = None
    m.stop()
    r.server.shutdown()
    return curated, locked, stream, still, g and g["n"]


def m6_lone(tree, name):
    m, _ = mind(name, tree=tree)
    pl = fx.payload(m.hist + [u(KA), T.use("toolu_lone", "hacs read 42"), T.result("toolu_lone", T.MAIL)])
    m.hist = pl["messages"]
    g = T.send(m, session="s-other", pl=pl)       # another owner: no open stretch, every page new
    out = (T.is_minimal(g, m), T.on_body(g, T.MAIL) and T.is_minimal(g, m))
    m.stop()
    return out


def m6_sub(tree, name):
    m, _ = mind(name, tree=tree)
    hist = m.hist + [u(KA)]
    g = T.send(m, headers={"x-claude-code-agent-id": "agent-zz"}, pl=fx.payload(hist))
    out = (g is not None and g["n"] == len(hist), [n for n in T.min_notes(m)][-1:], g and g["n"])
    m.stop()
    return out


def m6():
    print("M6: the untested decisions, each with a planted control")
    FT, SV = "proxy/ferry_tags.py", "proxy/server.py"
    # run_in_background
    mini, outs = m6_rib(REPO, "m6-rib")
    check("M6: a run_in_background use of the very reply_command breaks out (FULL), receipt "
          "`minimal: broke out on Bash:run_in_background`",
          not mini and "minimal: broke out on Bash:run_in_background" in outs, (mini, outs))
    t = plant("plant-rib", FT, '        if inp.get("run_in_background"):\n            return False, f"{name}:run_in_background"\n',
              "        if False:  # PLANTED\n            pass\n")
    if t:
        mini, outs = m6_rib(t, "m6-rib-plant")
        check("CONTROL (must fail the claim): without the check the run_in_background re-arm stays MINIMAL", mini, outs)
    # bundled
    mini, leak = m6_bundled(REPO, "m6-bundled")
    check("M6: the prompt + an appended line (bundled) is no event: FULL", not mini and leak, (mini, leak))
    t = plant("plant-bundled", FT, '            v, _copies = self._kind.match_prompt(text)\n            return v == "ok"\n',
              '            return any(text.startswith(x) for x in self.exact_texts)  # PLANTED\n')
    if t:
        mini, leak = m6_bundled(t, "m6-bundled-plant")
        check("CONTROL (must fail the claim): a prefix match ships the bundled prompt MINIMAL with the human's line",
              mini and leak, (mini, leak))
    # reserved labels
    oa, orr = m6_labels(REPO, "m6-labels")
    check("M6: `add produced-on:minimal:heartbeat` and `rm produced-on:minimal:heartbeat` are refused "
          "(failed:reserved-label)", str(oa).startswith("failed:reserved-label")
          and str(orr).startswith("failed:reserved-label"), (oa, orr))
    t = plant("plant-labels", FT, "            if tag.startswith(MINIMAL_LABEL):\n",
              "            if False:  # PLANTED\n")
    if t:
        oa, orr = m6_labels(t, "m6-labels-plant")
        check("CONTROL (must fail the claim): without the refusal both ops apply", oa == "applied" and orr == "applied",
              (oa, orr))
    # lockout
    curated, locked, stream, still, n = m6_lockout(REPO, "m6-lock")
    check("M6 lockout setup: curated once, the landing locked it out (STRIKES=1)", curated and locked, (curated, locked))
    check("M6: a minimal heartbeat reporting 3,000 (< target) does NOT clear the lockout",
          stream == "main:minimal:heartbeat" and still is True, (stream, still, n))
    t = plant("plant-lock", SV, "            if total_input and not _is_min:",
              "            if total_input:  # PLANTED")
    if t:
        curated, locked, stream, still, n = m6_lockout(t, "m6-lock-plant")
        check("CONTROL (must fail the claim): without the guard the minimal reading clears the lockout",
              locked and stream == "main:minimal:heartbeat" and still is False, (locked, stream, still))
    # lone page
    mini, leak = m6_lone(REPO, "m6-lone")
    check("M6: an event group that already holds a `hacs read` loop, with no open stretch, is FULL", not mini,
          (mini, leak))
    t = plant("plant-lone", FT, "            if ge - gs != 1 or gs not in set(d.new_idx):\n",
              "            if gs not in set(d.new_idx):  # PLANTED\n")
    if t:
        mini, leak = m6_lone(t, "m6-lone-plant")
        check("CONTROL (must fail the claim): without the lone-page check the whole group ships MINIMAL with the mail",
              mini and leak, (mini, leak))
    # subagent, complete working set
    full, notes, n = m6_sub(REPO, "m6-sub")
    check("M6: a subagent's keepalive over the COMPLETE working set goes out whole, and the row says why: "
          "`owner is not main`", full and any("owner is not main" in x for x in notes), (full, notes, n))
    t = plant("plant-sub", FT, "            if not d.main:\n", "            if False:  # PLANTED\n")
    if t:
        full, notes, n = m6_sub(t, "m6-sub-plant")
        check("CONTROL (must fail the claim): without `if not d.main` the subagent's keepalive ships MINIMAL (3)",
              not full and n == 3, (full, notes, n))


try:
    try:
        b1()
        m1()
        m2()
        m3()
        s5()
        s7()
        m6()
    except tp.CouldNotLook as e:
        print(f"COULD-NOT-LOOK: {e}")
        teardown()
        sys.exit(3)
finally:
    teardown()

print(f"\n{check.passed} passed, {check.failed} failed")
sys.exit(1 if check.failed else 0)
