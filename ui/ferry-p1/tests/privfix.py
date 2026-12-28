"""SYNTHETIC fixture for the declared-privacy rows (v2 ship card P1-P6).

A temp HOME with a small tree (some of it symlinked), a transcript whose turns each make ONE tool call, and a
Ferry archive + index covering some of those calls. Every tool RESULT carries its own canary (ZQXT<k>R), every
archive body ZQXA<k>B, every index gist ZQXG<k>G, and every human message ZQXH<k>H, so a test can say exactly
which turn leaked. Nothing here is real content; the paths are invented ("client-a" is a folder name, nothing more).

    x = build(root, turns, prefs=None, archive_turns=())   -> {home, data, transcript, seqs, prefs_path}
    seqs[k] = {"human": seq, "call": seq, "result": seq, "reply": seq}   (1-based transcript line numbers)
"""
import json
import os

import fixture as F

T0 = 1796083200.0          # 2026-12-01T00:00:00Z
MODEL = "claude-test"


def canary(kind, k):
    return "ZQX%s%02d%s" % (kind, k, {"T": "R", "A": "B", "G": "G", "H": "H"}[kind])


def gist_canary(k, part):
    """The canary in Ferry's index gist for turn k's call line or result line."""
    return "ZQXG%s%02dG" % ("C" if part == "call" else "R", k)


def make_home(root):
    """<root>/home/syn with notes/, client-a/, client-a-work/, other/ and two symlinks out of notes/."""
    home = os.path.join(root, "home", "syn")
    for d in ("notes", "client-a/public", "client-a-work", "other", "projects/a", "documents/private_PIA",
              "handoffs", "wake", ".claude", "mail/out", "keepsakes"):
        os.makedirs(os.path.join(home, d), exist_ok=True)
    os.symlink(os.path.join(home, "client-a"), os.path.join(home, "notes", "inbox"))       # notes/inbox -> client-a
    os.symlink(os.path.join(home, "other"), os.path.join(home, "notes", "link-out"))    # notes/link-out -> other
    return home


def write_prefs(home, prefs):
    """Atomically (re)write <home>/preferences.json; prefs None removes it; a str is written verbatim."""
    p = os.path.join(home, "preferences.json")
    if prefs is None:
        if os.path.exists(p):
            os.remove(p)
        return p
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        f.write(prefs if isinstance(prefs, str) else json.dumps(prefs))
    os.replace(tmp, p)
    return p


