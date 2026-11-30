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
}
# extra controls: (control id, the row module it must make FAIL)
EXTRA = [("O4-D1", "test_O04_private"), ("O10-hatch", "test_O10_blank_estimate"),
         ("O12-colour", "test_O12_names"), ("D2", "test_D2_windows")]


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

        def cr(curs, readings):
            out = orig(curs, readings)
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
    else:
        raise SystemExit("unknown control %r" % row)
