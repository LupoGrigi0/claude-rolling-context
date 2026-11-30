"""v0.5 identity round (spec 43 B, ship card O12). stdlib unittest; synthetic only.

    python3 -m unittest discover -s ui/ferry-p1/tests -v

1. No hardcoded she/her/hers/herself, "the human", Zara or Lupo in tabs/*.js, common.js or index.html
   (comments stripped). CONTROL: the same scanner, fed a planted string, finds it (the check can fail).
2. /api/v1/meta identity: pronouns from the mind's OWN profile; unset = null; --pronouns overrides;
   the collaborator from --human / --human-pronouns; unset = null (never "the human").
3. say(): the one copy helper, run in node (skipped if node is absent): unset -> the name;
   she/her; "they" takes plural verbs; the collaborator falls back to "collaborator".
4. The stderr note: printed without --require-token when other users can reach the page; not with it.
"""
import glob
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
UI = os.path.dirname(HERE)
SERVER = os.path.join(UI, "server.py")
sys.path.insert(0, UI)
import server  # noqa: E402

FORBIDDEN = re.compile(r"(?i)\b(she|her|hers|herself)\b|\bthe human\b|zara|lupo")


def strip_comments(src, html=False):
    """Remove /* */ blocks, <!-- --> (html), whole-line // comments and trailing '  // ...' comments.
    Deliberately simple: a planted string inside code is still seen (see the control)."""
    src = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), src, flags=re.S)
    if html:
        src = re.sub(r"<!--.*?-->", lambda m: "\n" * m.group(0).count("\n"), src, flags=re.S)
    out = []
    for line in src.split("\n"):
        if line.lstrip().startswith("//"):
            out.append("")
            continue
        out.append(re.sub(r"\s//\s.*$", "", line) if "://" not in line else line)
    return "\n".join(out)


def scan(text, html=False):
    return [(i, m.group(0)) for i, line in enumerate(strip_comments(text, html).split("\n"), 1)
            for m in FORBIDDEN.finditer(line)]


def copy_files():
    return sorted(glob.glob(os.path.join(UI, "tabs", "*.js"))) + [os.path.join(UI, "common.js"),
                                                                 os.path.join(UI, "index.html")]


class NoHardcodedPeople(unittest.TestCase):
    def test_zero_hits_in_tabs_and_copy(self):
        hits = []
        for f in copy_files():
            for i, w in scan(open(f, encoding="utf-8").read(), html=f.endswith(".html")):
                hits.append("%s:%d %r" % (os.path.relpath(f, UI), i, w))
        print("\nO12 grep: %d hits in %d files" % (len(hits), len(copy_files())))
        self.assertEqual(hits, [], "hardcoded people in copy:\n" + "\n".join(hits))

    def test_control_the_scanner_can_fail(self):
        planted = 'export const question = "What did she forget?";  // a comment about Zara is fine\n'
        self.assertEqual([w for _, w in scan(planted)], ["she"])
        self.assertTrue(scan('el.innerHTML = `asked by the human`;'))
        self.assertTrue(scan('const who = "Lupo";'))
        self.assertEqual(scan("// Zara wrote this\n/* her history */ const x = 1;"), [])


