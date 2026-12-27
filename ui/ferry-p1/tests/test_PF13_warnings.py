"""PF13 (re-test on a real Ferry, 2026-12-27, the SHOULD items) -- What a person must know stands at the top of Pinned, in
plain words, once.

SYNTHETIC, headless Chrome, phone + desktop.
  (a) Ferry's alarm `tags-private-undone` (a page the mind wanted private is NOT) stands above everything on the tab,
      whether it has Ferry's one alarm slot or waits in its `others` list, and from status.json when Ferry is down;
      alarms that are not about tags are not repeated here;
  (b) the kill switch, a refused config and tags off read as a warning: "Ferry's privacy is off since <state_ts>; new
      private marks don't work.", in an alert, and so does a pin's own state kill-switch or tags-off;
  (c) the provider line stands once above the private cards, not on each; "If someone quotes a private page later ..." too;
  (d) no builder's words: not reported here, ls --json, page-key, quota, witness, Ferry gave no ord.
COULD-NOT-RUN without Chrome (the API half runs).
CONTROL PF13: `others` is not read.  PF13-off: the off states are a calm label again.  PF13-line: the line on every card.
"""
import json
import os
import re
import socket
import unittest

import fixture as F
import keptfix as K
from test_PF10_reads_like_a_person import aged

UNDONE = {"alarm": "tags: a page is NOT private: `add private` was not applied", "kind": "tags-private-undone", "at": "2026-11-30T00:05:00Z",
          "since": "2026-11-30T00:04:00Z", "ops": "op_0123 add private: refused:no-match", "step": "`ferry_tag.py status <op id>` says why."}
OTHER = {"alarm": "upstream 400: synthetic", "kind": None, "at": "2026-11-30T00:06:00Z"}
CARRY = {"alarm": "carry: a synthetic file is missing", "kind": "carry", "at": "2026-11-30T00:06:30Z"}
SPOOL = {"alarm": "tags: the queue is not read", "kind": "tags-spool", "at": "2026-11-30T00:07:00Z"}
BUILDER = re.compile(r"not reported here|ls --json|page.key|quota|witness|gave no ord|Ferry doesn't tell the page|did not report", re.I)


def world(alarm=None, tags=None, body=None, down=False):
    dead = socket.socket()
    dead.bind(("127.0.0.1", 0))
    try:
        with F.Tmp() as d:
            repo = K.fake_clone(d, body or aged(60))

            def make(x):
                if down:
                    with open(os.path.join(x["data"], "status.json"), "w") as f:
                        json.dump(dict(alarm, ok=False), f)
                return {"view": None, "health": dict(K.health(tags), alarm=alarm)}
            kw = dict(ferry=False, extra_args=["--ferry-port", str(dead.getsockname()[1])]) if down else {}
            with K.World(d, make, repo=repo, **kw) as w:
                api, _ = w.api()
                try:
                    dom = w.dom("kept")["results"]
                except unittest.SkipTest as e:
                    dom = str(e)
                return api, dom
    finally:
        dead.close()


class PF13Warnings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w = {"slot": world(UNDONE), "others": world(dict(OTHER, others=[SPOOL, CARRY, UNDONE])), "down": world(dict(OTHER, others=[UNDONE]), down=True),
                 "quiet": world(None),
                 "kill": world(None, tags=dict(K.RULES_TAGS, state="off:kill-switch"), body=dict(aged(90), pins=[dict(p, state="kill-switch") for p in aged(90)["pins"]])),
                 "refused": world(None, tags={"state": "config-error", "enabled": False}),
                 "off": world(None, tags={"state": "off", "enabled": False}),
                 "pin-states": world(None, body=dict(aged(90), pins=[dict(p, state="tags-off") for p in aged(90)["pins"]]))}

    def views(self, k):
        dom = self.w[k][1]
        if isinstance(dom, str):
            raise unittest.SkipTest(dom)
        return dom.items()

    def test_a_undone_first(self):
        bad = []
        for k in ("slot", "others", "down"):
            al = self.w[k][0].get("ferry_alarms") or []
            if [a["kind"] for a in al][:1] != ["tags-private-undone"] or any(not a["kind"].startswith("tags-") for a in al):
                bad.append("%s API: %s" % (k, [a["kind"] for a in al]))
        for k in ("slot", "others", "down"):
            for vn, m in self.views(k):
                t = " ".join(m["panel"].split())
                i, j = t.find("asked for a page to be private, and it is NOT private."), t.find("keeps")
                if i < 0 or not (i < j or j < 0) or "carry: a synthetic" in t:
                    bad.append("%s %s: %r" % (k, vn, t[:160]))
        for vn, m in self.views("quiet"):
            if "NOT private" in m["panel"]:
                bad.append("quiet %s: an alarm that does not stand" % vn)
        print("PF13 undone: %d problems over slot, others, status.json (Ferry down) and none" % len(bad))
        self.assertEqual(bad, [])

    def test_b_off_is_a_warning(self):
        bad = []
        for k in ("kill", "refused", "off", "pin-states"):
            for vn, m in self.views(k):
                hit = re.search(r"Ferry's privacy is off since \d{4}-\d\d-\d\d \d\d:\d\dZ[^;]*; new private marks don't work\.", m["panel"])
                if not hit or "data-privacy-off" not in m["html"]:
                    bad.append("%s %s: %r" % (k, vn, m["panel"][:200]))
                if m["scrollW"] > m["W"] or m["nSmall"] or m["errors"]:
                    bad.append("%s %s: layout %s %s" % (k, vn, m["small"], m["errors"]))
        for vn, m in self.views("pin-states"):
            n = sum(1 for r in m["states"] if (r["state"] or "").startswith("Ferry's privacy is off since "))
            if n != len(m["states"]) or not n:
                bad.append("pin-states %s: %d of %d rows" % (vn, n, len(m["states"])))
        for vn, m in self.views("quiet"):
            if "privacy is off" in m["panel"]:
                bad.append("quiet %s: a warning with tags on" % vn)
        print("PF13 off: %d problems over kill switch, refused, off, and the pins' own states" % len(bad))
        for b in bad:
            print("  " + b)
        self.assertEqual(bad, [])

    def test_c_once(self):
        bad = []
        for vn, m in self.views("quiet"):
            n, q = m["panel"].count("word for word on every full request"), m["panel"].count("If someone quotes a private page later, that is a new turn, and it is shown.")
            priv = sum(1 for r in m["states"] if r["priv"])
            if n != 1 or q != 1 or priv != 3:
                bad.append("%s: provider line %d, quoted line %d, private cards %d" % (vn, n, q, priv))
        print("PF13 once: %d problems (one provider line for 3 private cards)" % len(bad))
        self.assertEqual(bad, [])

    def test_d_plain_words(self):
        bad = []
        for k in ("quiet", "slot", "kill", "off"):
            for vn, m in self.views(k):
                h = sorted(set(x.lower() for x in BUILDER.findall(m["panel"])))
                if h:
                    bad.append("%s %s: %s" % (k, vn, h))
        print("PF13 plain words: %d problems" % len(bad))
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