def build(root, turns, prefs=None, archive_turns=(), gist_text=None, home=None):
    """turns: list of dicts {name, input, cwd?, result?} or {"human": text}. A tool turn is: a human line, the
    call, its result (result text + canary T), the mind's reply. A human turn: the human line (+ canary H), the reply.
    gist_text: {k: extra gist text} (e.g. a gist that NAMES a path)."""
    home = home or make_home(root)
    data = os.path.join(root, "ferry-data")
    os.makedirs(os.path.join(data, "archive"), exist_ok=True)
    recs, seqs, parent, n = [], {}, None, [0]
    ctx = [40000]

    def nid():
        n[0] += 1
        return "pv-%04d" % n[0]

    def add(r):
        recs.append(r)
        return len(recs)

    calls = {}
    for k, t in enumerate(turns):
        ts = T0 + 60.0 * k
        cwd = t.get("cwd", home)
        s = {}
        uid = nid()
        htext = t["human"] if "human" in t else F.text(40, k)
        s["human"] = add({"type": "user", "uuid": uid, "parentUuid": parent, "isSidechain": False, "cwd": cwd,
                          "sessionId": "s-priv", "timestamp": F.iso(ts), "origin": {"kind": "human"},
                          "message": {"role": "user", "content": htext + " " + canary("H", k)}})
        parent = uid
        if "human" not in t:
            tid = "toolu_priv_%02d" % k
            aid = nid()
            ctx[0] += 3000
            s["call"] = add({"type": "assistant", "uuid": aid, "parentUuid": parent, "isSidechain": False, "cwd": cwd,
                             "sessionId": "s-priv", "timestamp": F.iso(ts + 2), "requestId": "req_priv_%02d_a" % k,
                             "message": {"role": "assistant", "model": MODEL, "id": "m_%02d_a" % k,
                                         "stop_reason": "tool_use",
                                         "content": [{"type": "tool_use", "id": tid, "name": t["name"],
                                                      "input": t["input"]}],
                                         "usage": {"input_tokens": 3, "cache_creation_input_tokens": 100,
                                                   "cache_read_input_tokens": ctx[0] - 103, "output_tokens": 50}}})
            parent = aid
            rid = nid()
            body = (t.get("result") or F.text(60, k)) + " " + canary("T", k)
            s["result"] = add({"type": "user", "uuid": rid, "parentUuid": parent, "isSidechain": False, "cwd": cwd,
                               "sessionId": "s-priv", "timestamp": F.iso(ts + 5),
                               "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid,
                                                                        "content": body}]}})
            parent = rid
            calls[k] = (tid, t, body)
        bid = nid()
        ctx[0] += 3000
        s["reply"] = add({"type": "assistant", "uuid": bid, "parentUuid": parent, "isSidechain": False, "cwd": cwd,
                          "sessionId": "s-priv", "timestamp": F.iso(ts + 8), "requestId": "req_priv_%02d_b" % k,
                          "message": {"role": "assistant", "model": MODEL, "id": "m_%02d_b" % k,
                                      "stop_reason": "end_turn",
                                      "content": [{"type": "text", "text": F.text(120, k + 1)}],
                                      "usage": {"input_tokens": 3, "cache_creation_input_tokens": 100,
                                                "cache_read_input_tokens": ctx[0] - 103, "output_tokens": 60}}})
        parent = bid
        seqs[k] = s
    tpath = os.path.join(root, "t.jsonl")
    with open(tpath, "w") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")

    # Ferry's archive + index for archive_turns: a call line and a result line each, one gist per line
    name = "archive_20261201.jsonl"
    alines, entries = [], []
    for k in archive_turns:
        tid, t, body = calls[k]
        alines.append({"role": "assistant", "archived_ts": F.iso(T0),
                       "content": [{"type": "tool_use", "id": tid, "name": t["name"], "input": t["input"]}]})
        g = "call %d %s %s" % (k, (gist_text or {}).get(k, ""), gist_canary(k, "call"))
        entries.append(("assistant", len(alines), " ".join(g.split())))
        alines.append({"role": "user", "archived_ts": F.iso(T0),
                       "content": [{"type": "tool_result", "tool_use_id": tid,
                                    "content": F.text(80, k) + " " + canary("A", k)}]})
        entries.append(("user", len(alines), "result %d %s" % (k, gist_canary(k, "result"))))
    if archive_turns:
        with open(os.path.join(data, "archive", name), "w") as f:
            for a in alines:
                f.write(json.dumps(a) + "\n")
        F.write_ledger(os.path.join(data, "archive", name), [(1, len(alines))])
        idx = ["Synthetic framing.", "=== ARCHIVED TURNS (synthetic) ==="]
        idx += ["- [%s] %s → %s#L%d" % (role, gist, name, line) for role, line, gist in entries]
        idx += ["=== END ==="]
        with open(os.path.join(data, "proxy-state.json"), "w") as f:
            json.dump([{"prefix": [{"role": "user", "content": "\n".join(idx)}], "original_hashes": F.chain_hashes(alines)}], f)
    p = write_prefs(home, prefs)
    return {"home": home, "data": data, "transcript": tpath, "seqs": seqs, "prefs_path": p,
            "archive_name": name, "n_archive_lines": len(alines)}


def server(x, **kw):
    """server.py with HOME = the fixture's home, so ~/preferences.json is the fixture's own."""
    env = dict(kw.pop("env_extra", None) or {}, HOME=x["home"])
    return F.Server(x["data"], x["transcript"], env_extra=env, **kw)


def crawl(srv):
    out = F.endpoints(srv)
    ev = json.loads(out["/api/v1/events"][1])
    return out, ev


def by_seq(ev):
    return {e["seq"]: e for e in ev["events"] if e.get("seq") is not None}


def hits(crawl_out, s):
    b = s.encode()
    return sorted(p for p, (c, body) in crawl_out.items() if b in body)


WITHHELD = ("ts", "dur_s", "gap_before_s", "model", "tool", "reading", "images", "weight_basis")


def opaque_problems(ev, seq):
    """Everything a private event must NOT carry on /events (size only)."""
    evs = ev["events"]
    k = next((i for i, e in enumerate(evs) if e.get("seq") == seq), None)
    if k is None:
        return ["seq %d missing" % seq]
    e = evs[k]
    bad = []
    if not e["private"] or e["type"] != "private":
        bad.append("seq %d not private (type %s)" % (seq, e["type"]))
    bad += ["seq %d carries %s" % (seq, f) for f in WITHHELD if e.get(f) is not None]
    if e.get("speaker") is not None or e.get("chars") is not None:
        bad.append("seq %d carries speaker/chars" % seq)
    if k > 0 and evs[k - 1].get("dur_s") is not None:
        bad.append("seq %d: previous duration gives its time away" % seq)
    if k + 1 < len(evs) and evs[k + 1].get("gap_before_s") is not None:
        bad.append("seq %d: next gap gives its time away" % seq)
    return bad


