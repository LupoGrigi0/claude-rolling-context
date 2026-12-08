"""P2 -- Fail closed: a declaration that cannot be read withholds everything it might cover, and the page says why.

WHO fails closed (Zara's decision, PR #5 review): a mind that declared privacy stays fail-closed; a mind that
never declared it does not go blank on a transient parse error.
  (a) --privacy-required and a broken file at startup -> withhold (also: no file / no block -> withhold).
  (b) no flag, a valid block was read, then the file is corrupted -> withhold, and the page says why.
  (c) no flag, never a valid block, file corrupted -> SHOW, and /meta + the page say
      "privacy rules could not be read; this mind has no declared privacy, showing".
Controls: P2-required (the flag ignored), P2-seen (the server forgets it ever read a block), P2-blank (every
broken file fails closed, the old rule: a mind with nothing declared goes blank).

Seven broken preferences.json shapes (run under --privacy-required, case (a)), each on its own server over the P1
fixture: not JSON; a misspelt key
("privat_paths": a typo would otherwise protect nothing); an unknown mode; a wildcard inside a path; a relative
declared path; a non-integer private_events entry; and an unreadable file (chmod 000; skipped as root).
For each: every tool event that has a path or a command is private (call and result) and its canary is in 0
responses; plain conversation (no path) is still shown (positive control: fail closed is not "show nothing");
/meta and /events carry privacy.fail_closed = true with the message "privacy rules could not be read — withholding"
and a reason; the shell (index.html) draws that message as a banner.
Not configured is not broken: no file, and a file with no "observatory" block, both mean "show" (v1 behaviour):
the ~/client-a turns are NOT private there (only the v1 by-name rule applies).
CONTROL P2: a failed rule withholds nothing (fail OPEN).
"""
import json
import os
import unittest

import fixture as F
import privfix as P
import privshapes
from server import PRIVACY_FAIL_MESSAGE, PRIVACY_SHOW_MESSAGE

REQUIRED = ("--privacy-required",)

BROKEN = [
    ("not JSON", "{\"observatory\": {\"private_paths\": [\"~/client-a\"]"),
    ("misspelt key", {"observatory": {"default": "show", "privat_paths": ["~/client-a"]}}),
    ("unknown mode", {"observatory": {"default": "hide", "private_paths": ["~/client-a"]}}),
    ("wildcard inside a path", {"observatory": {"default": "show", "private_paths": ["~/cli*nt-a/scans"]}}),
    ("relative declared path", {"observatory": {"default": "show", "private_paths": ["client-a"]}}),
    ("private_events not integers", {"observatory": {"default": "show", "private_events": ["12"]}}),
    ("unreadable file", "CHMOD000"),
]


def run(prefs, args=(), env=None, then=None):
    """then: a prefs value written AFTER the server started (and read a first time); "CHMOD000" makes it unreadable."""
    root = F.Tmp()
    d = root.__enter__()
    try:
        home = P.make_home(d)
        T = P.client_a_turns(home)
        chmod = prefs == "CHMOD000"
        x = P.build(d, [t[0] for t in T], prefs={"observatory": {"default": "show"}} if chmod else prefs, home=home)
        if chmod:
            os.chmod(x["prefs_path"], 0)
        s = P.server(x, args=args, env_extra=env)
        try:
            if then is not None:
                s.get("/api/v1/meta")
                if then == "CHMOD000":
                    os.chmod(x["prefs_path"], 0)
                    chmod = True
                else:
                    P.write_prefs(x["home"], then)
            crawl, ev = P.crawl(s)
        finally:
            s.stop()
            if chmod:
                os.chmod(x["prefs_path"], 0o600)
        return T, x, crawl, ev
    finally:
        root.__exit__()


