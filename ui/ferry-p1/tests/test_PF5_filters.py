"""PF5 (D2-01, D2-11 page half, D2-15 bins, D2-16, D2-17, D2-20) -- The Filters tab counts what Ferry recorded,
in tokens estimated from raw_chars, and never a saving.

SYNTHETIC: three rules in Ferry's /health (two discard, one minimal "hb"), kinds with one fleet sender and one
person ("client-a"), and metrics rows on stream "main", "main:minimal:hb" and a decoy "mainline". API: the main
chain is exactly stream == "main" (the decoy is not in it), one lane per exact "main:minimal:<rule>", counts
{rules 3, minimal 1, discard 2, neither 1}; "client-a" 0 times in the raw JSON; no saving field. Page (phone,
desktop): ONE plain headline sentence ("Last 24 h: N doorbells answered on small context, about Xk tokens (est.)
each, instead of the full window of about Yk tokens (est.).") and one quiet caveat line (not yet proven against the
real model; payoff not measured; break-outs not reported); no "saved"/"saving"; bins at
least 44 px wide; the channels >= 60% of the phone's height; no bare "k"; every estimate marked; "client-a" 0
times. COULD-NOT-RUN without Chrome (the API half runs).
CONTROL PF5: the main chain read with startswith("main").  PF5-human: every sender treated as a fleet mind.
"""
import re
import unittest

import fixture as F
import keptfix as K


class PF5Filters(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exp = {}

        def mx(x):
            cls.exp.update(K.filter_metrics(x))
        with F.Tmp() as d, K.World(d, K.standard, metrics_extra=mx) as w:
            cls.api, cls.raw = w.raw("/api/v1/filters")
            try:
                cls.dom = w.dom("filters")["results"]
            except unittest.SkipTest as e:
                cls.dom = str(e)

    def test_api(self):
        a = self.api
        L = a["lanes"]
        print("PF5 API: main %s of %s expected (exact), lanes %s, counts %s, 'client-a' %d times, saving keys %s"
              % (L["main"]["n"], self.exp["main"], {k: v["n"] for k, v in L["minimal"].items()}, a["counts"],
                 self.raw.count("client-a"), [k for k in ("saved", "savings", "relief", "instead_of") if k in self.raw]))
        self.assertEqual(L["main"]["n"], self.exp["main"])
        self.assertEqual({k: v["n"] for k, v in L["minimal"].items()}, {"hb": self.exp["hb"]})
        self.assertEqual(a["counts"], {"rules": 3, "minimal": 1, "discard": 2, "neither": 1})
        self.assertEqual(self.raw.count("client-a"), 0)
        self.assertFalse(any(k in self.raw for k in ("saved", "savings", "instead_of")))
        self.assertIsNone(a["breakouts"])
        self.assertTrue(a["t23b_open"])

    def test_page(self):
        if isinstance(self.dom, str):
            raise unittest.SkipTest(self.dom)
        bad = []
        for vn, m in self.dom.items():
            p = m["panel"]
            cav = m.get("caveat") or ""
            if "Small-context answers are built but not yet proven against the real model." not in cav or "Ferry doesn't report break-outs yet" not in cav:
                bad.append("%s: caveat line %r" % (vn, cav))
            h = m["headline"] or ""
            if not re.fullmatch(r"Last 24 h: %d doorbells answered on small context, about \d+k tokens \(est\.\) each, instead of the full window of about \d+k tokens \(est\.\)\." % self.exp["hb"], h.strip()):
                bad.append("%s: headline %r" % (vn, h))
            if not m["binPx"] or m["binPx"] < 44:
                bad.append("%s: bins %s px" % (vn, m["binPx"]))
            bare = re.findall(r"\d+(?:\.\d+)?k\b(?!(?:\s*tokens|-token))", p)
            if bare:
                bad.append("%s: a bare k %s" % (vn, bare[:4]))
            if m["estBare"] or not m["estN"]:
                bad.append("%s: %d of %d estimates unmarked" % (vn, m["estBare"], m["estN"]))
            if "client-a" in m["html"] or re.search(r"\bsaved\b|\bsavings?\b", p, re.I):
                bad.append("%s: a person's name or a counterfactual drawn" % vn)
            if m["scrollW"] > m["W"] or m["nSmall"]:
                bad.append("%s: scroll %d/%d, small %s" % (vn, m["scrollW"], m["W"], m["small"]))
            bad += ["%s: %s" % (vn, e) for e in m["errors"]]
        ph = self.dom["phone"]
        if ph["heroH"] < 0.6 * ph["vh"]:
            bad.append("phone: channels %d px of %d" % (ph["heroH"], ph["vh"]))
        print("PF5 page: %d problems over %d views; bins %s px (%s h); channels %d of %d px on the phone"
              % (len(bad), len(self.dom), [m["binPx"] for m in self.dom.values()], [m["binHours"] for m in self.dom.values()], ph["heroH"], ph["vh"]))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
