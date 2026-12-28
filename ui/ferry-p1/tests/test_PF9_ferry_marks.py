"""PF9 (the real-Ferry check, 2026-12-26, M1) -- Ferry's private marks bind EVERY tab, and fail closed.

A page Ferry holds private (a pinned turn: four pages on the wire, seven transcript records; and a private page that is
not pinned; the archive's copies marked late, flagged by Ferry, or only pointed at) must never be served: not by /api/v1/events, /event/<seq>, /window (Now), /archive
(Yeeted), /voice, /tags, /filters, /meta, and not drawn by any tab, nor by the Events detail of any of its events.

SYNTHETIC (marksfix.py): the canaries live only in the private pages' words and in Ferry's index gist of them.
  (a) show, (b) withhold, (c) no setting at all: 0 canaries in every /api response (every seq, listed or not) and
      in every tab's document + the Events detail of each private event; (c) also reads "withhold" by default
      (Ferry's tags are on, the mind declared nothing) and the Pinned tab says "undeclared", not "couldn't be read".
  (d) Ferry not answering while the mind's preferences turn tags on: EVERY event is private (0 of N served with
      content, the public canary too), and the page says why; (e) ls exits 4 (the tag store unreadable) and (f) a
      private group that cannot be placed in the transcript: the same, by the API.
  (h) the pin record alone (the store holds no marks): the whole turn is private, not only its first four records.
  (i) the kill switch thrown: everything is withheld (rows of it: PF12). (j) tags turned off: pages the store still marks stay private,
      everything else reads as before. (k) Ferry stops while the server runs, the preferences silent: fail closed.
      (l) Ferry down and the preferences unreadable: fail closed.
  Each with a control that LEAKS, in the same world but for one thing: Ferry marks nothing private (a, b, c), or
  tags are off (d). The control must serve the canary: so the zeros above are a check that could have failed.
COULD-NOT-RUN without Chrome (the API half runs).
CONTROL PF9: Ferry's marks are not laid over the transcript (the Observatory's own rules only: the leak that check found).
CONTROL PF9-open: marks that cannot be read are treated as "tags off" (fail open).
"""
import json
import os
import socket
import time
import unittest

import fixture as F
import keptfix as K
import marksfix as M

TAGS_ON = {"ferry": {"tags": {"enabled": True}}}
TAGS_OFF = {"ferry": {"tags": {"enabled": False}}}


def world(d, prefs, private=True, ferry=True, extra=(), store=True, view_none=False, repo=K.REPO, extra_pins=(), tags=None,
          view=True, alarm=None, status=None):
    mk = M.make(private=private, store=store, extra_pins=extra_pins, tags=tags, view=view, alarm=alarm, status=status)
    if view_none:
        mk0 = mk
        mk = lambda x: dict(mk0(x), view=None)
    return K.World(d, mk, prefs=prefs, ferry=ferry, extra_args=list(extra), repo=repo)


def run(name, prefs, dom=True, details=lambda m: m["group"] + [m["bind"], m["public"][0]], **kw):
    """-> {api: {path: text}, marks, events, privacy, dom: results|str}. Under a control the pages are not opened: the
    routes alone must fail it (and the leaking control worlds prove that the page check can see a canary)."""
    dom = dom and not F.control()
    dead = socket.socket()
    dead.bind(("127.0.0.1", 0))
    stop_ferry = kw.pop("stop_ferry", False)
    try:
        with F.Tmp() as d:
            if kw.pop("down", False):
                kw.update(ferry=False, extra=["--ferry-port", str(dead.getsockname()[1])])
            if kw.pop("exit4", False):
                kw.update(view_none=True, repo=K.fake_clone(d, None, rc=4))
            with world(d, prefs, **kw) as w:
                if stop_ferry:
                    w.s.get("/api/v1/events")                   # the server has seen this Ferry say "tags on"
                    w.stub.kill()
                    w.stub.wait(5)
                    time.sleep(2.2)                             # FERRY_MARKS_TTL: the last reading is used up
                api = M.scan_api(w)
                ev = json.loads(api["/api/v1/events"])
                out = {"api": api, "marks": w.x["marks"], "events": ev, "tags": json.loads(api["/api/v1/tags"])}
                if dom:
                    seqs = details(w.x["marks"])
                    try:
                        out["dom"] = F.cdp("leak", w.s.port, ",".join(M.CANARIES + (F.CANARY_PUBLIC,)),
                                           ",".join(str(i) for i in M.event_is(w, seqs)))["results"]
                    except unittest.SkipTest as e:
                        out["dom"] = str(e)
                return out
    finally:
        dead.close()


