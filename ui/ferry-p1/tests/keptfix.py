"""SYNTHETIC world for the Kept tab's rows K1..K6: the v1 fixture's transcript, a stand-in Ferry serving
/tags/view and /health (tests/_stub_tags_ferry.py), and the Observatory pointed at both.

Page keys in the fixture view are computed HERE, independently of server.py's join: one key per main-chain
user/assistant record in file order, with the page-key module the server is told to load. The server builds
its own list from its own chain; the two agreeing is the check (K6).

    CANARY_KEPTGIST  Ferry's gist on a pin Ferry itself marks private: never served, never drawn
    CANARY_OBSGIST   Ferry's gist on a pin Ferry calls public, whose transcript line is private by the mind's
                     rules (a diary call): the Observatory re-nulls it (belt and braces)
"""
import importlib.util
import json
import os
import subprocess
import sys

import fixture as F

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(F.UI))          # this checkout: a Ferry clone with proxy/pagekey.py
STUB = os.path.join(HERE, "_stub_tags_ferry.py")
CANARY_KEPTGIST = "ZQXKEPTGIST6a2f"
CANARY_OBSGIST = "ZQXOBSGIST0c4d"

LEGACY_PAGEKEY = '''"""SYNTHETIC versioned pagekey.py for the K6 join test (shape per the Ferry tags contract, 2026-12-24)."""
import hashlib
import json
VERSION = 2


def _keys(messages, salt):
    counts, out = {}, []
    for m in messages:
        c = m.get("content", "")
        if not isinstance(c, str):
            c = json.dumps(c, sort_keys=True)
        h = hashlib.sha256((salt + m.get("role", "") + ":" + c).encode("utf-8", "replace")).hexdigest()[:16]
        counts[h] = counts.get(h, 0) + 1
        out.append("%s.%d" % (h, counts[h]))
    return out


def page_keys(messages):
    return _keys(messages, "v2|")


def page_keys_legacy(messages):
    return _keys(messages, "")
'''


