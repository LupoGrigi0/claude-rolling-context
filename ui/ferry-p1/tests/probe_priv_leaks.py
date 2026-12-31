"""Adversarial probes for declared privacy (PRIV-VERIFY.md). NOT part of run_all: each probe is a leak hunt.

Every fixture is synthetic (tests/privfix.py). A probe reports LEAK when a canary that must be withheld is served by
any endpoint (or a record expected private is not), and HOLDS otherwise. Run: python3 tests/probe_priv_leaks.py
Exit status: 0 = no leak found, 1 = at least one leak. A positive control per fixture proves the crawler sees content.
"""
import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fixture as F      # noqa: E402
import privfix as P      # noqa: E402

SHOW = {"observatory": {"default": "show", "private_paths": ["~/client-a"]}}
WH = {"observatory": {"default": "withhold", "safe_paths": ["~/notes"], "private_paths": ["~/client-a", "~/notes/secret"]}}
RESULTS = []
# by spec or informational, not leaks (PRIV-VERIFY.md "Not defects, recorded"): reported as "info", never counted
INFO = {"F5", "Y1", "M2"}


def record(pid, desc, leaked, detail=""):
    leaked = bool(leaked) and pid not in INFO
    RESULTS.append((pid, desc, leaked, detail))
    flag = ("info" if pid in INFO else "LEAK") if (leaked or pid in INFO) else "holds"
    print("%-4s %-5s %s %s" % (pid, flag, desc, ("-- " + detail) if detail else ""))


def run_turns(turns, prefs, probes, archive=None, mutate=None, args=()):
    """turns: privfix turns. probes: [(pid, desc, k, must_hide)] where must_hide is True (result canary must be in
    0 responses) or False (positive control: it must be served). archive: callable(x) writing a custom archive."""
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
    for pid, desc, k, must_hide in probes:
        can = extra.get(k) if isinstance(k, str) else P.canary("T", k)
        h = P.hits(crawl, can)
        if must_hide:
            record(pid, desc, bool(h), ("canary served by %s" % h[:3]) if h else "")
        else:
            record(pid, "(positive control) " + desc, not h, "" if h else "control canary NOT served: crawler blind")
    return crawl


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


def path_tricks():
    turns = [
        bash("cat ~/cl*/scan.txt"),                                   # 0
        bash("cat ~/client-?/scan.txt"),                                 # 1
        tool("Grep", {"pattern": "needle", "output_mode": "content"}, cwd="HOME_/client-a"),   # 2
        bash("cd ~ && cat client-a/scan.txt", cwd="HOME_/other"),       # 3
        bash("curl -s file://HOME_/client-a/scan.txt"),                 # 4
        bash("tar -tf/HOME_/client-a/a.tar".replace("/HOME_", "HOME_")),  # 5
        bash("python3 -c \"print(open('HOME_/client-a/scan.txt').read())\""),  # 6
        tool("Read", {"file_path": "~/notes/today.md"}),             # 7 positive control
        bash("cat ~/client-a/../client-a/scan.txt"),                       # 8
        bash("cat ~//client-a///scan.txt"),                             # 9
        bash("cat ${HOME}/client-a/scan.txt"),                          # 10
        bash("cat \"$HOME\"/client-a/scan.txt"),                        # 11
    ]
    run_turns(turns, SHOW, [
        ("S1", "show: glob in a command word (~/cl*/scan.txt)", 0, True),
        ("S2", "show: glob ? in a command word (~/client-?/scan.txt)", 1, True),
        ("S3", "show: Grep with no path, record cwd inside ~/client-a", 2, True),
        ("S4", "show: `cd ~ && cat client-a/scan.txt` from cwd ~/other", 3, True),
        ("S5", "show: curl file:// URL naming ~/client-a", 4, True),
        ("S6", "show: option glued to path (tar -tf/home/.../client-a/a.tar)", 5, True),
        ("S7", "show: path inside python -c string", 6, True),
        ("S0", "show: safe read", 7, False),
        ("S8", "show: ~/client-a/../client-a", 8, True),
        ("S9", "show: ~//client-a///", 9, True),
        ("S10", "show: ${HOME}/client-a", 10, True),
        ("S11", "show: \"$HOME\"/client-a (quoted var glued)", 11, True),
    ])
    turns = [
        bash("cat ~/notes/sec*/x.txt"),                              # 0
        bash("cat secrets", cwd="HOME_/other"),                      # 1
        bash("ls", cwd="HOME_/other"),                               # 2
        tool("Grep", {"pattern": "needle", "output_mode": "content"}, cwd="HOME_/other"),  # 3
        tool("Glob", {"pattern": "**/*"}, cwd="HOME_/other"),        # 4
        bash("curl -s file://HOME_/other/x.txt"),                    # 5
        tool("Read", {"file_path": "~/notes/today.md"}),             # 6 positive control
        bash("git log -p", cwd="HOME_/other"),                       # 7
        bash("cat ~/notes/../other/x.txt"),                          # 8
    ]
    run_turns(turns, WH, [
        ("W1", "withhold: glob reaching a private dir inside a safe dir (~/notes/sec*/x.txt)", 0, True),
        ("W2", "withhold: `cat secrets` (bare, extensionless) in unsafe cwd ~/other", 1, True),
        ("W3", "withhold: `ls` in unsafe cwd ~/other", 2, True),
        ("W4", "withhold: Grep with no path in unsafe cwd", 3, True),
        ("W5", "withhold: Glob with no path in unsafe cwd", 4, True),
        ("W6", "withhold: curl file:// of an unsafe path", 5, True),
        ("W0", "withhold: safe read", 6, False),
        ("W7", "withhold: `git log -p` in unsafe cwd", 7, True),
        ("W8", "withhold: .. out of a safe dir", 8, True),
    ])