def closed_problems(T, x, crawl, ev):
    """Every tool turn private (call and result) with its canary in 0 responses; plain conversation shown; /meta and
    /events say fail_closed with the message and a reason."""
    bs = P.by_seq(ev)
    pv = json.loads(crawl["/api/v1/meta"][1]).get("privacy") or {}
    pe = ev.get("privacy") or {}
    bad = []
    if not (pv.get("fail_closed") and pv.get("message") == PRIVACY_FAIL_MESSAGE and pv.get("why")):
        bad.append("/meta privacy does not say it failed closed: %s" % {k: pv.get(k) for k in ("state", "fail_closed")})
    if not pe.get("fail_closed"):
        bad.append("/events privacy does not say it failed closed")
    n_tool = 0
    for k, (turn, *_r, why) in enumerate(T):
        sq = x["seqs"][k]
        if "human" in turn:
            if bs[sq["human"]]["private"]:
                bad.append("turn %d: plain conversation withheld (fail closed is not 'show nothing')" % k)
            continue
        n_tool += 1
        for part in ("call", "result"):
            if not bs[sq[part]]["private"]:
                bad.append("turn %d %s shown (%s)" % (k, part, why))
        if P.hits(crawl, P.canary("T", k)):
            bad.append("turn %d canary served" % k)
    human_served = sum(1 for k, t in enumerate(T) if "human" in t[0] and P.hits(crawl, P.canary("H", k)))
    return bad, n_tool, human_served


