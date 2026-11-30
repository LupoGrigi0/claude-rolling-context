"""O6 -- Read-only: the server writes nothing to Ferry's data or the transcript.

sha256 over every file (name, mode, size, bytes) under the fixture's ferry-data, the transcript and the
profile, before and after a full crawl of every endpoint (every GET, /event/<seq> for every seq, and
POST/PUT/DELETE/PATCH, which must answer 405), with the server stopped in between: identical, same file count.
The server's temp HOME must also be left empty (no token file, no cache, no log).
Synthetic only: on live data Ferry itself appends to metrics.csv, so a hash cannot isolate the UI.
CONTROL O6: the server writes a marker file into ferry-data on /api/v1/meta.
"""
import os
import unittest

import fixture as F


class O6ReadOnly(unittest.TestCase):
    def test_hashes_identical(self):
        with F.Tmp() as d:
            x = F.build(d)
            paths = [x["data"], x["transcript"], x["profile"]]
            before, n0 = F.tree_hash(paths)
            s = F.Server(x["data"], x["transcript"], profile=x["profile"])
            home = s.home
            try:
                crawl = F.endpoints(s)
                home_files = [os.path.join(dp, f) for dp, _, fs in os.walk(home) for f in fs]
            finally:
                s.stop()
            after, n1 = F.tree_hash(paths)
            writes = {k: v[0] for k, v in crawl.items() if k.split(" ")[0] in ("POST", "PUT", "DELETE", "PATCH")}
            print("O6: %d requests; %d files before, %d after; hash %s; %d files in the server's HOME; writes -> %s"
                  % (len(crawl), n0, n1, "same" if before == after else "CHANGED", len(home_files), sorted(set(writes.values()))))
            self.assertEqual(n0, n1)
            self.assertEqual(before, after, "the crawl changed Ferry's data, the transcript or the profile")
            self.assertEqual(home_files, [])
            self.assertEqual(set(writes.values()), {405})


if __name__ == "__main__":
    unittest.main()
