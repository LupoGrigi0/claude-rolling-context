"""OC1 -- The notes, the lines and the cut are the mind's OWN: another conversation's words are served nowhere.

SYNTHETIC (tests/ownfix.py), API only. Ferry stores the curations of helpers beside the mind's, and the newest is nearly always
a helper's. Seven worlds: its own chain and a newer helper's (which was handed a page the mind holds private); only helpers;
own chains from before a /compact; repeated messages both histories hold; a fork (newer, longer, 80% shared, 20% its own); an
older store (`original_hashes` alone); a Ferry that fills in `stream`. Each under show, withhold and no declaration:
  (a) no canary of a helper's, of the quoted private page or of the fork's own part in ANY response;
  (b) under show, its own notes ARE served (the positive control), and only for its own lines, each with a pointer;
  (c) helpers' lines: a count and a size, no pointer, no entry;
  (d) the cut is the line of the last message of its own chain, plain text after the last call included (cut_from own-chain),
      on /window and /archive alike; with only helpers: no cut, no notes, and it says so;
  (e) the active chain is its own, never the newest stored.
Then: a Ferry clone with an OLDER pagekey.py (2026-12-25; and one from before there were versions) writes the store and lends its
page keys, or the store is older than the clone: the same answers. No message is held once its keys are made (`Hashes`
remembers lists of hashes; a transcript of 45 MB must not stay in memory through it).
Then: no page-key module: nobody can tell, no notes, the old cut and it says so.
CONTROLS OC1: the newest stored chain is the active one again (d[-1]). OC1-cut: the tool-id cut again. OC1-words: every
archive line counts as its own. OC1-fork: a chain needs no match at its end.
"""
import json
import os
import re
import unittest

import fixture as F
import ownfix as O

GET = ("/api/v1/meta", "/api/v1/series", "/api/v1/witness", "/api/v1/witness?range=all", "/api/v1/events", "/api/v1/window",
       "/api/v1/archive", "/api/v1/voice", "/api/v1/tags", "/api/v1/filters")


def crawl(s, n):
    out = {p: s.get(p)[1].decode("utf-8", "replace") for p in GET}
    for q in range(1, n + 1):
        out["/api/v1/event/%d" % q] = s.get("/api/v1/event/%d" % q)[1].decode("utf-8", "replace")
    return out


