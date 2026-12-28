"""Deliberate breakages, one per ship-card row: each proves that row's test CAN fail.

    OBS_CONTROL=O4 python3 tests/run_all.py --only O4      (or: python3 tests/run_all.py --controls)

apply(row, server) monkeypatches the imported server module (in-process tests) and is also run by
tests/_control_server.py before server.main() (tests that start a server process). Every control breaks
the PRODUCT the way a plausible regression would; none touches the test. A control that does not make its
row FAIL is reported by run_all.py as "control did not fail" (the check could not fail = not a check).
"""
import atexit
import os
import shutil
import signal
import sys
import tempfile
import urllib.request

DESCRIPTION = {
    "O1": "Now drops the frame layer from its sum (sum_of_layers no longer equals the latest reading)",
    "O2": "time-to-relief hardcoded to 180 s",
    "O3": "Ferry's stream column ignored (the old rule: the side call becomes the curated request)",
    "O4": "private-by-name rule reduced to the tool NAME (the diary.md / private_PIA near-misses leak)",
    "O5": "archive lines never marked private (private gists served)",
    "O6": "the server writes a marker file into ferry-data on /api/v1/meta",
    "O7": "/event/<seq> also prints the content it serves to stderr",
    "O8": "every --bind treated as loopback (non-loopback bind allowed without --allow-remote)",
    "O9": "a missing transcript is drawn as a 0-token reading",
    "O10": "blank context_tokens read as 0",
    "O11": "unknown metrics columns and event types dropped",
    "O12": "identity ignores --mind/--profile and says Zara",
    "O13": "a 3000 px wide element injected into the page",
    "O14": "every touch event swallowed at the window (charts cannot zoom)",
    "O15": "the UI server stops Ferry (the stub) on SIGTERM",
    "O16": "the served common.js differs from the committed one by one byte",
    # fix round (verifier V1-VERIFY.md): extra controls, each proving a NEW check can fail
    "O4-D1": "the v0.5 private rule (name, diary.md, private_PIA only): Lodestone's diary-by-script shape leaks",
    "O10-hatch": "the Events chart dashes/hatches the MEASURED candles and draws estimates solid",
    "O12-colour": "the mind's colour is the fixed lift (no lightness walk): a non-blue profile falls back to the default blue",
    "D2": "server.py with a bare `import pwd` (Lodestone's feba090 guard removed)",
    # v2 declared privacy (ship card 60, rows P1-P6)
    "P1": "the declared rules are ignored: only the v1 by-name rule makes anything private",
    "P2": "a rule that could not be read withholds nothing (fail OPEN)",
    "P3": "the archive ignores the declaration (only the line's own by-name flag hides a gist)",
    "P4": "the rules are read once, at the first request, and never again (not retroactive)",
    "P5": "private_events ignored",
    "P6": "the map gate keeps only the declared private paths (no allow-list, no built-in never-list)",
    "P1-prefix": "paths compared as STRING prefixes (~/client-a swallows ~/client-a-work)",
    "P1-symlink": "no symlink-resolved form (a link into ~/client-a passes as the safe dir it sits in)",
    "P1-relative": "relative paths dropped (cat client-a/x and '.' are not resolved against the cwd)",
    "P1-withhold": "withhold mode treated as show (default-deny off)",
    "P1-result": "a tool RESULT that names a private path is not caught",
    # privacy fix round (PRIV-VERIFY.md items 1-11): one control per leak fixed
    "P1-implicit": "the cwd a command (ls, git log -p, cat secrets) or a path-less Grep/Glob acts on is ignored",
    "P1-glob": "a glob judged by its fixed root only (~/cl*/x passes as ~)",
    "P1-fileurl": "file:// URLs skipped as URLs",
    "P1-cd": "cd inside a command not followed (cd ~ && cat client-a/x judged from the old cwd)",
    "P1-glued": "an option glued to a path (-tf/x) dropped whole",
    "P2-result": "once the rules fail closed, a result that NAMES a path is no longer withheld",
    "P2-echo": "the fail-closed reason repeats the unknown keys (a path written as a key is served)",
    "P2-fifo": "preferences.json read with a blocking open() (a FIFO hangs every request)",
    # PR #5 review: who fails closed (a mind that declared privacy) and who shows (a mind that never did)
    "P2-required": "--privacy-required / FERRY_UI_PRIVACY_REQUIRED ignored (a broken file at startup shows)",
    "P2-seen": "the server forgets it ever read a valid block (declared, then corrupted, shows)",
    "P2-blank": "every broken file fails closed, the old rule (a mind that never declared privacy goes blank)",
    "P3-crossfile": "an archive call and its result linked only within one archive file",
    "P3-nocwd": "an archive line (no cwd recorded) judged as if it ran in ~",
    "P4-ctime": "the rules' cache key ignores the ctime (same-size edit, mtime restored, never re-read)",
    "P5-archive": "hand-marked text events never matched to the archive's text lines",
    # one classifier for every shrink (rows T1-T4 + TA)
    "T1": "the shrink classifier looks for a curation only between the two readings (no look-back)",
    "T2": "the unexplained-drop label goes back to \"drop, not Ferry\"",
    "T3": "\"felt it\" back to the first main-chain reading below target",
    "T4": "jumps next to a model change not detected",
    "TA": "Events derives its own attribution (pre-fix rule: any unused curation at or before the drop)",
    # Pinned + Filters (spec 91): rows PF1-PF7
    "PF1": "the declared mode is ignored: a declared withhold, or a rule that cannot be read, serves as show",
    "PF1-or": "the private flags are ANDed: Ferry's private flag alone no longer hides a row",
    "PF4": "the ls --json source is never asked (every missing /tags/view reads as \"needs a newer Ferry\")",
    "PF2": "the declared mode is ignored on the rendered page (served as show)",
    "PF2-present": "presentation mode ignored: Explain on still shows the private count and sizes",
    "PF5": "the main chain read with startswith(\"main\") (a \"mainline\" stream and every minimal lane join it)",
    "PF5-human": "every sender treated as a fleet mind (a person's name reaches the page)",
    "PF7": "every pin state reads \"riding\" (a pin off the wire looks kept)",
    "PF7-sent": "the provider line is dropped from private pins",
    "PF7-name": "the mind's label is written unescaped",
    "PF7-hatch": "the hold's blocks lose the estimate mark (drawn as measured)",
    "PF8": "the Filters caveat line carries a ticket id again (\"(T23b open)\")",
    "PF6": "server.py also runs `ferry_tag.py pin` (one more process start, an op verb)",
    "PF3": "the commands of one request are joined with && again (the first exit 5 or 6 leaves the rest unqueued)",
    "PF3-priv": "the composer is fed a private row as if it were public (its ord reaches the command)",
    "PF3-seq": "the selector is written as --seq (exit 2 in Ferry, U5)",
    "PF3-time": "Yeet now promises a fixed time (\"about 36 min\") instead of the data-driven warning",
    # the Kept tab (Ferry's tags): rows K1-K6
    "K1": "the band's total keeps only the largest row (a summing bug)",
    "K2": "the row-privacy check returns \"public\" for every row (Ferry's private flag and the mind's rules ignored)",
    "K3": "an older Ferry's missing /tags/view is drawn as an empty \"ok\" view (zeros), not the /health summary",
    "K4": "the discard rows say \"yeeted at the door\" instead of the whole-mind line",
    "K5": "the tab ignores the off state and draws the quota (zeros) anyway",
    "K6": "the legacy page-key function is not looked for (pins under the legacy key stop joining)",
    # the real-Ferry check (2026-12-26): Ferry's private marks bind every tab; the Pinned tab says what is true
    "PF9": "Ferry's private marks are not laid over the transcript (the Observatory's own rules only: the leak that check found)",
    "PF9-open": "Ferry's marks that cannot be read are treated as \"tags off\" (fail open)",
    "PF10": "the riding line counts unknown as not riding again (\"Seen riding: 0 of 5 pins\")",
    "PF10-now": "a riding state reads \"in her view now\" however old it is",
    "PF9-turn": "a page found makes only its own lines private, not its turn (the pinned turn's tail shows)",
    "PF11": "only the leaf chain's shapes are known and only a page's own lines are withheld; one not found is dropped in silence",
    "PF11-par": "a message of several lines (parallel calls and their results) is not rebuilt: (a) leaks again",
    "PF11-edit": "the filled-in replace_all: false is not taken out: (b) leaks again",
    "PF11-silent": "a page known only by its place in Ferry's record is dropped in silence",
    "PF11-archive": "an archive line is not asked for its own page key: the gist of a page marked late is served",
    "PF12": "with tags off, a tag store that cannot be read counts as an empty one",
    "PF12-gone": "a missing tag store is a new one, whatever stands beside it",
    "PF12-off": "tags declared but off (refused, kill switch): the marks that are there are read, the rest is served",
    "PF12-unknown": "Ferry says it cannot tell what is private, and every event is served as before",
    "PF13": "alarms are read from Ferry's one slot only, not from its `others`",
    "PF13-off": "tags off, refused or killed is a calm label again, no warning",
    "PF13-line": "the provider line stands on every private card again",
    "PF10-bidi": "text-direction controls are no longer stripped from a pin's name",
    "PF10-cmd": "a public pin with no ord offers the action box again (a command that never comes)",
    "PF14": "tags.state \"absent\" reads \"This Ferry predates tags\" again, on both tabs",
    "PF14-old": "a Ferry without any tags in /health is \"could not look\" again",
    "PF15": "a pin that left the history is always put down to a compaction",
    # whose curation is it (2026-12-28)
    "OC1": "the newest stored chain is the active one again (d[-1]): a helper's notes under the mind's name",
    "OC1-cut": "the cut is the newest tool id in the archive again (plain text after the last call is missed)",
    "OC1-words": "every archive line counts as the mind's own",
    "OC1-fork": "a chain needs no match at its end: a fork passes as the mind's own",
    "OC2": "every curation row is the mind's own (86 again)",
    "OC2-never": "an attempt that never took effect counts as landed",
    "OC2-substring": "the stream label is searched for \"main\" (agent:<id>:main counts as the mind's own, side does not)",
    "OC3": "Tide draws a button and a card for every curation again",
    "OC2-walk": "a page said thousands of times is looked for by walking all its places (47 s for an idle mind)",
    "OC2-cold": "whose curations these are is read by the first visitor, not when the server starts",
    "OC2-lost": "a curation planned just now is counted in no group",
    "OC3-no": "a curation is called by Ferry's cycle number again (#85 for a mind that has had 18)",
    "OC1-keep": "the page keys' lists hold on to the messages they were made of",
    "OC3-split": "the pages do not name the helpers' curations",
    "PF10-said": "\"Nothing is kept longer\" on a source that carries no priority list",
}
# extra controls: (control id, the row module it must make FAIL)
EXTRA = [("PF5-human", "test_PF5_filters"), ("PF7-sent", "test_PF7_pins_page"), ("PF7-name", "test_PF7_pins_page"),
         ("PF7-hatch", "test_PF7_pins_page"),
         ("PF1-or", "test_PF1_privacy_api"), ("PF2-present", "test_PF2_privacy_render"), ("PF3-priv", "test_PF3_composer"), ("PF3-seq", "test_PF3_composer"),
         ("PF3-time", "test_PF3_composer"),
         ("O4-D1", "test_O04_private"), ("O10-hatch", "test_O10_blank_estimate"),
         ("O12-colour", "test_O12_names"), ("D2", "test_D2_windows"),
         ("P1-prefix", "test_P1_declared"), ("P1-symlink", "test_P1_declared"),
         ("P1-relative", "test_P1_declared"), ("P1-withhold", "test_P1_declared"),
         ("P1-result", "test_P1_declared"),
         ("P1-implicit", "test_P1_declared"), ("P1-glob", "test_P1_declared"), ("P1-fileurl", "test_P1_declared"),
         ("P1-cd", "test_P1_declared"), ("P1-glued", "test_P1_declared"),
         ("P2-result", "test_P2_fail_closed"), ("P2-echo", "test_P2_fail_closed"), ("P2-fifo", "test_P2_fail_closed"),
         ("P2-required", "test_P2_fail_closed"), ("P2-seen", "test_P2_fail_closed"),
         ("P2-blank", "test_P2_fail_closed"),
         ("P3-crossfile", "test_P3_archive"), ("P3-nocwd", "test_P3_archive"),
         ("P4-ctime", "test_P4_retroactive"), ("P5-archive", "test_P5_mark_event"),
         ("PF9-open", "test_PF9_ferry_marks"), ("PF9-turn", "test_PF9_ferry_marks"),
         ("PF11-par", "test_PF11_private_turns"), ("PF11-edit", "test_PF11_private_turns"), ("PF11-silent", "test_PF11_private_turns"), ("PF11-archive", "test_PF11_private_turns"),
         ("PF12-gone", "test_PF12_store_and_off"), ("PF12-off", "test_PF12_store_and_off"), ("PF12-unknown", "test_PF12_store_and_off"),
         ("PF13-off", "test_PF13_warnings"), ("PF13-line", "test_PF13_warnings"), ("PF10-now", "test_PF10_reads_like_a_person"), ("PF10-bidi", "test_PF10_reads_like_a_person"),
         ("PF14-old", "test_PF14_not_on_yet"), ("OC1-cut", "test_OC1_own_curation"), ("OC1-words", "test_OC1_own_curation"), ("OC1-fork", "test_OC1_own_curation"),
         ("OC2-never", "test_OC2_one_count"), ("OC2-substring", "test_OC2_one_count"), ("OC2-walk", "test_OC2_one_count"), ("OC2-cold", "test_OC2_one_count"), ("OC2-lost", "test_OC2_one_count"), ("OC3-split", "test_OC3_pages"), ("OC3-no", "test_OC3_pages"), ("OC1-keep", "test_OC1_own_curation"),
         ("PF10-cmd", "test_PF10_reads_like_a_person"), ("PF10-said", "test_PF10_reads_like_a_person")]


