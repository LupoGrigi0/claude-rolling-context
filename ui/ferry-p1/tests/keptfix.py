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


def pin(key, ord_, tok, role="assistant", reason="manual", private=False, gist=None, tags=("pinned", "core"), ptr=None):
    return {"key": key, "ord": ord_, "line": None, "ptr": ptr, "role": role, "est_tokens": tok, "tags": list(tags),
            "pinned_at": F.T0 + 100, "reason": reason, "private": private, "gist": gist}


def view(pins, priority=(), state="ok", enabled=True, alarms=(), quota=None):
    pt = sum(p["est_tokens"] for p in pins if p["est_tokens"] is not None)
    rt = sum(p["est_tokens"] for p in priority if p["est_tokens"] is not None)
    q = {"pinned_est": pt, "pin_budget": 150000, "priority_est": rt, "priority_budget": 100000,
         "target": F.TARGET, "set_by": "ferry.tags in preferences.json"}
    q.update(quota or {})
    return {
        "schema": "ferry-tags-view/1", "generated_ts": F.T0 + 700, "state": state, "reason": None, "enabled": enabled,
        "quota": q, "pins": list(pins), "priority": list(priority),
        "removed": [{"kind": "keepalive", "why": "a keepalive prompt carries nothing", "count": 41,
                     "first_ts": F.T0 + 10, "last_ts": F.T0 + 600, "example_ptr": F.ARCHIVE_NAME + "#L3"},
                    {"kind": "task-notification", "why": "a finished task's notice, once read", "count": 7,
                     "first_ts": F.T0 + 20, "last_ts": F.T0 + 590, "example_ptr": None}],
        "sets": [{"name": "core-identity", "state": "open", "members": 3, "in_window_est": 52000, "archived_est": 8000,
                  "mapped_in": True, "last_ka_thunk": None, "last_re_thunk": F.T0 + 400},
                 {"name": "old-work", "state": "thunked", "members": 12, "in_window_est": 0, "archived_est": 61000,
                  "mapped_in": False, "last_ka_thunk": F.T0 + 300, "last_re_thunk": None}],
        "private_count": sum(1 for p in pins if p["private"]), "other_owners": 2,
        "receipts": [{"id": "op_0001", "ts": F.T0 + 100, "op": "pin", "outcome": "applied", "reason": None,
                      "est_tokens": 42000, "by": "synthetic-person"},
                     {"id": "op_0002", "ts": F.T0 + 200, "op": "pin", "outcome": "refused", "reason": "budget",
                      "est_tokens": 90000, "by": None}],
        "alarms": list(alarms),
    }


def health(tags):
    return {"status": "ok", "enabled": True, "curation_mode": "ferry", "trigger_tokens": F.TRIGGER,
            "target_tokens": F.TARGET, "tags": tags}


class World:
    """with World(d, make, repo=...) as w: w.api(), w.dom(). make(x) -> {"view", "health", "view_status"} for the
    stand-in Ferry, given the built fixture x (transcript path in x["transcript"]). Torn down on exit."""

    def __init__(self, d, make, repo=REPO, ferry=True, extra_args=()):
        self.d = d
        self.x = F.build(d)
        self.stubcfg = make(self.x)
        self.cfg = os.path.join(d, "stub.json")
        with open(self.cfg, "w") as f:
            json.dump(self.stubcfg, f)
        self.stub = None
        args = ["--mind", "Crossing-2d23"] + list(extra_args)
        if repo:
            args += ["--ferry-repo", repo]
        if ferry:
            self.stub = subprocess.Popen([sys.executable, STUB, self.cfg], stdout=subprocess.PIPE, text=True)
            port = int(self.stub.stdout.readline().strip().rsplit(":", 1)[1])
            args += ["--ferry-port", str(port)]
        # Claude Code's settings (where a Ferry clone could be discovered) are the temp HOME's, never this machine's
        self.s = F.Server(self.x["data"], self.x["transcript"], profile=self.x["profile"], args=args,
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

    def dom(self):
        r = F.cdp("kept", self.s.port)
        for vn, m in r["results"].items():
            if m.get("retried") or m.get("netFail") or (m.get("composeTries") or 1) > 1 and m.get("state") == "ok":
                print("K page %s: load retried after: %s; network failures since %s; composer tries %s" % (vn, m.get("retried"), m.get("netFail"), m.get("composeTries")))
        return r


def standard(x, repo=REPO):
    """The K1/K2/K4 world: five pins (two public with lines, one Ferry-private, one private by the mind's
    rules, one whose key is in no transcript), two kept with priority, two discarded kinds, two sets."""
    t = x["transcript"]
    ks = keys_by_seq(t, load_pagekey(repo).page_keys)
    L = lines(t)
    pins = [pin(ks[L["user0"]], 3, 42000, role="user", gist="the opening question about the river"),
            pin(ks[L["text3"]], 16, 18500, reason="synopsis"),
            pin(ks[L["privres1"]], 7, 9100, role="user", private=True, gist="g " + CANARY_KEPTGIST),
            pin(ks[L["privcall2"]], 10, 5000, gist="g " + CANARY_OBSGIST),
            pin("0000000000000000.1", 40, 1200, ptr=ARCHIVE_PTR)]
    prio = [pin(ks[L["user0"] + 3], 6, 7000, tags=("priority",)),
            pin("1111111111111111.1", 41, 3000, tags=("priority",))]
    return {"view": view(pins, prio), "health": None}


ARCHIVE_PTR = F.ARCHIVE_NAME + "#L5"
