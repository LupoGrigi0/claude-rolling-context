"""PF7 (D2-07, D2-08, D2-15, D2-17, D2-20, D2-22 page half; per-pin state; provider line; the mind's label) -- The
Pinned tab says what Ferry says, honestly, and fits a phone.

SYNTHETIC, headless Chrome, phone 384x694 + desktop 1440x900, mode show:
  - a pin's state: "was in <pos> view at the last request Ferry saw" only when Ferry says riding (the fixture's
    state_ts is old, so never "now"); every other row reads "not in <pos> view, or not whole, ...", "not known yet (as of <t>)" or "state: Ferry did not say", and NO row says "kept" but for its
    "kept since <day>"; one fixture row per state Ferry
    names, plus a future word (it reads "unknown"); a pin whose provider changed carries the warning, with "—" for a
    null provider, and the page does not crash on a null pointer;
  - once, above the private cards: "goes to <host> word for word on every full request — private covers what Ferry
    writes, not what the provider sees", N of N;
  - the mind's label leads its card, exactly where Ferry sent one, nowhere else, HTML-escaped
    (a label holding "<b>" shows the characters, never a bold element);
  - every [data-basis=est] element carries the estimate mark (hatch / dotted), N of N;
  - rows that do not sum to Ferry's quota print both numbers; a budget Ferry did not send is left out;
  - no number followed by a bare "k" without "tokens";
  - phone: no sideways scroll, every target >= 44 px, the hold >= 60% of the viewport's height, the nav shows the
    group chip and the six CAPACITY tabs, none clipped, none under 44 px;
  - desktop action box: Keep with no strength chosen offers no Copy and asks to pick; Keep longer on a pin writes
    `unpin ...; echo "1 of 2: exit $?"; add priority ...; echo "2 of 2: exit $?"`; Yeet now's subtitle is computed (minimal rules active: 1, "can be hours");
    the undo of an applied yeet re-thunks the set its receipt names; a pending yeet reads
    "queued · waits for a full request"; Read this together is mind-led.
COULD-NOT-RUN without Chrome.
CONTROL PF7: every state reads "riding".  PF7-sent: the provider line dropped.  PF7-name: the label unescaped.
PF7-hatch: the hold's blocks lose the estimate mark.
"""
import re
import unittest

import fixture as F
import keptfix as K

LABEL_HTML = "core <b>x</b> & y"


def named(x):
    w = K.standard(x)
    w["view"]["pins"][1]["name"] = LABEL_HTML                     # Ferry refuses these; the page escapes anyway
    w["view"]["quota"]["pinned_est"] += 3000                      # rows no longer sum to the quota
    w["view"]["quota"].pop("priority_budget")                     # a budget Ferry did not send
    return w