def _sub(path, old, new, count=1):
    with open(path, encoding="utf-8") as f:
        s = f.read()
    if s.count(old) != count:
        raise SystemExit("control: expected %d of %r in %s, found %d" % (count, old, path, s.count(old)))
    with open(path, "w", encoding="utf-8") as f:
        f.write(s.replace(old, new))


def server_source():
    """The server.py a no-pwd test imports. Under control D2: a temp copy with the import guard removed."""
    real = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server.py")
    if os.environ.get("OBS_CONTROL") != "D2":
        return real
    tmp = tempfile.mkdtemp(prefix="obs-control-d2-")
    atexit.register(shutil.rmtree, tmp, True)
    dst = os.path.join(tmp, "server.py")
    shutil.copy2(real, dst)
    with open(dst, encoding="utf-8") as f:
        src = f.read()
    i, j = src.index("try:\n    import pwd"), src.index("    pwd = None")
    j = src.index("\n", j) + 1
    with open(dst, "w", encoding="utf-8") as f:
        f.write(src[:i] + "import pwd\n" + src[j:])
    return dst


# controls that break tabs/pins-core.js itself, for a test that imports it under node (PF3): {control: (old, new)}
PINS_CORE_BREAKS = {
    "PF3": ('out.command = joinCommands(out.commands);', 'out.command = out.commands.join(" && ");'),
    "PF3-priv": ("const pub = rows.filter(r => !r.private);", "const pub = rows.slice();"),
    "PF3-seq": ("ordArg = r => `--ord ${r[0]}", "ordArg = r => `--seq ${r[0]}"),
    "PF3-time": ("if (minimalRules) s += \" · heartbeats answered small don't count; on a quiet mind this can be hours\";",
                 "s += \" · about 36 min\";"),
}


