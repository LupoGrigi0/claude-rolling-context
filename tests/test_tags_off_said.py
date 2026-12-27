#!/usr/bin/env python3
"""Tags are off in the running Ferry: whoever asks for protection is told so, first and plainly (Crossing's coordinator, 2026-12-27).

An op given while tags were off was `queued ... NOT applied yet`, exit 0, then `pending`. A mind that marked a page private believed
it; the page's first words went into the index of the next curation and to the provider.

  SAID    a real proxy, tags off for every reason there is: a refused config, not enabled, the kill switch, Ferry off for the user, for
          this conversation, by default, a store it cannot read. `add private`, `pin`, `yeet`, `ka-thunk` say NOT PROTECTED / PINNED / HIDDEN in
          their first line, why, and what to do; exit 5; `status` too. The op waits, and is applied once tags are on
  UNKNOWN nobody answers, or a Ferry with another data dir: said as that, exit 6, never a silent 0
  GAP     what the words are for, under the kill switch: a page marked then IS in the next index; one marked before is not
          control: the tree before, from history, says `queued` and exit 0 to all of it
  ALARM   it stands while tags are declared and off, over good turns; ends when they are on; and hides neither `carry` nor `thrash`:
          they take the slot from it, name it in `tags_off`, and it is back when they end. control: gone after one good turn

Run: python3 tests/test_tags_off_said.py      (stdlib only)
"""
import importlib.util
import json
import os
import shutil
import signal
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import _tags_proxy as tp  # noqa: E402
from _tags_s3 import Checker, Mind, asst, honest, user, work  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-off-said-")).resolve()
PROCS, EXTRA = [], [0]
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))    # interrupted: the `finally` below stops the proxies
rec = tp.Recorder(tokens_for_body=lambda ms: honest(ms) + EXTRA[0])
SESS = "sess-s3"
BLOCK = {"enabled": True, "kill_switch": str(root / "switch" / "off"), "capacity_margin_tokens": 500, "pin_budget_tokens": 4000}
(root / "switch").mkdir()
SWITCH = Path(BLOCK["kill_switch"])
os.environ["CLAUDE_CODE_SESSION_ID"] = SESS
PROTECT = ((("add", "private", "--grep", "SECRETB"), "NOT PROTECTED:"), (("pin", "--grep", "PINPAGE"), "NOT PINNED:"),
           (("yeet", "--grep", "HIDEPAGE"), "NOT HIDDEN:"), (("ka-thunk", "junk"), "NOT HIDDEN:"))


def mind(name, tree=REPO, block=BLOCK, **kw):
    m = Mind(root, name, block, rec, PROCS, tree=tree, trigger=30000, target=16000, **kw)
    m.hist = work(3, "lead", chars=600) + [user("SECRETA told no one"), asst("SECRETA kept"), user("PINPAGE keep me"), asst("PINPAGE ok"),
                                           user("HIDEPAGE one"), asst("HIDEPAGE ok"), user("SECRETB later"), asst("SECRETB ok")] \
        + work(24, "tail", chars=900) + [user("go")]
    m.send()
    return m


def turn(m, text="on"):
    m.hist += [asst("k"), user(text)]
    return m.send()


def first(out):
    return out.strip().splitlines()[0] if out.strip() else ""


def op_of(out):
    return next((x.split()[1].rstrip(":") for x in out.splitlines() if x.startswith("queued ")), None)


def ask(m, *args):
    """-> (exit code, the first line, the op's id, everything)."""
    rc, out = m.cli(*args)
    return rc, first(out), op_of(out), out


def index(wire):
    c = wire[0]["content"]
    return c if isinstance(c, str) else "".join(b.get("text", "") for b in c)


def curate(m):
    log = root / m.name / "debug.log"
    n = log.read_text(errors="replace").count("[BG] Compression ready")
    EXTRA[0] = 30000
    turn(m, "more")
    EXTRA[0] = 0
    ok = tp.wait_until(lambda: log.read_text(errors="replace").count("[BG] Compression ready") > n, timeout=30)
    return ok, turn(m, "next")


def slot(m):
    return tp.health(m.px.port).get("alarm") or {}