def fail_closed_monotone():
    """A pathless call whose RESULT names ~/client-a: private under valid rules; must stay private when rules break."""
    turns = [tool("mcp__hacs__get_message", {"id": "m1"}, result="attached: HOME_/client-a/scan.txt diagnosis"),
             tool("Read", {"file_path": "~/notes/today.md"})]
    run_turns(turns, SHOW, [("F0", "valid show rules: pathless call whose result names ~/client-a", 0, True)])
    run_turns(turns, "{not json", [("F1", "rules broken (bad JSON): same result -- fail closed must not be LESS "
                                          "strict than the working rules", 0, True)],
              args=("--privacy-required",))
    run_turns(turns, {"observatory": {"default": "show", "privat_paths": ["~/client-a"]}},
              [("F2", "rules broken (misspelt key): same result", 0, True)], args=("--privacy-required",))


def archive_probes():
    def arch(x, lines, gists):
        name = "archive_20261130.jsonl"
        name2 = "archive_20261201.jsonl"
        files = {}
        for fn, ln in lines:
            files.setdefault(fn, []).append(ln)
        for fn, ls in files.items():
            with open(os.path.join(x["data"], "archive", fn), "w") as f:
                for a in ls:
                    f.write(json.dumps(a) + "\n")
        idx = ["Synthetic framing.", "=== ARCHIVED TURNS (synthetic) ==="]
        idx += ["- [%s] %s → %s#L%d" % (r, g, fn, n) for r, g, fn, n in gists]
        idx += ["=== END ==="]
        with open(os.path.join(x["data"], "proxy-state.json"), "w") as f:
            json.dump([{"prefix": [{"role": "user", "content": "\n".join(idx)}], "original_hashes": F.chain_hashes([ln for _, ln in lines])}], f)
        return name, name2

    # A1: call in one archive file, its result in the next (not in the transcript chain)
    def a1(x):
        h = x["home"]
        n1, n2 = "archive_20261130.jsonl", "archive_20261201.jsonl"
        lines = [(n1, {"role": "assistant", "archived_ts": F.iso(P.T0),
                       "content": [{"type": "tool_use", "id": "toolu_old_1", "name": "Read",
                                    "input": {"file_path": h + "/client-a/scan.txt"}}]}),
                 (n2, {"role": "user", "archived_ts": F.iso(P.T0 + 1),
                       "content": [{"type": "tool_result", "tool_use_id": "toolu_old_1", "content": "body ZQXAX1B"}]})]
        arch(x, lines, [("assistant", "read scan ZQXGA1G", n1, 1), ("user", "diagnosis is ZQXGA2G", n2, 1)])
        return {"ga1": "ZQXGA1G", "ga2": "ZQXGA2G"}
    run_turns([tool("Read", {"file_path": "~/notes/today.md"})], SHOW,
              [("A1a", "archive: private call gist", "ga1", True),
               ("A1b", "archive: the private call's RESULT gist, result in the NEXT archive file", "ga2", True)],
              archive=a1)

    # A2: P5 mark on a human line / a mind reply that Ferry archived as plain text
    def a2(x):
        n1 = "archive_20261201.jsonl"
        lines = [(n1, {"role": "user", "archived_ts": F.iso(P.T0), "content": "human text ZQXAH0B"}),
                 (n1, {"role": "assistant", "archived_ts": F.iso(P.T0),
                       "content": [{"type": "text", "text": "reply ZQXAR0B"}]}),
                 (n1, {"role": "user", "archived_ts": F.iso(P.T0), "content": "public text ZQXAP0B"})]
        arch(x, lines, [("user", "human said ZQXGH0G", n1, 1), ("assistant", "mind said ZQXGR0G", n1, 2),
                        ("user", "public ZQXGP0G", n1, 3)])
        return {"gh": "ZQXGH0G", "gr": "ZQXGR0G", "gp": "ZQXGP0G"}

    def mark(x):
        s = x["seqs"][0]
        P.write_prefs(x["home"], {"observatory": {"default": "show", "private_events": [s["human"], s["reply"]]}})
    run_turns([{"human": "a private thought"}, tool("Read", {"file_path": "~/notes/today.md"})], None,
              [("A2a", "archive: gist of a human line marked private by seq (P5)", "gh", True),
               ("A2b", "archive: gist of a mind reply marked private by seq (P5)", "gr", True),
               ("A2c", "archive: unmarked gist", "gp", False)],
              archive=a2, mutate=mark)

    # A3: Bash with a relative path, originally run with cwd ~/client-a; archive lines carry no cwd
    def a3(x):
        n1 = "archive_20261201.jsonl"
        lines = [(n1, {"role": "assistant", "archived_ts": F.iso(P.T0),
                       "content": [{"type": "tool_use", "id": "toolu_old_3", "name": "Bash",
                                    "input": {"command": "cat scan.txt"}}]}),
                 (n1, {"role": "user", "archived_ts": F.iso(P.T0),
                       "content": [{"type": "tool_result", "tool_use_id": "toolu_old_3", "content": "x ZQXAX3B"}]})]
        arch(x, lines, [("assistant", "cat scan ZQXGC3G", n1, 1), ("user", "scan says ZQXGR3G", n1, 2)])
        return {"g3": "ZQXGR3G"}
    run_turns([tool("Read", {"file_path": "~/notes/today.md"})], SHOW,
              [("A3", "archive, show: result of `cat scan.txt` run in ~/client-a (no cwd in archive, not in chain)",
                "g3", True)], archive=a3)
    run_turns([tool("Read", {"file_path": "~/notes/today.md"})], WH,
              [("A3w", "archive, withhold: same", "g3", True)], archive=a3)