class OC1Own(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.got = {}
        for name, make in O.WORLDS.items():
            with F.Tmp() as d:
                m = make(d)
                with open(m.transcript) as f:
                    n = sum(1 for _ in f)
                for mode, prefs in O.MODES.items():
                    s = m.serve(prefs)
                    try:
                        out = crawl(s, n)
                    finally:
                        _, err = s.stop()
                    assert "Traceback" not in err, err.strip().splitlines()[-1][:200]
                    cls.got[(name, mode)] = (m, out, json.loads(out["/api/v1/archive"]), json.loads(out["/api/v1/window"]))

    def test_no_other_words_anywhere(self):
        bad = []
        n = 0
        for (name, mode), (m, out, a, w) in self.got.items():
            n += len(out)
            bad += ["%s, %s: %s... on %s" % (name, mode, c[:10], p) for p, t in out.items() for c in O.SECRET if c in t]
        print("OC1 canaries (helper, quoted private page, fork) served: %d of %d responses, %d worlds x 3 modes" % (len(bad), n, len(O.WORLDS)))
        self.assertEqual(bad[:6], [])

    def test_its_own_notes_are_served(self):
        for name in O.WORLDS:
            m, out, a, w = self.got[(name, "show")]
            notes = [e for e in a["entries"] if e["gist"] is not None]
            print("OC1 %s: %d of %d entries with a note; helpers %s, undecided %s" % (name, len(notes), len(a["entries"]), a["helpers"], a["undecided"]))
            if name == "only helpers":
                self.assertEqual(a["entries"], [])
                self.assertEqual(a["ownership"]["state"], "could-not-tell")
                self.assertTrue(a["ownership"]["message"])
                continue
            self.assertGreater(len(notes), 10, name)
            self.assertTrue(all(O.CANARY_NOTE in e["gist"] for e in notes), name)
            self.assertTrue(all(re.search(r"#L\d+$", e["pointer"]) for e in a["entries"]))
            quiet = [e for e in a["entries"] if e["private"]]
            self.assertEqual(len(quiet), 0 if name == "repeated messages" or name == "a fork" else 2, name)     # its own private call and result

    def test_helpers_are_a_count(self):
        want = {"hers and a newer helper": 12, "only helpers": 24, "old chains before a compact": 12, "repeated messages": 41,
                "an older store": 12, "streams filled in": 12}
        for name in O.WORLDS:
            m, out, a, w = self.got[(name, "show")]
            n = want.get(name, 0) or m.shared + m.forked
            self.assertEqual(a["helpers"]["lines"], n, name)
            self.assertGreater(a["helpers"]["tokens_estimate"], 0)
            self.assertEqual(a["undecided"]["lines"], 0, name)
            own = sum(f["lines"] for f in a["files"])
            self.assertEqual(own + n, sum(len(v) for v in m.files.values()), name)
            # no pointer to a helper's line: not in an entry, a range, a batch or Ferry's rows
            said = {(x, int(q)) for t in out.values() for x, q in re.findall(r"(archive_\d{8}\.jsonl)#L(\d+)", t)}
            self.assertEqual(sorted(said - m.own_lines)[:4], [], name)

    def test_the_cut_is_its_last_message(self):
        for (name, mode), (m, out, a, w) in self.got.items():
            t = a["transcript"]
            self.assertEqual((w["archive_cut_seq"], w["cut_from"]), (t["archive_cut_seq"], t["cut_from"]), name)
            if name in ("only helpers", "old chains before a compact"):
                self.assertEqual((w["archive_cut_seq"], w["cut_from"]), (None, None), name)
                continue
            if mode == "show":
                print("OC1 %s: cut %s (%s), its last message is line %d, next in full %s" % (name, w["archive_cut_seq"], w["cut_from"], m.edge_seq, t["in_window"]["first_seq"]))
            self.assertEqual((w["archive_cut_seq"], w["cut_from"]), (m.edge_seq, "own-chain"), name)
            self.assertLessEqual(abs(w["totals"]["residual"]), 0.001 * w["latest_reading"]["ctx"])
            self.assertIn("ferry-index", w["by_type"])

    def test_the_active_chain_is_its_own(self):
        for name in O.WORLDS:
            m, out, a, w = self.got[(name, "show")]
            o = a["ownership"]
            want = {"only helpers": None, "old chains before a compact": None}.get(name, 1)
            self.assertEqual(o["active"], want, name)
            self.assertLess(o["active"] or 0, o["chains"], name)
            if name == "old chains before a compact":
                self.assertEqual((o["own"], o["notes_of"], o["notes_in_window"]), (2, 2, False))

    def test_older_page_keys(self):
        """[who wrote the store, whose page keys the page has]"""
        for name, store, page in (("older clone", "older", "older"), ("store older than the clone", "older", None), ("before versions", "first", "first"),
                                  ("store from before versions", "first", None)):
            for make in (O.hers_and_helper, O.fork, O.repeated):
                with F.Tmp() as d, F.Tmp() as c1, F.Tmp() as c2:
                    clone = {"older": O.older_clone(c1), "first": O.older_clone(c2, first=True), None: None}
                    O.KEYS_REPO = clone[store]
                    try:
                        m = make(d, only_v1=True) if store == "first" and make is O.hers_and_helper else make(d)
                    finally:
                        O.KEYS_REPO = None
                    s = m.serve(**({"ferry_repo": clone[page]} if page else {}))
                    try:
                        out = {p: s.get(p)[1].decode() for p in GET}
                    finally:
                        s.stop()
                a, w = json.loads(out["/api/v1/archive"]), json.loads(out["/api/v1/window"])
                print("OC1 %s, %s: cut %s (%s), %d notes, helpers %s" % (name, make.__name__, w["archive_cut_seq"], w["cut_from"], len(a["entries"]), a["helpers"]["lines"]))
                self.assertEqual((w["archive_cut_seq"], w["cut_from"]), (m.edge_seq, "own-chain"), name)
                self.assertGreater(sum(1 for e in a["entries"] if e["gist"]), 10)
                self.assertEqual([(c, p) for p, t in out.items() for c in O.SECRET if c in t], [], name)

    def test_keeps_no_message(self):
        import gc
        import weakref
        import server
        held = [] if os.environ.get("OBS_CONTROL") == "OC1-keep" else None

        class Msgs(list):
            __slots__ = ("__weakref__",)
        refs = []

        def watched(fn):
            def f(ms):
                ms = Msgs(ms)
                refs.append(weakref.ref(ms))
                if held is not None:
                    held.append(ms)
                return fn(ms)
            return f
        with F.Tmp() as d:
            m = O.hers_and_helper(d)
            mod = O.pk()
            tev = server.TranscriptEvents(m.transcript)
            pages = server.OwnPages(tev)
            with tev.view_lock:
                tev.derive()
                self.assertIsNone(pages.update([(n, watched(getattr(mod, n))) for n in ("page_keys", "page_keys_v2", "legacy_page_keys")]))
        gc.collect()
        alive = sum(1 for r in refs if r() is not None)
        kinds = {type(x).__name__ for x in [*pages.sealed, *pages.tail]}
        print("OC1 lists of messages handed to pagekey.py: %d, still alive: %d; %d page hashes, kept as %s" % (len(refs), alive, len(pages.sealed) + len(pages.tail), kinds))
        self.assertGreater(len(refs), 2)
        self.assertEqual((alive, kinds), (0, {"str"}))

    def test_nobody_can_tell(self):
        with F.Tmp() as d:
            m = O.hers_and_helper(d)
            s = m.serve(ferry_repo=None, env_extra={"CLAUDE_CONFIG_DIR": os.path.join(d, "none")})
            try:
                a, w = s.json("/api/v1/archive")[1], s.json("/api/v1/window")[1]
                body = s.get("/api/v1/archive")[1].decode()
            finally:
                s.stop()
        print("OC1 no page keys: %s, %d entries, cut %s by %s; undecided %s" % (a["ownership"]["state"], len(a["entries"]), w["archive_cut_seq"], w["cut_from"], a["undecided"]))
        self.assertEqual(a["ownership"]["state"], "could-not-tell")
        self.assertEqual((a["entries"], a["ranges"], a["index"]["prefix_chars"]), ([], [], 0))
        self.assertEqual(w["cut_from"], "tool-ids")
        self.assertLess(w["archive_cut_seq"], m.edge_seq)                  # the old rule misses the plain text: said, not hidden
        self.assertNotIn(O.CANARY_NOTE, body)


if __name__ == "__main__":
    unittest.main()
