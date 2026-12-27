#!/usr/bin/env python3
"""--key <hash16>.<n>: the whole turn that holds a page, for pin, unpin, add, rm and yeet (Hark, 2026-12-27; asked for by Zara).

A viewer knows a page by its key and by nothing readable; until now no command took it, so it could write none for `unpin`.

  PIN      the key `ls --json` prints takes that very pin away, a private one too: it stays private, and no file or row that Ferry writes for people names
           the key. By any page of the turn. Also when an earlier copy of the page is gone (the number in the key moved), and when the turn is gone.
  ANY      pin, add TAG, add private, rm TAG, yeet by the key of any page; and it is the whole turn.
  GUESS    a page whose text stands in several turns: refused, with the count, exit 3, nothing changed; another page of the turn will do. An unknown key, a
           malformed one, a turn that is not finished: said.

Control: the tree before, from history. Private temp root.
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "proxy"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
from _tags_s3 import Checker, Mind, asst, contains, honest, user, work  # noqa: E402
from pagekey import page_keys  # noqa: E402

check = Checker()
root = Path(tempfile.mkdtemp(prefix="ferry-tags-key-"))
PROCS = []
rec = tp.Recorder(tokens_for_body=honest)
BLOCK = {"enabled": True, "kill_switch": str(root / "no-switch"), "capacity_margin_tokens": 1000, "pin_budget_tokens": 4000, "set_op_max_per_window": 50}
SESS = "sess-key"
os.environ["CLAUDE_CODE_SESSION_ID"] = SESS               # (Mind.cli then puts the command and its answer into the history)


class M(Mind):
    def go(self, *args):
        """Ask, and send the next request. -> (exit code of `status`, its first line, the receipt)."""
        rc, out = self.cli(*args)
        oid = tp.queued_id(out)
        if oid is None:
            return rc, out.strip().splitlines()[0], {}
        self.hist += [asst("k"), user("on")]
        self.send(session=SESS)
        rc, out = self.cli("status", oid)
        return rc, out.strip().splitlines()[0], json.loads(next(x for x in out.splitlines() if x.startswith("{")))

    def key(self, words):
        return next(k for k, m in zip(page_keys(self.hist), self.hist) if words in json.dumps(m["content"]))

    def ls(self):
        r = json.loads(next(x for x in self.cli("ls", "--json")[1].splitlines() if x.startswith("{")))
        return r["pins"]


def mind(name, tree=REPO):
    m = M(root, name, BLOCK, rec, PROCS, tree=tree, trigger=200000, target=100000)
    m.hist = [user("same words"), asst("same answer")] + work(2, "w", 300) + [user("PINPAGE one"), asst("PINPAGE kept")] + [user("same words"), asst("the second time")] \
        + [user("same words"), asst("the third time")] + [user("SETPAGE a"), asst("SETPAGE b")] + work(1, "v", 300) + [user("go")]
    m.send(session=SESS)
    return m


try:
    before, sha = tp.history_tree_before(root, "before", "def _select_key(", "proxy/ferry_tags.py")
    check(f"control setup: the tree before, from history ({str(sha)[:10]})", before is not None, sha)
    print("PIN")
    m = mind("pin")
    m.go("add", "private", "--grep", "PINPAGE")
    m.go("pin", "--grep", "PINPAGE")
    pins = m.ls()
    rc, said, r = m.go("unpin", "--key", pins[0]["key"])
    side = m.side()
    check("`unpin --key` with what `ls --json` printed: applied to that turn, and the pin is gone", len(pins) == 1 and pins[0]["private"] and rc == 0 and "applied: 1 turn, " in said and m.ls() == [], (pins, rc, said))
    check("... the page is private still", sum(bool(b.get("private")) for b in side["bindings"].values()) == 2, side["bindings"])
    logs = "".join(p.read_text(encoding="utf-8", errors="replace") for p in (m.data / "tags.receipts.jsonl", m.data / "metrics.csv", root / "pin" / "debug.log"))
    keys = [k for k, b in side["bindings"].items() if b.get("private")]
    check("... and its key stands in no receipt, row or log line", len(keys) == 2 and not any(k in logs for k in keys), [k for k in keys if k in logs])
    # pinned: a turn whose first page stands in three turns. Then the first copy goes, and every number after it is one less.
    rc, _said, _r = m.go("pin", "--grep", "the second time")
    k2 = m.ls()[0]["key"]
    m.hist = m.hist[2:]
    m.send(session=SESS)
    now = [k for k, x in zip(page_keys(m.hist), m.hist) if x["content"] == "same words" or "same words" in json.dumps(x["content"])]
    rc2, said, _r = m.go("unpin", "--key", k2)
    check(f"an earlier copy of its first page is gone ({k2[-2:]} is now {now[0][-2:]}): the pin is found by all its pages, and is gone", rc == rc2 == 0 and k2.endswith(".2") and now[0].endswith(".1") and m.ls() == [],
          (k2, now, said, m.ls()))
    m.go("pin", "--grep", "SETPAGE a")
    k3, second = m.ls()[0]["key"], m.key("SETPAGE b")
    m.hist = [user("This session is being continued: a summary")] + work(3, "n", 200) + [user("go")]
    m.send(session=SESS)
    rc, said, _r = m.go("unpin", "--key", second)
    check("a pin whose turn is gone (/compact), by the key of its second page: it can still be let go", k3 != second and rc == 0 and m.ls() == [], (rc, said, m.ls()))
    m.stop()

    print("ANY")
    m = mind("any")
    a, b = m.key("SETPAGE a"), m.key("SETPAGE b")
    got = {}
    got["pin"] = m.go("pin", "--key", b)[0], [(p["key"], p["pages"]) for p in m.ls()] == [(a, 2)]
    got["unpin"] = m.go("unpin", "--key", b)[0], m.ls() == []
    got["add"] = m.go("add", "tale", "--key", b)[0], [len(g["keys"]) for g in m.side()["sets"]["tale"]["groups"].values()] == [2]
    got["rm"] = m.go("rm", "tale", "--key", a)[0], not (m.side()["sets"].get("tale") or {}).get("groups")
    got["private"] = m.go("add", "private", "--key", b)[0], sorted(k for k, x in m.side()["bindings"].items() if x.get("private")) == sorted([a, b])
    got["yeet"] = m.go("yeet", "--key", m.key("PINPAGE kept"))[0], not contains(rec.last["messages"], "PINPAGE one") and not contains(rec.last["messages"], "PINPAGE kept")
    check("pin, unpin, add, rm, add private, yeet, by the key of the turn's first or last page: applied, to the whole turn", all(v == (0, True) for v in got.values()), got)

    print("GUESS")
    side = m.side()
    rc, said, r = m.go("pin", "--key", m.key("same words"))
    check("a text that stands in three turns: refused, exit 3, with the count and what to do; no pin", rc == 3 and "refused:ambiguous-key" in said and "3 turns hold a page with this very text" in said and "another page" in said
          and m.ls() == [], (rc, said))
    rc, said, _r = m.go("pin", "--key", m.key("the third time"))
    check("... the key of the other page of that turn: applied to that one", rc == 0 and len(m.ls()) == 1 and m.ls()[0]["key"] == m.key("same words")[:-1] + "3", (rc, said, m.ls()))
    rc, said, _r = m.go("pin", "--key", "0123456789abcdef.1")
    check("an unknown key: failed, and said", rc == 2 and "No turn of this conversation holds that page" in said, (rc, said))
    m.hist += [asst("k"), user("OPENTURN words")]
    m.hist = m.hist[:-1] + [user("BROKEN words"), {"role": "assistant", "content": [fx.tool_use("toolu_b", "Bash", command="x")]}, user("on")]
    rc, said, _r = m.go("pin", "--key", m.key("BROKEN"))
    check("a turn that was broken off: failed, and said", rc == 2 and "broken off" in said, (rc, said))
    bad = [m.cli("pin", "--key", x)[0] for x in ("abc", "0123456789abcdef", "0123456789ABCDEF.1", "0123456789abcdef.1; rm")]
    check("a malformed key: exit 2 at the command, nothing is queued", bad == [2] * 4 and not (m.data / "tags.ops.jsonl").exists(), bad)
    m.stop()
    o = mind("before-m", before)
    o.go("pin", "--grep", "PINPAGE")
    rc, out = o.cli("unpin", "--key", o.ls()[0]["key"])
    check("CONTROL (must FAIL it): before, no command took a key", rc == 2 and "malformed selector" in out and len(o.ls()) == 1, (rc, out))
    o.stop()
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
