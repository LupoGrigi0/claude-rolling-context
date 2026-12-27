"""PF10 (the real-Ferry check, 2026-12-26: M2, the SHOULD items, "as a person would read it") -- The Pinned tab says
what is true on REAL records, and reads like a person.

SYNTHETIC, records shaped as the real `ferry_tag.py ls --json` prints them (no ord, no role, no gist; no quota,
no priority, no sets, no receipts), served by a fake clone; /tags/view answers 404. Headless Chrome, phone + desktop.
  (a) just restarted (Ferry answering, every state "unknown"): the riding line counts unknown APART ("Not known
      yet for any of the 5 pins"), never "0 of 5"; "as of" is Ferry's state time (the last request it saw), with its age, not the page's load time;
      what this Ferry does not list (kept longer, sets, receipts, synopses) is left out, never "Nothing is kept longer" / "No named sets"
      / "No receipts"; the Private chip says the provider still reads them, never "only <name> sees";
  (b) the cards: each leads with the mind's own name for it, its size as a share of the room, "kept since <day>"
      and one plain state line; the three private pages are cards too (not "[private x3]"); "no ord", "role not
      given" and "page key" are folded away (not in the visible text); a name carrying U+202E (a direction override)
      reaches neither the API nor the page;
  (c) no button promises a command it can't compose: "What should happen to this?" on a public pin with no ord is
      disabled with the reason; a private pin's request says no "run the command";
  (d) stopped (Ferry not answering, ls --json still reads the store): "Ferry is not running" on the page and on
      every row; never "0 of 5";
  (e) Filters without raw_chars: no "peak ≈1 tokens"; it says the thickness is not drawn.
  (f) every state riding, the last request 6 h ago: no row and no summary says "view now"; both say "6.0 h ago". The
      same pins with a request 1 min ago DO read "in their view now" (so the absence means something).
COULD-NOT-RUN without Chrome (the API half runs).
CONTROL PF10-now: an old riding reads as now.
CONTROL PF10: the riding line counts unknown as not riding ("0 of 5").  PF10-bidi: direction controls kept.
PF10-cmd: a pin with no ord offers the action box.  PF10-said: "Nothing is kept longer" on a source that has no list.
"""
import json
import re
import socket
import time
import unittest

import fixture as F
import keptfix as K

RLO = "‮"
STATE_TS = "2026-11-30T00:02:30Z"


def real_pin(key, tok, private, name=None, state="unknown"):
    """One record exactly as `ferry_tag.py ls --json` prints it (ferry_tag.pin_records): no ord, role or gist."""
    r = {"key": key, "pages": 1, "tokens_est": tok, "pinned_ts": "2026-11-30T00:01:40Z", "private": private,
         "pointer": None, "sent_to": "api.provider-a.test", "sent_to_changed": False, "state": state, "state_ts": STATE_TS}
    if name is not None:
        r["name"] = name
    return r


BODY = {"schema": "ferry-tags-view/1", "at": "2026-12-26T03:05:00Z", "pins": [
    real_pin("aaaaaaaaaaaaaaaa.1", 2356, False, "core"),
    real_pin("bbbbbbbbbbbbbbbb.1", 2040, False, None),
    real_pin("cccccccccccccccc.1", 2100, True, "letters from home"),
    real_pin("dddddddddddddddd.1", 1900, True, "our words" + RLO + "evil"),
    real_pin("eeeeeeeeeeeeeeee.1", 1800, True, None)]}


def aged(seconds):
    """BODY with every pin riding on a request `seconds` ago (private pins too: Ferry gives one time for all)."""
    t = F.iso(time.time() - seconds)[:19] + "Z"
    return dict(BODY, at=t, pins=[dict(p, state="riding", state_ts=t) for p in BODY["pins"]])


