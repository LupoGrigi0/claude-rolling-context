"""PF4 -- Where the tag view comes from, in order, by transaction: GET /tags/view on the mind's Ferry; else the
mind's own `<clone>/proxy/ferry_tag.py ls --json`, read-only; else "needs a newer Ferry" + the /health summary.
And the record's names are ferry-tags-view/1's (tokens_est, pinned_ts, pointer), never the old ones.

SYNTHETIC, no browser:
  (a) /tags/view answers: via "tags/view"; the fake clone is never run (its canary file stays absent).
  (b) /tags/view 404, the clone's ls --json prints the contract's {"schema", "at", "pins"} (no quota: /health has it): via "ferry_tag.py ls --json", rows
      served (public rows joined by page key); no spool, tags.json or receipt written in the data dir; the CLI was
      called with exactly `ls --json` (any other verb would leave the canary file).
  (c) ls exits 4: could-not-look, "Ferry's tag store is unreadable".
  (d) ls prints text (an older CLI, in a fake clone): unavailable, "needs a newer Ferry", /health summary.
  (e) field names: tokens_est, pinned_ts, pointer present on public rows; est_tokens, pinned_at, ptr absent.
CONTROL PF4: the ls --json source is never asked (every missing /tags/view reads as "needs a newer Ferry").
"""
import json
import os
import unittest

import fixture as F
import keptfix as K


def no_view(x):
    return {"view": None}


class PF4Source(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = {}
        with F.Tmp() as d:
            repo = K.fake_clone(d, None)
            with K.World(d, K.standard, repo=repo) as w:
                cls.r["a"] = (w.api()[0], os.path.exists(os.path.join(repo, "proxy", "ops-attempted")))
        with F.Tmp() as d:
            x0 = F.build(os.path.join(d, "probe"))         # the same fixture: its keys, for the ls body
            body = K.ls_body(K.standard(x0)["view"])
            repo = K.fake_clone(d, body)
            with K.World(d, no_view, repo=repo) as w:
                before = sorted(os.listdir(w.x["data"]))
                a = w.api()[0]
                after = sorted(os.listdir(w.x["data"]))
                cls.r["b"] = (a, os.path.exists(os.path.join(repo, "proxy", "ops-attempted")), before, after)
        with F.Tmp() as d:
            repo = K.fake_clone(d, None, rc=4)
            with K.World(d, no_view, repo=repo) as w:
                cls.r["c"] = w.api()[0]
        with F.Tmp() as d:
            repo = K.fake_clone(d, None)                 # an older CLI: `ls` prints text (master's own has --json now)
            with K.World(d, lambda x: {"view": None, "health": K.health()}, repo=repo) as w:
                cls.r["d"] = w.api()[0]

    def test_a_view_first(self):
        a, ran = self.r["a"]
        print("PF4 a: view %s via %s; the clone's CLI asked for anything: %s" % (a["view"], a["via"], ran))
        self.assertEqual((a["view"], a["via"]), ("ok", "tags/view"))
        self.assertFalse(ran)

    def test_b_ls_json(self):
        a, ran, before, after = self.r["b"]
        pub = [p for p in a["tags_view"]["pins"] if not p["private"]] if a.get("tags_view") else []
        print("PF4 b: view %s via %s; %d pins (%d public, %d joined); a verb other than `ls --json`: %s; data dir before %s after %s"
              % (a["view"], a.get("via"), len((a.get("tags_view") or {}).get("pins") or []), len(pub),
                 sum(1 for p in pub if p["join_state"] == "joined"), ran, before, after))
        self.assertEqual((a["view"], a.get("via")), ("ok", "ferry_tag.py ls --json"))
        self.assertFalse(ran)
        self.assertEqual(before, after)
        self.assertGreaterEqual(sum(1 for p in pub if p["join_state"] == "joined"), 1)
        self.assertEqual(a["tags_view"]["generated_ts"], "2026-11-30T00:11:40Z")          # the snapshot time is `at`
        self.assertEqual(a["tags_view"]["quota"]["pin_budget"], K.RULES_TAGS["pin_budget"])   # from /health.tags

    def test_c_unreadable(self):
        c = self.r["c"]
        print("PF4 c: view %s, reason %r, tags_view %s; the CLI's stderr path served: %s" % (c["view"], c["reason"], c.get("tags_view"), "/home/mind-a" in json.dumps(c)))
        self.assertNotIn("/home/mind-a", json.dumps(c))
        self.assertEqual(c["view"], "could-not-look")
        self.assertIn("unreadable", c["reason"])
        self.assertEqual((c.get("tags_view") or {}).get("state"), "unreadable")

    def test_d_text_ls(self):
        d = self.r["d"]
        print("PF4 d: view %s, reason %r, ls %s" % (d["view"], d["reason"], (d.get("source") or {}).get("ls")))
        self.assertEqual(d["view"], "unavailable")
        self.assertIn("needs a newer Ferry", d["reason"])
        self.assertIsNotNone(d.get("health_tags"))

    def test_e_field_names(self):
        a, _ = self.r["a"]
        pub = [p for p in a["tags_view"]["pins"] + a["tags_view"]["priority"] if not p["private"]]
        have = all(all(k in p for k in ("tokens_est", "pinned_ts", "pointer")) for p in pub)
        old = sum(1 for p in pub for k in ("est_tokens", "pinned_at", "ptr") if k in p)
        print("PF4 e: new names on %d of %d public rows; old names %d" % (sum(1 for p in pub if all(k in p for k in ("tokens_est", "pinned_ts", "pointer"))), len(pub), old))
        self.assertTrue(have and pub)
        self.assertEqual(old, 0)


if __name__ == "__main__":
    unittest.main()
