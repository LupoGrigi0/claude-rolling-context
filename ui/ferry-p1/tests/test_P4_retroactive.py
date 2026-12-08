"""P4 -- Retroactive: declaring protects what is ALREADY in the transcript, the archive and the map.

ONE server, started with nothing declared, over the P1 fixture + archive (turns 0, 2, 9). Four phases, the same
server process throughout, preferences.json rewritten between them (the server re-reads it on change):
  1. nothing declared   -> the ~/client-a turns are visible: their canaries and gists ARE served (the check can see)
  2. show + ~/client-a     -> 0 canaries, 0 gists for them, anywhere; ~/other still visible
  3. withhold           -> ~/other (not safe) now withheld as well, still nothing of ~/client-a
  4. declaration removed -> visible again: rules are re-evaluated, not merely sticky
The knowledge map's ingest (P6's gate, in-process) is rebuilt per call: after declaring a path, a rebuild holds
0 files from it (purge = rebuild from the allow-list; nothing is cached past a rule change).
CONTROL P4: the rules are read once at the first request and never again.
"""
import json
import os
import unittest

import fixture as F
import privfix as P
import controls
import server as S

controls.apply(F.control() if F.control() == "P4" else None, S)

ARCH = (0, 2, 9)
CLIENT_A = (0, 2, 3, 5)          # turns that touch ~/client-a (by path, command, relative, ..)


class P4Retroactive(unittest.TestCase):
    def test_declare_after_ingest(self):
        with F.Tmp() as root:
            home = P.make_home(root)
            T = P.client_a_turns(home)
            x = P.build(root, [t[0] for t in T], prefs=None, archive_turns=ARCH, home=home)
            s = P.server(x)
            phases = []
            try:
                for label, prefs in (("nothing declared", None), ("show + ~/client-a", P.PREFS_SHOW),
                                     ("withhold", P.PREFS_WITHHOLD), ("declaration removed", None)):
                    P.write_prefs(home, prefs)
                    crawl, ev = P.crawl(s)
                    client_a = sum(1 for k in CLIENT_A if P.hits(crawl, P.canary("T", k)))
                    gists = sum(1 for k in (0, 2) for part in ("call", "result")
                                if P.hits(crawl, P.gist_canary(k, part)))
                    other = bool(P.hits(crawl, P.canary("T", 9)))
                    mode = json.loads(crawl["/api/v1/meta"][1])["privacy"]["mode"]
                    print("P4 %-20s mode %-8s: ~/client-a results served %d of %d, ~/client-a gists served %d of 4, "
                          "~/other served %s" % (label, mode, client_a, len(CLIENT_A), gists, other))
                    phases.append((client_a, gists, other))
            finally:
                s.stop()
        self.assertEqual(phases[0], (len(CLIENT_A), 4, True), "phase 1: nothing declared, everything visible")
        self.assertEqual(phases[1], (0, 0, True), "phase 2: declared after ingest -> 0 exposed")
        self.assertEqual(phases[2], (0, 0, False), "phase 3: withhold -> ~/other withheld too")
        self.assertEqual(phases[3], (len(CLIENT_A), 4, True), "phase 4: removed -> re-evaluated")

    def test_map_rebuilds(self):
        with F.Tmp() as root:
            home = os.path.join(root, "h")
            for d in ("documents/scans", "documents/recipes"):
                os.makedirs(os.path.join(home, d))
            for rel, body in (("documents/scans/s1.txt", "ZQXMAPSCAN1"), ("documents/recipes/r1.md", "ZQXMAPRECIPE")):
                with open(os.path.join(home, rel), "w") as f:
                    f.write(body)
            src = S.PrivacySource(P.write_prefs(home, {"observatory": {"default": "withhold",
                                                                       "safe_paths": [home + "/documents"]}}))

            def graph():
                return "".join(open(p).read() for p in S.map_ingest_files(src.get()))
            before = graph()
            st = os.stat(src.path)
            P.write_prefs(home, {"observatory": {"default": "withhold", "safe_paths": [home + "/documents"],
                                                 "private_paths": [home + "/documents/scans"]}})
            os.utime(src.path, ns=(st.st_atime_ns, st.st_mtime_ns + 10 ** 9))
            after = graph()
        print("P4 map: scan canary in the graph before declaring %s, after %s; recipe after %s"
              % ("ZQXMAPSCAN1" in before, "ZQXMAPSCAN1" in after, "ZQXMAPRECIPE" in after))
        self.assertIn("ZQXMAPSCAN1", before)
        self.assertNotIn("ZQXMAPSCAN1", after)
        self.assertIn("ZQXMAPRECIPE", after)


    def test_same_size_edit_mtime_restored(self):
        """Fix round (PRIV-VERIFY.md item 10). Control P4-ctime: the cache key ignores the ctime."""
        with F.Tmp() as root:
            home = P.make_home(root)
            os.makedirs(os.path.join(home, "client-b"), exist_ok=True)
            x = P.build(root, [{"name": "Read", "input": {"file_path": "~/client-a/scan.txt"}},
                               {"name": "Read", "input": {"file_path": "~/client-b/scan.txt"}}],
                        prefs={"observatory": {"default": "show", "private_paths": ["~/client-a"]}}, home=home)
            s = P.server(x)
            try:
                c1, _ = P.crawl(s)
                p = x["prefs_path"]
                st = os.stat(p)
                raw = open(p).read().replace("~/client-a", "~/client-b")
                with open(p, "r+") as f:
                    f.write(raw)
                os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
                c2, _ = P.crawl(s)
            finally:
                s.stop()
        a1, b1 = bool(P.hits(c1, P.canary("T", 0))), bool(P.hits(c1, P.canary("T", 1)))
        a2, b2 = bool(P.hits(c2, P.canary("T", 0))), bool(P.hits(c2, P.canary("T", 1)))
        print("P4 in-place same-size edit, mtime restored: before client-a/client-b served %s/%s, after %s/%s"
              % (a1, b1, a2, b2))
        self.assertEqual((a1, b1), (False, True), "before: ~/client-a declared")
        self.assertEqual((a2, b2), (True, False), "after the edit: ~/client-b declared, ~/client-a no longer")

if __name__ == "__main__":
    unittest.main()
