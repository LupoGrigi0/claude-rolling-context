#!/usr/bin/env python3
"""Ferry tags under load: the pre-registered thresholds of card T26, relative to a measured baseline (T42).

  tests/test_tags_load.py              SHORT: the same request shapes on a small slab, under 20 seconds. It says
                                       it is short. It judges the counting thresholds on its own slab, prints
                                       latency without a verdict, and never claims T26.
  tests/test_tags_load.py --baseline   the full slab with NO tags block: writes tests/out/t26_baseline.json
                                       {p50, p99, n, commit, box, date, slab}. --tree DIR measures the proxy of
                                       another checkout (a master one) with this suite's slab.
  tests/test_tags_load.py --full       the full slab with tags ON, judged against that file. No file, a failed
                                       one, another box's or another slab's: NO VERDICT, exit 3, nothing run.

The numbers come from tests/load/thresholds.json, committed before the first run; each one's ruler is
written beside it there. Nothing here sets a threshold.

THE SLAB. One proxy, an instant local upstream reporting input_tokens = bytes received // 4. Four owners:
the main one (70% of the requests; it starts just under the trigger and grows across it several times), a
second session, and two agents carrying the MAIN session's id. 20% of the main turns bring a doorbell ring;
two sets are ka-thunked and re-thunked in turn; 20 groups pinned, 5 priority; a keepalive answered minimal;
ops from a concurrent process; the kill switch on for a stretch in the middle. Every page carries its own
nonce. The baseline run sends the SAME requests and spawns the same op processes, with no tags block.

LATENCY is the client's time from send to last byte. Bodies are serialised before the clock starts and
everything this suite inspects is inspected after it stops.

FLUSH (T26's last clause). A DECISION (an op, a receipt, a discard, a fire, a member's state) is on disk before
the request it happened on is forwarded or answered, whatever the clock says; what only moves the seen-ledger
waits for the 30 s, and the views live in tags.view.json. So the clause is judged on the writes no decision
explains: in the F section on a quiet conversation (counted inside an instrumented copy, by caller; its control
is the tree before the view file, from history, which wrote tags.json on every request that grew the history),
and on the slab by request. The words as the card has them, every write counted, stay a printed FINDING on the
slab: a ring every fifth turn is a decision every fifth turn.

CONTROLS (short run): `--full` with no baseline file exits 3 and prints NO VERDICT; a proxy with a planted
200 ms sleep in the handler fails the p99 rule against its own unplanted baseline; each counting judge is
handed rows with the fault it looks for.

Private temp root, removed at exit unless a check failed. Hark, 2026-12-25.
"""
import argparse
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402
import _tags_fixtures as fx  # noqa: E402
import _tags_min as mn  # noqa: E402
from _tags_s3 import Checker, table_group, asst  # noqa: E402

GENERATOR = 1                       # bump when the requests this file sends change: an older baseline is then refused
ap = argparse.ArgumentParser()
ap.add_argument("--baseline", action="store_true")
ap.add_argument("--full", action="store_true")
ap.add_argument("--tree", default=str(REPO), help="--baseline: the checkout whose proxy is measured")
ap.add_argument("--baseline-file", default=None)
ap.add_argument("--keep", action="store_true")
A = ap.parse_args()
CFG = json.loads((REPO / "tests" / "load" / "thresholds.json").read_text(encoding="utf-8"))
TH = CFG["thresholds"]
BASEFILE = Path(A.baseline_file) if A.baseline_file else REPO / CFG["baseline"]["file"]
check = Checker()
PROCS = []


def slab_id():
    return hashlib.sha256(json.dumps([GENERATOR, CFG["slab"]], sort_keys=True).encode()).hexdigest()[:16]


def box():
    return {"host": os.uname().nodename if hasattr(os, "uname") else os.environ.get("COMPUTERNAME", "?"),
            "cpus": os.cpu_count()}


