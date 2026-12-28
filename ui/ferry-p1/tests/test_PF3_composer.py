"""PF3 (D2-04, D2-05, D2-18, D2-22, undo) -- The ONE composer (tabs/pins-core.js, the very file the page imports),
run under node over SYNTHETIC rows, no browser:
  - every composed command is ONE line that runs EVERY command and says each one's own exit code (`c1; echo "1 of 2: exit $?"; c2; ...`), never &&:
    a marking command that exits 5 or 6 has queued its op, and && would drop the rest; every ferry_tag.py is `python3 <clone>/proxy/
    ferry_tag.py`; exit-code text under every command, N of N;
  - never `--line`, `--from-find` or `--seq`; ords collapse ([3],[4],[5] -> 3-5) and round to whole groups (ord 10
    with 3 pages -> 10-12); Yeet now on a pinned row is `unpin ...; ...; yeet ...`;
  - a private row's ord (77) and key never appear in any message or command; it becomes the "you hold privately"
    request with its size and the mind's own label; no content sentinel anywhere;
  - every message ends with the fixed closing, carries a p-<yyyymmdd>-<h8> id;
  - undo of an applied yeet is `re-thunk <the receipt's set>`, and nothing for a set name that is not yeet-<8 hex>;
  - the Yeet-now subtitle never names a fixed time; with minimal rules active it says "can be hours"; under the
    kill switch "while the kill switch is present";
  - a pin's state line says "in <pos> view now" only for state riding on a FRESH request; a riding 6 h old
    reads "was in <pos> view at the last request Ferry saw ... 6.0 h ago"; every line has "as of <state_ts>"; any
    other word reads "not in <pos> view, or not whole, ...: <why>" or "not known yet", and "Ferry is not running" when Ferry does not answer; never "kept" (real-data check, M2);
  - the riding count leaves unknown out of the denominator: 0 of 5 never stands for "Ferry is not running" (M2);
  - a message with no command in it never says "run the command".
CONTROL PF3: && again.  PF3-priv: a private row fed as public.  PF3-seq: --seq.  PF3-time: a fixed time.
"""
import json
import os
import re
import subprocess
import tempfile
import unittest

import fixture as F
import controls

CLONE = "/home/mind-a/ferry-clone"
SENT = "ZQXCONTENT5150"
ROWS = [
    {"kind": "pin", "private": False, "ord": 3, "pages": 1, "tokens_est": 4000, "role": "user", "seq": 11, "key": "aaaa.1", "join": "current"},
    {"kind": "pin", "private": False, "ord": 4, "pages": 1, "tokens_est": 1000, "role": "assistant", "seq": 12, "key": "bbbb.1", "join": "current"},
    {"kind": "pin", "private": False, "ord": 5, "pages": 1, "tokens_est": 500, "role": "assistant", "seq": 13, "key": "cccc.1", "join": "legacy"},
    {"kind": "priority", "private": False, "ord": 10, "pages": 3, "tokens_est": 9000, "role": "user", "seq": 20, "key": "dddd.1", "join": "current"},
    {"kind": "pin", "private": True, "ord": 77, "key": "PRIVKEY77", "tokens_est": 9100, "name": "letter draft", "gist": SENT},
]
CTX = {"clone": CLONE, "hArg": "person-a", "hName": "Person-A", "mName": "Mind-A", "now": 1798416000,
       "quota": {"pinned_est": 150000, "pin_budget": 155000, "priority_est": 9000, "priority_budget": 100000},
       "headroom": {"context": 500000, "window": 1000000}}