def load_pagekey(repo):
    path = os.path.join(repo, "proxy", "pagekey.py")
    spec = importlib.util.spec_from_file_location("keptfix_pagekey_%d" % abs(hash(path)), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main_records(tpath):
    """[(seq, record)] for main-chain user/assistant records, file order (the fixture has no boundary)."""
    out = []
    with open(tpath) as f:
        for seq, line in enumerate(f, 1):
            o = json.loads(line)
            if o.get("type") in ("user", "assistant") and not o.get("isSidechain"):
                out.append((seq, o))
    return out


def keys_by_seq(tpath, fn):
    recs = main_records(tpath)
    ks = fn([{"role": o["message"]["role"], "content": o["message"]["content"]} for _, o in recs])
    return {seq: k for (seq, _), k in zip(recs, ks)}


def find_seq(tpath, pred):
    for seq, o in main_records(tpath):
        if pred(o):
            return seq
    raise AssertionError("fixture record not found")


def lines(tpath):
    """The fixture lines the K rows pin: public user text, public assistant text, a private-by-name tool result,
    the private-by-path call (Bash cat diary.md)."""
    return {
        "user0": find_seq(tpath, lambda o: o["type"] == "user" and isinstance(o["message"]["content"], str)),
        "text3": find_seq(tpath, lambda o: o["message"].get("id") == "msg_03_b"),
        "privres1": find_seq(tpath, lambda o: o["type"] == "user" and isinstance(o["message"]["content"], list)
                             and o["message"]["content"][0].get("tool_use_id") == "toolu_syn_01"),
        "privcall2": find_seq(tpath, lambda o: o["message"].get("id") == "msg_02_a"),
    }


def iso(t):
    return F.iso(t)[:19] + "Z"


def pin(key, ord_, tok, role="assistant", reason="manual", private=False, gist=None, tags=("pinned", "core"), ptr=None,
        pages=1, state="riding", sent_to="api.provider-a.test", name=None, state_ts=None, sent_to_changed=False):
    """One pin record (the Ferry contract, `ferry_tag.py ls --json`, branch pins-view): key, pages, tokens_est, pinned_ts, private,
    pointer, sent_to, sent_to_changed, state, state_ts, name (ABSENT when unset). ord/role/gist/tags/pin_reason only on public."""
    r = {"key": key, "pages": pages, "tokens_est": tok, "pinned_ts": iso(F.T0 + 100), "private": private, "pointer": ptr,
         "sent_to": sent_to, "sent_to_changed": sent_to_changed, "state": state, "state_ts": iso(state_ts or F.T0 + 150)}
    if name is not None:
        r["name"] = name
    if not private:
        r.update(ord=ord_, role=role, gist=gist, tags=list(tags), pin_reason=reason, line=None)
    else:                                   # Ferry's own contract says nothing of a private one's words or place;
        r.update(ord=ord_, role=role, gist=gist)   # the fixture plants them anyway: the SERVER must drop them
    return r


def view(pins, priority=(), state="on", enabled=True, alarms=(), quota=None, receipts=None, sets=None):
    pt = sum(p["tokens_est"] for p in pins if p["tokens_est"] is not None)
    rt = sum(p["tokens_est"] for p in priority if p["tokens_est"] is not None)
    q = {"pinned_est": pt, "pin_budget": 150000, "priority_est": rt, "priority_budget": 100000,
         "target": F.TARGET, "set_by": "ferry.tags in preferences.json"}
    q.update(quota or {})
    return {
        "schema": "ferry-tags-view/1", "generated_ts": iso(F.T0 + 700), "state": state, "reason": None, "enabled": enabled,
        "quota": q, "pins": list(pins), "priority": list(priority),
        "removed": [{"kind": "keepalive", "why": "a keepalive prompt carries nothing", "count": 41}],
        "kinds": {"keepalive-check": {"why": "a keepalive prompt carries nothing", "count": 41, "copies": 1,
                                      "bytes_discarded": 90210, "tail_version": "t2", "example_ptr": F.ARCHIVE_NAME + "#L3",
                                      "fired": [{"ts": iso(F.T0 + 60 * k), "sender": "Ringer-0a1b"} for k in range(5)]},
                  "doorbell": {"why": "a ring with nothing in it", "count": 7, "copies": 1, "bytes_discarded": 1200,
                               "fired": [{"ts": iso(F.T0 + 300), "sender": "client-a"}, {"ts": iso(F.T0 + 400), "sender": "client-a"}]}},
        "sets": sets if sets is not None else [
            {"name": "core-identity", "state": "open", "members": 3, "in_window_est": 52000, "archived_est": 8000,
             "mapped_in": True, "last_ka_thunk": None, "last_re_thunk": iso(F.T0 + 400)},
            {"name": "yeet-0badc0de", "anon": True, "state": "thunked", "members": 2, "in_window_est": 0, "archived_est": 6100,
             "mapped_in": False}],
        "other_owners": 2,
        "receipts": receipts if receipts is not None else [
            {"op_id": "op_0001", "ts": iso(F.T0 + 100), "op": "pin", "outcome": "applied", "reason": None,
             "tokens_est": 42000, "by": "synthetic-person"},
            {"op_id": "op_0002", "ts": iso(F.T0 + 200), "op": "pin", "outcome": "refused:budget", "reason": "budget",
             "tokens_est": 90000, "by": None},
            {"op_id": "op_0003", "ts": iso(F.T0 + 300), "op": "yeet", "outcome": "applied", "set": "yeet-0badc0de",
             "tokens_est": 6100, "by": "synthetic-person"},
            {"op_id": "op_0004", "ts": iso(F.T0 + 320), "op": "yeet", "outcome": "pending: waiting for a full-history request",
             "tokens_est": 800, "by": None},
            {"op_id": "op_0005", "ts": iso(F.T0 + 330), "op": "pin", "outcome": "applied", "private": True,
             "target": "ords:(private)", "tokens_est": 9100, "by": "ZQXRCPTBY77"}],
        "alarms": list(alarms),
    }


RULES_TAGS = {"state": "on", "rules": ["keepalive-check", "doorbell", "hb"],
              "rule_detail": {"keepalive-check": {"wrapped": True, "source_prefix": None, "reply_tools": [], "tail_version": "t2", "policy": "discard"},
                              "doorbell": {"wrapped": False, "source_prefix": "hacs-ringer-", "reply_tools": [], "tail_version": None, "policy": "discard"},
                              "hb": {"wrapped": False, "source_prefix": "hb-", "reply_tools": ["Bash"], "tail_version": None, "policy": "minimal"}},
              "minimal_rules": {"hb": {"context": "for:heartbeat", "loop_tools": 1, "inert": False, "route": None}},
              "kinds": {"keepalive-check": 41, "doorbell": 7, "task-notification": 3},
              "pinned_est": 0, "pin_budget": 150000, "pins_private": 1}


def health(tags=None):
    return {"status": "ok", "enabled": True, "curation_mode": "ferry", "trigger_tokens": F.TRIGGER,
            "target_tokens": F.TARGET, "tags": RULES_TAGS if tags is None else tags}


# the fixture mind: an invented name (Kestrel-4e7a), pronoun they -- never a real mind's name in a public repo
PROFILE = {"glyph": "◇", "color": "#2d6a4f", "pronouns": {"subject": "they", "object": "them", "possessive": "their"}}
SHOW = {"observatory": {"default": "show"}}
WITHHOLD = {"observatory": {"default": "withhold", "safe_paths": []}}


class World:
    """with World(d, make, repo=...) as w: w.api(), w.dom(). make(x) -> {"view", "health", "view_status"} for the
    stand-in Ferry, given the built fixture x (transcript path in x["transcript"]). Torn down on exit."""

    def __init__(self, d, make, repo=REPO, ferry=True, extra_args=(), prefs=SHOW, metrics_extra=None):
        self.d = d
        self.x = F.build(d, profile=PROFILE)
        if metrics_extra:
            metrics_extra(self.x)
        self.stubcfg = make(self.x)
        if "health" not in self.stubcfg:
            self.stubcfg["health"] = health()
        self.cfg = os.path.join(d, "stub.json")
        with open(self.cfg, "w") as f:
            json.dump(self.stubcfg, f)
        self.stub = None
        args = ["--mind", "Kestrel-4e7a"] + list(extra_args)
        # the mind's declared privacy: SHOW (default here, so public rows stay public), a dict, raw text, or None (absent)
        if prefs is not None:
            pp = os.path.join(d, "mind-preferences.json")
            with open(pp, "w") as f:
                f.write(prefs if isinstance(prefs, str) else json.dumps(prefs))
            args += ["--preferences", pp]
        else:
            args += ["--preferences", os.path.join(d, "no-preferences.json")]
        if repo:
            args += ["--ferry-repo", repo]
        if ferry:
            self.stub = subprocess.Popen([sys.executable, STUB, self.cfg], stdout=subprocess.PIPE, text=True)
            port = int(self.stub.stdout.readline().strip().rsplit(":", 1)[1])
            args += ["--ferry-port", str(port)]
        # Claude Code's settings (where a Ferry clone could be discovered) are the temp HOME's, never this machine's
        self.s = F.Server(self.x["data"], self.x["transcript"], profile=self.x["profile"], args=args, ferry_repo=None,
                          env_extra={"CLAUDE_CONFIG_DIR": os.path.join(d, "no-claude-config")})

    def __enter__(self):
        return self

    def __exit__(self, *a):
        _, err = self.s.stop()
        if "Traceback" in (err or ""):        # the server's own errors (never content: types and frames only)
            print("K server stderr: %d tracebacks; last: %s" % (err.count("Traceback"), err.strip().splitlines()[-1][:200]))
        if self.stub:
            self.stub.kill()
            self.stub.wait(5)
            self.stub.stdout.close()

    def api(self):
        code, body = self.s.get("/api/v1/tags")
        assert code == 200, code
        return json.loads(body), body.decode("utf-8", "replace")

    def dom(self, mode="kept", *args):
        r = F.cdp(mode, self.s.port, *args)
        for vn, m in r["results"].items():
            if m.get("retried") or m.get("netFail"):
                print("K page %s: load retried after: %s; network failures since %s" % (vn, m.get("retried"), m.get("netFail")))
        return r

    def raw(self, path):
        code, body = self.s.get(path)
        assert code == 200, (path, code)
        return json.loads(body), body.decode("utf-8", "replace")


def standard(x, repo=REPO):
    """The K1/K2 world: five pins (two public with lines, one Ferry-private with the mind's own label, one private
    by the mind's rules, one whose key is in no transcript), two kept with priority, two kinds, two sets."""
    t = x["transcript"]
    ks = keys_by_seq(t, load_pagekey(repo).page_keys)
    L = lines(t)
    pins = [pin(ks[L["user0"]], 3, 42000, role="user", gist="the opening question about the river", name="first question"),
            pin(ks[L["text3"]], 16, 18500, reason="synopsis", pages=2, state="cut-inside-group"),
            pin(ks[L["privres1"]], 7, 9100, role="user", private=True, gist="g " + CANARY_KEPTGIST, name="letter draft",
                ptr=F.ARCHIVE_NAME + "#L77", sent_to="api.provider-a.test"),
            pin(ks[L["privcall2"]], 10, 5000, gist="g " + CANARY_OBSGIST, state="mystery-new-state"),
            pin("0000000000000000.1", 40, 1200, ptr=ARCHIVE_PTR, state=None)]
    prio = [pin(ks[L["user0"] + 3], 6, 7000, tags=("priority",)),
            pin("1111111111111111.1", 41, 3000, tags=("priority",))]
    return {"view": view(pins, prio), "health": health()}


ARCHIVE_PTR = F.ARCHIVE_NAME + "#L5"

# every state Ferry's ls --json names (2026-12-26), plus a word it may add later
ALL_STATES = ("riding", "cut-inside-group", "waiting-for-place", "reworded", "retry-without-pins", "overlay-refused",
              "not-in-this-history", "kill-switch", "tags-off", "unknown", "a-future-word")


def allstates(x):
    """One public pin per state (no transcript join needed), one private pin whose provider just changed and whose
    pointer and sent_to are null."""
    pins = [pin("%016x.1" % (0xabc000 + i), 100 + i, 1000 + i, state=s, ptr=None if i % 2 else ARCHIVE_PTR)
            for i, s in enumerate(ALL_STATES)]
    pins.append(pin("fedcba9876543210.1", 200, 4321, private=True, sent_to=None, ptr=None, sent_to_changed=True))
    pins.append(pin("fedcba9876543211.1", 201, 1234, private=True, sent_to="api.provider-b.test", sent_to_changed=True))
    return {"view": view(pins)}


def ls_body(view_body):
    """The view, as the contract's `ferry_tag.py ls --json` prints it: {"schema", "at", "pins"} (no quota, no priority)."""
    return {"schema": "ferry-tags-view/1", "at": view_body["generated_ts"], "pins": view_body["pins"]}


FAKE_TAG_PY = '''"""SYNTHETIC stand-in for <clone>/proxy/ferry_tag.py, for the source-order test: `ls --json` prints the view
in ls.json beside it (or exits with the code in ls.rc). Any other verb exits 9 and writes ops-attempted (a canary)."""
import os
import sys
here = os.path.dirname(os.path.abspath(__file__))
argv = sys.argv[1:]
if "--data" in argv:
    i = argv.index("--data"); del argv[i:i + 2]
if argv[:2] != ["ls", "--json"]:
    open(os.path.join(here, "ops-attempted"), "a").write(" ".join(argv) + "\\n")
    sys.exit(9)
rc = int(open(os.path.join(here, "ls.rc")).read()) if os.path.exists(os.path.join(here, "ls.rc")) else 0
if rc:
    sys.stderr.write("COULD-NOT-LOOK: tags.json unreadable at /home/mind-a/ferry-data (a path: never served)\\n")
    sys.exit(rc)
sys.stdout.write(open(os.path.join(here, "ls.json")).read())
'''


def fake_clone(d, view_body=None, rc=0, real_pagekey=REPO):
    """A Ferry clone whose proxy/ferry_tag.py answers `ls --json` with view_body (or exits rc), with the real
    proxy/pagekey.py beside it (so the join still works)."""
    import shutil
    repo = os.path.join(d, "fake-clone")
    os.makedirs(os.path.join(repo, "proxy"), exist_ok=True)
    shutil.copy(os.path.join(real_pagekey, "proxy", "pagekey.py"), os.path.join(repo, "proxy", "pagekey.py"))
    with open(os.path.join(repo, "proxy", "ferry_tag.py"), "w") as f:
        f.write(FAKE_TAG_PY)
    with open(os.path.join(repo, "proxy", "ls.json"), "w") as f:
        f.write(json.dumps(view_body) if view_body is not None else "pinned  group=x pages=1 est=1\n")
    if rc:
        with open(os.path.join(repo, "proxy", "ls.rc"), "w") as f:
            f.write(str(rc))
    return repo


def _parse_iso(s):
    import datetime
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def filter_metrics(x, quiet_hours=0.0):
    """Add a raw_chars column and the Filters lanes to the fixture's metrics.csv: main rows (raw_chars ~720k),
    minimal answers on stream "main:minimal:hb" (~64k) and one "main:minimal:hbx" decoy, all inside one 24 h
    window ending at the fixture's newest row. quiet_hours: the main rows stop this long before the end."""
    import csv
    path = os.path.join(x["data"], "metrics.csv")
    with open(path, newline="") as f:
        rd = csv.DictReader(f)
        cols, rows = list(rd.fieldnames), list(rd)
    if "raw_chars" not in cols:
        cols.append("raw_chars")
    t1 = max(F.T0 + 2000, max(_parse_iso(r["ts_iso"]) for r in rows if r.get("ts_iso")))
    for r in rows:
        if r.get("stream") == "main":
            r["raw_chars"] = "720000"
    add = []
    for k in range(40):                                      # main: every ~30 min, the last quiet_hours empty
        t = t1 - 86000 + k * 2100
        if t <= t1 - quiet_hours * 3600:
            add.append({"ts_iso": F.iso(t), "event": "request", "context_tokens": "180000", "model": F.MODEL,
                        "stream": "main", "raw_chars": str(700000 + 1000 * (k % 7)), "session": "s-syn"})
    for k in range(30):                                      # minimal heartbeat answers
        add.append({"ts_iso": F.iso(t1 - 80000 + k * 2600), "event": "request", "context_tokens": "16000", "model": F.MODEL,
                    "stream": "main:minimal:hb", "raw_chars": str(64000 + 100 * (k % 5)), "session": "s-syn"})
    add.append({"ts_iso": F.iso(t1 - 5000), "event": "request", "context_tokens": "9000", "model": F.MODEL,
                "stream": "mainline", "raw_chars": "5", "session": "s-syn"})       # NOT main: a decoy for startswith
    rows = sorted(rows + add, key=lambda r: r["ts_iso"])
    for i, r in enumerate(rows, 1):
        r["seq"] = str(i)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in cols})
    return {"main": sum(1 for r in rows if r.get("stream") == "main" and r.get("event") == "request"), "hb": 30}