def ui_file(rel):
    """The product file a node-side test imports: the committed one, or (under a control in PINS_CORE_BREAKS) a
    temp copy of the tabs directory with that one deliberate breakage."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    c = os.environ.get("OBS_CONTROL")
    if c not in PINS_CORE_BREAKS:
        return os.path.join(here, rel)
    tmp = tempfile.mkdtemp(prefix="obs-control-js-")
    atexit.register(shutil.rmtree, tmp, True)
    shutil.copytree(os.path.join(here, "tabs"), os.path.join(tmp, "tabs"))
    _sub(os.path.join(tmp, "tabs", "pins-core.js"), *PINS_CORE_BREAKS[c])
    return os.path.join(tmp, rel)


def pf6_server_source():
    """server.py as PF6 reads it. Under control PF6: a temp copy that ALSO runs `ferry_tag.py pin`."""
    real = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server.py")
    if os.environ.get("OBS_CONTROL") != "PF6":
        return real
    tmp = tempfile.mkdtemp(prefix="obs-control-pf6-")
    atexit.register(shutil.rmtree, tmp, True)
    dst = os.path.join(tmp, "server.py")
    shutil.copy2(real, dst)
    _sub(dst, "def tags_source(cfg):", "def _pin_for_them(path):\n    import subprocess\n    subprocess.run([sys.executable, path, \"pin\", \"--ord\", \"1\"])\n\n\ndef tags_source(cfg):")
    return dst


def _patch_fn(server, name, old, new):
    """Re-define server.<name> from its own source with one deliberate change (a control)."""
    import inspect
    import textwrap
    f = getattr(server, name)
    src = getattr(f, "_src", None) or textwrap.dedent(inspect.getsource(f))      # patched before: its patched source
    if src.count(old) != 1:
        raise SystemExit("control: %r not found once in %s" % (old, name))
    src = src.replace(old, new)
    exec(compile(src, "<control %s>" % name, "exec"), server.__dict__)
    getattr(server, name)._src = src


def _patch_method(server, cls, name, old, new):
    """Re-define a method of server.<cls> from its own source with one deliberate change (a control)."""
    import inspect
    import textwrap
    f = getattr(getattr(server, cls), name)
    src = getattr(f, "_src", None) or textwrap.dedent(inspect.getsource(f))      # patched before: its patched source
    if src.count(old) != 1:
        raise SystemExit("control: %r not found once in %s.%s" % (old, cls, name))
    ns, src = {}, src.replace(old, new)
    exec(compile(src, "<control %s.%s>" % (cls, name), "exec"), server.__dict__, ns)
    ns[name]._src = src
    setattr(getattr(server, cls), name, ns[name])


def _pages_not_turns(server):
    """Every record is a turn of its own, and a call and its result are parted: a mark covers only the lines it names."""
    server.TranscriptEvents._turn_starts = staticmethod(lambda recs: [r["seq"] for r in recs])
    _patch_method(server, "TranscriptEvents", "_place_marks", 'if r.get("mid") in mids or not tids.isdisjoint(r.get("tids") or ()):', 'if False:')


def _ui_copy(server, mutate):
    tmp = tempfile.mkdtemp(prefix="obs-control-ui-")
    atexit.register(shutil.rmtree, tmp, True)
    src = server.HERE
    for f in os.listdir(src):
        p = os.path.join(src, f)
        if os.path.isfile(p) and f.endswith((".html", ".js", ".css")):
            shutil.copy2(p, os.path.join(tmp, f))
    shutil.copytree(os.path.join(src, "tabs"), os.path.join(tmp, "tabs"))
    mutate(tmp)
    server.HERE = tmp


def _append(path, text):
    with open(path, "a", encoding="utf-8") as f:
        f.write(text)


def _inject_before_body_end(path, snippet):
    with open(path, encoding="utf-8") as f:
        s = f.read()
    i = s.rfind("</body>")
    s = (s[:i] + snippet + s[i:]) if i >= 0 else (s + snippet)
    with open(path, "w", encoding="utf-8") as f:
        f.write(s)


def _lines_as_flagged(files, tools, chain=None, line_src=None):
    """archive_lines_private broken back to each line's own per-file flag (no transcript, no cross-file, no marks)."""
    return {(f["name"], ln["line"]): bool(ln["private"]) for f in files for ln in f.get("lines", ())}


