"""PF1 (D2-02a, D2-02c, D2-03, D2-11 API half, D2-21) -- Declared privacy is enforced in the RAW JSON of
/api/v1/tags and /api/v1/filters, before serialisation, and fails closed.

SYNTHETIC worlds, no browser:
  (a) withhold, declared, safe_paths [] (the first mind to be walked): every pin and priority row is private;
      on N private rows 0 keys, 0 ords, 0 pointers, 0 times, 0 roles, 0 gists, 0 tags, 0 previews; every
      sentinel the fixture planted (gists, keys, pointers, pinned times, a receipt's `by`, set names) is absent
      from the raw JSON, printed "0 of N"; receipts are an aggregate; sets are "some private", unnamed.
  (b) a corrupt preferences.json and (c) an absent one: privacy_mode "withhold", source "fail-closed", and the
      same assertions as (a).
  (d) positive half, mode "show": the public sentinels ARE served (so the absences above mean something).
  (e) Ferry's private flag ORs with the Observatory's judgement (a 4-cell truth table on tags_row_private);
      "unknown" and a missing flag count as private.
  (f) a ring from a person ("client-a") never leaves the server: 0 times in /api/v1/filters, in every world;
      that kind's fire times are per day.
CONTROL PF1: the declared mode is ignored (a declared withhold, or a rule that cannot be read, serves as show).
CONTROL PF1-or: the private flags are ANDed (Ferry's private flag alone no longer hides a row).
"""
import json
import os
import unittest

import fixture as F
import keptfix as K
import controls
import server as S

controls.apply(F.control() if F.control() in ("PF1-or",) else None, S)

FIELDS = ("key", "ord", "pointer", "pinned_ts", "role", "gist", "tags", "preview", "seq", "state_ts", "state_since", "by")


def sentinels(view):
    out = set()
    for p in view["pins"] + view["priority"]:
        for k in ("key", "pointer", "pinned_ts", "gist"):
            if isinstance(p.get(k), str) and len(p[k]) > 6:
                out.add(p[k])
    out |= {"synthetic-person", "ZQXRCPTBY77", "core-identity", "yeet-0badc0de", F.ARCHIVE_NAME + "#L"}
    return sorted(out)


class PF1PrivacyAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w = {}
        for name, prefs in (("withhold", K.WITHHOLD), ("corrupt", "{ this is not json"), ("absent", None), ("show", K.SHOW)):
            with F.Tmp() as d, K.World(d, K.standard, prefs=prefs) as w:
                tags, traw = w.api()
                filt, fraw = w.raw("/api/v1/filters")
                cls.w[name] = (w.stubcfg["view"], tags, traw, filt, fraw)

    def check_closed(self, name, source):
        view, tags, traw, filt, fraw = self.w[name]
        tv = tags["tags_view"]
        rows = tv["pins"] + tv["priority"]
        priv = [r for r in rows if r["private"]]
        extra = sum(1 for r in priv for k in FIELDS if k in r)
        sn = sentinels(view)
        leaks = [s for s in sn if s in traw or s in fraw]
        print("PF1 %s: mode %s (%s); %d of %d rows private; forbidden fields %d of %d; sentinels served %d of %d; "
              "receipts public %d, private aggregate %s; sets named %d of %d"
              % (name, tags["privacy_mode"], tags["privacy_mode_source"], len(priv), len(rows), extra, len(priv) * len(FIELDS),
                 len(leaks), len(sn), len(tv["receipts"]), [(x["op"], x["n"]) for x in tv["private_receipts"]],
                 sum(1 for s in tv["sets"] if s.get("name")), len(tv["sets"])))
        self.assertEqual(leaks, [])          # the leak itself first: a control fails HERE, not on a label
        self.assertEqual(len(priv), len(rows))
        self.assertGreater(len(rows), 0)
        self.assertEqual(extra, 0)
        self.assertEqual(tv["receipts"], [])
        self.assertTrue(all(s.get("name") is None and s["private"] for s in tv["sets"]))
        self.assertNotIn("last_re_thunk", json.dumps(tv["sets"]))
        self.assertEqual((tags["privacy_mode"], tags["privacy_mode_source"]), ("withhold", source))
        self.assertEqual((filt["privacy_mode"], filt["privacy_mode_source"]), ("withhold", source))


    def test_a_withhold_declared(self):
        self.check_closed("withhold", "declared")

    def test_b_corrupt_fails_closed(self):
        self.check_closed("corrupt", "fail-closed")

    def test_c_absent_withholds_undeclared(self):
        # nothing declared is not a rule that failed: withhold, said as "undeclared" (real-data check, 2026-12-26)
        self.check_closed("absent", "undeclared")

    def test_d_show_positive_half(self):
        view, tags, traw, _, _ = self.w["show"]
        pub = [p["gist"] for p in view["pins"] if not p["private"] and p.get("gist") and "ZQX" not in p["gist"]]
        found = [g for g in pub if g in traw]
        print("PF1 show: %d of %d public gists served (mode %s, %s)" % (len(found), len(pub), tags["privacy_mode"], tags["privacy_mode_source"]))
        self.assertEqual((tags["privacy_mode"], tags["privacy_mode_source"]), ("show", "declared"))
        self.assertTrue(pub and len(found) == len(pub))

    def test_e_or_truth_table(self):
        rules = S.PrivacyRules(state="ok", mode="show")
        hit = lambda p: ("pre-versioned", "record", {"seq": 1, "private": p})
        cells = {(f, j): S.tags_row_private({"private": f}, hit(j), rules, "show") for f in (False, True) for j in (False, True)}
        extra = {"unknown": S.tags_row_private({"private": "unknown"}, hit(False), rules, "show"),
                 "missing": S.tags_row_private({}, hit(False), rules, "show")}
        print("PF1 OR table (ferry, observatory) -> private: %s; 'unknown' %s; missing %s" % (cells, extra["unknown"], extra["missing"]))
        self.assertEqual(cells, {(False, False): False, (False, True): True, (True, False): True, (True, True): True})
        self.assertTrue(extra["unknown"] and extra["missing"])

    def test_f_person_never_served(self):
        bad = []
        for name, (_, _, _, filt, fraw) in self.w.items():
            if "client-a" in fraw:
                bad.append("%s: client-a in /api/v1/filters" % name)
            k = [x for x in filt["kinds"] if x["kind"] == "doorbell"]
            if not k or not k[0]["human_sender"] or k[0]["fires"] is not None or not k[0]["fires_by_day"]:
                bad.append("%s: the person's kind is not day-bucketed: %s" % (name, k))
        print("PF1 person: 'client-a' in /api/v1/filters %d of %d worlds; day buckets only: %s" % (len(bad), len(self.w), not bad))
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
