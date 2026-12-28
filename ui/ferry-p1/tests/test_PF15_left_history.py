"""PF15 -- A pin whose turn left the history: what it means, and a cause only when the transcript shows one.

SYNTHETIC, phone + desktop. Pins in the state `not-in-this-history`, public and private, in four transcripts:
  "none"    no compact_boundary: no cause is named;
  "before"  a boundary OLDER than the pin: no cause;
  "after"   a boundary newer than the pin, on the history: "A compaction on 2026-11-30 removed it.";
  "undone"  a newer boundary that the history does not go through (it was taken back): no cause.
Always: "Not in Kestrel's window: ...", "as of <time>", how to have it back; never "another session". A public pin with a
pointer has its fetch line right under it. A private one: no pointer and no word of it, in the JSON or on the page.
COULD-NOT-RUN without Chrome (the API half runs). CONTROL PF15: a compaction is always named as the cause.
"""
import json
import unittest

import fixture as F
import keptfix as K

WORDS = "ZQXLEFTWORDS5d1"
PTR_PUB, PTR_PRIV = F.ARCHIVE_NAME + "#L1-L2", F.ARCHIVE_NAME + "#L7-L8"
MEANS = ("Not in Kestrel's window: its turn is no longer part of this conversation's history.",
         "The text is safe in the archive. To have it back: fetch it, then pin the turn that shows it (as of ")


def world(kind):
    def make(x):
        with open(x["transcript"]) as f:
            recs = [json.loads(l) for l in f]
        at = {"before": 90, "after": 400, "undone": 400}.get(kind)          # the pins are made at T0 + 100
        if at:
            i = next(i for i, r in enumerate(recs) if json.dumps(r).find('"timestamp"') > 0 and r["timestamp"] > F.iso(F.T0 + at) and r["type"] == "user" and not isinstance(r["message"]["content"], list))
            b = {"type": "system", "subtype": "compact_boundary", "uuid": "bb-1", "parentUuid": None, "logicalParentUuid": recs[i - 1]["uuid"],
                 "isSidechain": False, "sessionId": "s-syn", "timestamp": F.iso(F.T0 + at), "content": "Conversation compacted"}
            if kind != "undone":
                recs[i]["parentUuid"] = "bb-1"                              # the history goes on from the boundary
            recs.insert(i, b)
            with open(x["transcript"], "w") as f:
                f.writelines(json.dumps(r) + "\n" for r in recs)
        pins = [K.pin("1111111111111111.1", 3, 42000, gist="an open question", name="open question", state="not-in-this-history", ptr=PTR_PUB),
                K.pin("2222222222222222.1", 5, 9000, private=True, gist=WORDS, name="a letter", state="not-in-this-history", ptr=PTR_PRIV)]
        return {"view": K.view(pins)}
    return make


class PF15LeftHistory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api, cls.raw, cls.dom, cls.why = {}, {}, {}, None
        for k in ("none", "before", "after", "undone"):
            with F.Tmp() as d, K.World(d, world(k)) as w:
                cls.api[k], cls.raw[k] = w.api()
                try:
                    cls.dom[k] = w.dom("kept")["results"]
                except unittest.SkipTest as e:
                    cls.why = str(e)

    def test_api(self):
        got = {k: [p["compacted_day"] for p in a["tags_view"]["pins"]] for k, a in self.api.items()}
        print("PF15 compaction named (public, private): %s" % got)
        self.assertEqual(got, {"none": [None, None], "before": [None, None], "after": ["2026-11-30"] * 2, "undone": [None, None]})
        for k, raw in self.raw.items():
            self.assertNotIn(WORDS, raw)
            self.assertNotIn(PTR_PRIV, raw)
            self.assertIn(PTR_PUB, raw)

    def test_page(self):
        if self.why:
            raise unittest.SkipTest(self.why)
        for k, r in self.dom.items():
            for vn, m in r.items():
                rows = {s["name"]: s for s in m["states"]}
                for nm in ("open question", "a letter"):
                    st = rows[nm]["state"]
                    self.assertTrue(st.startswith(MEANS[0]), (k, vn, st))
                    self.assertIn(MEANS[1], st)
                    self.assertEqual("A compaction on 2026-11-30 removed it." in st, k == "after", (k, vn, st))
                    self.assertNotRegex(st, r"another session|rewind")
                self.assertIn("ferry-fetch '%s'" % PTR_PUB, rows["open question"]["text"].split("details")[0])
                self.assertNotIn("ferry-fetch", rows["a letter"]["text"])
                self.assertNotIn(WORDS, m["html"])
                self.assertNotIn(PTR_PRIV, m["html"])
                self.assertEqual((m["nSmall"], m["errors"]), (0, []), m["small"])
                self.assertLessEqual(m["scrollW"], m["W"])
        print("PF15 page, a compaction since: %r" % self.dom["after"]["phone"]["states"][0]["state"])


if __name__ == "__main__":
    unittest.main()
