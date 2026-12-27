#!/usr/bin/env python3
"""Nights of a mind with tags, with faults put in on purpose, unattended (card T27; Hark, 2026-12-27).

  tests/test_tags_long_run.py              4 nights, in the full run. It says that it is short, and never claims T27's 8 hours.
  tests/test_tags_long_run.py --hours 8    night after night until then; a line every 20 minutes. Exit 0 GREEN, 1 FAIL, 3 NO VERDICT (it could not start,
                                           or its own control did not fail).

ONE NIGHT: a new conversation; a page pinned, a set tagged; then again and again: ka-thunk, work, re-thunk, work, across curations. One Ferry and one data dir
for all nights. An honest local upstream (chars / 4); no model, no tokens.
FAULTS, one each night in turn, each announced before the start (PREDICTED): tags.json overwritten with garbage and put back; the queue of ops
open to others and closed again; one body over the raw-size limit. And the kill switch, on purpose, with a restart of Ferry after it.
JUDGED on what the upstream RECEIVED and on the files, never on what Ferry says of itself:
  the pinned page is in every body of its conversation, but for the stretches in which the tags are off (switch, garbage), and there it is as the client sent it;
  the set's page is in none while the set is hidden, in every one after the re-thunk, and back while the tags are off;
  the kinds of alarm that were raised are the predicted ones, no other; none stands at the end; metrics.csv counts without a gap; the archive is whole
  (tools/reconcile-archive.py); no temp file is left; tags.json has its schema and mode 0600; memory and the index's size are printed.
CONTROLS, run first: a Ferry that does not put a pinned page back after a curation, and one that hides nothing: each must be FAIL, for that reason.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
from _tags_s3 import Mind, asst, contains, honest, summary_of, user, work  # noqa: E402

A = argparse.ArgumentParser()
A.add_argument("--hours", type=float, default=0)
A.add_argument("--pause", type=float, default=None, help="seconds between two requests (default 0; with --hours 0.5)")
A = A.parse_args()
PAUSE = A.pause if A.pause is not None else 0.5 if A.hours else 0
root = Path(tempfile.mkdtemp(prefix="ferry-tags-long-"))
PROCS = []
SWITCH, RAW_LIMIT = root / "switch-off", 900000
BLOCK = {"enabled": True, "kill_switch": str(SWITCH), "capacity_margin_tokens": 1000, "pin_budget_tokens": 4000, "set_op_max_per_window": 100000,
         "raw_size_alarm_chars": RAW_LIMIT, "alarm_rearm_seconds": 5}
PREDICTED = {"the store overwritten": "tags-store", "the queue open to others": "tags-spool", "a body over the raw limit": "raw-size", "the kill switch": "tags-kill-switch"}
FILL = "so that the words below are in no index line, which has the first eighty characters of a page only. "


class Broken(Exception):
    """The first thing that is not as predicted."""


class Rig:
    def __init__(self, name, tree=REPO):
        self.rec = tp.Recorder(tokens_for_body=honest)
        self.m = Mind(root, name, BLOCK, self.rec, PROCS, tree=tree, trigger=40000, target=24000)
        self.n = self.bodies = self.curated = self.cycles = self.stores = 0
        self.rss, self.index, self.told = [], [], time.monotonic()
        self.pin = self.set_ = self.sess = None           # the words looked for, and whose night it is
        self.pinned, self.hidden, self.off = False, None, False

    def turn(self, n=0, text="on"):
        """One request, and what must be in it."""
        m = self.m
        m.hist += [asst("k")] + (work(n, f"w{self.n}", 3600) if n else []) + [user(f"{text} {self.n}")]
        self.n += 1
        w = m.send(session=self.sess)
        self.bodies += 1
        where = f"request {self.n} ({self.sess}, {'tags off' if self.off else 'tags on'}, {'curated' if summary_of(w) else 'raw'})"
        if self.pinned and not self.off and not contains(w, self.pin):
            raise Broken(f"the pinned page is missing: {where}")
        if self.hidden is True and not self.off and contains(w, self.set_):
            raise Broken(f"a hidden set's page is on the wire: {where}")
        if self.hidden is False and not self.off and not contains(w, self.set_):
            raise Broken(f"the set is not back after its re-thunk: {where}")
        if self.hidden is True and self.off and not summary_of(w) and not contains(w, self.set_):
            raise Broken(f"tags are off and the hidden page is not back: {where}")
        if summary_of(w):
            self.index.append(len(summary_of(w)))
        self.curated = max(self.curated, m.curations())
        time.sleep(PAUSE)
        if time.monotonic() - self.told > 1200:
            self.told = time.monotonic()
            self.line()
        return w

    def line(self):
        if self.m.px.proc.poll() is None:
            self.memory()
        print(f"  {time.strftime('%H:%M:%SZ', time.gmtime())} {self.bodies} requests, {self.curated} curations, {self.cycles} ka-thunk/re-thunk, RSS {self.rss[-1]:.0f} MB, "
              f"index {self.index[-1] if self.index else 0:,} chars", flush=True)

    def memory(self):
        try:
            for ln in Path(f"/proc/{self.m.px.proc.pid}/status").read_text().splitlines():
                if ln.startswith("VmRSS"):
                    self.rss.append(int(ln.split()[1]) / 1024)
        except OSError:
            self.rss.append(0.0)

    def op(self, *args):
        """Ask, and go on until it is decided."""
        oid, (rc, out) = self.m.queue(*args, "--session", self.sess)
        if oid is None:
            raise Broken(f"{' '.join(args)}: not queued, exit {rc}: {out[:200]}")
        for _ in range(40):
            self.turn()
            rc, r = self.m.status(oid)
            if rc != 1:
                break
            time.sleep(0.05)
        if rc != 0:
            raise Broken(f"{' '.join(args)}: {r}")
        return r

    def expect_alarm(self, what, on=True):
        def kinds():
            a = tp.health(self.m.px.port).get("alarm")
            return [x.get("kind") for x in ([a] if a else []) + ((a or {}).get("others") or [])]
        if not tp.wait_until(lambda: (PREDICTED[what] in kinds()) is on, timeout=5):
            raise Broken(f"{what}: the alarm {PREDICTED[what]} {'was not raised' if on else 'did not end'}: {kinds()}")

    def night(self, k, cycles, sick):
        m = self.m
        self.memory()
        self.sess, self.pin, self.set_ = f"night-{k}", f"LANTERN-{k}-RIVER", f"TABLE-{k}-TALE"
        self.pinned, self.hidden = False, None
        name = f"tale-{k}"
        m.hist = work(2, f"n{k}", 1800) + [user(f"PINME{k} {FILL}{self.pin} " + "p " * 300), asst("kept")] \
            + [x for i in range(3) for x in (user(f"SETME{k} part {i} {FILL}{self.set_} " + "s " * 600), asst("told"))] + work(2, f"m{k}", 1800) + [user("begin")]
        self.turn()
        self.op("pin", "--grep", f"PINME{k}")
        self.pinned = True
        self.op("add", name, "--grep", f"SETME{k}")
        for c in range(cycles):
            self.op("ka-thunk", name)
            self.hidden = True
            for _ in range(6):
                self.turn(3)
            if sick and c == 1:
                self.fault(sick)
            self.hidden = None                            # (it is back at the very request that decides this)
            r = self.op("re-thunk", name)
            self.hidden = False if not r.get("remainder") else None
            for _ in range(3):
                self.turn(3)
            self.hidden = None
            self.cycles += 1

    def fault(self, what):
        m, side, sp = self.m, self.m.data / "tags.json", self.m.data / "tags.ops.jsonl"
        for _ in range(2):                                # a curation that is running, or landing, writes tags.json too: not in that moment
            time.sleep(0.5)
            self.turn()
        time.sleep(0.5)
        if what == "the store overwritten":
            good = side.read_bytes()
            self.off = True
            side.write_text("{ not json", encoding="utf-8")
            for i in range(3):                            # (this one goes with a good answer and is raised again after it: at every second request)
                self.turn(1)
                n = sum("kind=tags-store" in x["note"] for x in m.rows("alarm")) - self.stores
                st = tp.health(m.px.port)["tags"]["state"]
                if n < i // 2 + 1 or st != "unreadable":
                    raise Broken(f"{what}: raised {n} times in {i + 1} requests, tags {st}")
            self.stores += n
            side.write_bytes(good)
            self.off = False                              # from the very next request
            self.turn(1)
            self.turn(1)
            self.expect_alarm(what, on=False)
        elif what == "the queue open to others":
            oid, _ = m.queue("add", "note", "--grep", self.set_, "--session", self.sess)
            os.chmod(sp, 0o644)
            for _ in range(3):
                self.turn(1)
                self.expect_alarm(what)
            if m.status(oid)[0] not in (1, 5):
                raise Broken("an op was applied from a queue open to others")
            os.chmod(sp, 0o600)
            self.turn(1)
            self.expect_alarm(what, on=False)
        elif what == "a body over the raw limit":
            hist, m.hist = m.hist, [user("x" * (RAW_LIMIT + 1000))]          # one page: nothing to curate
            m.send(session=self.sess + "-big")
            self.expect_alarm(what)
            m.hist = hist
            self.turn(1)
            self.expect_alarm(what, on=False)
        elif what == "the kill switch":
            self.off = True
            SWITCH.write_text("", encoding="utf-8")
            for _ in range(3):
                self.turn(1)
                self.expect_alarm(what)
            SWITCH.unlink()
            self.off = False
            self.turn(1)
            self.expect_alarm(what, on=False)
            m.restart()                                   # and a restart, on the way
            self.turn(1)

    def end(self, faults):
        """The files, at the end."""
        m, bad = self.m, []
        self.memory()
        rows = m.rows()
        got = {k for r in rows if r["event"] == "alarm" for k in [next((x.split("=", 1)[1] for x in r["note"].split("; ") if x.startswith("kind=")), "?")]}
        want = {PREDICTED[f] for f in faults}
        if got != want:
            bad.append(f"alarm kinds {sorted(got)}, predicted {sorted(want)}")
        h = tp.health(m.px.port)
        if h.get("alarm") or h["tags"]["state"] != "on":
            bad.append(f"at the end: alarm {h.get('alarm')}, tags {h['tags']['state']}")
        seq = [int(r["seq"]) for r in rows if r.get("seq")]
        if seq != list(range(seq[0], seq[0] + len(seq))):
            bad.append("metrics.csv has a gap in its row counter")
        rc, out = m.reconcile()
        if rc:
            bad.append(f"reconcile-archive exit {rc}: {out[-200:]}")
        if m.side().get("schema") != "ferry-tags/1" or os.name != "nt" and (m.data / "tags.json").stat().st_mode & 0o777 != 0o600:
            bad.append("tags.json: schema or mode")
        m.stop()
        tmp = [p.name for p in m.data.rglob("*") if ".tmp" in p.name]
        if tmp:
            bad.append(f"left behind: {tmp}")
        if not self.curated or not self.cycles:
            bad.append(f"it did not do what it is for: {self.curated} curations, {self.cycles} cycles")
        return bad


def go(name, tree, nights, cycles, hours=0.0):
    """-> (the reasons for FAIL, the rig)."""
    r, end, k, faults = Rig(name, tree), time.monotonic() + hours * 3600, 0, []
    try:
        while k < nights or time.monotonic() < end:
            sick = list(PREDICTED)[k % 4] if nights > 1 or hours else None
            faults += [sick] if sick and sick not in faults else []
            r.night(k, cycles, sick)
            k += 1
        return r.end(faults), r
    except Broken as e:
        r.m.stop()
        return [str(e)], r


code = 3
try:
    print(f"PREDICTED: {json.dumps(PREDICTED)}")
    ok = 0
    for what, rel, needle, repl, reason in (
            ("a Ferry that does not put a pinned page back", "proxy/ferry_tags.py", "        if (not pins and not extras) or not d.keys:\n            return None\n        raw, n_raw", "        pins = {}  # PLANTED\n        if (not pins and not extras) or not d.keys:\n            return None\n        raw, n_raw", "the pinned page is missing"),
            ("a Ferry that hides nothing", "proxy/ferry_tags.py", "            g[\"hidden\"] = True\n", "            g[\"hidden\"] = False  # PLANTED\n", "a hidden set's page is on the wire")):
        tree, prob = tp.plant_tree(root, f"plant-{ok}", {rel: [(needle, repl)]})
        bad, _r = go(f"control-{ok}", tree, 1, 2) if not prob else ([f"not planted: {prob}"], None)
        good = bool(bad) and bad[0].startswith(reason)
        print(f"  {'ok  ' if good else 'FAIL'} CONTROL (must be FAIL for this reason): {what}: {bad[:1]}")
        ok += good
    if ok < 2:
        print("NO VERDICT: the rig does not see what it is there to see")
        print(f"\n{ok} passed, {2 - ok} failed")
    else:
        t0 = time.monotonic()
        bad, r = go("rig", REPO, 4, 3, A.hours)
        r.line()
        took = (time.monotonic() - t0) / 3600
        print(f"  {'ok  ' if not bad else 'FAIL'} {r.bodies} bodies received in {took:.2f} h, {r.curated} curations, {r.cycles} ka-thunk/re-thunk, every fault with its alarm and none other: {bad or 'as predicted'}")
        print(f"  index peak {max(r.index or [0]):,} chars; RSS {r.rss[0]:.0f} -> {r.rss[-1]:.0f} MB")
        print(f"{'GREEN' if not bad else 'FAIL'}{'' if A.hours >= 8 else ' (a SHORT run: not the 8 hours of T27)'}")
        print(f"\n{2 + (not bad)} passed, {int(bool(bad))} failed")
        code = int(bool(bad))
except tp.CouldNotLook as e:
    print(f"NO VERDICT: {e}")
finally:
    tp.stop_all(PROCS)
    if code:
        print(f"(kept {root} for inspection)")
    else:
        shutil.rmtree(root, ignore_errors=True)
sys.exit(code)
