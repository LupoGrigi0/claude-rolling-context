"""Shared harness for the reachability rows R1..R4: 'Down' only when this mind's own route is dead.

run(settings) builds the synthetic fixture, writes the mind's Claude Code settings (a dict -> JSON, a str -> raw
bytes, a callable(path) -> makes whatever it likes at path, None -> no file), points --ferry-port at a CLOSED port
(connection refused) and --claude-settings at that file, then returns
    {"port", "meta", "status": ferryStatus(meta), "route_line": routeLine(meta), "srv"?}
ferryStatus is evaluated in node on the common.js the server SERVES (so a control's broken page is what is judged).
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

import fixture as F

NODE = shutil.which("node")
EVAL_JS = r"""
const el = () => ({ style: { setProperty(){} }, dataset: {}, classList: { toggle(){}, add(){} }, setAttribute(){}, appendChild(){}, prepend(){} });
globalThis.document = { documentElement: el(), getElementById: () => null, createElement: el, head: el(), querySelectorAll: () => [] };
globalThis.localStorage = { getItem: () => null, setItem(){} }; globalThis.sessionStorage = globalThis.localStorage;
globalThis.matchMedia = () => ({ matches: false, addEventListener(){} });
globalThis.getComputedStyle = () => ({ getPropertyValue: () => "" });
const fs = await import("node:fs");
const C = await import(process.argv[2]);
const meta = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
console.log(JSON.stringify({ status: C.ferryStatus(meta), route_line: C.routeLine ? C.routeLine(meta) : null }));
"""


def eval_status(srv, meta):
    if not NODE:
        raise unittest.SkipTest("COULD-NOT-RUN: no node (ferryStatus is evaluated on the served common.js)")
    code, js = srv.get("/common.js")
    if code != 200:
        raise AssertionError("/common.js -> %s" % code)
    tmp = tempfile.mkdtemp(prefix="obs-reach-")
    try:
        paths = {n: os.path.join(tmp, n) for n in ("common.mjs", "meta.json", "eval.mjs")}
        with open(paths["common.mjs"], "wb") as f:
            f.write(js)
        with open(paths["meta.json"], "w") as f:
            json.dump(meta, f)
        with open(paths["eval.mjs"], "w") as f:
            f.write(EVAL_JS)
        r = subprocess.run([NODE, paths["eval.mjs"], paths["common.mjs"], paths["meta.json"]],
                           capture_output=True, text=True, timeout=60)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if r.returncode:
        raise AssertionError("node failed: " + r.stderr[-600:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def run(settings, keep=False, ferry_port=None, scan=None):
    """scan(srv) is called with the server still up (R4 reads every endpoint)."""
    with F.Tmp() as d:
        x = F.build(d)
        sp = os.path.join(d, "claude", "settings.json")
        os.makedirs(os.path.dirname(sp))
        port = ferry_port or F.free_port()
        if callable(settings):
            settings(sp, port)
        elif isinstance(settings, dict):
            with open(sp, "w") as f:
                json.dump(settings, f)
        elif isinstance(settings, str):
            with open(sp, "w") as f:
                f.write(settings)
        s = F.Server(x["data"], x["transcript"], args=["--ferry-port", str(port), "--claude-settings", sp,
                                                       "--mind", "Test-0001"])
        try:
            meta = s.json("/api/v1/meta")[1]
            out = {"port": port, "meta": meta, "scan": scan(s) if scan else None}
            out.update(eval_status(s, meta))
            return out
        finally:
            s.stop()


def light(r):
    """One printable measurement line."""
    st, h = r["status"], r["meta"]["sources"]["health"]
    return "health %s (%s) route %s -> level %s, title %r: %s" % (
        h.get("state"), h.get("error"), json.dumps(h.get("route")), st["level"], st.get("title"), st["sentence"])
