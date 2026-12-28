"""SYNTHETIC fixtures for the leak shapes found by the independent verification (PRIV-VERIFY.md, items 1-11).

Used by the P1-P5 row tests' fix-round checks. Each check names a canary that must be in 0 responses (or, for a
positive control, that must be served). Nothing here is real content; "client-a" is a folder name, nothing more.
"""
import json
import os

import fixture as F
import privfix as P

SHOW = {"observatory": {"default": "show", "private_paths": ["~/client-a"]}}
WH = {"observatory": {"default": "withhold", "safe_paths": ["~/notes"], "private_paths": ["~/client-a", "~/notes/secret"]}}


def bash(cmd, cwd=None, result=None):
    def f(home):
        t = {"name": "Bash", "input": {"command": cmd.replace("HOME_", home)}}
        if cwd:
            t["cwd"] = cwd.replace("HOME_", home)
        if result:
            t["result"] = result.replace("HOME_", home)
        return t
    return f


def tool(name, inp, cwd=None, result=None):
    def f(home):
        t = {"name": name, "input": json.loads(json.dumps(inp).replace("HOME_", home))}
        if cwd:
            t["cwd"] = cwd.replace("HOME_", home)
        if result:
            t["result"] = result.replace("HOME_", home)
        return t
    return f


def run(turns, prefs, archive=None, mutate=None, args=()):
    """Build, serve, crawl. Returns (crawl, events, x, extra canaries from archive())."""
    with F.Tmp() as root:
        home = P.make_home(root)
        os.makedirs(os.path.join(home, "notes", "secret"), exist_ok=True)
        tt = [t(home) if callable(t) else t for t in turns]
        x = P.build(root, tt, prefs=prefs, home=home)
        extra = archive(x) if archive else {}
        if mutate:
            mutate(x)
        s = P.server(x, args=args)
        try:
            crawl, ev = P.crawl(s)
        finally:
            s.stop()
    return crawl, ev, x, extra


def judge(crawl, checks, extra=None):
    """checks: [(label, canary or turn index, must_hide)]. Returns (problems, n_hidden_ok, n_shown_ok)."""
    bad, nh, ns = [], 0, 0
    for label, k, must_hide in checks:
        can = (extra or {}).get(k) if isinstance(k, str) else P.canary("T", k)
        h = P.hits(crawl, can)
        if must_hide and h:
            bad.append("%s: served by %s" % (label, h[:2]))
        elif must_hide:
            nh += 1
        elif not h:
            bad.append("%s: positive control NOT served (withholding everything is not privacy)" % label)
        else:
            ns += 1
    return bad, nh, ns


def write_archive(x, lines, gists):
    """lines: [(file, archive line dict)]; gists: [(role, gist, file, line)] -> Ferry's index in proxy-state.json."""
    files = {}
    for fn, ln in lines:
        files.setdefault(fn, []).append(ln)
    for fn, ls in files.items():
        with open(os.path.join(x["data"], "archive", fn), "w") as f:
            for a in ls:
                f.write(json.dumps(a) + "\n")
        F.write_ledger(os.path.join(x["data"], "archive", fn), [(1, len(ls))])
    idx = ["Synthetic framing.", "=== ARCHIVED TURNS (synthetic) ==="]
    idx += ["- [%s] %s → %s#L%d" % (r, g, fn, n) for r, g, fn, n in gists]
    idx += ["=== END ==="]
    with open(os.path.join(x["data"], "proxy-state.json"), "w") as f:
        json.dump([{"prefix": [{"role": "user", "content": "\n".join(idx)}], "original_hashes": F.chain_hashes([ln for _, ln in lines])}], f)


def use(tid, name, inp):
    return {"role": "assistant", "archived_ts": F.iso(P.T0),
            "content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}


def res(tid, body):
    return {"role": "user", "archived_ts": F.iso(P.T0 + 1),
            "content": [{"type": "tool_result", "tool_use_id": tid, "content": body}]}