def said(before):
    print("SAID")
    m = mind("said")
    rch, junk = Path(m.px.rch), m.queue("add", "junk", "--grep", "HIDEPAGE")[0]
    turn(m)
    check("setup: tags on: nothing is said about them, exit 0", m.status(junk)[0] == 0 and m.cli("add", "note", "--grep", "lead-0")[1].startswith("queued "), m.status(junk))
    turn(m)

    def off(block=None):
        def on_():
            m.block = block
            m.restart()

        def back():
            m.block = BLOCK
            m.restart()
        return on_, back

    def flag(path, text):
        def on_():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return on_, lambda: path.unlink()

    def marker():
        def say(which):
            import switch
            turn(m, f"<local-command-stdout>{getattr(switch, which)}</local-command-stdout>")
        return lambda: say("MARKER_OFF"), lambda: say("MARKER_ON")

    side = m.data / "tags.json"
    keep = {}

    def spoil():
        keep["text"] = side.read_text(encoding="utf-8")
        side.write_text("{not json", encoding="utf-8")
        turn(m)

    def mend():
        side.write_text(keep["text"], encoding="utf-8")
        turn(m)
    ways = (("a refused config", *off(dict(BLOCK, pin_budget_tokens=16000)), "its tags config is refused: tags.pin_budget_tokens"),
            ("tags not enabled", *off(dict(BLOCK, enabled=False)), "not enabled"), ("no tags block at all", *off(None), "not enabled"),
            ("the kill switch", *flag(SWITCH, ""), f"the kill switch is on, {SWITCH}"),
            ("Ferry off for this user", *flag(rch / "disabled", "x"), "Ferry itself is switched off"),
            ("Ferry off for this conversation", *marker(), "Ferry is off for this conversation"),
            ("a tag store it cannot read", spoil, mend, "state unreadable"))
    for what, on_, back, why in ways:
        on_()
        if what.startswith("Ferry off for this c"):
            pass
        elif not what.startswith("a tag store"):
            turn(m)                                       # (a request has run while it is so)
        got = [ask(m, *args) for args, _word in PROTECT]
        check(f"{what}: each of the four says it in its first line, with the reason, what to do, and exit 5",
              all(g[0] == 5 and g[1].startswith(word) and why in g[1] and "What to do:" in g[3].splitlines()[1] and g[2] for g, (_a, word) in zip(got, PROTECT)),
              [(g[0], g[1][:160]) for g in got])
        st = [m.cli("status", g[2]) for g in got]
        check("... `status` the same, exit 5", all(rc == 5 and first(out).startswith(word) and why in first(out) for (rc, out), (_a, word) in zip(st, PROTECT)),
              [(rc, first(out)[:120]) for rc, out in st])
        other = ask(m, "add", "note", "--grep", "tail-1 ")
        check("... an op that protects nothing: said too, exit 0", other[0] == 0 and other[1].startswith("NOT DONE:") and why in other[1], other[:2])
        back()
        turn(m)
        turn(m)
        st = [m.status(g[2]) for g in got[:1]]
        check("... it waited: with tags on again it is applied", st[0][0] == 0, st)
        m.queue("rm", "private", "--grep", "SECRETB")
        m.queue("unpin", "--grep", "PINPAGE")
        turn(m)
    SWITCH.write_text("", encoding="utf-8")
    m.queue("pin", "--grep", "PINPAGE")
    SWITCH.unlink()
    p2, _ = m.queue("pin", "--grep", "PINPAGE")
    turn(m)
    SWITCH.write_text("", encoding="utf-8")
    rc, out = m.cli("status", p2)
    check("a pin that WAS applied, asked about while tags are off: applied, and not in effect now", rc == 0 and first(out).startswith("applied")
          and "tags are off NOW" in first(out) and "not in effect" in first(out), first(out))
    SWITCH.unlink()

    print("UNKNOWN")
    env = dict(os.environ)
    m.px.stop()
    got = [ask(m, *args) for args, _word in PROTECT]
    check("no Ferry runs: CANNOT TELL, exit 6, and still queued", all(g[0] == 6 and g[1].startswith("CANNOT TELL") and "no Ferry runs" in g[1] and g[2] for g in got), [g[:2] for g in got])
    rc, out = m.cli("status", got[0][2])
    check("... `status` the same", rc == 6 and first(out).startswith("CANNOT TELL"), (rc, first(out)))
    live = m.data / "proxy-live.json"
    was = json.loads(live.read_text(encoding="utf-8"))
    check("proxy-live.json: owner only, no words in it", oct(live.stat().st_mode & 0o777) == "0o600" and sorted(was) == ["at", "pid", "port", "proc"], was)
    m.restart()
    now = json.loads(live.read_text(encoding="utf-8"))
    other = Mind(root, "other", BLOCK, rec, PROCS, trigger=30000, target=16000)
    live.write_text(json.dumps(dict(now, port=other.px.port)), encoding="utf-8")
    g = ask(m, *PROTECT[0][0])
    check("the port belongs to a Ferry with another data dir: CANNOT TELL", g[0] == 6 and "another data dir" in g[1], g[:2])
    live.unlink()
    g = ask(m, *PROTECT[0][0])
    check("an older Ferry, which leaves no file: CANNOT TELL", g[0] == 6 and "proxy-live.json is missing" in g[1], g[:2])
    m.stop()
    other.stop()

    # The CLI is new as soon as the repository is updated; the Ferry that runs is the old one until its restart. It leaves no file, but the
    # port is in ~/preferences.json.
    o = Mind(root, "older", BLOCK, rec, PROCS, tree=before, trigger=30000, target=16000)
    o.hist = work(3, "x") + [user("SECRETB"), asst("k"), user("go")]
    o.send()
    o.tree = REPO
    os.environ.update(HOME=str(root / "older" / "home"), USERPROFILE=str(root / "older" / "home"), FERRY_DATA=str(o.data))
    g = ask(o, *PROTECT[0][0])
    SWITCH.write_text("", encoding="utf-8")
    h = ask(o, *PROTECT[0][0])
    SWITCH.unlink()
    check("after an update, before the restart: the old Ferry is asked at the port of ~/preferences.json: on, nothing is said; the kill switch, NOT PROTECTED",
          g[0] == 0 and g[1].startswith("queued ") and h[0] == 5 and h[1].startswith("NOT PROTECTED") and "kill switch" in h[1], (g[:2], h[:2]))
    os.environ.clear()
    os.environ.update(env)
    o.stop()