JS = r"""
const P = await import(process.argv[2]);
const rows = JSON.parse(process.argv[3]), ctx = JSON.parse(process.argv[4]);
const NOW = Date.parse("2026-12-20T10:00:00Z") / 1000;
const out = { actions: {} };
for (const a of ["keep-always", "keep-longer", "yeet-now", "let-go", "mark-private"]) {
  out.actions[a] = P.composeAction(a, rows, ctx);
  out.actions[a + ":private-only"] = P.composeAction(a, rows.filter(r => r.private), ctx);
  out.actions[a + ":pin3"] = P.composeAction(a, [rows[0]], ctx);
}
out.undo = P.undoYeet("yeet-0badc0de", ctx); out.undoBad = P.undoYeet("core; rm -rf x", ctx);
out.together = P.readTogether(ctx);
out.sub = { quiet: P.yeetSubtitle({ pos: "Mind-A's", lastMainAge: 6 * 3600, minimalRules: 2, killSwitch: false }),
            none: P.yeetSubtitle({ pos: "Mind-A's", lastMainAge: 120, minimalRules: 0, killSwitch: false }),
            kill: P.yeetSubtitle({ pos: "Mind-A's", lastMainAge: 120, minimalRules: 0, killSwitch: true }) };
out.states = Object.fromEntries(["riding", "cut-inside-group", "waiting-for-place", "reworded", "retry-without-pins", "overlay-refused",
  "not-in-this-history", "kill-switch", "tags-off", "unknown", "something-new", null].map(s => [String(s), P.stateLine({ state: s, state_ts: "2026-12-20T10:00:00Z" }, { now: NOW + 120 }).line]));
out.down = P.stateLine({ state: "unknown", state_ts: "2026-12-20T10:00:00Z" }, { pos: "their", ferryUp: false, now: NOW + 120 }).line;
const ride = (dt, o = {}) => P.stateLine({ state: "riding", state_ts: "2026-12-20T10:00:00Z" }, { pos: "their", now: NOW + dt, ...o }).line;
out.ride = { fresh: ride(120), h6: ride(6 * 3600), down: ride(120, { ferryUp: false }),
  noTime: P.stateLine({ state: "riding" }, { now: NOW }).line, dayOnly: P.stateLine({ state: "riding", state_day: "2026-12-20" }, { now: NOW }).line };
const five = ["unknown", "unknown", "unknown", "unknown", "unknown"].map(s => ({ kind: "pin", state: s }));
out.summary = { down: P.ridingSummary(five, { pos: "their", ferryUp: false }), restarted: P.ridingSummary(five, { pos: "their" }),
  mixed: P.ridingSummary([{ kind: "pin", state: "riding" }, { kind: "pin", state: "reworded" }, { kind: "pin", state: "unknown" }], { pos: "their", at: "2026-12-20T10:00:00Z", now: NOW + 120 }),
  mixed6h: P.ridingSummary([{ kind: "pin", state: "riding" }, { kind: "pin", state: "reworded" }], { pos: "their", at: "2026-12-20T10:00:00Z", now: NOW + 6 * 3600 }) };
out.sentNull = P.sentToLine(null);
out.sentTo = P.sentToLine("api.provider-a.test");
out.filter = P.proposeFilter({ kind: "doorbell", policy: "minimal", humanSender: true }, ctx);
out.filterOk = P.proposeFilter({ kind: "hb", policy: "discard", humanSender: false }, ctx);
console.log(JSON.stringify(out));
"""


