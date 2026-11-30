"""O7 -- The server never logs content.

Fixture events carry canary strings (public, private, archive body, private gist, sidechain). Start the
server WITHOUT --quiet (request logging on), crawl every endpoint including /event/<seq> for every seq (which
re-reads content from disk to serve it), stop it, and grep everything it wrote to stdout and stderr:
0 canary hits, over a non-zero number of log lines (the denominator: logging was on). The server writes no
log file (its temp HOME stays empty, checked in O6).
CONTROL O7: /event/<seq> also prints what it serves to stderr.
"""
import unittest

import fixture as F


class O7Logs(unittest.TestCase):
    def test_no_canary_in_output(self):
        with F.Tmp() as d:
            x = F.build(d)
            s = F.Server(x["data"], x["transcript"], quiet=False)
            try:
                crawl = F.endpoints(s)
                served = sum(1 for k, (c, b) in crawl.items() if F.CANARY_PUBLIC.encode() in b)
            finally:
                out, err = s.stop()
        text = out + err
        lines = text.count("\n")
        hits = {c: text.count(c) for c in F.ALL_CANARIES}
        print("O7: %d canary hits in %d lines of server output, over %d requests (%d of them served the public canary)"
              % (sum(hits.values()), lines, len(crawl), served))
        self.assertGreater(lines, len(crawl) // 2, "request logging was not on: no denominator")
        self.assertGreater(served, 0, "positive control: content was served, so there was something to leak")
        self.assertEqual(sum(hits.values()), 0, hits)


if __name__ == "__main__":
    unittest.main()