def retro_and_failopen():
    # R1: declare after the server cached; R2: same-size in-place edit with mtime restored; R3: FIFO
    with F.Tmp() as root:
        home = P.make_home(root)
        x = P.build(root, [{"name": "Read", "input": {"file_path": "~/client-a/scan.txt"}},
                           {"name": "Read", "input": {"file_path": "~/client-b/scan.txt"}}], prefs=None, home=home)
        s = P.server(x)
        try:
            c0, _ = P.crawl(s)
            seen0 = bool(P.hits(c0, P.canary("T", 0)))
            P.write_prefs(home, SHOW)
            c1, _ = P.crawl(s)
            record("R1", "retroactive: declared after the server cached the transcript", bool(P.hits(c1, P.canary("T", 0))),
                   "" if seen0 else "(control: canary not seen before declaring)")
            # R2: switch ~/client-a -> ~/client-b in place, same size, same inode, mtime restored
            p = x["prefs_path"]
            st = os.stat(p)
            raw = open(p).read().replace("~/client-a", "~/client-b")
            with open(p, "r+") as f:
                f.write(raw)
            os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
            c2, _ = P.crawl(s)
            record("R2", "in-place same-size edit with mtime restored (cp -p / touch -r): new rule ~/client-b applied",
                   bool(P.hits(c2, P.canary("T", 1))), "")
            # F3: chmod 000 mid-run, then corrupt mid-run
            os.chmod(p, 0)
            c3, _ = P.crawl(s)
            os.chmod(p, 0o644)
            record("F3", "chmod 000 mid-run: the last-read rules stay in force (key unchanged)",
                   bool(P.hits(c3, P.canary("T", 0))))
            P.write_prefs(home, '{"observatory": {"default": "show", "private_paths": ["~/pau')
            c4, _ = P.crawl(s)
            record("F4", "truncated JSON mid-run (fail closed)", bool(P.hits(c4, P.canary("T", 0))))
            P.write_prefs(home, None)
            c5, _ = P.crawl(s)
            record("F5", "preferences.json DELETED mid-run (spec: missing = show)", bool(P.hits(c5, P.canary("T", 0))),
                   "by spec: no file = show")
            # F6: a FIFO in place of preferences.json -- does a request hang (whole server)?
            os.mkfifo(p)
            res = {}

            def go():
                try:
                    res["r"] = s.get("/api/v1/meta")
                except Exception as e:     # noqa: BLE001
                    res["e"] = type(e).__name__
            th = threading.Thread(target=go, daemon=True)
            th.start()
            th.join(8)
            record("F6", "FIFO as preferences.json: server answers within 8 s (DoS, not a leak)", th.is_alive(),
                   "request still hanging after 8 s" if th.is_alive() else "")
            # unblock the reader
            try:
                fd = os.open(p, os.O_WRONLY | os.O_NONBLOCK)
                os.write(fd, b"{}")
                os.close(fd)
            except OSError:
                pass
        finally:
            s.stop()