def gap(name, tree):
    """The kill switch, a page marked before it and one while it is on, and a curation."""
    m, o = mind(name, tree), {}
    a = m.queue("add", "private", "--grep", "SECRETA")[0]
    turn(m)
    o["before"] = m.status(a)[0]
    SWITCH.write_text("", encoding="utf-8")
    o["asked"] = ask(m, "add", "private", "--grep", "SECRETB")
    turn(m)
    o["status"] = (lambda r: (r[0], first(r[1])))(m.cli("status", o["asked"][2]))
    o["alarm"] = slot(m).get("kind")
    o["curated"], w = curate(m)
    o["A in the index"], o["B in the index"] = "SECRETA" in index(w), "SECRETB" in index(w)
    SWITCH.unlink()
    turn(m)
    o["after"] = m.status(o["asked"][2])[0]
    o["curated again"], w = curate(m)
    o["B later"] = "SECRETB" in index(w)
    o["alarm later"] = slot(m).get("kind")
    m.stop()
    return o


def alarm(before):
    print("ALARM")
    bad = dict(BLOCK, pin_budget_tokens=16000)
    m = mind("alarm", block=bad)
    turn(m)
    turn(m)
    st = json.loads((m.data / "status.json").read_text(encoding="utf-8"))
    check("a refused config: `tags-config` stands over three good turns, in /health and in status.json", slot(m).get("kind") == "tags-config"
          and st.get("ok") is False and st.get("kind") == "tags-config", (slot(m), st))
    m.block = BLOCK
    m.restart()
    turn(m)
    check("... and is gone with a good config", slot(m) == {}, slot(m))
    SWITCH.write_text("", encoding="utf-8")
    one = slot(m).get("kind")
    turn(m)
    turn(m)
    two = slot(m).get("kind")
    SWITCH.unlink()
    check("the kill switch: `tags-kill-switch` at once, over good turns, and gone with it", (one, two, slot(m)) == ("tags-kill-switch", "tags-kill-switch", {}), (one, two, slot(m)))
    m.stop()
    o = mind("alarm-before", before, bad)
    turn(o)
    turn(o)
    check("CONTROL (must FAIL it): before, it was gone after a good turn", slot(o) == {}, slot(o))
    o.stop()

    d = root / "slot-data"
    d.mkdir()
    os.environ.update(FERRY_DATA=str(d), ROLLING_CONTEXT_CURATION="ferry", ROLLING_CONTEXT_HOME=str(root / "slot-rch"), ROLLING_CONTEXT_LOG=str(root / "slot.log"),
                      FERRY_TAGS_JSON=json.dumps(bad), ROLLING_CONTEXT_TRIGGER="30000", ROLLING_CONTEXT_TARGET="16000")
    spec = importlib.util.spec_from_file_location("srv_slot", REPO / "proxy" / "server.py")
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    kind = lambda: (srv._alarm or {}).get("kind")  # noqa: E731
    trail = [kind()]
    srv._carry_why["files"] = ["CLAUDE.md is not carried"]
    srv._carry_alarm()
    same = srv._alarm
    srv._tags_watch()
    trail.append(kind())
    check("the line about the tags goes into the alarm that stands, not into a copy (which could bring back one that was cleared meanwhile)", srv._alarm is same, srv._alarm)
    check("`carry` stands below it, whole", trail == ["tags-config", "tags-config"] and [x["kind"] for x in srv._alarm.get("others", ())] == ["carry"], srv._alarm)
    srv._raise_alarm("curation failing", kind="curation-failing")
    srv._tags_watch()
    check("a worse one has the slot, with this one in `others` and its sentence in `tags_off`; `carry` stands below both", kind() == "curation-failing"
          and [x["kind"] for x in srv._alarm["others"]] == ["tags-config", "carry"] and "tags config invalid" in srv._alarm.get("tags_off", ""), srv._alarm)
    srv._tags_watch()
    srv._carry_alarm()
    check("... and stays there while that holds", kind() == "curation-failing")
    srv._end_alarm("curation-failing")
    srv._carry_why["files"] = []
    srv._carry_alarm()
    check("... and is back when that ends", kind() == "tags-config", srv._alarm)
    srv._convergence["locked_out"] = True
    srv._raise_alarm("NOT CONVERGING", kind="thrash")
    srv._tags_watch()
    a = kind(), "tags_off" in srv._alarm
    srv._raise_alarm("x", kind="raw-size")
    srv._end_alarm("raw-size")
    b = kind()
    srv._convergence["locked_out"] = False
    srv._end_alarm("thrash")
    check("`thrash` the same; and a lockout stands before the tags do", (a, b, kind()) == (("thrash", True), "thrash", "tags-config"), (a, b, kind()))
    srv._raise_alarm("upstream 400")
    srv._check_model_leak("claude-opus-5-5", "", 5, True, "s")
    check("an alarm without a kind is not taken for a free slot", srv._alarm.get("alarm") == "upstream 400", srv._alarm)
    srv._clear_alarm()
    srv._tags_fault = None
    srv._tags_watch()
    st = json.loads((d / "status.json").read_text(encoding="utf-8"))
    check("nothing wrong any more: the slot is free, status.json says ok", srv._alarm is None and st.get("ok") is True, (srv._alarm, st))


