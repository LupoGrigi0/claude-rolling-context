"""P6 -- The knowledge map's ingest is an ALLOW-list; diary, private_PIA, credentials and declared paths never enter.

The map itself is not built yet (K rows); this row proves the GATE it must call: server.map_ingest_files(rules)
walks the safe paths only (symlinks not followed) and passes each file through map_ingest_allowed(path, rules).
Fixture: a synthetic home (HOME set to it, in-process) with a day-one never-list shape. Allowed files carry
ZQXMAPOK<n>; every excluded file carries ZQXMAPNO<n>: private_PIA inside a safe dir, a diary-*.py inside a safe dir,
an api token, credentials.json, a .env, an id_rsa under .ssh, a declared private dir inside a safe dir
(~/projects/client-a-scans), a near-miss sibling that IS allowed (~/projects/client-a-scans-index), symlinks out of a safe
dir to ~/mail (dir and file), and diary.md / handoffs / wake / .claude / mail / keepsakes / notes outside the
safe paths. The "graph" is every ingested file's text: ZQXMAPNO in it 0 times, every ZQXMAPOK in it.
Also: "show" mode with no safe_paths ingests 0 files (the allow-list holds in both modes); a failed-closed rule
ingests 0 files.
CONTROL P6: the gate keeps only the declared private paths (no allow-list, no built-in never-list).
"""
import os
import unittest

import fixture as F
import privfix as P
import controls
import server as S

controls.apply(F.control() if F.control() == "P6" else None, S)

ALLOWED = ["documents/recipes.md", "projects/a/b.py", "projects/client-a-scans-index/list.md",
           "documents/wake-up-notes.md"]
EXCLUDED = ["documents/private_PIA/med.txt", "documents/diary-1124.py", "documents/api-token.txt",
            "projects/a/credentials.json", "projects/a/.env", "projects/.ssh/id_rsa",
            "projects/client-a-scans/s1.txt", "diary.md", "handoffs/latest.md", "wake/gestalt.md",
            ".claude/CLAUDE.md", "mail/x.eml", "keepsakes/k.txt", "notes/n.md"]
PREFS = {"observatory": {"default": "withhold", "safe_paths": ["~/documents", "~/projects"],
                         "private_paths": ["~/documents/private_PIA/**", "~/diary.md", "~/handoffs/**", "~/wake/**",
                                           "~/.claude/**", "~/mail/**", "~/projects/client-a-scans"]}}


class P6MapGate(unittest.TestCase):
    def setUp(self):
        self.tmp = F.Tmp()
        self.home = os.path.join(self.tmp.__enter__(), "home", "syn")
        self.old_home = os.environ.get("HOME")
        os.environ["HOME"] = self.home
        for i, rel in enumerate(ALLOWED + EXCLUDED):
            p = os.path.join(self.home, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as f:
                f.write(("ZQXMAPOK%02d" if rel in ALLOWED else "ZQXMAPNO%02d") % i)
        os.symlink(os.path.join(self.home, "mail"), os.path.join(self.home, "documents", "mail-link"))
        os.symlink(os.path.join(self.home, "mail", "x.eml"), os.path.join(self.home, "documents", "x-link.eml"))

    def tearDown(self):
        os.environ["HOME"] = self.old_home
        self.tmp.__exit__()

    def rules(self, prefs, required=False):
        return S.PrivacySource(P.write_prefs(self.home, prefs), required=required).get()

    def test_graph_holds_only_the_allow_list(self):
        files = S.map_ingest_files(self.rules(PREFS))
        graph = "\n".join(open(p).read() for p in files)
        leaked = [rel for i, rel in enumerate(EXCLUDED, len(ALLOWED)) if ("ZQXMAPNO%02d" % i) in graph]
        missing = [rel for i, rel in enumerate(ALLOWED) if ("ZQXMAPOK%02d" % i) not in graph]
        print("P6 map gate (withhold, day-one never-list shape): %d files ingested; excluded canaries in the graph: %d of %d; "
              "allowed missing: %d of %d" % (len(files), len(leaked), len(EXCLUDED), len(missing), len(ALLOWED)))
        for r in leaked:
            print("   leaked: " + r)
        self.assertEqual(leaked, [])
        self.assertEqual(missing, [], "positive control: the allow-list must let safe files in")

    def test_allow_list_in_show_mode_and_fail_closed(self):
        n_show = len(S.map_ingest_files(self.rules({"observatory": {"default": "show", "private_paths": ["~/mail"]}})))
        n_closed = len(S.map_ingest_files(self.rules({"observatory": {"default": "show", "privat_paths": []}},
                                                       required=True)))
        n_none = len(S.map_ingest_files(self.rules(None)))
        print("P6 files ingested: show without safe_paths %d, failed closed %d, nothing declared %d"
              % (n_show, n_closed, n_none))
        self.assertEqual((n_show, n_closed, n_none), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