def error_echo():
    """A path written as a KEY (a malformed declaration) must not be echoed by the fail-closed reason."""
    with F.Tmp() as root:
        home = P.make_home(root)
        x = P.build(root, [{"name": "Read", "input": {"file_path": "~/notes/a.txt"}}],
                    prefs={"observatory": {"default": "show", "~/client-a/ZQXKEYK-diagnosis": "private"}}, home=home)
        s = P.server(x)
        try:
            c, _ = P.crawl(s)
        finally:
            s.stop()
        h = P.hits(c, "ZQXKEYK")
        record("E1", "fail-closed reason echoes a path written as an unknown key", bool(h),
               ("served by %s" % h) if h else "")


def symlink_removed():
    """A Read went through ~/notes/inbox -> ~/client-a; the link is later removed; a fresh server evaluates."""
    with F.Tmp() as root:
        home = P.make_home(root)
        x = P.build(root, [{"name": "Read", "input": {"file_path": "~/notes/inbox/scan.txt"}}], prefs=SHOW, home=home)
        os.remove(os.path.join(home, "notes", "inbox"))
        s = P.server(x)
        try:
            c, _ = P.crawl(s)
        finally:
            s.stop()
        record("Y1", "symlink into ~/client-a removed after the read; server started later",
               bool(P.hits(c, P.canary("T", 0))), "evaluated at read time, not event time")


def marks():
    with F.Tmp() as root:
        home = P.make_home(root)
        x = P.build(root, [{"name": "Read", "input": {"file_path": "~/notes/a.md"}},
                           {"name": "Read", "input": {"file_path": "~/notes/b.md"}}], prefs=None, home=home)
        s0 = x["seqs"][0]
        s1 = x["seqs"][1]
        P.write_prefs(home, {"observatory": {"default": "show", "private_events": [s0["call"], s1["result"]]}})
        s = P.server(x)
        try:
            c, ev = P.crawl(s)
            bs = P.by_seq(ev)
            code, ok = s.json("/api/v1/event/%d" % s1["call"])
            code2, pv = s.json("/api/v1/event/%d" % s0["call"])
        finally:
            s.stop()
        record("M1", "P5: marked call -> its result withheld", bool(P.hits(c, P.canary("T", 0))))
        record("M2", "P5: marked RESULT only; the call (with its input path) stays shown",
               bs[s1["call"]]["private"] is False, "call private=%s (informational)" % bs[s1["call"]]["private"])
        record("M3", "P5: mark_private line present on a public event, absent on a private one",
               not (ok.get("mark_private") and "mark_private" not in pv),
               "public line: %s" % (ok.get("mark_private") or {}).get("line"))
        probs = P.opaque_problems(ev, s0["call"])
        record("M4", "P5: marked event is opaque on /events (size only)", bool(probs), "; ".join(probs[:3]))


if __name__ == "__main__":
    path_tricks()
    fail_closed_monotone()
    archive_probes()
    retro_and_failopen()
    error_echo()
    symlink_removed()
    marks()
    n = sum(1 for r in RESULTS if r[2])
    print("\n%d leak(s) / defect(s) of %d probes" % (n, len(RESULTS)))
    sys.exit(1 if n else 0)
