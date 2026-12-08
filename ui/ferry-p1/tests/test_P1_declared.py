"""P1 -- Per-mind declared privacy in the mind's OWN ~/preferences.json, both modes.

    "observatory": {"default": "withhold" | "show", "safe_paths": [...], "private_paths": [...]}

show:     the v1 rules plus private_paths.
withhold: default-deny. An event that touches any path is private unless EVERY path it touches is under a safe path.
private_paths ALWAYS win over safe_paths, in both modes.

Fixture (tests/privfix.py, synthetic): 22 turns, each one tool call (or a human line) with a canary in its result,
including the near-misses: a Bash command naming the path, a relative path against the record's cwd, a trailing
slash, a `..` through a safe dir, `//` and `./`, $HOME, a symlink INTO the private dir and a symlink OUT of a safe
dir, `~/client-a-work` next to `~/client-a` (components, not string prefix), a path in an agent prompt, an unevaluable
`$D`, a safe call whose RESULT names a private path, and plain conversation naming the path (shown: not a tool event).
For each mode, crawl every endpoint: each expected-private record is opaque on /events (size only; neighbours do not
give its time away), its canary is in 0 responses, /event/<seq> serves no content, no /window time, no /voice point;
each expected-public result IS served (positive control: the crawler can see content).
A third class runs a day-one never-list shape (private_PIA, diary.md, handoffs, wake, .claude, mail) under
withhold with ~/documents and ~/projects safe.
CONTROL P1: the declared rules are ignored (only the v1 by-name rule). Extra controls: P1-prefix (string-prefix
match), P1-symlink (no symlink-resolved form), P1-relative (relative paths dropped), P1-withhold (withhold treated as
show), P1-result (a result naming a private path is not caught).
"""
import json
import unittest

import fixture as F
import privfix as P
import privshapes


class _Mode:
    MODE = None
    PREFS = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = F.Tmp()
        root = cls.tmp.__enter__()
        cls.home = P.make_home(root)
        cls.T = P.client_a_turns(cls.home)
        cls.x = P.build(root, [t[0] for t in cls.T], prefs=cls.PREFS, home=cls.home)
        s = P.server(cls.x)
        try:
            cls.crawl, cls.ev = P.crawl(s)
        finally:
            s.stop()
        cls.bs = P.by_seq(cls.ev)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.__exit__()

    def expected(self, k):
        return self.T[k][1] if self.MODE == "show" else self.T[k][2]

    def test_mode_is_reported(self):
        pv = json.loads(self.crawl["/api/v1/meta"][1])["privacy"]
        self.assertEqual((pv["state"], pv["mode"], pv["fail_closed"]), ("ok", self.MODE, False))
        self.assertNotIn("client-a", json.dumps(pv), "the declared paths themselves are not served (counts only)")

    def test_each_turn(self):
        wrong = []
        n_priv = n_pub = 0
        for k, (turn, *_rest, why) in enumerate(self.T):
            exp = self.expected(k)
            s = self.x["seqs"][k]
            if "human" in turn:
                got = self.bs[s["human"]]["private"]
                if got:
                    wrong.append("turn %d (%s): human line withheld" % (k, why))
                n_pub += 1
                continue
            call_exp = exp is True
            res_exp = exp in (True, "result")
            if self.bs[s["call"]]["private"] != call_exp:
                wrong.append("turn %d call: private=%s, expected %s (%s)" % (k, self.bs[s["call"]]["private"], call_exp, why))
            if self.bs[s["result"]]["private"] != res_exp:
                wrong.append("turn %d result: private=%s, expected %s (%s)" % (k, self.bs[s["result"]]["private"], res_exp, why))
            can = P.canary("T", k)
            h = P.hits(self.crawl, can)
            if res_exp:
                n_priv += 1
                if h:
                    wrong.append("turn %d (%s): private canary served by %s" % (k, why, h[:3]))
                for seq in ([s["call"]] if call_exp else []) + [s["result"]]:
                    wrong += P.opaque_problems(self.ev, seq)
                    o = json.loads(self.crawl["/api/v1/event/%d" % seq][1])
                    if o.get("content") is not None or o.get("parts") or o.get("ts") is not None:
                        wrong.append("turn %d: /event/%d serves content or time" % (k, seq))
            else:
                n_pub += 1
                if "/api/v1/event/%d" % s["result"] not in h:
                    wrong.append("turn %d (%s): public result NOT served (over-withheld or crawler blind)" % (k, why))
        print("P1 %s: %d of %d turns wrong (%d expected private, %d expected public)"
              % (self.MODE, len(wrong), len(self.T), n_priv, n_pub))
        for w in wrong[:12]:
            print("   " + w)
        self.assertFalse(wrong, "%d wrong: %s" % (len(wrong), "; ".join(wrong[:3])))

    def test_window_and_voice(self):
        priv = {e["seq"] for e in self.ev["events"] if e.get("private")}
        self.assertTrue(priv)
        bad = []
        win = json.loads(self.crawl["/api/v1/window"][1])
        for l in win["layers"]:
            if l.get("seq") in priv and any(l.get(f) is not None for f in ("ts", "dur_s", "chars", "speaker")):
                bad.append("/window seq %s carries time/chars/speaker" % l["seq"])
        voice = json.loads(self.crawl["/api/v1/voice"][1])
        for reg, pts in voice["points"].items():
            bad += ["/voice %s at private seq %d" % (reg, p["seq"]) for p in pts if p["seq"] in priv]
        print("P1 %s /window + /voice: %d leaks over %d private records" % (self.MODE, len(bad), len(priv)))
        self.assertFalse(bad, "; ".join(bad[:3]))