class Server:
    def __init__(self, profile=None, args=()):
        self.tmp = tempfile.mkdtemp(prefix="obs-ident-")
        data = os.path.join(self.tmp, "ferry-data")
        os.makedirs(data)
        prof = os.path.join(self.tmp, "profile.json")
        if profile is not None:
            with open(prof, "w") as f:
                json.dump(profile, f)
        env = {k: v for k, v in os.environ.items() if not k.startswith("FERRY_UI_")}
        env["HOME"] = self.tmp
        self.p = subprocess.Popen([sys.executable, SERVER, "--bind", "127.0.0.1", "--port", "0", "--data-dir", data,
                                   "--profile", prof, "--mind", "Crossing-2d23", "--quiet"] + list(args),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        line = self.p.stdout.readline()
        self.port = int(re.search(r":(\d+)/", line).group(1))

    def meta(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        c.request("GET", "/api/v1/meta")
        return json.loads(c.getresponse().read())["identity"]

    def stop(self):
        self.p.terminate()
        self.p.wait(10)
        err = self.p.stderr.read()
        self.p.stdout.close()
        self.p.stderr.close()
        shutil.rmtree(self.tmp, ignore_errors=True)
        return err


class Identity(unittest.TestCase):
    def run_meta(self, profile=None, args=()):
        s = Server(profile, args)
        try:
            return s.meta()
        finally:
            s.stop()

    def test_unset_pronouns_and_collaborator_are_null(self):
        i = self.run_meta({"glyph": "x", "color": "#05336b"})
        self.assertIsNone(i["pronouns"])
        self.assertIsNone(i["human"])
        self.assertEqual(i["mind_label"], "Crossing")

    def test_pronouns_from_the_minds_own_profile(self):
        i = self.run_meta({"pronouns": {"subject": "they", "object": "them", "possessive": "their"}})
        self.assertEqual(i["pronouns"], {"subject": "they", "object": "them", "possessive": "their"})
        self.assertEqual(i["pronouns_source"], "profile")

    def test_flag_overrides_and_collaborator_flags(self):
        i = self.run_meta({"pronouns": "they/them/their"},
                          ["--pronouns", "she/her/her", "--human", "Sam", "--human-pronouns", "he/him/his"])
        self.assertEqual(i["pronouns"]["subject"], "she")
        self.assertEqual(i["pronouns_source"], "flag/env")
        self.assertEqual(i["human"], "Sam")
        self.assertEqual(i["human_pronouns"], {"subject": "he", "object": "him", "possessive": "his"})

    def test_markup_is_stripped_from_pronouns(self):
        self.assertEqual(server.parse_pronouns("<b>x</b>/y/z")["subject"], "bx")
        self.assertIsNone(server.parse_pronouns({"object": "her"}))   # no subject = no pronouns


NODE = shutil.which("node")
SAY_JS = r"""
const el = () => ({ style: { setProperty(){} }, dataset: {}, classList: { toggle(){}, add(){} }, setAttribute(){}, appendChild(){}, prepend(){} });
globalThis.document = { documentElement: el(), getElementById: () => null, createElement: el, head: el(), querySelectorAll: () => [] };
globalThis.localStorage = { getItem: () => null, setItem(){} }; globalThis.sessionStorage = globalThis.localStorage;
globalThis.matchMedia = () => ({ matches: false, addEventListener(){} });
globalThis.getComputedStyle = () => ({ getPropertyValue: () => "" });
const C = await import(process.argv[2]);
const T = "What's in {pos} mind? How {is|are} {sub} sounding? Ask {obj}. {h.Name} decides.";
const out = {};
C.setIdentity({ identity: { mind: "Crossing-2d23", mind_label: "Crossing", human: null } });
out.unset = C.say(T);
C.setIdentity({ identity: { mind: "M", mind_label: "Mo", human: "Sam", pronouns: { subject: "she", object: "her", possessive: "her" } } });
out.she = C.say(T);
C.setIdentity({ identity: { mind: "M", mind_label: "Kai", human: "Sam", pronouns: { subject: "they", object: "them", possessive: "their" } } });
out.they = C.say(T);
out.html = C.sayHTML("{h.Name}");
C.setIdentity({ identity: { mind: "M", mind_label: "Kai", human: "<i>x</i>" } });
out.html = C.sayHTML("{h.Name}");
C.setIdentity({ identity: { mind: "M", mind_label: "Kai", color: "#05336b" } });
out.color = C.identityColors();
// v0.5.1: the hue is kept and the lightness walks until the guard passes. A red sitting on the Others
// orange has no passing lightness (measured: 0, 340, 350 deg) -> the default, with the reason.
C.setIdentity({ identity: { mind: "M", mind_label: "Kai", color: "#7a1f1f" } });
out.clash = C.identityColors();
// the Others orange itself: a walked variant of the same hue, at least dE 15 from Others in both themes
C.setIdentity({ identity: { mind: "M", mind_label: "Kai", color: "#d95926" } });
out.walk = C.identityColors();
out.walkDE = ["dark", "light"].map(m => C.deltaE(out.walk[m], C.FAMILIES.others[m]));
console.log(JSON.stringify(out));
"""


@unittest.skipUnless(NODE, "node not installed: say() is exercised by the browser shots instead")
class SayHelper(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.mkdtemp(prefix="obs-say-")
        js = os.path.join(tmp, "say.mjs")
        with open(js, "w") as f:
            f.write(SAY_JS)
        try:
            r = subprocess.run([NODE, js, os.path.join(UI, "common.js")], capture_output=True, text=True, timeout=60)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if r.returncode:
            raise AssertionError("node run failed: " + r.stderr[-800:])
        cls.out = json.loads(r.stdout.strip().splitlines()[-1])

    def test_unset_uses_the_name(self):
        self.assertEqual(self.out["unset"],
                         "What's in Crossing's mind? How is Crossing sounding? Ask Crossing. Collaborator decides.")

    def test_declared_pronouns(self):
        self.assertEqual(self.out["she"], "What's in her mind? How is she sounding? Ask her. Sam decides.")

    def test_they_takes_plural_verbs(self):
        self.assertEqual(self.out["they"], "What's in their mind? How are they sounding? Ask them. Sam decides.")

    def test_html_escapes_names(self):
        self.assertEqual(self.out["html"], "&lt;i&gt;x&lt;/i&gt;")

    def test_bright_own_colour_and_guard(self):
        self.assertEqual(self.out["color"]["source"], "profile")
        self.assertEqual(self.out["clash"]["source"], "default")
        self.assertIn("too close", self.out["clash"]["fallback"])
        # the walk: same hue as the profile, and the guard really holds for the walked colour
        self.assertEqual(self.out["walk"]["source"], "profile", self.out["walk"].get("fallback"))
        for de in self.out["walkDE"]:
            self.assertGreaterEqual(de, 15)


class StderrNote(unittest.TestCase):
    def test_note_only_without_the_token(self):
        others = server.other_login_users()
        s = Server({})
        err = s.stop()
        if others:
            self.assertIn("no token is required", err)
        else:
            self.assertNotIn("no token is required", err)
        s = Server({}, ["--require-token", "--token-file", os.path.join(tempfile.gettempdir(), "obs-ident-tok-%d" % os.getpid(), "t")])
        err = s.stop()
        shutil.rmtree(os.path.join(tempfile.gettempdir(), "obs-ident-tok-%d" % os.getpid()), ignore_errors=True)
        self.assertNotIn("no token is required", err)


if __name__ == "__main__":
    unittest.main()
