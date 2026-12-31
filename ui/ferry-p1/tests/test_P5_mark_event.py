"""P5 -- Mark a single event private by hand: "observatory": {"private_events": [seq, ...]}.

Fixture: the P1 turns, show mode with nothing but private_events = [turn 7's CALL seq, turn 8's HUMAN line seq,
turn 9's REPLY seq] -- three events no path rule would catch. Crawl every endpoint:
  * each marked record is opaque (size only) on /events, /event/<seq> serves no content; a marked tool CALL takes
    its RESULT with it; the marked human line and the marked reply have no /voice point; their canaries are in
    0 responses (the human line's own canary, turn 7's result canary);
  * an unmarked neighbour is untouched (turn 10's result is still served: the mark is one event, not a range);
  * the page can say how: /event/<seq> of a public event carries mark_private.line naming THAT seq, and the shell's
    content loader shows it; the server never writes the file (preferences.json byte-identical after the crawl,
    POST is 405).
CONTROL P5: private_events ignored.
"""
import hashlib
import json
import os
import unittest

import fixture as F
import privfix as P
import privshapes


class P5Mark(unittest.TestCase):
    def test_marked_events(self):
        with F.Tmp() as root:
            home = P.make_home(root)
            T = P.client_a_turns(home)
            # seqs are deterministic: build once without marks to learn them, then mark
            x = P.build(root, [t[0] for t in T], prefs=None, home=home)
            sq = x["seqs"]
            marks = [sq[7]["call"], sq[8]["human"], sq[9]["reply"]]
            prefs = {"observatory": {"default": "show", "private_events": marks}}
            P.write_prefs(home, prefs)
            h0 = hashlib.sha256(open(x["prefs_path"], "rb").read()).hexdigest()
            s = P.server(x)
            try:
                crawl, ev = P.crawl(s)
                post = s.get("/api/v1/meta", method="POST")[0]
            finally:
                s.stop()
            h1 = hashlib.sha256(open(x["prefs_path"], "rb").read()).hexdigest()
        bs = P.by_seq(ev)
        wrong = []
        for seq in marks + [sq[7]["result"]]:
            wrong += P.opaque_problems(ev, seq)
            o = json.loads(crawl["/api/v1/event/%d" % seq][1])
            if o.get("content") is not None or o.get("parts"):
                wrong.append("/event/%d serves content" % seq)
        voice = json.loads(crawl["/api/v1/voice"][1])
        vseqs = {p["seq"] for pts in voice["points"].values() for p in pts}
        wrong += ["/voice point at marked seq %d" % q for q in marks if q in vseqs]
        for can in (P.canary("T", 7), P.canary("H", 8)):
            h = P.hits(crawl, can)
            if h:
                wrong.append("marked canary %s served by %s" % (can, h[:3]))
        if "/api/v1/event/%d" % sq[10]["result"] not in P.hits(crawl, P.canary("T", 10)):
            wrong.append("an unmarked neighbour was withheld")
        if sq[8]["reply"] not in vseqs:
            wrong.append("positive control: an unmarked reply has no voice point")
        pub = json.loads(crawl["/api/v1/event/%d" % sq[10]["call"]][1])
        line = (pub.get("mark_private") or {}).get("line", "")
        if '"private_events": [%d]' % sq[10]["call"] not in line:
            wrong.append("/event/<seq> does not say how to mark it: %r" % line)
        with open(os.path.join(F.UI, "common.js"), encoding="utf-8") as f:
            if "mark_private" not in f.read():
                wrong.append("the page never shows how to mark an event private")
        print("P5: %d problems; %d marked (+1 result taken with its call); preferences.json unchanged %s; POST %d"
              % (len(wrong), len(marks), h0 == h1, post))
        for w in wrong[:10]:
            print("   " + w)
        self.assertFalse(wrong, "%d wrong: %s" % (len(wrong), "; ".join(wrong[:3])))
        self.assertEqual(h0, h1, "the server must never write the mind's preferences.json")
        self.assertEqual(post, 405)



class P5ArchiveGists(unittest.TestCase):
    """Fix round (PRIV-VERIFY.md item 6): a hand-marked human line or mind reply covers its archive gist too.
    Control P5-archive: text lines of the archive never matched to marked events."""

    def test_marked_text_gists(self):
        S = privshapes

        def arch(x):
            n1 = "archive_20261201.jsonl"
            S.write_archive(x, [(n1, {"role": "user", "archived_ts": F.iso(P.T0), "content": "human text ZQXAH0B"}),
                                (n1, {"role": "assistant", "archived_ts": F.iso(P.T0),
                                      "content": [{"type": "text", "text": "reply ZQXAR0B"}]}),
                                (n1, {"role": "user", "archived_ts": F.iso(P.T0), "content": "public text ZQXAP0B"})]
                            # the calls of the turns after them, as the transcript has them: the batch is this mind's own
                            + [(n1, f("toolu_priv_%02d" % k, *a)) for k in (1, 2, 3) for f, a in (
                                (S.use, ("Read", {"file_path": "~/notes/today.md"})), (S.res, ("body ZQXAX%dB" % k,)))],
                            [("user", "human said ZQXGH0G", n1, 1), ("assistant", "mind said ZQXGR0G", n1, 2),
                             ("user", "public ZQXGP0G", n1, 3)])
            return {"gh": "ZQXGH0G", "gr": "ZQXGR0G", "gp": "ZQXGP0G"}

        def mark(x):
            s0 = x["seqs"][0]
            P.write_prefs(x["home"], {"observatory": {"default": "show", "private_events": [s0["human"], s0["reply"]]}})
        crawl, ev, x, extra = S.run([{"human": "a private thought"}] + [S.tool("Read", {"file_path": "~/notes/today.md"})] * 3,
                                    None, archive=arch, mutate=mark)
        bad, nh, ns = S.judge(crawl, [("gist of a marked human line", "gh", True),
                                      ("gist of a marked mind reply", "gr", True),
                                      ("gist of an unmarked human line", "gp", False)], extra)
        print("P5 marked text events in the archive: %d of 2 gists withheld, unmarked served %s" % (nh, ns == 1))
        self.assertFalse(bad, "; ".join(bad))

if __name__ == "__main__":
    unittest.main()
