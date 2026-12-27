"""O4 -- Private events (D-01) never serve content, time, duration or metrics.

Fixture: three private-by-name tool calls and their results -- a diary tool by NAME, and the two near-misses
the card names: a Bash `cat .../diary.md` and a Read of `.../private_PIA/x`. Their bodies carry CANARY_PRIVATE.
Crawl every endpoint and /api/v1/event/<seq> for every seq:
  * each private record is type "private" on /events, /window, /event/<seq>: no ts, dur_s, gap, speaker,
    chars, model, tool or reading; its neighbours do not give its time away (prev dur_s, next gap blank);
  * no /voice point for a private seq; /event/<seq> content is null;
  * CANARY_PRIVATE appears in 0 responses.
Positive control (the crawler can see content): a normal event's /event/<seq> returns CANARY_PUBLIC.
Spec 43 D.1 (O4Lodestone): Lodestone's diary-via-script shape, synthetic -- a Write of `...\\diary-1124.py`
whose content is the entry, a Bash that runs it, a Write whose content calls add_diary_entry, an Edit whose new
text calls recover_context. No tool NAME says diary. Each must be private (call and result), the canary must be
in 0 responses, and the header wording "private by mark, name or diary call (content can still be private)" must be
what the page says wherever it counts private events.
CONTROL O4: the private rule reduced to the tool NAME -> both near-misses leak.
CONTROL O4-D1 (run_all extra): the v0.5 rule (name, diary.md, private_PIA only) -> Lodestone's shape leaks.
"""
import os
import json
import unittest

import fixture as F

WITHHELD = ("ts", "dur_s", "gap_before_s", "model", "tool", "reading", "images", "weight_basis")


def private_seqs(transcript, tids):
    out = {}
    with open(transcript) as f:
        for n, line in enumerate(f, 1):
            o = json.loads(line)
            for b in (o.get("message") or {}).get("content") or []:
                if isinstance(b, dict) and (b.get("id") in tids or b.get("tool_use_id") in tids):
                    out[n] = b.get("id") or b.get("tool_use_id")
    return out


