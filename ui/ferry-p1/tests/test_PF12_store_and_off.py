"""PF12 (re-test on a real Ferry, 2026-12-27, M2) -- A tag store that is torn or gone is not an empty one, and tags that
are declared but OFF withhold everything.

SYNTHETIC (marksfix.py). The grid, each cell in show, withhold and no-setting modes:
    tags off, not declared      x  the store torn | gone, with a record of marks beside it
    the config refused          x  the store whole | torn | gone
    the kill switch on          x  the store whole | torn | gone
Every cell: every event private (Events first), 0 canaries -- the public one too -- in every /api response, and in every
tab's document; the page says why. Tags whole and on is PF9 / PF11.
"Gone" is judged by what stands beside it (API only): receipts, a spool, a backup, or tags declared in the preferences:
withheld. A mind that never had tags: as ever, its public text is served. A store of another version: withheld.
  The leaking half: tags off, not declared, no store at all, in each mode: the canaries ARE served, and drawn.
COULD-NOT-RUN without Chrome (the API half runs).
CONTROL PF12: a store that cannot be read counts as empty when tags are off.  PF12-gone: what stands beside a missing
store is not looked at.  PF12-off: declared but off reads the marks that are there and serves the rest.
"""
import unittest

import fixture as F
import keptfix as K
import marksfix as M
from test_PF9_ferry_marks import run

DECL = {"ferry": {"tags": {"enabled": True}}}
MODES = {"show": K.SHOW, "withhold": K.WITHHOLD, "none": {}}
OFF = {"off": {"state": "off", "enabled": False},
       "refused": {"state": "config-error", "enabled": False, "reason": "ferry.tags.rules: synthetic"},
       "kill": dict(K.RULES_TAGS, state="off:kill-switch")}
CELLS = [("off", "torn"), ("off", "receipts")] + [(t, s) for t in ("refused", "kill") for s in (True, "torn", "receipts")]
EVERY = M.CANARIES + (F.CANARY_PUBLIC,)
name = lambda t, s, m: "%s, store %s, %s" % (t, {True: "whole", "receipts": "gone"}.get(s, s), m)


def world(t, s, m, dom=True, declared=None, **kw):
    declared = t != "off" if declared is None else declared
    return run(name(t, s, m), dict(MODES[m], **(DECL if declared else {})), dom=dom, details=lambda x: x["group"][:1],
               view_none=True, tags=OFF.get(t), store=s, **kw)


class PF12StoreAndOff(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w = {(t, s, m): world(t, s, m) for t, s in CELLS for m in MODES}
        cls.leak = {m: world("off", False, m, dom=m == "show") for m in MODES}
        cls.beside = {s: world("off", s, "show", dom=False) for s in ("spool", "backup", "schema")}
        cls.beside["declared, on, no store"] = world("on", False, "show", dom=False, declared=True)
        cls.beside["declared, health says off"] = world("off", True, "show", dom=False, declared=True)

        un = {"kind": "tags-private-unknown", "alarm": "synthetic", "since": "2026-11-30T00:04:00Z"}
        slot = {"kind": None, "alarm": "upstream 400: synthetic", "others": [un]}
        cls.unknown = {m: world("on", True, m, declared=True, alarm=un) for m in MODES}
        cls.unknown["in others"] = world("on", True, "show", dom=False, declared=True, alarm=slot)
        cls.unknown["a kind not heard of yet"] = world("on", True, "show", dom=False, declared=True, alarm=dict(un, kind="tags-private-newer"))
        cls.known = {k: world("on", True, "show", dom=False, declared=True, alarm=dict(un, kind=k)) for k in ("tags-private-undone", "tags-private-provider")}
        cls.unknown["Ferry down, status.json"] = world("off", True, "show", dom=False, declared=False, down=True, status=dict(slot, ok=False))

    def check(self, cell, w, why=""):
        evs = [e for e in w["events"]["events"] if e.get("seq") is not None]
        hits = M.hits(w["api"], EVERY)
        fm = w["events"].get("ferry_marks") or {}
        dom = w.get("dom")
        drawn = sorted({(c, v) for v, m in dom.items() for c in m["found"]}) if isinstance(dom, dict) else None
        ban = dom["events"]["banners"] if isinstance(dom, dict) else None
        print("PF12 %-34s events private %d of %d; canaries served in %d of %d responses, drawn in %s; %s: %s"
              % (cell, sum(e["private"] for e in evs), len(evs), len(hits), len(w["api"]),
                 "-" if drawn is None else "%d of %d views" % (len(drawn), len(dom)), fm.get("state"), (fm.get("why") or "")[:110]))
        bad = []
        if not evs or not all(e["private"] for e in evs):
            bad.append("%s: events shown" % cell)
        if hits or drawn:
            bad.append("%s: served %s, drawn %s" % (cell, hits[:3], (drawn or [])[:3]))
        if fm.get("state") != "closed" or not fm.get("why") or why not in fm["why"]:
            bad.append("%s: the reason: %r" % (cell, fm.get("why")))
        if ban is not None and "Every event is withheld, size only: " not in ban:
            bad.append("%s: the page does not say so: %r" % (cell, ban[:120]))
        return bad

    def grid(self, tags):
        bad = []
        for (t, s, m), w in self.w.items():
            if t == tags:
                bad += self.check(name(t, s, m), w, "declared for this mind but off" if t != "off" else "not valid JSON" if s == "torn" else "is missing, but")
        self.assertEqual(bad, [])

    def test_a_kill_switch(self):
        self.grid("kill")

    def test_b_config_refused(self):
        self.grid("refused")

    def test_c_off_store_unreadable(self):
        self.grid("off")

    def test_d_what_stands_beside(self):
        bad = []
        for k, w in self.beside.items():
            bad += self.check(k, w)
        self.assertEqual(bad, [])

    def test_f_ferry_cannot_tell_what_is_private(self):
        """Tags on, the store readable, and Ferry's alarm says it cannot tell what is private: any event could be."""
        bad = []
        for k, w in self.unknown.items():
            bad += self.check("cannot tell, %s" % k, w, "cannot tell right now which pages are private")
        for k, w in self.known.items():                      # these two say something else: not a reason to blank the page
            evs = [e for e in w["events"]["events"] if e.get("seq") is not None]
            if all(e["private"] for e in evs) or (w["events"].get("ferry_marks") or {}).get("state") != "ok":
                bad.append("%s: everything withheld" % k)
        self.assertEqual(bad, [])

    def test_e_never_had_tags_and_the_leaking_half(self):
        for m, w in self.leak.items():
            hits = M.hits(w["api"], (M.CANARY_PIN, M.CANARY_PAR, F.CANARY_PUBLIC))
            fm = w["events"].get("ferry_marks") or {}
            dom = w.get("dom")
            n = sum(1 for x in dom.values() if x["found"]) if isinstance(dom, dict) else None
            print("PF12 never had tags, %s: ferry_marks %s; canaries served in %d responses, drawn in %s views" % (m, fm.get("state"), len(hits), n))
            self.assertEqual(fm.get("state"), "off")
            self.assertEqual({c for c, _ in hits}, {M.CANARY_PIN, M.CANARY_PAR, F.CANARY_PUBLIC})
            self.assertNotEqual(n, 0)


if __name__ == "__main__":
    unittest.main()
