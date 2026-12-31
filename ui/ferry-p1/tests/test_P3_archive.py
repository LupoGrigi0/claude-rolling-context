"""P3 -- The same marks cover Ferry's archive gists.

Fixture: the P1 turns, with Ferry's archive + index (one gist per archive line, each gist its own canary) for turns
0 (Read ~/client-a), 1 (~/client-a-work, the near-miss), 2 (Bash naming ~/client-a), 7 (a safe read whose CALL gist names
~/client-a/scan1.txt), 9 (~/other: not safe), 21 (a safe call whose transcript RESULT names a private path -- its archive
body does not, so only the transcript link can catch it). Both modes.
Crawl /api/v1/archive and every other endpoint: each expected-private entry has gist null, role null, no time, and
gist_withheld "[private, N tokens]"; its gist canary is in 0 responses; no archive body canary anywhere; every
expected-public gist IS served (positive control).
CONTROL P3: the archive ignores the declaration (only the line's v1 by-name flag hides a gist).
"""
import json
import re
import unittest

import fixture as F
import privfix as P
import privshapes

ARCH = (0, 1, 2, 7, 9, 21)
GIST_TEXT = {7: "see ~/client-a/scan1.txt"}
# (turn, part) -> private in (show, withhold)
EXPECT = {(0, "call"): (True, True), (0, "result"): (True, True),
          (1, "call"): (False, False), (1, "result"): (False, False),
          (2, "call"): (True, True), (2, "result"): (True, True),
          (7, "call"): (True, True), (7, "result"): (False, False),
          (9, "call"): (False, True), (9, "result"): (False, True),
          (21, "call"): (False, False), (21, "result"): (True, True)}


class _Arch:
    MODE, PREFS = None, None

    def test_gists(self):
        with F.Tmp() as root:
            home = P.make_home(root)
            T = P.client_a_turns(home)
            x = P.build(root, [t[0] for t in T], prefs=self.PREFS, archive_turns=ARCH, gist_text=GIST_TEXT, home=home)
            s = P.server(x)
            try:
                crawl, ev = P.crawl(s)
            finally:
                s.stop()
        a = json.loads(crawl["/api/v1/archive"][1])
        ents = {(e["file"], e["line"]): e for e in a["entries"]}
        self.assertEqual(len(ents), 2 * len(ARCH))
        wrong = []
        line = 0
        for k in ARCH:
            for part in ("call", "result"):
                line += 1
                e = ents[(x["archive_name"], line)]
                exp = EXPECT[(k, part)][0 if self.MODE == "show" else 1]
                can = P.gist_canary(k, part)
                h = P.hits(crawl, can)
                if e["private"] != exp:
                    wrong.append("turn %d %s: private=%s expected %s" % (k, part, e["private"], exp))
                if exp:
                    if e["gist"] is not None or e["role"] is not None or e["ts"] is not None:
                        wrong.append("turn %d %s: private entry carries gist/role/ts" % (k, part))
                    if not re.match(r"^\[private, (\d+|\?) tokens\]$", e.get("gist_withheld") or ""):
                        wrong.append("turn %d %s: gist_withheld %r" % (k, part, e.get("gist_withheld")))
                    if h:
                        wrong.append("turn %d %s: private gist canary served by %s" % (k, part, h[:3]))
                else:
                    if "/api/v1/archive" not in h:
                        wrong.append("turn %d %s: public gist not served" % (k, part))
        bodies = [k for k in ARCH if P.hits(crawl, P.canary("A", k))]
        n_priv = sum(1 for v in EXPECT.values() if v[0 if self.MODE == "show" else 1])
        print("P3 %s /archive: %d of %d gists wrong (%d expected private); archive bodies served: %d of %d"
              % (self.MODE, len(wrong), len(EXPECT), n_priv, len(bodies), len(ARCH)))
        for w in wrong[:10]:
            print("   " + w)
        self.assertFalse(wrong, "%d wrong: %s" % (len(wrong), "; ".join(wrong[:3])))
        self.assertEqual(bodies, [])
        self.assertEqual(a["privacy"]["mode"], self.MODE)