try:
    before, sha = tp.history_tree_before(root, "before", "def _tags_watch(", "proxy/server.py")
    check(f"the control tree is the parent of the change, from history ({str(sha)[:10]})", before is not None, sha)
    said(before)
    print("GAP")
    o = gap("gap", REPO)
    check("under the kill switch: NOT PROTECTED, exit 5, `status` too, and an alarm", o["asked"][0] == 5 and o["asked"][1].startswith("NOT PROTECTED: tags are off in the running Ferry")
          and o["status"][0] == 5 and o["status"][1].startswith("NOT PROTECTED") and o["alarm"] == "tags-kill-switch", o)
    check("... and it is true: the page marked then is in the next index, the one marked before is not; with tags on again it is applied and leaves with the next "
          "curation", o["before"] == 0 and o["curated"] and not o["A in the index"] and o["B in the index"] and o["after"] == 0 and o["curated again"] and not o["B later"]
          and o["alarm later"] is None, o)
    c = gap("gap-before", before)
    check("CONTROL (must FAIL it): before, the same page in the same index, and the mind was told `queued`, exit 0, then `pending`, and there was no alarm",
          c["B in the index"] and c["asked"][0] == 0 and c["asked"][1].startswith("queued") and "pending" in c["status"][1] and c["alarm"] is None, c)
    alarm(before)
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