def apply(row, server):
    if not row:
        return
    if row == "O1":
        orig = server.compose_window

        def cw(core, arch):
            W = orig(core, arch)
            W["counted"] -= (W["frame"] or 0)
            return W
        server.compose_window = cw
    elif row == "O2":
        orig = server.curation_relief

        def cr(curs, readings, *a, **k):
            out = orig(curs, readings, *a, **k)
            for o in out:
                o["time_to_relief_s"] = 180.0
            return out
        server.curation_relief = cr
    elif row == "O3":
        server.request_stream = lambda r: None
    elif row == "O4":
        server.private_tool = lambda name, input_json: "diary" in (name or "").lower()
    elif row == "O5":
        orig = server.ArchiveSource._file

        def f(self, name):
            s = orig(self, name)
            for ln in s["lines"]:
                ln["private"] = False
            return s
        server.ArchiveSource._file = f
        server.archive_entry_private = lambda ln, src, gist, rules: bool(ln and ln["private"])
        server.archive_lines_private = _lines_as_flagged
    elif row == "O6":
        orig = server.build_meta

        def bm(cfg, *a, **k):
            with open(os.path.join(cfg.data_dir, "ui-was-here"), "a") as f:
                f.write("x")
            return orig(cfg, *a, **k)
        server.build_meta = bm
    elif row == "O7":
        orig = server.render_event

        def re_(tev, seq):
            code, out = orig(tev, seq)
            for p in out.get("parts") or []:
                sys.stderr.write("served: %s\n" % (p.get("text") or ""))
            return code, out
        server.render_event = re_
    elif row == "O8":
        class _Loop:
            is_loopback = True

        class _Fake:
            @staticmethod
            def ip_address(x):
                return _Loop()
        server.ipaddress = _Fake
    elif row == "O9":
        orig_w, orig_c = server.build_window, server.context_now

        def bw(tev, msrc, asrc, cfg):
            out = orig_w(tev, msrc, asrc, cfg)
            if out.get("latest_reading") is None:
                out["latest_reading"] = {"t": None, "ctx": 0, "seq": None, "model": None}
                out["pct_of_declared_window"] = 0.0
            return out

        def cn(tev):
            out = orig_c(tev)
            if out.get("state") != "ok":
                out = {"state": "ok", "t": None, "ctx": 0, "seq": None, "model": None}
            return out
        server.build_window, server.context_now = bw, cn
    elif row == "O10":
        orig = server.to_int
        server.to_int = lambda s: 0 if (s is None or s == "") else orig(s)
    elif row == "O11":
        orig = server.build_series

        def bs(m, **k):
            out = orig(m, **k)
            out["columns"]["unknown"] = []
            out["columns"]["unknown_samples"] = {}
            out["ferry_format"]["unknown_columns"] = []
            out["ferry_format"]["matches"] = not out["ferry_format"]["missing_columns"]
            out["counts"]["unknown_event_types"] = []
            out["events"] = [e for e in out["events"] if e.get("known", True)]
            for e in out["events"]:
                e.pop("extra", None)
            return out
        server.build_series = bs
        orig_m = server.build_meta

        def bm(*a, **k):
            out = orig_m(*a, **k)
            out["sources"]["metrics"]["unknown_columns"] = []
            return out
        server.build_meta = bm
    elif row == "O12":
        orig = server.read_identity

        def ri(cfg):
            out = orig(cfg)
            out["mind"], out["mind_label"] = "Zara-c207", "Zara"
            return out
        server.read_identity = ri
        orig_m = server.build_meta

        def bm(*a, **k):
            out = orig_m(*a, **k)
            out["mind"] = "Zara-c207"
            return out
        server.build_meta = bm
    elif row == "O13":
        _ui_copy(server, lambda d: _inject_before_body_end(
            os.path.join(d, "index.html"), '<div id="obs-control-wide" style="width:3000px;height:2px"></div>'))
    elif row == "O14":
        js = ("<script>for (const t of ['touchstart','touchmove','touchend','pointerdown','pointermove','wheel'])"
              " window.addEventListener(t, e => e.stopImmediatePropagation(), {capture: true});</script>")
        _ui_copy(server, lambda d: _inject_before_body_end(os.path.join(d, "index.html"), js))
    elif row == "O15":
        stub = os.environ.get("OBS_STUB_FERRY")

        def term(*_):
            if stub:
                try:
                    urllib.request.urlopen(stub + "/quit", timeout=2).read()
                except Exception:
                    pass
            os._exit(0)
        signal.signal(signal.SIGTERM, term)
    elif row == "O16":
        _ui_copy(server, lambda d: _append(os.path.join(d, "common.js"), "\n"))
    elif row == "O4-D1":
        server.private_tool = lambda name, input_json: ("diary" in (name or "").lower()
                                                        or "diary.md" in (input_json or "").lower()
                                                        or "private_pia" in (input_json or "").lower())
    elif row == "O10-hatch":
        def m(d):
            p = os.path.join(d, "tabs", "events.js")
            _sub(p, '"stroke-dasharray": est ? "3 2" : null', '"stroke-dasharray": !est ? "3 2" : null')
            _sub(p, "const fill = shrink ? color : est ? hatch : color;", "const fill = shrink ? color : !est ? hatch : color;")
        _ui_copy(server, m)
    elif row == "O12-colour":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "common.js"), "    if (!nominalWhy) continue;\n",
                                        "    if (!nominalWhy) continue;\n    return { ...out, ok: false, why: nominalWhy };\n"))
    elif row == "D2":
        pass                     # D2 breaks the server SOURCE the test imports: see server_source()
    elif row == "P1":
        server.PrivacyRules.tool_private = lambda self, name, inp, cwd=None: False
        server.PrivacyRules.text_private = lambda self, text, cwd=None: False
    elif row == "P1-prefix":
        server._under = lambda p, root: "/".join(p).startswith("/".join(root))
    elif row == "P1-symlink":
        server._forms = lambda c: () if c is None else (c,)
    elif row == "P1-relative":
        orig = server.path_comps

        def pc(p, base=None, home=None):
            if isinstance(p, str) and not p.strip().startswith(("/", "~", "$")) and not server._WIN_ABS.match(p.strip()):
                return None
            return orig(p, base, home)
        server.path_comps = pc
    elif row == "P1-withhold":
        orig = server.PrivacyRules.tool_private

        def tp(self, name, inp, cwd=None):
            m, self.mode = self.mode, "show"
            try:
                return orig(self, name, inp, cwd)
            finally:
                self.mode = m
        server.PrivacyRules.tool_private = tp
    elif row == "P1-result":
        server.PrivacyRules.text_private = lambda self, text, cwd=None: False
    elif row == "P1-implicit":
        server.implicit_cwd = lambda name, args: False
        server.TREE_TOOLS = set()
    elif row == "P1-glob":
        server.glob_could_match = lambda pc, root: False
        server.glob_expand = lambda pc, budget=2000: []
    elif row == "P1-fileurl":
        server.strip_file_url = lambda s: s
    elif row == "P1-cd":
        server.follow_cd = lambda segs, base, home: [[base] for _ in segs]
    elif row == "P1-glued":
        server._option_path = lambda t: None
    elif row == "P2-result":
        orig = server.PrivacyRules.text_private
        server.PrivacyRules.text_private = lambda self, text, cwd=None: (
            False if self.fail_closed else orig(self, text, cwd))
    elif row == "P2-echo":
        server.unknown_keys_reason = lambda unknown: "unknown key(s) in \"observatory\": %s" % ", ".join(
            repr(k)[:40] for k in unknown)
    elif row == "P2-required":
        orig = server.PrivacySource.__init__
        server.PrivacySource.__init__ = lambda self, path, required=False: orig(self, path, False)
    elif row == "P2-seen":
        orig = server.privacy_policy
        server.privacy_policy = lambda r, required, seen: orig(r, required, False)
    elif row == "P2-blank":
        orig = server.privacy_policy
        server.privacy_policy = lambda r, required, seen: r if r.fail_closed else orig(r, required, seen)
    elif row == "P2-fifo":
        def rp(path, limit):
            with open(path, "rb") as f:
                return f.read(limit)
        server.read_prefs = rp
    elif row == "P3-crossfile":
        orig = server.archive_lines_private

        def alp(files, tools, chain=None, line_src=None):
            out = {}
            for f in files:
                out.update(orig([f], tools, chain, line_src))
            return out
        server.archive_lines_private = alp
    elif row == "P3-nocwd":
        orig = server.PrivacyRules.tool_private
        server.PrivacyRules.tool_private = lambda self, name, inp, cwd=None: orig(
            self, name, inp, None if cwd is server.CWD_UNKNOWN else cwd)
    elif row == "P4-ctime":
        server.prefs_key = lambda st, home: (st.st_ino, st.st_mtime_ns, st.st_size, home)
    elif row == "P5-archive":
        server.archive_text_marks = lambda files, chain, line_src: set()
    elif row == "P2":
        orig = server.PrivacyRules.tool_private
        server.PrivacyRules.tool_private = lambda self, name, inp, cwd=None: (
            False if self.fail_closed else orig(self, name, inp, cwd))
    elif row == "P3":
        orig = server.ArchiveSource.__init__
        server.ArchiveSource.__init__ = lambda self, data_dir, privacy=None: orig(self, data_dir, None)
        server.archive_entry_private = lambda ln, src, gist, rules: bool(ln and ln["private"])
        server.archive_lines_private = _lines_as_flagged
    elif row == "P4":
        orig = server.PrivacySource.get

        def get(self):
            if getattr(self, "_first", None) is None:
                self._first = orig(self)
            return self._first
        server.PrivacySource.get = get
    elif row == "P5":
        orig = server.parse_observatory

        def po(*a, **k):
            r = orig(*a, **k)
            r.events = frozenset()
            return r
        server.parse_observatory = po
    elif row == "P6":
        server.map_ingest_allowed = lambda path, rules: (
            not rules.fail_closed and not rules.is_private_path(server.path_comps(path, None, rules.home)), "")
    elif row == "T1":
        orig = server.classify_shrinks

        def cs(*a, **k):
            out = orig(*a, **k)
            for sh in out:
                if sh["kind"] == "ferry" and sh["curation_ts"] <= sh["t_prev"]:
                    sh.update(kind="unexplained", label=server.SHRINK_LABELS["unexplained"], curation_ts=None,
                              cycle=None, target=None, landed_vs_target=None)
            return out
        server.classify_shrinks = cs
    elif row == "T2":
        server.SHRINK_LABELS["unexplained"] = "drop, not Ferry"
    elif row == "T3":
        orig = server.curation_relief

        def cr(curs, readings, *a, **k):
            out = orig(curs, readings, *a, **k)
            for o in out:
                if o["relief"] is not None and o["target"] is not None and o["relief"]["ctx"] >= o["target"]:
                    o.update(relief=None, time_to_relief_s=None, landed=None, landed_vs_target=None,
                             undershoot=None, relief_state="pending: no main-chain reading below target yet")
            return out
        server.curation_relief = cr
    elif row == "T4":
        server.MODEL_JUMP_FRACTION = 1e9
    elif row == "PF1":
        server.tags_privacy = lambda rules: ("show", "declared")
    elif row == "PF1-or":
        server.tags_row_private = lambda row, joined, rules, mode="show": (
            (row.get("private") is True and bool(joined and joined[2]["private"])) or mode == "withhold")
    elif row in PINS_CORE_BREAKS:
        pass                                  # breaks tabs/pins-core.js for a node-side import: see ui_file()
    elif row == "PF2":
        server.tags_privacy = lambda rules: ("show", "declared")
    elif row == "PF2-present":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "tabs", "kept.js"), "const present = () => Explain.isOn();", "const present = () => false;"))
    elif row == "PF5":
        _patch_fn(server, "filter_lanes", 'if s == "main":', 'if s.startswith("main"):')
    elif row == "PF5-human":
        import re as _re
        server.FLEET_SENDER_RE = _re.compile(r".+")
    elif row == "PF7":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "tabs", "pins-core.js"), 'if (st === "riding") {', 'if (st) {'))
    elif row == "PF7-sent":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "tabs", "kept.js"), '<div class="kp-sent" data-sent-to>', '<div class="kp-sent" hidden>'))
    elif row == "PF7-name":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "tabs", "kept.js"), "<b class=\"kp-title\" data-name>${esc(nm)}</b>", "<b class=\"kp-title\" data-name>${nm}</b>"))
    elif row == "PF7-hatch":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "tabs", "kept.js"), "class: `kp-est kp-blk", "class: `kp-blk"))
    elif row == "PF8":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "tabs", "filters.js"), "not yet proven against the real model$",
                                        "not yet proven against the real model (T23b open)$"))
    elif row == "PF6":
        pass                                  # breaks a copy of server.py that PF6 reads: see pf6_server_source()
    elif row == "PF4":
        server.ferry_ls_json = lambda cfg: {"state": "unsupported", "rc": 0}
    elif row == "K1":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "tabs", "kept.js"), "const sum = rows.reduce((s, r) => s + (num(r.tokens_est) || 0), 0);",
                                        "const sum = rows.reduce((s, r) => Math.max(s, num(r.tokens_est) || 0), 0);"))
    elif row == "K2":
        server.tags_row_private = lambda row, joined, rules, mode="show": False
    elif row == "K3":
        server.tags_source = lambda cfg: {"state": "ok", "via": "tags/view", "source": {}, "V": {
            "schema": server.TAGS_VIEW_SCHEMA, "state": "on", "enabled": True,
            "quota": {"pinned_est": 0, "pin_budget": 0, "priority_est": 0, "priority_budget": 0, "target": 0},
            "pins": [], "priority": [], "removed": [], "sets": [], "receipts": [], "alarms": []}}
    elif row == "K4":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "tabs", "filters.js"),
                                        "each ring still answered by the whole mind; only old copies dropped", "yeeted at the door"))
    elif row == "K5":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "tabs", "kept.js"), "if (isOff(V.state, V.enabled)) {",
                                        "if (false && isOff(V.state, V.enabled)) {"))
    elif row == "K6":
        server.PAGEKEY_LEGACY_NAMES = ()
    elif row == "PF9":
        server.TranscriptEvents._overlay = lambda self, st, d, marks, mod: None
    elif row == "PF9-open":
        orig = server.FerryMarks._read

        def rd(self):
            v = orig(self)
            return {"state": "off", "why": "treated as off"} if v.get("state") == "closed" else v
        server.FerryMarks._read = rd
    elif row == "PF10":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "tabs", "pins-core.js"),
                                        'export function ridingSummary(rows, { at = null, now = null, pos = "the mind\'s", ferryUp = true } = {}) {',
                                        'export function ridingSummary(rows, { at = null, now = null, pos = "the mind\'s", ferryUp = true } = {}) {\n'
                                        '  return `Seen riding at the last full request: ${rows.filter(r => r.kind === "pin" && r.state === "riding").length} of ${rows.filter(r => r.kind === "pin").length} pins.`;'))
    elif row == "PF9-turn":
        _pages_not_turns(server)
    elif row == "PF11":                       # both leaks of the re-test: only the leaf chain's own shapes, only the page
        _pages_not_turns(server)
        server._wire_guesses = lambda recs, body: []
        _patch_method(server, "TranscriptEvents", "_place_marks", 't = guessed[h] if h in guessed else by_place(h)', 't = None')
    elif row == "PF11-par":
        _pages_not_turns(server)
        orig_wg = server._wire_guesses
        server._wire_guesses = lambda recs, body: [x for x in orig_wg(recs, body) if len(x[2]) == 1]
        _patch_method(server, "TranscriptEvents", "_place_marks", 't = guessed[h] if h in guessed else by_place(h)', 't = None')
    elif row == "PF11-edit":
        _pages_not_turns(server)
        server._as_sent = lambda b, drop: b
        _patch_method(server, "TranscriptEvents", "_place_marks", 't = guessed[h] if h in guessed else by_place(h)', 't = None')
    elif row == "PF11-silent":
        _patch_method(server, "TranscriptEvents", "_place_marks", 't = guessed[h] if h in guessed else by_place(h)', 't = None')
    elif row == "PF11-archive":
        server.ArchiveSource.lines_of = lambda self, name, hashes, fns: ()
    elif row == "PF12":
        _patch_method(server, "FerryMarks", "_off", 'if store["state"] == "unreadable":', 'if False:')
    elif row == "PF12-gone":
        _patch_fn(server, "tag_store_private", '        if was:', '        if False:')
    elif row == "PF12-off":
        _patch_method(server, "FerryMarks", "_read", 'if declared or (st or "").startswith(("off:", "config-error")):', 'if False:')
    elif row == "PF12-unknown":
        _patch_method(server, "FerryMarks", "_read", 'if any(private_unknown(x.get("kind")) for x in standing_alarms(cfg, h)):', 'if False:')
    elif row == "PF13":
        _patch_fn(server, "standing_alarms", '[a] + [y for y in (a.get("others") if isinstance(a.get("others"), list) else ()) if isinstance(y, dict)]', '[a]')
    elif row == "PF13-off":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "tabs", "kept.js"), 'return `<div class="banner kp-alarm" role="alert" data-privacy-off>', 'return ""; return `<div data-privacy-off>'))
    elif row == "PF13-line":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "tabs", "kept.js"), "privHeadHTML(priv) + priv.map(rowHTML)", "priv.map(r => privHeadHTML([r]) + rowHTML(r))"))
    elif row == "PF10-now":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "tabs", "pins-core.js"), "export const FRESH_S = 600;", "export const FRESH_S = 1e12;"))
    elif row == "PF10-bidi":
        import re as _re
        server._BIDI_RE = _re.compile("(?!x)x")
        _ui_copy(server, lambda d: _sub(os.path.join(d, "tabs", "kept.js"), 'const nm = typeof r.name === "string" ? r.name.replace(BIDI, "") : "";',
                                        'const nm = typeof r.name === "string" ? r.name : "";'))
    elif row == "PF10-cmd":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "tabs", "kept.js"), "    const why = P.noCommandReason(r);\n", "    const why = null;\n"))
    elif row == "PF10-said":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "tabs", "kept.js"), 'const reported = kind === "pin" || !carried || carried.priority !== false;',
                                        "const reported = true;"))
    elif row == "PF14":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "common.js"), "`{Name} hasn't switched ${what} on yet.`", "`This Ferry predates tags.`"))
    elif row == "PF14-old":
        server.no_tags_feature = lambda h: False
    elif row == "PF15":
        server.compacted_day = lambda x, state, comps: "2026-11-30" if state == "not-in-this-history" else None
    elif row == "OC1":
        server.choose_active = lambda chains, pending=(): len(chains) - 1 if chains else None
        orig_as = server.OwnView._lines
        server.OwnView._lines = lambda self, f, items, ptrs, runs: {q: "own" for q in orig_as(self, f, items, ptrs, runs)}
        server.settle_lines = lambda lines, rows: lines
    elif row == "OC1-cut":
        _patch_fn(server, "archive_cut", 'if v.get("cut") is not None:', 'if False:')
        _patch_fn(server, "archive_cut", 'if any(c["verdict"] == "own" for c in v.get("chains") or ()):', 'if False:')
    elif row == "OC1-words":
        server.settle_lines = lambda lines, rows: {f: {q: "own" for q in w} for f, w in lines.items()}
    elif row == "OC1-fork":
        _patch_fn(server, "judge_chain", 'whole = bool(run) and not any(k in ("decides", "foreign") for k in kind[run[-1] + 1:])', 'whole = bool(run)')
        _patch_fn(server, "judge_chain", 'whole = whole and 2 * sum(1 for i in tail if i in found) >= len(tail)', 'pass')
    elif row == "OC2":
        orig = server._curation_rows
        server._curation_rows = lambda m: [dict(c, stream="main") for c in orig(m)]
    elif row == "OC2-never":
        _patch_fn(server, "curation_table", '"never_landed" if passed else "waiting"', '"landed"')
    elif row == "OC2-walk":
        server.OwnPages.after = lambda self, h, line: next((p for p in self.places(h) if max(p) > line), None)
    elif row == "OC2-cold":
        server.warm = lambda own: None
    elif row == "OC2-lost":
        _patch_fn(server, "curation_table", '"waiting": n(lambda c: c.get("status") == "waiting"),', '"waiting": 0,')
    elif row == "OC2-substring":
        server.stream_owner = lambda s: "own" if "main" in (s or "") else "helper" if (s or "").startswith("agent:") else None
    elif row == "OC3":
        _ui_copy(server, lambda d: (_sub(os.path.join(d, "tabs", "tide.js"), "const CUR_BUTTONS = 3;", "const CUR_BUTTONS = 1e6;"),
                                    _sub(os.path.join(d, "tabs", "tide.js"), "const CUR_CARDS = 5;", "const CUR_CARDS = 1e6;")))
    elif row == "OC3-no":
        orig_ct = server.curation_table

        def ct(*a, **k):
            T = orig_ct(*a, **k)
            for c in T["rows"]:
                c["n"] = c["cycle"] if c.get("n") else None
            return T
        server.curation_table = ct
    elif row == "OC1-keep":
        pass                                  # breaks the list the test itself hands over: see test_OC1's KeepsNothing
    elif row == "OC3-split":
        _ui_copy(server, lambda d: _sub(os.path.join(d, "common.js"), 'if (!c || c.state !== "ok") return "";', 'return "";'))
    elif row == "TA":
        orig = server._build_events_core

        def bec(tev, msrc):
            st, core = orig(tev, msrc)
            if core is None:
                return st, core
            curs, used = core["curations"], set()
            for e in core["events"]:
                if not e.get("synthetic"):
                    continue
                cyc = None
                for j, c in enumerate(curs):
                    if j not in used and e["ts"] is not None and c["t"] <= e["ts"]:
                        cyc = j
                if cyc is not None:
                    used.add(cyc)
                    e.update(type="ferry-index", kind="ferry", cycle=curs[cyc]["cycle"], curation_ts=curs[cyc]["t"])
                else:
                    e.update(type="other", kind="unexplained", cycle=None, curation_ts=None)
            return st, core
        server._build_events_core = bec
    else:
        raise SystemExit("unknown control %r" % row)
