"""O11 -- Unknown columns and event types are shown, not dropped.

Fixture: metrics.csv with an extra column `flux_capacitor` and a row of an unknown event type `teleport`.
API: /series lists the column as unknown with its non-blank sample, lists the event type, keeps the row with
its extra value; /meta names the column. Page (headless Chrome, Ferry tab, phone): both names are visible
in the tab's text. COULD-NOT-RUN without Chrome.
CONTROL O11: unknown metrics columns and event types dropped.
"""
import unittest

import fixture as F


class O11Unknown(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = F.Tmp()
        d = cls.tmp.__enter__()
        x = F.build(d, extras=True)
        s = F.Server(x["data"], x["transcript"])
        try:
            cls.series = s.json("/api/v1/series")[1]
            cls.meta = s.json("/api/v1/meta")[1]
            try:
                cls.dom = F.cdp("text", s.port)["results"]
            except unittest.SkipTest as e:
                cls.dom = str(e)
        finally:
            s.stop()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.__exit__()

    def test_api_keeps_them(self):
        s = self.series
        tele = [e for e in s["events"] if e["type"] == "teleport"]
        print("O11 API: unknown columns %s, unknown event types %s, teleport rows %d"
              % (s["columns"]["unknown"], s["counts"]["unknown_event_types"], len(tele)))
        self.assertEqual(s["columns"]["unknown"], ["flux_capacitor"])
        self.assertEqual(s["columns"]["unknown_samples"]["flux_capacitor"]["nonblank"], 1)
        self.assertEqual(s["counts"]["unknown_event_types"], ["teleport"])
        self.assertEqual(len(tele), 1)
        self.assertEqual(tele[0].get("extra"), {"flux_capacitor": "1.21"})
        self.assertIs(tele[0]["known"], False)
        self.assertIn("flux_capacitor", self.meta["sources"]["metrics"]["unknown_columns"])

    def test_ferry_tab_shows_them(self):
        if isinstance(self.dom, str):
            raise unittest.SkipTest(self.dom)
        v = self.dom["ferry"]
        print("O11 page: column visible %s, event type visible %s"
              % ("flux_capacitor" in v["panel"], "teleport" in v["panel"]))
        self.assertIn("flux_capacitor", v["panel"])
        self.assertIn("teleport", v["panel"])
        self.assertEqual(v["errors"], [])


if __name__ == "__main__":
    unittest.main()