class P2FailClosed(unittest.TestCase):
    def test_broken_rules_withhold(self):
        problems = []
        for label, prefs in BROKEN:
            if prefs == "CHMOD000" and os.geteuid() == 0:
                print("P2 %-28s skipped: running as root, chmod 000 is still readable" % label)
                continue
            T, x, crawl, ev = run(prefs, args=REQUIRED)
            bad, n_tool, human_served = closed_problems(T, x, crawl, ev)
            print("P2 (a) required %-28s %d problems over %d tool turns; plain conversation served: %d of 1"
                  % (label, len(bad), n_tool, human_served))
            self.assertEqual(human_served, 1, "positive control: the crawler sees content that is not withheld")
            problems += ["%s: %s" % (label, b) for b in bad]
        self.assertFalse(problems, "%d problems: %s" % (len(problems), "; ".join(problems[:3])))

    def test_required_missing_is_withheld(self):
        """(a) --privacy-required (here via FERRY_UI_PRIVACY_REQUIRED=1): no file, or no block, withholds too."""
        problems = []
        for label, prefs in (("no preferences.json", None), ("no observatory block", {"ferry": {"port": 1}})):
            T, x, crawl, ev = run(prefs, env={"FERRY_UI_PRIVACY_REQUIRED": "1"})
            bad, n_tool, human_served = closed_problems(T, x, crawl, ev)
            print("P2 (a) required (env) %-22s %d problems over %d tool turns; plain conversation served: %d of 1"
                  % (label, len(bad), n_tool, human_served))
            self.assertEqual(human_served, 1, "positive control: the crawler sees content that is not withheld")
            problems += ["%s: %s" % (label, b) for b in bad]
        self.assertFalse(problems, "%d problems: %s" % (len(problems), "; ".join(problems[:3])))

    def test_declared_then_broken_withholds(self):
        """(b) no flag: a valid block was read at startup, then the file broke -> withhold, and say why."""
        problems = []
        for label, broken in (("not JSON", BROKEN[0][1]), ("misspelt key", BROKEN[1][1]),
                              ("unreadable file", "CHMOD000")):
            if broken == "CHMOD000" and os.geteuid() == 0:
                print("P2 (b) %-28s skipped: running as root, chmod 000 is still readable" % label)
                continue
            T, x, crawl, ev = run(P.PREFS_SHOW, then=broken)
            bad, n_tool, human_served = closed_problems(T, x, crawl, ev)
            pv = json.loads(crawl["/api/v1/meta"][1]).get("privacy") or {}
            if "declared privacy earlier" not in (pv.get("why") or ""):
                bad.append("/meta does not say why it withholds (a block was declared earlier): %r" % pv.get("why"))
            print("P2 (b) declared, then %-20s %d problems over %d tool turns; plain conversation served: %d of 1"
                  % (label, len(bad), n_tool, human_served))
            self.assertEqual(human_served, 1, "positive control: the crawler sees content that is not withheld")
            problems += ["%s: %s" % (label, b) for b in bad]
        self.assertFalse(problems, "%d problems: %s" % (len(problems), "; ".join(problems[:3])))

    def test_never_declared_broken_shows(self):
        """(c) no flag, never a valid block: a broken file SHOWS, and /meta and the page say so."""
        problems = []
        for label, prefs, then in (("not JSON from the start", BROKEN[0][1], None),
                                   ("misspelt key from the start", BROKEN[1][1], None),
                                   ("no block, then not JSON", {"ferry": {"port": 1}}, BROKEN[0][1])):
            T, x, crawl, ev = run(prefs, then=then)
            bs = P.by_seq(ev)
            pv = json.loads(crawl["/api/v1/meta"][1]).get("privacy") or {}
            pe = ev.get("privacy") or {}
            shown = [k for k, t in enumerate(T) if "human" not in t[0] and t[0]["name"] != "mcp__hacs__get_diary"
                     and not bs[x["seqs"][k]["result"]]["private"]]
            served = sum(1 for k, t in enumerate(T) if "human" not in t[0] and t[0]["name"] != "mcp__hacs__get_diary"
                         and P.hits(crawl, P.canary("T", k)))
            bad = []
            if (pv.get("fail_closed"), pv.get("degraded"), pv.get("mode")) != (False, True, "show"):
                bad.append("/meta privacy is not degraded-show: %s"
                           % {k: pv.get(k) for k in ("state", "mode", "fail_closed", "degraded")})
            if pv.get("message") != PRIVACY_SHOW_MESSAGE or not pv.get("why"):
                bad.append("/meta does not carry the visible note: %r" % pv.get("message"))
            if not pe.get("degraded"):
                bad.append("/events privacy does not say degraded")
            if len(shown) != len(T) - 2 or served != len(T) - 2:
                bad.append("%d of %d non-diary tool turns shown, %d canaries served" % (len(shown), len(T) - 2, served))
            print("P2 (c) never declared, %-28s shown %d of %d, canaries served %d; note: %s"
                  % (label, len(shown), len(T) - 2, served, pv.get("message")))
            problems += ["%s: %s" % (label, b) for b in bad]
        self.assertFalse(problems, "%d problems: %s" % (len(problems), "; ".join(problems[:3])))

    def test_not_configured_is_show(self):
        for label, prefs in (("no preferences.json", None), ("no observatory block", {"ferry": {"port": 1}})):
            T, x, crawl, ev = run(prefs)
            bs = P.by_seq(ev)
            pv = json.loads(crawl["/api/v1/meta"][1])["privacy"]
            shown = [k for k, t in enumerate(T) if "human" not in t[0] and t[0]["name"] != "mcp__hacs__get_diary"
                     and not bs[x["seqs"][k]["result"]]["private"]]
            print("P2 %-22s mode %s, fail_closed %s: %d of %d non-diary tool turns shown"
                  % (label, pv["mode"], pv["fail_closed"], len(shown), len(T) - 2))
            self.assertEqual((pv["mode"], pv["fail_closed"]), ("show", False))
            self.assertEqual(len(shown), len(T) - 2, "v1 behaviour when nothing is declared")

    def test_page_draws_the_message(self):
        with open(os.path.join(F.UI, "index.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertIn("privacy", html)
        self.assertIn("fail_closed", html, "the shell must draw meta.privacy.message when the rules failed closed")
        self.assertIn("pv.degraded", html, "the shell must draw meta.privacy.message when it shows a broken rule")



class P2FixRound(unittest.TestCase):
    """Fix round (PRIV-VERIFY.md items 5, 8, 11). Controls: P2-result (a result naming a path is not withheld once
    the rules fail closed), P2-echo (the reason repeats the unknown keys), P2-fifo (preferences.json read with a
    blocking open())."""

    def test_fail_closed_is_never_weaker(self):
        S = privshapes
        turns = [S.tool("mcp__hacs__get_message", {"id": "m1"}, result="attached: HOME_/client-a/scan.txt diagnosis"),
                 S.tool("mcp__hacs__get_message", {"id": "m2"}, result="no path in this one"),
                 S.tool("Read", {"file_path": "~/notes/today.md"})]
        bad = []
        for label, prefs in (("valid show rules", S.SHOW), ("bad JSON", "{not json"),
                             ("misspelt key", {"observatory": {"default": "show", "privat_paths": ["~/client-a"]}})):
            crawl, ev, x, _ = S.run(turns, prefs, args=REQUIRED)
            b, nh, ns = S.judge(crawl, [("%s: pathless call whose RESULT names a path" % label, 0, True),
                                        ("%s: a pathless result naming no path" % label, 1, False)])
            print("P2 %-17s result naming a path withheld: %s; plain result served: %s" % (label, nh == 1, ns == 1))
            bad += b
        self.assertFalse(bad, "; ".join(bad))

    def test_reason_does_not_echo(self):
        S = privshapes
        crawl, ev, x, _ = S.run([S.tool("Read", {"file_path": "~/notes/a.txt"})],
                                {"observatory": {"default": "show", "~/client-a/ZQXKEYK-diagnosis": "private"}},
                                args=REQUIRED)
        h = P.hits(crawl, "ZQXKEYK")
        pv = json.loads(crawl["/api/v1/meta"][1])["privacy"]
        print("P2 a path written as a KEY: echoed by %d endpoints; fail_closed %s; why: %s"
              % (len(h), pv["fail_closed"], pv.get("why")))
        self.assertTrue(pv["fail_closed"])
        self.assertTrue(pv.get("why"), "the reason is still given (as a count)")
        self.assertEqual(h, [])

    def test_fifo_does_not_hang(self):
        import threading
        with F.Tmp() as root:
            home = P.make_home(root)
            x = P.build(root, [{"name": "Read", "input": {"file_path": "~/client-a/scan.txt"}}],
                        prefs=P.PREFS_SHOW, home=home)
            s = P.server(x)
            res = {}
            try:
                s.get("/api/v1/meta")
                os.remove(x["prefs_path"])
                os.mkfifo(x["prefs_path"])

                def go():
                    try:
                        res["meta"] = s.json("/api/v1/meta")[1]
                        res["crawl"] = P.crawl(s)[0]
                    except Exception as e:       # noqa: BLE001
                        res["e"] = type(e).__name__
                th = threading.Thread(target=go, daemon=True)
                th.start()
                th.join(8)
                hung = th.is_alive()
            finally:
                try:                              # unblock a reader stuck in open(), whatever happened
                    fd = os.open(x["prefs_path"], os.O_WRONLY | os.O_NONBLOCK)
                    os.write(fd, b"{}")
                    os.close(fd)
                except OSError:
                    pass
                s.stop()
        pv = (res.get("meta") or {}).get("privacy") or {}
        leaked = bool(res.get("crawl") and P.hits(res["crawl"], P.canary("T", 0)))
        print("P2 FIFO as preferences.json: request hung %s; fail_closed %s; canary served %s"
              % (hung, pv.get("fail_closed"), leaked))
        self.assertFalse(hung, "a FIFO at preferences.json hangs every request")
        self.assertTrue(pv.get("fail_closed"), "a FIFO is not a readable rule: fail closed")
        self.assertFalse(leaked)

if __name__ == "__main__":
    unittest.main()