def world_run(d, down=False, body=BODY):
    dead = socket.socket()
    dead.bind(("127.0.0.1", 0))
    try:
        repo = K.fake_clone(d, body)
        kw = dict(ferry=False, extra_args=["--ferry-port", str(dead.getsockname()[1])]) if down else {}
        with K.World(d, lambda x: {"view": None, "health": K.health()}, repo=repo, **kw) as w:
            api, raw = w.api()
            try:
                dom = w.dom("kept")["results"]
            except unittest.SkipTest as e:
                dom = str(e)
            return api, raw, dom
    finally:
        dead.close()


class PF10ReadsLikeAPerson(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with F.Tmp() as d:
            cls.api, cls.raw, cls.dom = world_run(d)
        with F.Tmp() as d:
            cls.api_down, _, cls.dom_down = world_run(d, down=True)
        with F.Tmp() as d:
            _, _, cls.dom_6h = world_run(d, body=aged(6 * 3600))
        with F.Tmp() as d:
            _, _, cls.dom_1m = world_run(d, body=aged(60))
        with F.Tmp() as d, K.World(d, K.standard) as w:            # the v1 fixture's metrics.csv: no raw_chars
            try:
                cls.filters = w.dom("filters")["results"]
            except unittest.SkipTest as e:
                cls.filters = str(e)

    def need(self, dom):
        if isinstance(dom, str):
            raise unittest.SkipTest(dom)

    def test_a_restarted_says_what_is_true(self):
        self.need(self.dom)
        bad = []
        for vn, m in self.dom.items():
            p, h = m["panel"], m["html"]
            if "0 of 5" in p or "Seen riding" in p:
                bad.append("%s: '0 of 5' / 'Seen riding' drawn: %r" % (vn, re.findall(r"[^.]*0 of 5[^.]*", p)[:1]))
            if "Not known yet for any of the 5 pins" not in p:
                bad.append("%s: unknown not counted apart" % vn)
            if "as of 2026-12-26 03:05" in p or "as of 2026-11-30 00:02" not in p:
                bad.append("%s: 'as of' is not Ferry's state time" % vn)
            for said in ("Nothing is kept longer", "No named sets", "No receipts"):
                if said in h:
                    bad.append("%s: says %r on a source that lists pins only" % (vn, said))
            if any(x in h for x in ('data-band="priority"', 'data-twisty="sets"', 'data-twisty="receipts"', "<b>Synopses</b>", "not reported")):
                bad.append("%s: a section for what this Ferry does not list" % vn)
            if "what is kept longer without being pinned, named sets, and what was asked before: Kestrel can tell you" not in p:
                bad.append("%s: what is left out is not said" % vn)
            if re.search(r"in 0 groups|0 queued|Synopses\s*0", p):
                bad.append("%s: a zero for what the source does not carry" % vn)
            if re.search(r"only \w+ sees", p) or "the model provider still reads them" not in p:
                bad.append("%s: the Private chip: %r" % (vn, re.findall(r"Private\s*\n?[^\n]*", p)[:1]))
            bad += ["%s: %s" % (vn, e) for e in m["errors"]]
        print("PF10 restarted: %d problems over %d views; riding line %r" % (len(bad), len(self.dom), re.findall(r"Not known yet[^.]*\.", self.dom["phone"]["panel"])[:1]))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])

    def test_b_cards_lead_with_her_words(self):
        bad = []
        names = [x.get("name") for x in self.api["tags_view"]["pins"] if x.get("name")]
        if any(RLO in n for n in names) or RLO in self.raw:
            bad.append("API: a direction override is served")
        self.need(self.dom)
        for vn, m in self.dom.items():
            rows = m["states"]
            priv = [r for r in rows if r["priv"]]
            if len(priv) != 3 or m["privCollapsed"]:
                bad.append("%s: %d private cards, folded %s" % (vn, len(priv), m["privCollapsed"]))
            for r in rows:
                t = " ".join(r["text"].split())
                if r["name"] and not t.startswith(r["name"]):
                    bad.append("%s %s: does not lead with its name: %r" % (vn, r["rid"], t[:60]))
                if not re.search(r"of their room", t) or not re.search(r"kept since 2026-11-30", t):
                    bad.append("%s %s: no share of the room / kept since: %r" % (vn, r["rid"], t[:120]))
            for fold in ("no ord", "role not given", "page key"):
                if fold in m["panel"]:
                    bad.append("%s: %r is not folded away" % (vn, fold))
            if RLO in m["html"] or "our wordsevil" not in m["panel"]:
                bad.append("%s: the override reached the page, or the name is gone" % vn)
        print("PF10 cards: %d problems; names served %s" % (len(bad), names))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])

    def test_c_no_false_command(self):
        self.need(self.dom)
        bad = []
        for vn, m in self.dom.items():
            pub_act = re.findall(r'data-act="pub:[^"]*"', m["html"])
            if pub_act:
                bad.append("%s: a public pin with no ord offers the action box: %s" % (vn, pub_act[:2]))
            if "This page can't ask for this one yet. Ask in your own words" not in m["panel"]:
                bad.append("%s: the reason is not said" % vn)
        a = (self.dom["desktop"].get("actions") or {}).get("private") or {}
        msgs = [v.get("msg") or "" for v in a.values() if isinstance(v, dict)]
        if not msgs or any("run the command" in x for x in msgs):
            bad.append("desktop private actions: %d messages, one promises a command" % len(msgs))
        print("PF10 commands: %d problems; private-row messages %d, 'run the command' in %d"
              % (len(bad), len(msgs), sum("run the command" in x for x in msgs)))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])

    def test_d_stopped(self):
        print("PF10 stopped: view %s, ferry.answering %s" % (self.api_down.get("view"), (self.api_down.get("ferry") or {}).get("answering")))
        self.assertEqual(self.api_down.get("view"), "ok")
        self.assertIs((self.api_down.get("ferry") or {}).get("answering"), False)
        self.need(self.dom_down)
        bad = []
        for vn, m in self.dom_down.items():
            if "0 of 5" in m["panel"] or "Ferry is not running: whether these 5 pins are in their view is not known (last state as of 2026-11-30 00:02Z, " not in m["panel"]:
                bad.append("%s: the riding line: %r" % (vn, re.findall(r"[^.]*(?:0 of 5|not running)[^.]*", m["panel"])[:1]))
            n = sum(1 for r in m["states"] if (r["state"] or "").startswith("not known: Ferry is not running"))
            if n != len(m["states"]) or not n:
                bad.append("%s: %d of %d rows say Ferry is not running" % (vn, n, len(m["states"])))
        print("PF10 stopped page: %d problems" % len(bad))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])

    def test_f_old_riding_is_not_now(self):
        self.need(self.dom_6h)
        self.need(self.dom_1m)
        bad = []
        for vn, m in self.dom_6h.items():
            if re.search(r"view now", m["panel"], re.I):
                bad.append("%s 6 h: says 'view now'" % vn)
            old = sum(1 for r in m["states"] if "6.0 h ago" in (r["state"] or ""))
            if old != 5 or "In their view at the last request Ferry saw: 5 of the 5 pins" not in m["panel"]:
                bad.append("%s 6 h: the age on %d of 5 rows" % (vn, old))
        for vn, m in self.dom_1m.items():
            n = sum(1 for r in m["states"] if (r["state"] or "").startswith("in their view now (as of "))
            if n != 5 or "In their view now: 5 of the 5 pins" not in m["panel"]:
                bad.append("%s 1 min: %d of 5 rows read now" % (vn, n))
        print("PF10 riding by age: %d problems (6 h: 0 'view now' wanted; 1 min: 5 of 5)" % len(bad))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])

    def test_e_filters_no_peak_of_one(self):
        self.need(self.filters)
        bad = []
        for vn, m in self.filters.items():
            if re.search(r"peak \(≈1 tokens", m["panel"]) or "thickness is not drawn" not in m["panel"]:
                bad.append("%s: %r" % (vn, re.findall(r"MAIN's thickness[^.]*\.", m["panel"])[:1]))
        print("PF10 filters without raw_chars: %d problems" % len(bad))
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
