"""A user turn whose reminders are SEPARATE blocks keeps the human's words in its index line.

Claude Code 2.1.353 sends each <system-reminder> as its own text block ahead of what the human typed.
_gist read only the first text block, stripped the reminder and stopped: a blank index line for the one
turn that held the fact (ferrylab or-01, 2026-12-24; 224 blank user lines in one real mind's index).
CONTROL from history: the parent of the commit that introduced _strip_reminders gives the blank gist.
"""
import importlib.util, subprocess, sys, tempfile, shutil
from pathlib import Path
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "proxy"))
import curation

P = F = 0
def check(name, ok, detail=""):
    global P, F
    P, F = P + bool(ok), F + (not ok)
    print(("  ok   " if ok else "  FAIL ") + name + ("" if ok else f" -- {detail!r}"))

R = "<system-reminder>\nAs you answer, you can use this context.\n</system-reminder>"
T = lambda s: {"type": "text", "text": s}
FACT = "The lab hint is: a heron called Osric who lives by the third weir."
SHAPES = [
    ("two reminder blocks, then the human", [T(R), T(R + "\n"), T(FACT + "\n")], FACT[:curation.GIST_CHARS]),
    ("a reminder and the human in ONE block (the 2026-08-11 case)", [T(R + "\n" + FACT)], FACT[:curation.GIST_CHARS]),
    ("a plain string with a reminder in front", R + "\n" + FACT, FACT[:curation.GIST_CHARS]),
    ("no reminder at all", [T(FACT)], FACT[:curation.GIST_CHARS]),
    ("a reminder, then a tool_result", [T(R), {"type": "tool_result", "content": "42 files"}], "[tool_result] 42 files"),
    ("a reminder, then an image", [T(R), {"type": "image"}], "[image]"),
    ("an unterminated reminder is shown, not swallowed", [T("<system-reminder> oops " + FACT)], None),
    ("only reminders: blank, as before", [T(R), T(R)], ""),
]
g = curation.FerryCurationProducer._gist
for name, content, want in SHAPES:
    got = g(content)
    check(name, (got.startswith("<system-reminder> oops") if want is None else got == want), got)
line = curation.FerryCurationProducer(tempfile.mkdtemp())._slugs([{"role": "user", "content": SHAPES[0][1]}], "archive_20261224.jsonl", 25)[0]
check("the index line names the fact and its pointer", "a heron called Osric" in line and line.endswith("#L25"), line)

out = subprocess.run(["git", "-C", str(REPO), "log", "--format=%H", "-S", "def _strip_reminders", "--", "proxy/curation.py"],
                     capture_output=True, text=True, encoding="utf-8").stdout.split()
base = (out[-1] + "^") if out else "HEAD"
d = Path(tempfile.mkdtemp())
try:
    src = subprocess.run(["git", "-C", str(REPO), "show", f"{base}:proxy/curation.py"], capture_output=True, text=True, encoding="utf-8")
    if src.returncode or "_strip_reminders" in src.stdout:
        print("COULD-NOT-LOOK: no pre-fix curation.py in this checkout's history"); sys.exit(3)
    (d / "curation_old.py").write_text(src.stdout, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("curation_old", d / "curation_old.py")
    old = importlib.util.module_from_spec(spec); spec.loader.exec_module(old)
    check("CONTROL: the pre-fix code leaves the human's turn blank", old.FerryCurationProducer._gist(SHAPES[0][1]) == "",
          old.FerryCurationProducer._gist(SHAPES[0][1]))
finally:
    shutil.rmtree(d, ignore_errors=True)
print(f"\n{P} passed, {F} failed")
sys.exit(1 if F else 0)