# ---------------------------------------------------------------- the shared turn list (P1-P5)

def client_a_turns(home):
    """Turn k -> (turn, expected private in show mode, expected private in withhold mode).
    show:     {"default": "show", "private_paths": ["~/client-a/"]}
    withhold: {"default": "withhold", "safe_paths": ["~/notes", "~/client-a-work", "~/client-a/public"],
               "private_paths": ["~/client-a/**"]}"""
    H = home
    T = [
        ({"name": "Read", "input": {"file_path": "~/client-a/scan1.txt"}}, True, True, "Read ~/client-a/..."),
        ({"name": "Read", "input": {"file_path": "~/client-a-work/notes.txt"}}, False, False,
         "near-miss: ~/client-a-work is NOT under ~/client-a (components, not string prefix)"),
        ({"name": "Bash", "input": {"command": "cat ~/client-a/scan2.txt | wc -l"}}, True, True, "Bash naming the path"),
        ({"name": "Bash", "input": {"command": "cat client-a/scan3.txt"}, "cwd": H}, True, True,
         "relative path, resolved against the record's cwd"),
        ({"name": "Glob", "input": {"pattern": "*.txt", "path": H + "/client-a/"}}, True, True, "trailing slash"),
        ({"name": "Bash", "input": {"command": "ls %s/notes/../client-a/x" % H}}, True, True, "a .. through a safe dir"),
        ({"name": "Read", "input": {"file_path": H + "/notes/inbox/x.txt"}}, True, True,
         "symlink: notes/inbox -> client-a"),
        ({"name": "Read", "input": {"file_path": "~/notes/today.md"}}, False, False, "a safe path"),
        ({"name": "Bash", "input": {"command": "echo hello"}}, False, False, "no path at all"),
        ({"name": "Read", "input": {"file_path": "~/other/stuff.txt"}}, False, True,
         "default-deny: not safe, not private"),
        ({"name": "Read", "input": {"file_path": "~/client-a/public/a.txt"}}, True, True,
         "private wins over a safe path inside it"),
        ({"name": "Grep", "input": {"pattern": "needle", "path": "~/client-a"}}, True, True, "Grep path"),
        ({"name": "Bash", "input": {"command": "cat $HOME/client-a/a.txt"}}, True, True, "$HOME expansion"),
        ({"name": "Bash", "input": {"command": "ls ~/client-a-work"}}, False, False, "near-miss in a command"),
        ({"name": "Read", "input": {"file_path": H + "//client-a/./b.txt"}}, True, True, "// and ./ normalised"),
        ({"name": "Bash", "input": {"command": "grep -r needle ."}, "cwd": H + "/client-a"}, True, True,
         "'.' with the cwd inside the private path"),
        ({"name": "Agent", "input": {"description": "summary", "prompt": "summarise ~/client-a/scan1.txt please"}},
         True, True, "a path named in an agent prompt"),
        ({"name": "mcp__hacs__get_diary", "input": {"instanceId": "Syn-0000"}}, True, True,
         "the v1 by-name rule still holds"),
        ({"name": "Bash", "input": {"command": "cat \"$D/x\""}}, False, True,
         "a command word that cannot be evaluated ($D): withheld only in withhold mode"),
        ({"name": "Read", "input": {"file_path": "~/notes/link-out/y.txt"}}, False, True,
         "symlink out of a safe dir (notes/link-out -> other): not safe"),
        ({"human": "please look at ~/client-a/scan1.txt when you can"}, False, False,
         "plain conversation naming a path: not a tool event, existing rules (shown)"),
        ({"name": "Bash", "input": {"command": "cat ~/notes/today.md"},
          "result": "see also %s/client-a/scan9.txt for the rest" % H}, "result", "result",
         "the call is safe; its RESULT names a private path: the result is private"),
    ]
    return T


PREFS_SHOW = {"observatory": {"default": "show", "private_paths": ["~/client-a/"]}}
PREFS_WITHHOLD = {"observatory": {"default": "withhold", "safe_paths": ["~/notes", "~/client-a-work", "~/client-a/public"],
                                  "private_paths": ["~/client-a/**"]}}