def pct(v, q):
    """Nearest rank."""
    v = sorted(v)
    return v[max(0, min(len(v) - 1, -(-len(v) * q // 100) - 1))] if v else None


def load_baseline(path):
    """-> (baseline dict, None) or (None, why there can be no verdict)."""
    try:
        b = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, f"no baseline file {path}: run --baseline first, on this box"
    except ValueError as e:
        return None, f"the baseline file is not JSON: {e}"
    if b.get("ok") is not True or not isinstance(b.get("p99_ms"), (int, float)):
        return None, "the baseline run failed"
    if b.get("box") != box():
        return None, f"the baseline is another box's ({b.get('box')} vs {box()})"
    if b.get("slab") != slab_id():
        return None, f"the baseline is another slab's ({b.get('slab')} vs {slab_id()})"
    return b, None


# ---- the upstream and the client ------------------------------------------------------------------
class Up:
    """An instant upstream: keeps only the last body, answers one SSE turn with input = bytes // 4."""

    def __init__(self):
        up = self
        self.last = b""

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                up.last = raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                ev = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant",
                       "model": "m", "content": [], "usage": {"input_tokens": len(raw) // 4, "output_tokens": 1}}},
                      {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
                      {"type": "message_stop"}]
                out = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


class Driver:
    """One proxy and what is watched about it from outside after every request."""

    def __init__(self, root, name, block, up, trigger, target, tree=REPO):
        # Ferry's own curation rate limits (10 s apart, 4 per 300 s) are left at their defaults: a request over
        # the trigger that they hold back must leave a gate row, which is one of the things judged.
        self.px = tp.start_proxy(root, name, block, up.port, PROCS, tree=tree, trigger=trigger, target=target)
        self.up, self.data, self.root = up, self.px.data, Path(root)
        self.lat, self.bad, self.writes, self.max_side = [], [], {}, 0
        self.typed_in = None                              # the conversation cli() is run in, once there are several
        self.csv, self.side = self.data / "metrics.csv", self.data / "tags.json"
        self.quiet, self.new = [], b""                             # writes on a request whose rows show no decision
        self.sig, self.t0, self.off = self._sig(), time.monotonic(), 0

    def _sig(self):
        try:
            st = os.stat(self.side)
            self.max_side = max(self.max_side, st.st_size)
            return (st.st_ino, st.st_mtime_ns)
        except FileNotFoundError:
            return None

    def _row_landed(self):
        """True once metrics.csv has a request (or error) row it did not have: tag rows come before it."""
        if not self.csv.exists():
            return False
        with open(self.csv, "rb") as f:
            f.seek(self.off)
            new = f.read()
        whole = new[:new.rfind(b"\n") + 1]
        self.off += len(whole)
        self.new += whole
        return b",request," in whole or b",error," in whole

    def rss_mb(self):
        try:
            return int(Path(f"/proc/{self.px.proc.pid}/status").read_text(encoding="utf-8")
                       .split("VmRSS:")[1].split()[0]) / 1024
        except (OSError, IndexError):
            return None

    def send(self, owner, hist, session, agent=None, tools=None, system="sys"):
        """One request; -> ms. The row it leaves is waited for, so two requests never overlap."""
        pl = fx.payload(hist, tools=tools, system=False)
        pl["system"] = [{"type": "text", "text": system}]
        body = json.dumps(pl).encode()
        hd = {"Content-Type": "application/json", "x-api-key": "t", "X-Claude-Code-Session-Id": session}
        if agent:
            hd["x-claude-code-agent-id"] = agent
        c = http.client.HTTPConnection("127.0.0.1", self.px.port, timeout=300)
        t = time.monotonic()
        c.request("POST", "/v1/messages?beta=true", body=body, headers=hd)
        r = c.getresponse()
        r.read()
        ms = (time.monotonic() - t) * 1000
        c.close()
        self.lat.append(ms)
        if r.status != 200:
            self.bad.append((len(self.lat), r.status))
        end = time.monotonic() + 30                                # polled finer than tp.wait_until's 100 ms
        while not self._row_landed() and time.monotonic() < end:
            time.sleep(0.002)
        s = self._sig()
        if s != self.sig:
            self.writes[owner] = self.writes.get(owner, 0) + 1
            self.sig = s
            if not re.search(rb",(tag|curation|archive_write|plan|alarm),", self.new):
                self.quiet.append(len(self.lat))
        self.new = b""
        return ms

    def cli(self, *args):
        argv, env = tp.typed_in(REPO, self.typed_in, args) if self.typed_in else (args, None)
        r = subprocess.run([sys.executable, str(REPO / "proxy" / "ferry_tag.py"), "--data", str(self.data), *argv],
                           capture_output=True, text=True, encoding="utf-8", timeout=120, env=env)
        return tp.queued_id(r.stdout) if r.returncode in (0, 5, 6) else None      # (5: the kill switch is on just then)

    def rows(self):
        return tp.rows_of(self.data)

    def receipts(self):
        p = self.data / "tags.receipts.jsonl"
        return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()] if p.exists() else []


# ---- the judges: each takes what was recorded and returns the number its threshold is about ------------
def counter_gaps(rows):
    n = [int(r["seq"]) for r in rows]
    return sum(1 for a, b in zip(n, n[1:]) if b != a + 1) + (0 if n and n[0] == 1 else 1)


def over_trigger_silent(rows, trigger, session):
    """Main requests over the trigger that nothing answers for (ruler in thresholds.json). -> (their row
    counters, how many were over). A curation row names its starter by context_tokens; it is written by a
    background thread, so it covers the requests from that starter to its prefix's landing."""
    idx = [i for i, r in enumerate(rows) if r["event"] == "request" and r["stream"] == "main" and r["session"] == session]
    over = [i for i in idx if int(rows[i]["context_tokens"] or 0) > trigger]
    spans = []
    for j, c in enumerate(rows):
        if c["event"] == "curation":
            start = next((i for i in reversed(idx) if i < j and rows[i]["context_tokens"] == c["context_tokens"]), None)
            land = next((i for i in idx if i > j and "injected" in tp.marks(rows[i])), len(rows))
            if start is not None:
                spans.append((start, land))
    silent = []
    for i in over:
        end = next((k for k in idx if k > i), len(rows))
        if not any(a <= i <= b for a, b in spans) and not {r["event"] for r in rows[i + 1:end]} & {"gate", "tag"}:
            silent.append(int(rows[i]["seq"]))
    return silent, len(over)


def archive_growth(data):
    """-> (percent over the distinct records, records, distinct, content chars)."""
    seen, total, uniq, n = set(), 0, 0, 0
    for f in sorted((Path(data) / "archive").glob("archive_*.jsonl")):
        for ln in f.read_text(encoding="utf-8").splitlines():
            rec = json.loads(ln)
            c = json.dumps([rec.get("role"), rec.get("content")], ensure_ascii=False, sort_keys=True)
            h = hashlib.sha256(c.encode("utf-8")).digest()
            n, total = n + 1, total + len(c)
            if h not in seen:
                seen.add(h)
                uniq += len(c)
    return (100.0 * (total - uniq) / uniq if uniq else 0.0), n, len(seen), total


def op_accounting(rows, receipts):
    """Per op id: exactly one receipt line and one `tag` row per state change. -> the ops that break it."""
    bad, by, tags = [], {}, {}
    for r in receipts:
        if r.get("op_id") and not r.get("follow_up"):              # a follow-up measures; no state changed
            by.setdefault(r["op_id"], []).append(str(r.get("outcome")).split(" ")[0])
    for r in rows:
        m = re.search(r"op_id=([^;]+)", r["note"] or "") if r["event"] == "tag" else None
        if m:
            tags[m.group(1)] = tags.get(m.group(1), 0) + 1
    for oid in set(by) | set(tags):
        outs = by.get(oid, [])
        final_last = outs and outs[-1] != "queued" and outs[:-1] in ([], ["queued"])
        if not final_last or tags.get(oid, 0) != len(outs):
            bad.append((oid, outs, tags.get(oid, 0)))
    return bad, len(by)


def index_chars(raw):
    """The index section of an injected body's summary, in chars (0: no prefix)."""
    msgs = json.loads(raw).get("messages") or [{}]
    c = msgs[0].get("content")
    return len(c) - c.find("=== ARCHIVED TURNS") if isinstance(c, str) and "→ archive_" in c else 0


# ---- the slab ---------------------------------------------------------------------------------------
def slab_run(root, name, cfg, tags, tree=REPO):
    """The whole replay. -> everything recorded."""
    N, trig, targ = cfg["requests"], cfg["trigger"], cfg["target"]
    big = trig >= 400000
    ks = Path(root) / f"{name}-kill-switch"
    block = mn.block(ks, set_op_max_per_window=1000, capacity_margin_tokens=20000 if big else 1000)
    up = Up()
    d = Driver(root, name, block if tags else None, up, trig, targ, tree=tree)
    pad = max(0, (cfg["frame_chars"] - 20000) // 187)
    tools = [{"name": f"tool{i}", "description": "d" * pad, "input_schema": {"type": "object", "properties": {}}}
             for i in range(187)]
    system = "s" * 20000 if big else "sys"
    page = 3000 if big else 400                                    # chars of one table read
    sess = "load-main"
    o = {"d": d, "up": up, "ops": [], "ks": None, "trigger": trig, "session": sess, "index": []}
    hist = [mn.u("SETZERO start"), asst("ok")]
    hist += mn.GUIDE
    for i in range(cfg["pins"]):
        hist += table_group(10000 + i, beacon=f"LPIN{i:02d}X", chars=200)
    for i in range(cfg["priority"]):
        hist += table_group(11000 + i, beacon=f"LPRIO{i}X", chars=200)
    n = 0

    def filler(k, chars=page):
        nonlocal hist, n
        for _ in range(k):
            hist += table_group(n, beacon=f"W{n:05d}X", chars=chars)
            n += 1
    est = lambda: len(json.dumps(hist)) // 4 + cfg["frame_chars"] // 4                  # noqa: E731
    while est() < trig * 0.80:
        filler(20 if big else 5)
    for s in range(cfg["sets"]):                                   # in the newest part: still in the tail for a while
        for i in range(10):
            hist += table_group(12000 + 100 * s + i, beacon=f"LSET{s}X", chars=page)
        filler(3)
    while est() < trig * 0.95:
        filler(1)
    hist += [mn.u("go")]
    others = {"second": ("load-two", None, tools), "agent-c": (sess, "agent-c", tools[:60]),
              "agent-d": (sess, "agent-d", tools[:60])}
    oh = {k: [mn.u(f"{k} starts"), asst("ok")] + [m for i in range(20) for m in table_group(
        20000 + 1000 * j + i, beacon=f"O{j}-{i}X", chars=400)] + [mn.u("go")] for j, k in enumerate(others)}

    def main():
        d.send("main", hist, sess, tools=tools, system=system)

    d.typed_in = sess
    main()                                                         # the full starting history: RSS is counted from here
    o["rss0"] = d.rss_mb()
    ids = []
    for args in ([("pin", "--grep", f"LPIN{i:02d}X") for i in range(cfg["pins"])]
                 + [("add", "priority", "--grep", f"LPRIO{i}X") for i in range(cfg["priority"])]
                 + [("add", f"load{s}", "--grep", f"LSET{s}X") for s in range(cfg["sets"])]
                 + [("add", "for:heartbeat", "--grep", "PILOTS-GUIDE")]):
        ids.append(d.cli(*args))
    prog, stop, extra = {"i": 0}, threading.Event(), []

    def appender():
        for k in range(cfg["spool_ops_concurrent"]):
            while prog["i"] < (k + 0.5) * N / cfg["spool_ops_concurrent"]:
                if stop.wait(0.02):
                    return
            extra.append(d.cli("add", f"note{k % 5}", "--grep", f"LPRIO{k % 5}X" if cfg["priority"] > k % 5 else "SETZERO"))
    th = threading.Thread(target=appender, daemon=True)
    th.start()
    turn_i, per = 0, round(100 / cfg["ring_pct"])
    names = list(others)
    for i in range(1, N):
        prog["i"] = i
        if tags and i == cfg["kill_switch_on_at"]:
            ks.touch()
            o["ks"] = [len(d.rows()), None]
        if tags and i == cfg["kill_switch_off_at"]:
            ks.unlink()
            o["ks"][1] = len(d.rows())
        if i % cfg["set_cycle_requests"] == 0:
            c = i // cfg["set_cycle_requests"]
            for s in range(cfg["sets"]):
                ids.append(d.cli("ka-thunk" if (c + s) % 2 else "re-thunk", f"load{s}"))
        if i % 10 in (3, 6, 9):
            k = names[(i % 10) // 3 - 1]
            s_, ag, tl = others[k]
            oh[k] += [asst(f"done {i}")] + table_group(30000 + i, beacon=f"OT{i}X", chars=200) + [mn.u("go")]
            d.send(k, oh[k], s_, agent=ag, tools=tl)
            continue
        turn_i += 1
        hist += [asst(f"done {i}")]
        if i % cfg["minimal_every_requests"] == 0:
            hist += [mn.u(mn.KA)]
            main()
            o["n_ka"] = o.get("n_ka", 0) + 1
            continue
        if turn_i % per == 0:
            hist += fx.ring_group(f"17971388{i:08d}")
            o["n_ring"] = o.get("n_ring", 0) + 1
        filler(1)
        hist += [mn.u(f"go {i}")]
        main()
        if not big or i % 10 == 0:
            o["index"].append(index_chars(up.last))
    o["elapsed"] = time.monotonic() - d.t0
    stop.set()
    th.join(timeout=120)
    o["ids"], o["extra"] = ids, extra
    o["rss1"] = d.rss_mb()
    tp.wait_until(lambda: not (d.data / "tags.ops.jsonl.consuming").exists(), timeout=5)
    # A curation the last requests started writes its row when it ends: give it the time to.
    tp.wait_until(lambda: not over_trigger_silent(d.rows(), trig, sess)[0], timeout=30)
    o["rows"], o["receipts"] = d.rows(), d.receipts()
    o["growth"] = archive_growth(d.data)
    o["health"] = tp.health(d.px.port)
    o["n"] = len(d.lat)
    d.px.stop()
    up.server.shutdown()
    return o


def report(o, label):
    d, rows = o["d"], o["rows"]
    ev = {}
    for r in rows:
        ev[r["event"]] = ev.get(r["event"], 0) + 1
    print(f"  {label}: {o['n']} requests in {o['elapsed']:.0f} s ({o.get('n_ring', 0)} rings, {o.get('n_ka', 0)} keepalives); "
          f"p50 {pct(d.lat, 50):.1f} ms, p99 {pct(d.lat, 99):.1f} ms, max {max(d.lat):.1f} ms; RSS {o['rss0'] or 0:.0f} -> "
          f"{o['rss1'] or 0:.0f} MB; rows {ev}")


def judge(o, base=None):
    """The counting thresholds, each a check; p99 only against a baseline; index and flush never counted."""
    d, rows = o["d"], o["rows"]
    check(f"every request answered 200 ({o['n']})", not d.bad, d.bad[:5])
    if base is not None:
        p, lim = pct(d.lat, 99), base["p99_ms"] + TH["p99_over_baseline_ms"]["max"]
        check(f"T26/T42 p99 {p:.1f} ms <= baseline {base['p99_ms']:.1f} + {TH['p99_over_baseline_ms']['max']} ms "
              f"(p50 {pct(d.lat, 50):.1f} vs {base['p50_ms']:.1f})", p <= lim, (p, lim))
    g = counter_gaps(rows)
    check(f"T26 row-counter gaps: {g} (<= {TH['row_counter_gaps']['max']}) over {len(rows)} rows",
          g <= TH["row_counter_gaps"]["max"], g)
    silent, over = over_trigger_silent(rows, o["trigger"], o["session"])
    check(f"T26 every over-trigger request has a curation, gate or tag row: {len(silent)} of {over} without",
          over > 0 and len(silent) <= TH["over_trigger_requests_without_a_row"]["max"], silent[:10])
    pc, n, u, chars = o["growth"]
    check(f"T26 archive growth over raw: {pc:.2f}% (<= {TH['archive_growth_over_raw_pct']['max']}%): {n} records, {u} "
          f"distinct, {chars:,} content chars", n > 0 and pc <= TH["archive_growth_over_raw_pct"]["max"], (pc, n, u))
    check(f"T26 tags.json peaked at {d.max_side:,} bytes (<= {TH['tags_json_bytes']['max']:,})",
          0 < d.max_side <= TH["tags_json_bytes"]["max"], d.max_side)
    if o["rss0"] is not None:
        gr = o["rss1"] - o["rss0"]
        check(f"T26 RSS growth {gr:+.1f} MB (<= {TH['rss_growth_mb']['max']})"
              + (f"; the baseline's own on this slab {base['rss_growth_mb']:+.1f} MB" if base else ""),
              gr <= TH["rss_growth_mb"]["max"], (o["rss0"], o["rss1"]))
    lock = [r["note"] for r in rows if r["event"] == "alarm" and "kind=thrash" in r["note"].split("; ")]
    check(f"T26 thrash lockouts: {len(lock)} (<= {TH['thrash_lockouts']['max']})", len(lock) <= TH["thrash_lockouts"]["max"]
          and not o["health"].get("curation_locked_out"), lock[:2])
    bad, nops = op_accounting(rows, o["receipts"])
    asked = [i for i in o["ids"] + o["extra"]]
    check(f"T26 one tag row and one receipt line per state change: {len(bad)} of {nops} ops break it; every one of the "
          f"{len(asked)} ops issued was decided or is still in the spool", not bad and None not in asked and nops >= len(asked) - 2,
          (bad[:3], nops, len(asked), asked.count(None)))
    main_rows = [r for r in rows if r["event"] == "request" and r["stream"] == "main" and r["session"] == o["session"]]
    mins = [r for r in rows if r["event"] == "request" and (r["stream"] or "").startswith("main:minimal:")]
    side = {r["stream"] for r in rows if r["event"] == "request"}
    check(f"the slab did what it says: {sum(1 for r in rows if r['event'] == 'curation')} curation(s), {len(mins)} minimal "
          f"requests of {o.get('n_ka', 0)} keepalives, {sum(1 for r in rows if 'op=discard' in (r['note'] or ''))} rings "
          f"discarded, {len(main_rows)} main rows, set moves applied, streams {sorted(side)}",
          any(r["event"] == "curation" for r in rows) and mins and any("op=discard" in (r["note"] or "") for r in rows)
          and any("op=ka-thunk" in r["note"] and "outcome=applied" in r["note"] for r in rows if r["event"] == "tag")
          and any("op=re-thunk" in r["note"] and "outcome=applied" in r["note"] for r in rows if r["event"] == "tag"))
    if o["ks"] and o["ks"][1]:
        a, b = o["ks"]
        win = [r for r in rows[a:b] if r in main_rows]
        after = [r for r in rows[b:] if r in main_rows][:2]
        check(f"the kill switch under load: none of the {len(win)} main requests in its window carries an overlay, and one of "
              "the two after it does", win and not any("_est=" in r["note"] for r in win)
              and any("_est=" in r["note"] for r in after), ([r["note"] for r in win if "_est=" in r["note"]][:2],
                                                            [r["note"] for r in after]))
    peak = max(o["index"] or [0])
    if TH["index_max_chars"]["max"] is None:
        print(f"  NO VERDICT (not counted): T26 pointer-index bound: peak {peak:,} chars; thresholds.json has no bound until "
              "the one declared calibration run of the longevity rig has set it")
    else:
        check(f"T26 pointer index peaked at {peak:,} chars (<= {TH['index_max_chars']['max']:,})",
              0 < peak <= TH["index_max_chars"]["max"], peak)
    per = TH["sidecar_flush_min_seconds_per_owner"]["min"]
    # Writes no row explains: one per 30 s for the ledger, and the decisions that leave no row of their own: a
    # kind's first fire (3 kinds can fire here), and per curation its landing (every swept member's state) and the
    # reconcile that ends it.
    n_cur = sum(1 for r in rows if r["event"] == "curation")
    allow = 1 + int(o["elapsed"] // per) + 3 + 2 * n_cur
    check(f"T26 sidecar: {len(d.quiet)} of {o['n']} requests rewrote tags.json with no decision in their rows (<= {allow}: one "
          f"per {per} s, 3 first fires, 2 per curation of {n_cur})", len(d.quiet) <= allow, d.quiet[:20])
    w = d.writes.get("main", 0)
    return check.finding(f"T26 sidecar flushes <= 1 per {per} s per owner, DECISIONS COUNTED TOO: main owner {w} writes in {o['elapsed']:.0f} s "
                         f"(allowed {1 + int(o['elapsed'] // per)})", w <= 1 + o["elapsed"] // per,
                         f"writes seen after a request, by owner: {d.writes}; one every {o['elapsed'] / max(w, 1):.2f} s")


# ---- the flush rate on a quiet conversation -----------------------------------------------------------
REPLACED = "            os.replace(tmp, self.path)\n            self._dirty = False\n"
COUNTED = REPLACED + ('            with open(self.path + ".writes", "a", encoding="utf-8") as _wf:  # INSTRUMENT: who wrote\n'
                      '                _wf.write(__import__("sys")._getframe(1).f_code.co_name + "\\n")\n')


def quiet(root, name, tree, n=8):
    """A real proxy that writes down each replacement of tags.json and its caller. n requests per stretch:
    main ones that grow the history, identical resends, an agent's; then the same with ONE set in the
    sidecar. No rule fires; the one op (that set) is applied between the stretches."""
    up = Up()
    d = Driver(root, name, mn.block(Path(root) / "quiet-ks"), up, 800000, 600000, tree=tree)
    log = d.data / "tags.json.writes"
    hist = [m for i in range(10) for m in table_group(40000 + i, beacon=f"Q{i}X", chars=400)] + [mn.u("go")]
    ah = [mn.u("agent"), asst("ok")] + [m for i in range(4) for m in table_group(42000 + i, chars=200)] + [mn.u("go")]
    out, k = {"n": n}, 0

    def stretch(key, step):
        seen = len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0
        t = time.monotonic()
        for _ in range(n):
            step()
        who = {}
        for w in (log.read_text(encoding="utf-8").splitlines() if log.exists() else [])[seen:]:
            who[w] = who.get(w, 0) + 1
        out[key] = {"writes": sum(who.values()), "by": who, "secs": round(time.monotonic() - t, 1)}

    def grow():
        nonlocal hist, k
        k += 1
        hist += [asst("ok")] + table_group(41000 + k, beacon=f"QT{k}X", chars=200) + [mn.u(f"go {k}")]
        d.send("main", hist, "quiet")

    def agent():
        nonlocal ah, k
        k += 1
        ah += [asst("ok"), mn.u(f"go {k}")]
        d.send("agent", ah, "quiet", agent="a1")

    def resend():
        d.send("main", hist, "quiet")
    grow()
    stretch("main", grow)
    stretch("resend", resend)
    stretch("agent", agent)
    out["op"] = d.cli("add", "one", "--grep", "Q0X")
    grow()
    grow()
    stretch("main, one set", grow)
    stretch("agent, one set", agent)
    out.update(bad=d.bad, bytes=d.max_side)
    d.px.stop()
    up.server.shutdown()
    return out


def flush_section(root):
    print("F the flush rate on a quiet conversation (each replacement of tags.json counted inside the proxy, with its caller)")
    itree, p1 = tp.plant_tree(root, "count-writes", {"proxy/ferry_tags.py": [(REPLACED, COUNTED)]})
    btree, sha, _i = tp.history_tree(root, "before-view-file", "VIEW_NAME", "proxy/ferry_tags.py")
    f = (btree or itree) / "proxy" / "ferry_tags.py"
    src = f.read_text(encoding="utf-8")
    p2 = src.count(REPLACED)                                       # the same instrument in the tree from history
    f.write_text(src.replace(REPLACED, COUNTED), encoding="utf-8")
    q, c = quiet(root, "quiet", itree), quiet(root, "quiet-before", btree or itree)
    keys = [k for k in q if isinstance(q[k], dict)]
    for k in keys:
        print(f"  {k}: {q[k]['writes']} writes in {q['n']} requests, {q[k]['secs']} s {q[k]['by'] or ''}; before the view "
              f"file ({sha[:10]}): {c[k]['writes']} {c[k]['by'] or ''}")
    check("flush setup: a before-tree from history; every request of both runs answered 200; the instrument's site occurs "
          "exactly once in each; the set was queued",
          btree is not None and not p1 and p2 == 1 and not q["bad"] and not c["bad"] and q["op"] and c["op"],
          (sha, p1, p2, q["bad"], c["bad"]))

    def over(x, ks_):
        return [k for k in ks_ if x[k]["writes"] > 1 + x[k]["secs"] // 30]
    check("T26 `sidecar flushes <= 1 per 30 s per owner`, on every stretch of a quiet conversation: main growing, resends, "
          "an agent, and both again with a set in the sidecar", not over(q, keys),
          "; ".join(f"{k}: {q[k]['writes']} in {q[k]['secs']} s {q[k]['by']}" for k in over(q, keys)))
    check("CONTROL (must FAIL it): the tree from history rewrites tags.json on every request that grows the history, and with "
          "a set there twice for main and once for an agent",
          {"main", "main, one set", "agent, one set"} <= set(over(c, keys)), {k: c[k] for k in keys})


# ---- the three modes ------------------------------------------------------------------------------------
def commit_of(tree):
    r = subprocess.run(["git", "-C", str(tree), "rev-parse", "HEAD"], capture_output=True, text=True)
    return r.stdout.strip() or "?"


def main_baseline(root):
    print(f"BASELINE (T42): the full slab, NO tags block, proxy from {A.tree} at {commit_of(A.tree)[:10]}")
    BASEFILE.parent.mkdir(parents=True, exist_ok=True)
    BASEFILE.unlink(missing_ok=True)                               # a run that dies leaves no baseline
    o = slab_run(root, "baseline", CFG["slab"], tags=False, tree=Path(A.tree))
    report(o, "baseline")
    d = o["d"]
    ok = check(f"every request answered 200 ({o['n']} of {CFG['slab']['requests']})",
               not d.bad and o["n"] == CFG["slab"]["requests"], d.bad[:5])
    ok = check("no tags layer in the path: no tag row, no tags.json", not any(r["event"] == "tag" for r in o["rows"])
               and d.max_side == 0) and ok
    ok = check("the slab crossed the trigger: at least one curation", any(r["event"] == "curation" for r in o["rows"])) and ok
    BASEFILE.write_text(json.dumps({
        "ok": bool(ok), "p50_ms": round(pct(d.lat, 50), 3), "p99_ms": round(pct(d.lat, 99), 3), "n": o["n"],
        "rss_growth_mb": round((o["rss1"] or 0) - (o["rss0"] or 0), 1), "commit": commit_of(A.tree), "box": box(),
        "slab": slab_id(), "date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, indent=1) + "\n", encoding="utf-8")
    print(f"  wrote {BASEFILE}")


def main_full(root, base):
    print(f"FULL (T26): the {CFG['slab']['requests']}-request replay, tags on, against the baseline of {base['date']} "
          f"({base['commit'][:10]}, p99 {base['p99_ms']:.1f} ms)")
    o = slab_run(root, "full", CFG["slab"], tags=True)
    report(o, "tags on")
    flush_ok = judge(o, base)
    print(f"\nT26 on this box: {'every threshold holds' if flush_ok and not check.failed else 'NOT TRUE as the card words it'}"
          + ("" if flush_ok else "; the flush clause does not hold (the finding above)")
          + ("" if TH["index_max_chars"]["max"] is not None else "; the index bound has no verdict yet"))


SLEEP = "        messages = payload.get(\"messages\", [])\n        is_streaming = payload.get(\"stream\", False)\n"


def main_short(root):
    s = CFG["short"]
    N = s["requests"]
    cfg = dict(CFG["slab"], requests=N, trigger=s["trigger"], target=s["target"], frame_chars=20000,
               set_cycle_requests=N // 5, pins=4, priority=2, minimal_every_requests=20, spool_ops_concurrent=5,
               kill_switch_on_at=N * 5 // 10 + 1, kill_switch_off_at=N * 6 // 10 + 1)
    print(f"SHORT RUN: {N} requests on a {s['trigger']:,}/{s['target']:,} slab, not the card's "
          f"{CFG['slab']['requests']:,} on {CFG['slab']['trigger']:,}/{CFG['slab']['target']:,}. It proves the suite and the "
          "counting rules on a small slab; it is NOT a verdict on T26 (run --baseline, then --full).")
    o = slab_run(root, "short", cfg, tags=True)
    report(o, "tags on")
    judge(o)
    print("  latency above is printed, not judged: this run has no baseline of its slab")
    flush_section(root)

    print("CONTROLS")
    r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--full", "--baseline-file", str(root / "none.json")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    check("CONTROL (T42): --full with no baseline file is NO VERDICT, exit 3, and no summary line",
          r.returncode == 3 and "NO VERDICT" in r.stdout and " passed, " not in r.stdout, (r.returncode, r.stdout[-300:]))
    good = {"ok": True, "p50_ms": 1.0, "p99_ms": 2.0, "box": box(), "slab": slab_id()}
    alts = {"failed": dict(good, ok=False), "another box": dict(good, box={"host": "elsewhere", "cpus": 1}),
            "another slab": dict(good, slab="0" * 16)}
    res = {}
    for k, b in dict(alts, same=good).items():
        f = root / f"base-{k.replace(' ', '-')}.json"
        f.write_text(json.dumps(b), encoding="utf-8")
        res[k] = load_baseline(f)[0] is not None
    check("CONTROL (T42): a failed baseline, another box's and another slab's are refused; this box's is taken",
          res == {"failed": False, "another box": False, "another slab": False, "same": True}, res)
    tree, prob = tp.plant_tree(root, "plant-sleep", {"proxy/server.py": [
        (SLEEP, "        time.sleep(0.2)  # PLANTED\n" + SLEEP)]})
    lat = {}
    for k, t in (("unplanted", REPO), ("planted", tree)):
        up = Up()
        dd = Driver(root, f"sleep-{k}", None, up, 800000, 600000, tree=t)
        for i in range(6):
            dd.send("x", [mn.u("a"), asst("b"), mn.u(f"c {i}")], "sleep")
        lat[k] = pct(dd.lat[1:], 99)
        dd.px.stop()
        up.server.shutdown()
    X = TH["p99_over_baseline_ms"]["max"]
    check(f"CONTROL (must FAIL the p99 rule): a planted 200 ms in the handler: {lat['planted']:.0f} ms against its unplanted "
          f"baseline's {lat['unplanted']:.0f} + {X}", not prob and lat["planted"] > lat["unplanted"] + X, (prob, lat))
    rows = o["rows"]
    check("CONTROL (must FAIL the counter rule): one row taken out of the file is one gap",
          counter_gaps(rows[:6] + rows[7:]) == 1)
    quietened = [x for x in rows if x["event"] not in ("curation", "gate", "tag")]
    check("CONTROL (must FAIL the over-trigger rule): the same rows without curation, gate and tag rows leave every "
          "over-trigger request silent", len(over_trigger_silent(quietened, o["trigger"], o["session"])[0])
          == over_trigger_silent(rows, o["trigger"], o["session"])[1] > 0)
    twice = root / "twice" / "archive"
    twice.mkdir(parents=True)
    for f in (o["d"].data / "archive").glob("archive_*.jsonl"):
        t_ = f.read_text(encoding="utf-8")
        (twice / f.name).write_text(t_ + t_, encoding="utf-8")
    check("CONTROL (must FAIL the archive rule): every record written twice is >= 100% growth",
          archive_growth(root / "twice")[0] >= 100.0, archive_growth(root / "twice"))
    dup = next(r_ for r_ in o["receipts"] if r_.get("op_id") and str(r_.get("outcome")) == "applied")
    check("CONTROL (must FAIL the accounting rule): one receipt line written twice is caught",
          len(op_accounting(rows, o["receipts"] + [dup])[0]) == 1)


if __name__ == "__main__":
    base = None
    if A.full:
        base, why = load_baseline(BASEFILE)
        if base is None:
            print(f"NO VERDICT (T42): {why}")
            sys.exit(3)
    t_start = time.monotonic()
    root = Path(tempfile.mkdtemp(prefix="ferry-tags-load-"))
    try:
        if A.baseline:
            main_baseline(root)
        elif A.full:
            main_full(root, base)
        else:
            main_short(root)
    except tp.CouldNotLook as e:
        print(f"COULD-NOT-LOOK: {e}")
        tp.stop_all(PROCS)
        sys.exit(3)
    finally:
        tp.stop_all(PROCS)
        if check.failed or A.keep:
            print(f"(kept {root} for inspection: {check.failed} failed)")
        else:
            shutil.rmtree(root, ignore_errors=True)
    if not (A.baseline or A.full):
        print(f"  (a SHORT run, {time.monotonic() - t_start:.0f} s: not T26's verdict)")
    print(f"\n{check.passed} passed, {check.failed} failed")
    sys.exit(1 if check.failed else 0)