class PF3Composer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not F.NODE:
            raise unittest.SkipTest("COULD-NOT-RUN: no node")
        mod = controls.ui_file(os.path.join("tabs", "pins-core.js"))
        with tempfile.TemporaryDirectory(prefix="obs-pf3-") as d:
            js = os.path.join(d, "run.mjs")
            with open(js, "w") as f:
                f.write(JS)
            r = subprocess.run([F.NODE, js, "file://" + mod, json.dumps(ROWS), json.dumps(CTX)], capture_output=True, text=True, timeout=60)
        if r.returncode:
            raise AssertionError("node: " + r.stderr[-600:])
        cls.o = json.loads(r.stdout.strip().splitlines()[-1])

    def all_texts(self):
        o = self.o
        t = []
        for a in o["actions"].values():
            t += [a["message"], a["command"]] + a["commands"]
        t += [o["undo"]["message"], o["undo"]["command"], o["together"]["message"], o["filterOk"]["message"]]
        return t

    def test_one_line_and_prefix(self):
        cmds = [a["command"] for a in self.o["actions"].values() if a["command"]] + [self.o["undo"]["command"]]
        bad = []
        for c in cmds:
            parts = re.split(r'; echo "(\d+) of (\d+): exit \$\?"(?:; |$)', c)
            n = c.count("ferry_tag.py")
            if "\n" in c or "&&" in c:
                bad.append("not one line that runs every command: %r" % c)
            elif n > 1 and (parts[1::3] != [str(i + 1) for i in range(n)] or set(parts[2::3]) != {str(n)} or parts[-1] or any(";" in x for x in parts[::3])):
                bad.append("not every command says its exit code: %r" % c)
            elif n == 1 and ";" in c:
                bad.append("one command, joined: %r" % c)
            for m in re.finditer(r"(\S*)ferry_tag\.py", c):
                if m.group(1) != "python3 " and not m.group(0).startswith(CLONE + "/proxy/"):
                    pass
            n_tag = c.count("ferry_tag.py")
            n_full = c.count("python3 %s/proxy/ferry_tag.py" % CLONE)
            if n_tag != n_full:
                bad.append("a bare ferry_tag.py: %r" % c)
        msgs = [a for a in self.o["actions"].values() if a["command"]]
        with_exit = sum(1 for a in msgs if "Exit 0 = queued, not done." in a["message"] and "status <op_id>" in a["message"])
        codes = sum(1 for a in msgs if "5 = tags are off: this one is queued, but nothing is protected" in a["exit"] and "6 = no Ferry could be asked" in a["exit"])
        self.assertEqual(codes, len(msgs))
        mp = self.o["actions"]["mark-private"]
        self.assertIn("It acts at once, at your next message (add `--later` to wait", mp["message"])
        self.assertIn('says "waits" until that turn ends', mp["message"])
        self.assertNotIn("--now", mp["message"])
        print("PF3 commands: %d composed; && or newline joins, unsaid exit codes + bare ferry_tag.py: %d; exit-code text on %d of %d" % (len(cmds), len(bad), with_exit, len(msgs)))
        self.assertEqual(bad, [])
        self.assertEqual(with_exit, len(msgs))

    def test_selectors(self):
        a = self.o["actions"]
        allc = " ".join(x["command"] for x in a.values())
        bad = [s for s in ("--line", "--from-find", "--seq") if s in allc]
        ya = a["yeet-now"]["command"]
        ok_collapse = "unpin --ord 3-5 " in ya and "yeet --ord 3-5 " in ya
        ok_group = "rm priority --ord 10-12 " in ya and "yeet --ord 10-12 " in ya
        ok_pin3 = re.fullmatch(r"python3 \S+ unpin --ord 3 --proposed-by person-a --via chat; echo \"1 of 2: exit \$\?\"; python3 \S+ yeet --ord 3 --proposed-by person-a --via chat; echo \"2 of 2: exit \$\?\"", a["yeet-now:pin3"]["command"])
        print("PF3 selectors: forbidden %s; 3,4,5 -> 3-5: %s; ord 10 x 3 pages -> 10-12: %s; pinned yeet = unpin, then yeet: %s; legacy check line: %r"
              % (bad, ok_collapse, ok_group, bool(ok_pin3), a["yeet-now"]["check"]))
        self.assertEqual(bad, [])
        self.assertTrue(ok_collapse and ok_group and ok_pin3)
        self.assertEqual(a["yeet-now"]["check"], "python3 %s/proxy/ferry_tag.py ls" % CLONE)

    def test_private_never_named(self):
        texts = self.all_texts()
        hits = sum(len(re.findall(r"\b77\b", t)) + t.count("PRIVKEY77") + t.count(SENT) for t in texts)
        po = self.o["actions"]["yeet-now:private-only"]
        print("PF3 private: ord 77 / key / content found %d times over %d texts; private-only request: %r" % (hits, len(texts), po["message"][:160]))
        self.assertEqual(hits, 0)
        self.assertEqual(po["commands"], [])
        self.assertIn("you hold privately (≈9,100 tokens) (you call it: letter draft)", po["message"])

    def test_ids_and_closing(self):
        bad = []
        for k, a in self.o["actions"].items():
            if not re.fullmatch(r"p-\d{8}-[0-9a-f]{8}", a["id"]):
                bad.append("%s: id %r" % (k, a["id"]))
            first = ("If you agree, run the command." if a["commands"] else
                     "If you agree, do it in your own words with ferry_tag.py: the page wrote no command for this.")
            want = "%s If not, reply `declined %s` and, if you like, why. Not now is also an answer. Nothing has been changed: this is a request, not an action." % (first, a["id"])
            if not a["message"].endswith(want):
                bad.append("%s: closing" % k)
            if not a["commands"] and "run the command" in a["message"]:
                bad.append("%s: promises a command it does not hold" % k)
        print("PF3 ids + closing: %d problems over %d messages" % (len(bad), len(self.o["actions"])))
        self.assertEqual(bad, [])

    def test_cost_preview(self):
        p = self.o["actions"]["keep-always"]["preview"]
        print("PF3 keep-always preview: %s" % p)
        self.assertTrue(any("Ferry will likely refuse this pin" in x and "tokens (est.) over budget" in x for x in p))
        self.assertIn("Ferry decides at consume time; the receipt is the truth.", p)

    def test_undo_from_receipt(self):
        u, b = self.o["undo"], self.o["undoBad"]
        print("PF3 undo: %r; a non-yeet set name -> %r" % (u["command"], b))
        self.assertEqual(u["command"], "python3 %s/proxy/ferry_tag.py re-thunk yeet-0badc0de --proposed-by person-a --via chat" % CLONE)
        self.assertIsNone(b)

    def test_yeet_timing(self):
        s = self.o["sub"]
        fixed = [k for k, v in s.items() if re.search(r"\d+\s*min\b|about \d", v.split("last main-stream request")[0] + v.split("ago")[-1])]
        print("PF3 yeet subtitle: quiet -> %r; kill -> %r; fixed-time promises %d" % (s["quiet"], s["kill"], len(fixed)))
        self.assertEqual(fixed, [])
        self.assertIn("can be hours", s["quiet"])
        self.assertIn("will stay queued while the kill switch is present", s["kill"])
        self.assertNotIn("can be hours", s["none"])

    def test_states(self):
        st = self.o["states"]
        bad = [k for k, v in st.items() if (v.startswith("in the mind's view now")) != (k == "riding") or "kept" in v]
        sm = self.o["summary"]
        print("PF3 states: %s; Ferry down: %r; summaries %s" % (st, self.o["down"], sm))
        self.assertEqual(bad, [])
        ASOF = "(as of 2026-12-20 10:00Z, 2 min ago)"
        self.assertTrue(st["something-new"].startswith("not known yet " + ASOF))
        self.assertTrue(all(ASOF in v for k, v in st.items() if k not in ("null", "kill-switch", "tags-off")))
        self.assertEqual(st["unknown"], st["something-new"])
        self.assertTrue(all(st[k] == "Ferry's privacy is off since 2026-12-20 10:00Z (2 min ago); new private marks don't work." for k in ("kill-switch", "tags-off")))
        self.assertTrue(all(v.startswith("not in the mind's view, or not whole, at the last request Ferry saw: ")
                            for k, v in st.items() if k not in ("null", "kill-switch", "tags-off", "unknown", "something-new", "riding", "not-in-this-history")))
        self.assertTrue(st["not-in-this-history"].startswith("Not in the mind's window: its turn is no longer part of"))      # row PF15
        self.assertEqual(st["riding"], "in the mind's view now " + ASOF)
        rd = self.o["ride"]
        print("PF3 riding by age: %s" % rd)
        self.assertTrue(rd["fresh"].startswith("in their view now"))
        self.assertEqual(rd["h6"], "was in their view at the last request Ferry saw (as of 2026-12-20 10:00Z, 6.0 h ago); not known since")
        self.assertEqual([k for k in ("h6", "down", "noTime", "dayOnly") if "view now" in rd[k]], [])
        self.assertTrue("view now" not in sm["mixed6h"] and "6.0 h ago" in sm["mixed6h"])
        self.assertTrue(self.o["down"].startswith("not known: Ferry is not running"))
        self.assertTrue(sm["down"].startswith("Ferry is not running") and "0 of" not in sm["down"])
        self.assertTrue(sm["restarted"].startswith("Not known yet") and "0 of" not in sm["restarted"])
        self.assertEqual(sm["mixed"], "In their view now: 1 of the 2 pins whose state is known · 1 not known (as of 2026-12-20 10:00Z, 2 min ago).")
        self.assertTrue(self.o["sentNull"].startswith("goes to — word for word"))
        self.assertEqual(st["null"], "state: Ferry did not say")
        self.assertTrue(self.o["sentTo"].startswith("goes to api.provider-a.test word for word on every full request — private covers what Ferry writes, not what the provider sees"))

    def test_filter_consent(self):
        print("PF3 filter: minimal for a kind a person rings -> refused %r; discard -> %r" % (self.o["filter"]["refused"], self.o["filterOk"]["message"][:120]))
        self.assertTrue(self.o["filter"]["refused"])
        self.assertIn("consent f-", self.o["filterOk"]["message"])
        self.assertIn("each ring would still reach your whole mind", self.o["filterOk"]["message"])


if __name__ == "__main__":
    unittest.main()