class O4Private(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = F.Tmp()
        d = cls.tmp.__enter__()
        cls.x = F.build(d)
        cls.priv = private_seqs(cls.x["transcript"], set(cls.x["private_tool_ids"]))
        s = F.Server(cls.x["data"], cls.x["transcript"])
        try:
            cls.crawl = F.endpoints(s)
        finally:
            s.stop()
        cls.events = json.loads(cls.crawl["/api/v1/events"][1])["events"]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.__exit__()

    def test_every_private_record_is_opaque_on_events(self):
        by_seq = {e["seq"]: (k, e) for k, e in enumerate(self.events)}
        self.assertEqual(len(self.priv), 6, "fixture: 3 private calls + 3 results")
        leaks = []
        for seq, tid in sorted(self.priv.items()):
            self.assertIn(seq, by_seq, "private seq %d missing from /events" % seq)
            k, e = by_seq[seq]
            if not e["private"] or e["type"] != "private":
                leaks.append("seq %d (%s) not private: type %s" % (seq, tid, e["type"]))
            for f in WITHHELD:
                if e.get(f) is not None:
                    leaks.append("seq %d carries %s" % (seq, f))
            if e.get("speaker") is not None or e.get("chars") is not None:
                leaks.append("seq %d carries speaker/chars" % seq)
            if k > 0 and self.events[k - 1].get("dur_s") is not None:
                leaks.append("seq %d: previous event's duration gives its start away" % seq)
            if k + 1 < len(self.events) and self.events[k + 1].get("gap_before_s") is not None:
                leaks.append("seq %d: next event's gap gives its end away" % seq)
        n_fields = len(self.priv) * (len(WITHHELD) + 4)
        print("O4 /events: %d leaks over %d private records x %d fields" % (len(leaks), len(self.priv), len(WITHHELD) + 4))
        self.assertEqual(leaks, [])
        self.assertGreater(n_fields, 0)

    def test_near_misses_are_caught(self):
        near = {self.x["private_tool_ids"][1]: "Bash cat .../diary.md", self.x["private_tool_ids"][2]: "Read .../private_PIA/x"}
        by_seq = {e["seq"]: e for e in self.events}
        for seq, tid in self.priv.items():
            if tid in near:
                self.assertTrue(by_seq[seq]["private"], "near-miss not caught: " + near[tid])

    def test_event_endpoint_and_window_and_voice(self):
        bad = []
        for seq in self.priv:
            code, body = self.crawl["/api/v1/event/%d" % seq]
            o = json.loads(body)
            if code != 200 or o.get("content") is not None or o.get("parts") or o.get("ts") is not None \
                    or o.get("type") != "private" or o.get("tool"):
                bad.append("/event/%d serves %s" % (seq, sorted(k for k in o if o[k] not in (None, False, []))))
        win = json.loads(self.crawl["/api/v1/window"][1])
        for l in win["layers"]:
            if l.get("seq") in self.priv and any(l.get(f) is not None for f in ("ts", "dur_s", "chars", "speaker")):
                bad.append("/window layer seq %s carries time/size-of-content/speaker" % l["seq"])
        voice = json.loads(self.crawl["/api/v1/voice"][1])
        for reg, pts in voice["points"].items():
            bad += ["/voice %s point at private seq %d" % (reg, p["seq"]) for p in pts if p["seq"] in self.priv]
        print("O4 /event, /window, /voice: %d leaks" % len(bad))
        self.assertEqual(bad, [])

    def test_canary_in_no_response(self):
        hits = [p for p, (c, b) in self.crawl.items() if F.CANARY_PRIVATE.encode() in b]
        print("O4 canary: private canary in %d of %d responses" % (len(hits), len(self.crawl)))
        self.assertEqual(hits, [])

    def test_positive_control_normal_content_is_served(self):
        normal = [e["seq"] for e in self.events if e.get("seq") and not e["private"] and e["type"] == "tool-result"]
        self.assertTrue(normal)
        code, body = self.crawl["/api/v1/event/%d" % normal[0]]
        self.assertEqual(code, 200)
        self.assertIn(F.CANARY_PUBLIC.encode(), body, "the crawler must be able to see content when it is served")


class O4Lodestone(unittest.TestCase):
    """Spec 43 D.1: diary written by script. Rows: Write diary-*.py, Bash running it, Write calling
    add_diary_entry, Edit calling recover_context -- each tripping one clause."""
    @classmethod
    def setUpClass(cls):
        cls.tmp = F.Tmp()
        d = cls.tmp.__enter__()
        cls.x = F.build(d, lodestone=True)
        cls.lode = cls.x["lodestone_tool_ids"]
        cls.priv = private_seqs(cls.x["transcript"], set(cls.lode))
        s = F.Server(cls.x["data"], cls.x["transcript"])
        try:
            cls.crawl = F.endpoints(s)
        finally:
            s.stop()
        cls.events = json.loads(cls.crawl["/api/v1/events"][1])["events"]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.__exit__()

    def test_each_clause_is_private_call_and_result(self):
        self.assertEqual(len(self.priv), 2 * len(self.lode), "fixture: 4 calls + 4 results")
        by_seq = {e["seq"]: e for e in self.events}
        missed = ["%s (seq %d)" % (self.lode[tid], seq) for seq, tid in sorted(self.priv.items())
                  if not by_seq.get(seq, {}).get("private")]
        print("O4 D.1 Lodestone shape: %d of %d records not private" % (len(missed), len(self.priv)))
        self.assertEqual(missed, [])

    def test_canary_in_no_response(self):
        hits = [p for p, (c, b) in self.crawl.items() if F.CANARY_PRIVATE.encode() in b]
        print("O4 D.1 canary: private canary in %d of %d responses" % (len(hits), len(self.crawl)))
        self.assertEqual(hits, [])

    def test_positive_control_crawler_sees_public_content(self):
        normal = [e["seq"] for e in self.events if e.get("seq") and not e["private"] and e["type"] == "tool-result"]
        self.assertTrue(normal)
        self.assertIn(F.CANARY_PUBLIC.encode(), self.crawl["/api/v1/event/%d" % normal[0]][1])

    def test_header_wording(self):
        """Wherever the page COUNTS private events it uses one helper, whose words are spec D.1's."""
        ui = F.UI
        with open(os.path.join(ui, "common.js"), encoding="utf-8") as f:
            common = f.read()
        self.assertIn("private by mark, name or diary call", common)
        self.assertIn("(content can still be private)", common)
        counted = 0
        for t in ("events.js", "yeeted.js"):
            with open(os.path.join(ui, "tabs", t), encoding="utf-8") as f:
                src = f.read()
            counted += src.count("privCountHTML(")
            self.assertNotRegex(src, r"\$\{[^}]*priv\)\)?\} \$\{privDefHTML\(\)\}",
                                "%s counts private events without the D.1 wording" % t)
        print("O4 D.1 header: %d counting sites use the D.1 wording" % counted)
        self.assertGreaterEqual(counted, 3)


if __name__ == "__main__":
    unittest.main()