class P3Show(_Arch, unittest.TestCase):
    MODE, PREFS = "show", P.PREFS_SHOW


class P3Withhold(_Arch, unittest.TestCase):
    MODE, PREFS = "withhold", P.PREFS_WITHHOLD



class P3FixRound(unittest.TestCase):
    """Fix round (PRIV-VERIFY.md items 7, 9). Controls: P3-crossfile (call/result linked per archive file only),
    P3-nocwd (an archive line, which records no cwd, judged as if run in ~)."""

    def test_result_in_next_file(self):
        S = privshapes

        def arch(x):
            n1, n2 = "archive_20261130.jsonl", "archive_20261201.jsonl"
            # (the calls of turns 0 and 1 are in the transcript: they make both batches this mind's own)
            S.write_archive(x, [(n1, S.use("toolu_old_1", "Read", {"file_path": x["home"] + "/client-a/scan.txt"})),
                                (n1, S.use("toolu_priv_00", "Read", {"file_path": "~/notes/today.md"})),
                                (n1, S.res("toolu_priv_00", "body ZQXAX0B")),
                                (n2, S.res("toolu_old_1", "body ZQXAX1B")),
                                (n2, S.use("toolu_priv_01", "Read", {"file_path": "/srv/public/readme.txt"})),
                                (n2, S.res("toolu_priv_01", "body ZQXAX2B"))],
                            [("assistant", "read scan ZQXGA1G", n1, 1), ("user", "diagnosis ZQXGA2G", n2, 1),
                             ("assistant", "read readme ZQXGA3G", n2, 2), ("user", "readme says ZQXGA4G", n2, 3)])
            return {"call": "ZQXGA1G", "result": "ZQXGA2G", "pub": "ZQXGA4G"}
        crawl, ev, x, extra = S.run([S.tool("Read", {"file_path": "~/notes/today.md"}),
                                     S.tool("Read", {"file_path": "/srv/public/readme.txt"})], S.SHOW, archive=arch)
        bad, nh, ns = S.judge(crawl, [("private call gist", "call", True),
                                      ("its RESULT gist, in the NEXT archive file", "result", True),
                                      ("a public result gist", "pub", False)], extra)
        print("P3 call and result in different archive files: %d of 2 withheld, public served %s" % (nh, ns == 1))
        self.assertFalse(bad, "; ".join(bad))

    def test_no_cwd_in_archive(self):
        S = privshapes

        def arch(x):
            n1 = "archive_20261201.jsonl"
            S.write_archive(x, [(n1, S.use("toolu_old_3", "Bash", {"command": "cat scan.txt"})),
                                (n1, S.res("toolu_old_3", "x ZQXAX3B")),
                                (n1, S.use("toolu_priv_01", "Bash", {"command": "cat x.txt"})),
                                (n1, S.res("toolu_priv_01", "y ZQXAX4B"))],
                            [("assistant", "cat scan ZQXGC3G", n1, 1), ("user", "scan says ZQXGR3G", n1, 2),
                             ("assistant", "cat x ZQXGC4G", n1, 3), ("user", "x says ZQXGR4G", n1, 4)])
            return {"g3": "ZQXGR3G", "g4": "ZQXGR4G"}
        # turn 1 is in the transcript, run in ~/other: its archived gist keeps the transcript's verdict (shown)
        crawl, ev, x, extra = S.run([S.tool("Read", {"file_path": "~/notes/today.md"}),
                                     S.bash("cat x.txt", cwd="HOME_/other")], S.SHOW, archive=arch)
        bad, nh, ns = S.judge(crawl, [("show: `cat scan.txt` archived with no cwd, not in the transcript", "g3", True),
                                      ("show: `cat x.txt` archived, in the transcript with cwd ~/other", "g4", False)],
                              extra)
        print("P3 archive line with no cwd: withheld %s; the same shape with a known cwd served %s" % (nh == 1, ns == 1))
        self.assertFalse(bad, "; ".join(bad))

if __name__ == "__main__":
    unittest.main()
