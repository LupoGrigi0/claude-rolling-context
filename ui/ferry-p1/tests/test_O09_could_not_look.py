"""O9 -- COULD-NOT-LOOK is never shown as zero or empty-fine.

Three runs on the synthetic fixture, each with one source gone:
  no-transcript : --transcript points at a missing file
  no-metrics    : ferry-data/metrics.csv removed (archive and index kept)
  ferry-down    : --ferry-port is a closed port
API: the missing source is NAMED (absent / unreachable) and the numbers that depend on it are null, never 0.
Page (headless Chrome, every tab, phone): every tab that depends on the missing source says why; no context
number is drawn without a transcript; without metrics.csv no tab claims anything about Ferry's curations
("0 Ferry curations", "has not curated", "not started", "drop, not Ferry") and the tabs that would show
them name metrics.csv; 0 console errors. COULD-NOT-RUN without Chrome (the API half still runs).
CONTROL O9: a missing transcript is drawn as a 0-token reading.
"""
import os
import re
import unittest

import fixture as F

REASON = re.compile(r"absent|not configured|could not|not available|unreadable|not answering|not there", re.I)
CURATION_CLAIMS = re.compile(r"\b0 Ferry curations?\b|has not curated|Ferry not started|drops?,? not (by )?Ferry|"
                             r"not curated into", re.I)


def run(scenario, page=True):
    with F.Tmp() as d:
        x = F.build(d)
        tr, args = x["transcript"], []
        if scenario == "no-transcript":
            tr = os.path.join(d, "missing.jsonl")
        elif scenario == "no-metrics":
            os.remove(os.path.join(x["data"], "metrics.csv"))
        elif scenario == "ferry-down":
            args = ["--ferry-port", str(F.free_port())]
        s = F.Server(x["data"], tr, args=args + ["--mind", "Crossing-2d23"])
        try:
            api = {p: s.json(p)[1] for p in ("/api/v1/meta", "/api/v1/events", "/api/v1/window", "/api/v1/series",
                                              "/api/v1/witness")}
            dom = None
            if page:
                try:
                    dom = F.cdp("text", s.port)["results"]
                except unittest.SkipTest as e:
                    dom = str(e)
            return api, dom
        finally:
            s.stop()


class O9CouldNotLook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = {sc: run(sc) for sc in ("no-transcript", "no-metrics", "ferry-down")}

    def dom(self, sc):
        d = self.r[sc][1]
        if isinstance(d, str):
            raise unittest.SkipTest(d)
        return d

    def test_api_no_transcript(self):
        a = self.r["no-transcript"][0]
        m, e, w = a["/api/v1/meta"], a["/api/v1/events"], a["/api/v1/window"]
        print("O9 API no-transcript: meta %s, context %s, events %s/%d, window latest %s"
              % (m["sources"]["transcript"]["state"], m["context"]["state"], e["source"]["state"], len(e["events"]),
                 w.get("latest_reading")))
        self.assertEqual(m["sources"]["transcript"]["state"], "absent")
        self.assertEqual(m["context"]["state"], "absent")
        self.assertNotIn("ctx", m["context"])
        self.assertEqual(e["source"]["state"], "absent")
        self.assertIsNone(e.get("latest_reading"))
        self.assertIsNone(w.get("latest_reading"))
        self.assertIsNone(w.get("pct_of_declared_window"))
        self.assertEqual(a["/api/v1/witness"]["source"]["state"], "absent")

    def test_api_no_metrics(self):
        a = self.r["no-metrics"][0]
        print("O9 API no-metrics: meta %s, series %s, events metrics_state %s"
              % (a["/api/v1/meta"]["sources"]["metrics"]["state"], a["/api/v1/series"]["source"]["state"],
                 a["/api/v1/events"].get("metrics_state")))
        self.assertEqual(a["/api/v1/meta"]["sources"]["metrics"]["state"], "absent")
        self.assertEqual(a["/api/v1/series"]["source"]["state"], "absent")
        self.assertEqual(a["/api/v1/series"]["main"], [])
        # the curation list is EMPTY because nobody could look, and the response says so
        self.assertEqual(a["/api/v1/events"].get("metrics_state"), "absent")
        self.assertEqual(a["/api/v1/window"].get("metrics_state"), "absent")

    def test_api_ferry_down(self):
        h = self.r["ferry-down"][0]["/api/v1/meta"]["sources"]["health"]
        print("O9 API ferry-down: health %s" % h["state"])
        self.assertEqual(h["state"], "unreachable")

    def test_page_no_transcript(self):
        d = self.dom("no-transcript")
        bad = []
        for tab in ("now", "tide", "events", "yeeted", "voice"):
            if not REASON.search(d[tab]["panel"]):
                bad.append("%s does not say why" % tab)
        for tab, v in d.items():
            if v["batt"] and re.search(r"\d", v["batt"]):
                bad.append("%s: the battery shows a number (%s) without a transcript" % (tab, re.sub(r"\d", "N", v["batt"])))
            if re.search(r"\b0 tokens\b", v["panel"]):
                bad.append("%s draws 0 tokens" % tab)
            bad += ["%s: %s" % (tab, x) for x in v["errors"]]
        print("O9 page no-transcript: %d problems over %d tabs" % (len(bad), len(d)))
        self.assertEqual(bad, [])

    def test_page_no_metrics(self):
        d = self.dom("no-metrics")
        bad = []
        for tab, v in d.items():
            m = CURATION_CLAIMS.search(v["panel"])
            if m:
                bad.append("%s claims %r without metrics.csv" % (tab, m.group(0)))
            bad += ["%s: %s" % (tab, x) for x in v["errors"]]
        for tab in ("now", "tide", "events", "ferry"):
            if not re.search(r"metrics\.csv", d[tab]["panel"]) or not REASON.search(d[tab]["panel"]):
                bad.append("%s does not name metrics.csv as missing" % tab)
        print("O9 page no-metrics: %d problems over %d tabs" % (len(bad), len(d)))
        self.assertEqual(bad, [])

    def test_page_ferry_down(self):
        d = self.dom("ferry-down")
        p = d["ferry"]["panel"]
        print("O9 page ferry-down: Ferry tab names it: %s" % bool(re.search(r"not answering|unreachable|could not", p, re.I)))
        self.assertRegex(p, re.compile(r"not answering|unreachable|could not", re.I))
        self.assertNotRegex(p, re.compile(r"\bHealthy\b"))
        self.assertEqual([x for v in d.values() for x in v["errors"]], [])


if __name__ == "__main__":
    unittest.main()