class PF9FerryMarks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w = {
            "show": run("show", K.SHOW),
            "withhold": run("withhold", K.WITHHOLD),
            "none": run("none", None),
            "down": run("down", TAGS_ON, down=True),
            "exit4": run("exit4", K.SHOW, dom=False, exit4=True),
            "unplaced": run("unplaced", K.SHOW, dom=False,
                            view=False, extra_pins=[K.pin("3333333333333333.1", None, 900, private=True, state="riding")]),
            "pin-only": run("pin-only", K.SHOW, dom=False, store="empty"),
            "kill": run("kill", K.SHOW, dom=False, view_none=True, repo=K.REPO, tags=dict(K.RULES_TAGS, state="off:kill-switch")),
            "tags-off": run("tags-off", K.SHOW, dom=False, view_none=True, tags={"state": "off", "enabled": False}),
            "stopped": run("stopped", K.SHOW, dom=False, stop_ferry=True),
            "prefs-broken": run("prefs-broken", "{ not json", dom=False, down=True),
            # the controls that leak: the same worlds but for one thing
            "show-public": run("show-public", K.SHOW, private=False),
            "withhold-public": run("withhold-public", K.WITHHOLD, private=False, dom=False),
            "none-public": run("none-public", None, private=False, dom=False),
            "down-off": run("down-off", TAGS_OFF, down=True, store=False),
            "tags-off-public": run("tags-off-public", K.SHOW, dom=False, view_none=True, private=False, tags={"state": "off", "enabled": False}),
        }

    def api_hits(self, name, canaries=M.CANARIES):
        return M.hits(self.w[name]["api"], canaries)

    def dom_hits(self, name):
        dom = self.w[name].get("dom")
        if dom is None or isinstance(dom, str):
            return None
        return sorted({(c, v) for v, m in dom.items() for c in m["found"] if c in M.CANARIES}), dom

    def check_mode(self, name, control):
        a = self.api_hits(name)
        c = self.api_hits(control, (M.CANARY_PIN,))
        npaths = len(self.w[name]["api"])
        fm = self.w[name]["events"].get("ferry_marks") or {}
        want = set(self.w[name]["marks"]["private"])
        evs = [e for e in self.w[name]["events"]["events"] if e.get("seq") is not None]
        priv = [e for e in evs if e["seq"] in want]
        own = {e["seq"] for e in self.w[control]["events"]["events"] if e["private"]}         # by the mind's own rules
        more = sorted(e["seq"] for e in evs if e["private"] and e["seq"] not in want | own)
        print("PF9 %s: canaries served %d of %d responses (%s); private events of Ferry's marks %d of %d; ferry_marks %s; "
              "control %s (Ferry marks nothing) serves the pin canary in %d responses"
              % (name, len({p for _, p in a}), npaths, sorted({c for c, _ in a}), sum(1 for e in priv if e["private"]), len(priv),
                 {k: fm.get(k) for k in ("state", "here", "by_place", "elsewhere", "lost", "records_withheld")}, control, len(c)))
        self.assertEqual(a, [])
        self.assertTrue(c, "the control served no canary: the check could not have failed")
        self.assertGreater(len(priv), 20)
        self.assertTrue(all(e["private"] for e in priv))
        self.assertEqual(more, [], "public turns withheld that no private page could be in")
        d = self.dom_hits(name)
        if d is None:
            return
        found, dom = d
        print("PF9 %s page: canaries drawn %d (%s) over %d views (8 tabs + %d Events details); errors %d"
              % (name, len(found), found[:4], len(dom), len(dom) - 8, sum(len(m["errors"]) for m in dom.values())))
        self.assertEqual(found, [])

    def test_a_show(self):
        self.check_mode("show", "show-public")

    def test_b_withhold(self):
        self.check_mode("withhold", "withhold-public")

    def test_c_no_setting(self):
        self.check_mode("none", "none-public")
        pv = self.w["none"]["events"]["privacy"]
        tg = self.w["none"]["tags"]
        print("PF9 none: events privacy mode %s, default %r; tags privacy %s (%s)"
              % (pv.get("mode"), (pv.get("default") or "")[:60], tg.get("privacy_mode"), tg.get("privacy_mode_source")))
        self.assertEqual(pv.get("mode"), "withhold")
        self.assertIn("declared no privacy", pv.get("default") or "")
        self.assertEqual((tg.get("privacy_mode"), tg.get("privacy_mode_source")), ("withhold", "undeclared"))

    def check_closed(self, name, why_has):
        w = self.w[name]
        evs = [e for e in w["events"]["events"] if e.get("seq") is not None]
        served = [p for p, t in w["api"].items() if p.startswith("/api/v1/event/") and '"parts"' in t]
        pub = M.hits(w["api"], (F.CANARY_PUBLIC,) + M.CANARIES)
        fm = w["events"].get("ferry_marks") or {}
        print("PF9 %s: events private %d of %d; /event with content %d of %d; canaries (the public one too) served %d; "
              "ferry_marks %s: %r" % (name, sum(1 for e in evs if e["private"]), len(evs), len(served),
                                      sum(1 for p in w["api"] if p.startswith("/api/v1/event/")), len(pub), fm.get("state"), (fm.get("why") or "")[:120]))
        self.assertGreater(len(evs), 20)
        self.assertEqual(sum(1 for e in evs if not e["private"]), 0)
        self.assertEqual(served, [])
        self.assertEqual(pub, [])
        self.assertEqual(fm.get("state"), "closed")
        self.assertIn(why_has, fm.get("why") or "")

    def test_d_ferry_down(self):
        self.check_closed("down", "not answering")
        c = self.api_hits("down-off", (M.CANARY_PIN,))
        print("PF9 down control (tags off in the preferences): the pin canary served in %d responses" % len(c))
        self.assertTrue(c, "the control served no canary: the check could not have failed")
        d = self.dom_hits("down")
        if d is None:
            return
        found, dom = d
        ban = dom["now"]["banners"]
        print("PF9 down page: canaries drawn %d; banner %r" % (len(found), ban[:160]))
        self.assertEqual(found, [])
        self.assertIn("Every event is withheld, size only", ban)
        self.assertIn("private marks cannot be read", ban)
        cd = self.dom_hits("down-off")
        if cd is not None:
            print("PF9 down control page: the pin canary drawn in %d views" % sum(1 for c_, v in cd[0] if c_ == M.CANARY_PIN))
            self.assertTrue(any(c_ == M.CANARY_PIN for c_, v in cd[0]))

    def test_e_store_unreadable(self):
        self.check_closed("exit4", "unreadable")

    def test_f_unplaced(self):
        self.check_closed("unplaced", "could not be located")

    def test_h_pin_record_alone(self):
        a = self.api_hits("pin-only", (M.CANARY_PIN, M.CANARY_GIST))
        print("PF9 pin-only (no tag store): canaries served %d; ferry_marks %s" % (len(a), self.w["pin-only"]["events"].get("ferry_marks")))
        self.assertEqual(a, [])

    def test_i_kill_switch(self):
        self.check_closed("kill", "the kill switch is on")

    def test_j_tags_off_keeps_the_marks(self):
        a, c = self.api_hits("tags-off"), self.api_hits("tags-off-public", (M.CANARY_PIN,))
        pub = self.api_hits("tags-off", (F.CANARY_PUBLIC,))
        print("PF9 tags off: canaries served %d; public text served in %d responses; control (nothing marked) serves the pin canary in %d; ferry_marks %s"
              % (len(a), len(pub), len(c), self.w["tags-off"]["events"].get("ferry_marks")))
        self.assertEqual(a, [])
        self.assertTrue(pub and c)

    def test_k_stopped_while_running(self):
        self.check_closed("stopped", "not answering")

    def test_l_preferences_unreadable(self):
        self.check_closed("prefs-broken", "could not be read")

    def test_g_control_page_leaks(self):
        d = self.dom_hits("show-public")
        if d is None:
            raise unittest.SkipTest(self.w["show-public"].get("dom") or "no page")
        print("PF9 show control page (Ferry marks nothing): the pin canary drawn in %d views" % sum(1 for c, v in d[0] if c == M.CANARY_PIN))
        self.assertTrue(any(c == M.CANARY_PIN for c, v in d[0]))


if __name__ == "__main__":
    unittest.main()