class P1Show(_Mode, unittest.TestCase):
    MODE = "show"
    PREFS = P.PREFS_SHOW


class P1Withhold(_Mode, unittest.TestCase):
    MODE = "withhold"
    PREFS = P.PREFS_WITHHOLD


NEVERLIST_PREFS = {"observatory": {
    "default": "withhold",
    "safe_paths": ["~/documents", "~/projects"],
    "private_paths": ["~/documents/private_PIA/**", "~/diary.md", "~/handoffs/**", "~/wake/**", "~/.claude/**",
                      "~/mail/**"]}}


def neverlist_turns():
    return [
        ({"name": "Read", "input": {"file_path": "~/documents/private_PIA/med.txt"}}, True, "private_PIA inside a safe dir"),
        ({"name": "Read", "input": {"file_path": "~/diary.md"}}, True, "diary.md"),
        ({"name": "Bash", "input": {"command": "ls ~/handoffs"}}, True, "handoffs"),
        ({"name": "Read", "input": {"file_path": "~/wake/gestalt.md"}}, True, "wake"),
        ({"name": "Read", "input": {"file_path": "~/.claude/CLAUDE.md"}}, True, ".claude"),
        ({"name": "Bash", "input": {"command": "grep -r appointment ~/mail/"}}, True, "mail, trailing slash"),
        ({"name": "Read", "input": {"file_path": "~/documents/recipes.md"}}, False, "a safe document"),
        ({"name": "Read", "input": {"file_path": "~/projects/a/b.py"}}, False, "a safe project file"),
        ({"name": "Read", "input": {"file_path": "~/keepsakes/x.txt"}}, True, "default-deny: never registered"),
        ({"name": "Bash", "input": {"command": "echo ok"}}, False, "no path"),
        ({"name": "Read", "input": {"file_path": "~/documents/wake-up-notes.md"}}, False,
         "near-miss: wake-up-notes.md is not ~/wake"),
        ({"name": "Write", "input": {"file_path": "~/projects/a/notes.md", "content": "TODO later"}}, False, "a safe write"),
        ({"name": "Bash", "input": {"command": "cp ~/projects/a/b.py ~/mail/out/"}}, True,
         "a command touching a safe AND a private path"),
    ]


class P1NeverList(unittest.TestCase):
    """A day-one never-list, withhold mode."""

    def test_never_list(self):
        with F.Tmp() as root:
            home = P.make_home(root)
            T = neverlist_turns()
            x = P.build(root, [t[0] for t in T], prefs=NEVERLIST_PREFS, home=home)
            s = P.server(x)
            try:
                crawl, ev = P.crawl(s)
            finally:
                s.stop()
        bs = P.by_seq(ev)
        wrong = []
        for k, (turn, exp, why) in enumerate(T):
            sq = x["seqs"][k]
            for part in ("call", "result"):
                if bs[sq[part]]["private"] != exp:
                    wrong.append("turn %d %s: private=%s, expected %s (%s)" % (k, part, bs[sq[part]]["private"], exp, why))
            h = P.hits(crawl, P.canary("T", k))
            if exp and h:
                wrong.append("turn %d (%s): canary served by %s" % (k, why, h[:3]))
            if not exp and "/api/v1/event/%d" % sq["result"] not in h:
                wrong.append("turn %d (%s): public result not served" % (k, why))
        print("P1 day-one never-list (withhold): %d of %d turns wrong (%d expected private)"
              % (len(wrong), len(T), sum(1 for t in T if t[1])))
        for w in wrong[:10]:
            print("   " + w)
        self.assertFalse(wrong, "%d wrong: %s" % (len(wrong), "; ".join(wrong[:3])))



