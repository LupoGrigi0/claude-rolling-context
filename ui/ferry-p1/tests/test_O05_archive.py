"""O5 -- Archive bodies are never served, and private archive lines carry no gist.

Fixture: Ferry's archive (8 lines: 4 tool calls, 4 results; 3 calls + results private by name) with
CANARY_ARCHIVE in every non-private body and CANARY_PRIVATE in the private ones; Ferry's index (proxy-state
prefix) has one gist per line, the private ones carrying CANARY_PRIVGIST.
Crawl every endpoint: 0 bodies (neither body canary anywhere), 0 private gists (CANARY_PRIVGIST nowhere;
every private entry has gist null). Positive control: non-private gists ARE served (the gist path works).
CONTROL O5: archive lines never marked private.
"""
import json
import unittest

import fixture as F


class O5Archive(unittest.TestCase):
    def test_no_bodies_no_private_gists(self):
        with F.Tmp() as d:
            x = F.build(d)
            s = F.Server(x["data"], x["transcript"])
            try:
                crawl = F.endpoints(s)
            finally:
                s.stop()
        a = json.loads(crawl["/api/v1/archive"][1])
        ents = a["entries"]
        priv = [e for e in ents if e["private"]]
        print("O5 /archive: %d entries, %d private, %d private with a gist; %d files"
              % (len(ents), len(priv), sum(1 for e in priv if e["gist"] is not None), len(a["files"])))
        self.assertEqual(len(ents), 8)
        self.assertEqual(len(priv), 6)
        self.assertTrue(all(e["gist"] is None for e in priv))
        self.assertTrue(any(e["gist"] and "synthetic" in e["gist"] for e in ents if not e["private"]),
                        "positive control: a non-private gist must be served")
        for c in (F.CANARY_ARCHIVE, F.CANARY_PRIVGIST, F.CANARY_PRIVATE):
            hits = [p for p, (code, b) in crawl.items() if c.encode() in b]
            print("O5 canary %s...: in %d of %d responses" % (c[:8], len(hits), len(crawl)))
            self.assertEqual(hits, [], c)


if __name__ == "__main__":
    unittest.main()