class PF7PinsPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with F.Tmp() as d, K.World(d, named, metrics_extra=K.filter_metrics) as w:
            cls.view = w.stubcfg["view"]
            try:
                cls.dom = w.dom("kept")["results"]
            except unittest.SkipTest as e:
                cls.dom = str(e)
        with F.Tmp() as d, K.World(d, K.allstates) as w:
            cls.view_all = w.stubcfg["view"]
            try:
                cls.dom_all = w.dom("kept")["results"]
            except unittest.SkipTest as e:
                cls.dom_all = str(e)

    def test_every_state(self):
        if isinstance(self.dom_all, str):
            raise unittest.SkipTest(self.dom_all)
        bad = []
        for vn, m in self.dom_all.items():
            pub = {r["rid"]: r for r in m["states"] if not r["priv"]}
            for i, st in enumerate(K.ALL_STATES):
                key = "pub:pin:%016x.1" % (0xabc000 + i)
                line = (pub.get(key) or {}).get("state") or ""
                off = "Ferry's privacy is off since 2026-11-30 00:02Z ("
                if st in ("kill-switch", "tags-off"):
                    if not (line.startswith(off) and line.endswith("; new private marks don't work.")):
                        bad.append("%s %s: %r" % (vn, st, line))
                    continue
                want = ("was in their view at the last request Ferry saw" if st == "riding" else "not known yet (as of" if st in ("unknown", "a-future-word")
                        else "Not in Kestrel's window: its turn is no longer part of this conversation's history. " if st == "not-in-this-history"
                        else "not in their view, or not whole, at the last request Ferry saw: ")
                if not line.startswith(want) or "(as of 2026-11-30 00:02Z, " not in line:
                    bad.append("%s %s: %r" % (vn, st, line))
            chg = [r for r in m["states"] if r["priv"]]
            if len(chg) != 2 or len(m["sentHead"]) != 1 or "—, api.provider-b.test word for word" not in m["sentHead"][0].replace("api.provider-b.test, —", "—, api.provider-b.test"):
                bad.append("%s: private rows %d / null provider: %s" % (vn, len(chg), m["sentHead"]))
            if "data-provider-changed" not in m["html"] or m["html"].count("data-sent-changed") != 2:
                bad.append("%s: provider-change warning: banner %s, rows %d" % (vn, "data-provider-changed" in m["html"], m["html"].count("data-sent-changed")))
            bad += ["%s: %s" % (vn, e) for e in m["errors"]]
        print("PF7 every state: %d problems over %d views (%d states incl. a future word; provider changed on 2 private pins, one null)"
              % (len(bad), len(self.dom_all), len(K.ALL_STATES)))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])

    def setUp(self):
        if isinstance(self.dom, str):
            raise unittest.SkipTest(self.dom)

    def test_states_honest(self):
        bad = []
        for vn, m in self.dom.items():
            for r in m["states"]:
                st = r["state"] or ""
                if re.search(r"\bkept\b(?! since \d{4}-\d\d-\d\d)", r["text"], re.I):
                    bad.append("%s %s: says kept" % (vn, r["rid"]))
                if "view now" in st:
                    bad.append("%s %s: an old state read as now: %r" % (vn, r["rid"], st))
                if st.startswith("was in their view at the last request Ferry saw (as of "):
                    continue
                if not re.match(r"^(not in their view, or not whole, at the last request Ferry saw: .* \(as of |not known yet \(as of |state: Ferry did not say)", st):
                    bad.append("%s %s: state line %r" % (vn, r["rid"], st))
            n_riding = sum(1 for r in m["states"] if (r["state"] or "").startswith("was in their view"))
            want = sum(1 for p in self.view["pins"] + self.view["priority"] if p.get("state") == "riding")
            if n_riding != want:
                bad.append("%s: %d rows read riding, Ferry says %d" % (vn, n_riding, want))
        print("PF7 states: %d problems; riding rows match Ferry's riding count in %d views" % (len(bad), len(self.dom)))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])

    def test_provider_and_label(self):
        bad = []
        for vn, m in self.dom.items():
            pins = [r for r in m["states"] if r["rid"].startswith("priv:pin")]
            if m["sentHead"] != ["goes to api.provider-a.test word for word on every full request — private covers what Ferry writes, not what the provider sees"] or not pins:
                bad.append("%s: the provider line, once above %d private pins: %s" % (vn, len(pins), m["sentHead"]))
            names = [r for r in m["states"] if r["name"]]
            want = {"first question", "letter draft", LABEL_HTML}
            if {r["name"] for r in names} != want:
                bad.append("%s: labels %s" % (vn, sorted(r["name"] for r in names)))
            esc = [r for r in names if LABEL_HTML in r["name"]]
            if not esc or "&lt;b&gt;" not in esc[0]["nameHTML"] or "<b>" in esc[0]["nameHTML"]:
                bad.append("%s: the label is not escaped: %r" % (vn, esc and esc[0]["nameHTML"]))
        print("PF7 provider + label: %d problems over %d views" % (len(bad), len(self.dom)))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])

    def test_estimates_units_witness(self):
        bad = []
        for vn, m in self.dom.items():
            if not m["estN"] or m["estBare"]:
                bad.append("%s: %d of %d estimates without the mark" % (vn, m["estBare"], m["estN"]))
            bare = re.findall(r"\d+(?:\.\d+)?k\b(?!(?:\s*tokens|-token))", m["panel"])
            if bare:
                bad.append("%s: a bare k: %s" % (vn, bare[:4]))
            if not any(w.startswith("differ: these add up to") and "but Ferry counts" in w for w in m["witness"]):
                bad.append("%s: the row sum / quota mismatch is not printed (%s)" % (vn, m["witness"]))
            if "did not report" in m["panel"] or not re.search(r"longer(?! *, of)", (m["headline"] or "")):
                bad.append("%s: a budget Ferry did not send is spoken of: %r" % (vn, m["headline"]))
            if re.search(r"\b0 tokens\b|≈0\b", m["panel"]):
                bad.append("%s: a zero drawn" % vn)
        print("PF7 estimates/units/witness: %d problems; estimates marked %s" % (len(bad), ["%d of %d" % (m["estN"] - m["estBare"], m["estN"]) for m in self.dom.values()]))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])

    def test_phone_layout_and_nav(self):
        m = self.dom["phone"]
        seg = m["seg"] or {}
        items = seg.get("items") or []
        small = [i for i in items if i["w"] < 44 or i["h"] < 44 or i["clip"]]
        tabs = [i["t"] for i in items[1:]]
        print("PF7 phone: scroll %d of %d, targets under 44 px %d of %d, hold %d px of %d (%.0f%%), nav %s, small/clipped %s"
              % (m["scrollW"], m["W"], m["nSmall"], m["targets"], m["heroH"], m["vh"], 100 * m["heroH"] / m["vh"], [i["t"] + ":" + str(i["w"]) for i in items], small))
        self.assertLessEqual(m["scrollW"], m["W"])
        self.assertEqual(m["nSmall"], 0, m["small"])
        self.assertGreaterEqual(m["heroH"], 0.6 * m["vh"])
        self.assertEqual(tabs, ["Now", "Tide", "Events", "Yeeted", "Pinned", "Filters"])
        self.assertEqual(small, [])
        self.assertLessEqual(seg["scrollW"], seg["clientW"])
        self.assertEqual(m["errors"], [])

    def test_desktop_action_box(self):
        m = self.dom["desktop"]
        a = (m.get("actions") or {}).get("public") or {}
        bad = []
        k = a.get("keep") or {}
        if k.get("copy") or not k.get("pickStrength"):
            bad.append("Keep without a strength: copy %s, asks to pick %s" % (k.get("copy"), k.get("pickStrength")))
        kl = (a.get("keep-longer") or {}).get("cmd") or ""
        if not re.search(r'ferry_tag\.py unpin --ord \d+ .*; echo "1 of 2: exit \$\?"; python3 \S+ferry_tag\.py add priority --ord \d+ .*; echo "2 of 2: exit \$\?"$', kl):
            bad.append("Keep longer on a pin: %r" % kl)
        sub = a.get("yeetSub") or ""
        if "applies at their next full request" not in sub or "minimal rules active: 1" not in sub or "can be hours" not in sub:
            bad.append("yeet subtitle %r" % sub)
        if "re-thunk yeet-0badc0de" not in (m.get("undo") or ""):
            bad.append("undo %r" % (m.get("undo") or "")[:200])
        if "queued · waits for a full request" not in (m.get("receipts") or ""):
            bad.append("no pending chip in receipts")
        if not (m.get("together") or "").startswith("Person-A is ready to read your pins with you when you are") and "is ready to read your pins with you when you are" not in (m.get("together") or ""):
            bad.append("together %r" % (m.get("together") or "")[:120])
        if m["scrollW"] > m["W"] or m["nSmall"] or m["errors"]:
            bad.append("desktop layout: scroll %d/%d, small %s, errors %s" % (m["scrollW"], m["W"], m["small"], m["errors"]))
        print("PF7 desktop action box: %d problems" % len(bad))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