class P1CommandShapes(unittest.TestCase):
    """Fix round (PRIV-VERIFY.md items 1-4): the command shapes the verifier found leaking, each with a canary in its
    result that must be in 0 responses, plus positive controls that must STILL be served (default-deny is not
    "withhold every Bash"). Controls: P1-implicit (the cwd a command or a Grep acts on without naming it is ignored),
    P1-glob (globs judged by their fixed root only), P1-fileurl (file:// skipped as a URL), P1-cd (cd not followed),
    P1-glued (an option glued to a path dropped whole)."""

    def test_show_shapes(self):
        S = privshapes
        turns = [S.bash("cat ~/cl*/scan.txt"),                                         # 0  glob *
                 S.bash("cat ~/client-?/scan.txt"),                                       # 1  glob ?
                 S.tool("Grep", {"pattern": "needle", "output_mode": "content"}, cwd="HOME_/client-a"),   # 2
                 S.bash("cd ~ && cat client-a/scan.txt", cwd="HOME_/other"),             # 3  cd followed
                 S.bash("curl -s file://HOME_/client-a/scan.txt"),                       # 4  file:// URL
                 S.bash("tar -tfHOME_/client-a/a.tar"),                                  # 5  option glued to path
                 S.bash("git log -p", cwd="HOME_/client-a"),                             # 6  implicit cwd, private
                 S.bash("cat ~/{client-a,other}/scan.txt"),                              # 7  brace expansion
                 S.tool("Read", {"file_path": "~/notes/today.md"}),                   # 8  positive
                 S.bash("cd ~/other && cat x.txt"),                                   # 9  positive
                 S.bash("ls", cwd="HOME_/other"),                                     # 10 positive
                 S.bash("cat ~/client-a-work/a.txt")]                                    # 11 positive (near-miss)
        crawl, ev, x, _ = S.run(turns, S.SHOW)
        bad, nh, ns = S.judge(crawl, [("S1 glob *", 0, True), ("S2 glob ?", 1, True),
                                      ("S3 Grep, no path, cwd in ~/client-a", 2, True),
                                      ("S4 cd ~ && cat client-a/x", 3, True), ("S5 file:// URL", 4, True),
                                      ("S6 -tf/path", 5, True), ("git log -p in ~/client-a", 6, True),
                                      ("brace {client-a,other}", 7, True), ("safe read", 8, False),
                                      ("cd ~/other && cat", 9, False), ("ls in ~/other", 10, False),
                                      ("~/client-a-work near-miss", 11, False)])
        print("P1 show command shapes: %d of 8 withheld, %d of 4 positive controls served, %d problems"
              % (nh, ns, len(bad)))
        self.assertFalse(bad, "; ".join(bad))

    def test_withhold_shapes(self):
        S = privshapes
        turns = [S.bash("cat ~/notes/sec*/x.txt"),                                    # 0
                 S.bash("cat secrets", cwd="HOME_/other"),                            # 1
                 S.bash("ls", cwd="HOME_/other"),                                     # 2
                 S.tool("Grep", {"pattern": "needle", "output_mode": "content"}, cwd="HOME_/other"),  # 3
                 S.tool("Glob", {"pattern": "**/*"}, cwd="HOME_/other"),              # 4
                 S.bash("curl -s file://HOME_/other/x.txt"),                          # 5
                 S.bash("git log -p", cwd="HOME_/other"),                             # 6
                 S.bash("grep -r needle .", cwd="HOME_/notes"),                       # 7 safe dir holding a private one
                 S.tool("Read", {"file_path": "~/notes/today.md"}),                   # 8 positive
                 S.bash("echo hello", cwd="HOME_/other"),                             # 9 positive: no path at all
                 S.bash("cat ~/notes/today.md | wc -l", cwd="HOME_/other"),           # 10 positive: a filter on a pipe
                 S.bash("cd ~/notes && cat today.md", cwd="HOME_/other")]             # 11 positive: cd into safe
        crawl, ev, x, _ = S.run(turns, S.WH)
        bad, nh, ns = S.judge(crawl, [("W1 glob into private dir inside safe dir", 0, True),
                                      ("W2 cat secrets, unsafe cwd", 1, True), ("W3 ls, unsafe cwd", 2, True),
                                      ("W4 Grep no path, unsafe cwd", 3, True), ("W5 Glob no path", 4, True),
                                      ("W6 file:// URL", 5, True), ("W7 git log -p", 6, True),
                                      ("grep -r . in a safe dir holding a private dir", 7, True),
                                      ("safe read", 8, False), ("echo hello", 9, False),
                                      ("cat safe | wc -l", 10, False), ("cd ~/notes && cat today.md", 11, False)])
        print("P1 withhold command shapes: %d of 8 withheld, %d of 4 positive controls served, %d problems"
              % (nh, ns, len(bad)))
        self.assertFalse(bad, "; ".join(bad))

if __name__ == "__main__":
    unittest.main()
