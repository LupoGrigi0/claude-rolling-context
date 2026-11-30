"""v0.5 main-chain correctness (spec 43 C, ship card O3). stdlib unittest; SYNTHETIC fixtures only.

    python3 -m unittest discover -s ui/ferry-p1/tests -v

Forge's case (2026-11-29/30): after a curation, the first 'injected' request was Claude Code's
post-turn full-history SIDE call, not the mind's main loop, so the page read "relief in 3 min" where the
transcript said 10. With Ferry's `stream` column the injected side call must show as "injected into a
non-main call", the curated request must be the stream == "main" one, and the transcript must agree.
The CONTROL runs the same rows with no stream column: the old rule picks the side call (it can fail).
"""
import csv
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
UI = os.path.dirname(HERE)
SERVER = os.path.join(UI, "server.py")
sys.path.insert(0, UI)
import server  # noqa: E402

T0 = 1795996800.0          # 2026-11-30T00:00:00Z
MODEL = "claude-test"


def iso(t):
    import datetime
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def metrics_rows(with_stream=True):
    """Five main readings climbing, a curation, then Forge's shape: an injected SIDE call 60 s after the
    curation (same model, full history), then the real injected main request 600 s after."""
    rows, seq = [], 0

    def req(t, ctx, note, stream):
        nonlocal seq
        seq += 1
        r = {"ts_iso": iso(t), "event": "request", "context_tokens": str(ctx), "model": MODEL,
             "note": note, "seq": str(seq)}
        if with_stream:
            r["stream"] = stream
            r["session"] = "s-synthetic"
        rows.append(r)
    seq += 1
    rows.append({"ts_iso": iso(T0), "event": "proxy_start", "note": "mode=ferry, trigger=800000, target=600000",
                 "seq": str(seq)})
    for k in range(5):
        req(T0 + 60 * (k + 1), 700000 + 25000 * k, "", "main")
    seq += 1
    rows.append({"ts_iso": iso(T0 + 400), "event": "curation", "cycle": "1", "context_tokens": "810000",
                 "tokens_evicted": "250000", "seq": str(seq)})
    req(T0 + 460, 560000, "injected", "side")          # the post-turn full-history side call
    req(T0 + 1000, 555000, "injected", "main")         # the mind's own next turn: the real relief
    req(T0 + 1060, 580000, "", "main")
    return rows


def write_metrics(path, with_stream=True):
    cols = list(server.EXPECTED_COLUMNS) + (["session", "stream"] if with_stream else [])
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in metrics_rows(with_stream):
            w.writerow({c: r.get(c, "") for c in cols})


def witness(main_only=True):
    """The transcript's main loop: the five climbing readings and the real relief at +1000 s (the reply
    lands a few seconds after the request). The side call is NOT on the main loop."""
    pts = [(T0 + 60 * (k + 1) + 4, 700000 + 25000 * k) for k in range(5)]
    pts += [(T0 + 1004, 555000), (T0 + 1064, 580000)]
    return pts


def series(with_stream=True, wit=None):
    tmp = tempfile.mkdtemp(prefix="obs-mainchain-")
    try:
        p = os.path.join(tmp, "metrics.csv")
        write_metrics(p, with_stream)
        m = server.MetricsSource(p).load()
        return server.build_series(m, witness=wit)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class MainChain(unittest.TestCase):
    def test_stream_column_puts_side_injection_off_the_chain(self):
        s = series(True, witness())
        c = s["curations"][0]
        self.assertEqual(c["curated_request"]["t"], T0 + 1000, "curated request must be the stream==main one")
        self.assertEqual(c["curated_request_basis"], "stream column: main")
        self.assertEqual(c["injected_non_main"], 1)
        self.assertEqual(c["first_injected_non_main"]["stream"], "side")
        self.assertEqual(c["next_main"]["t"], T0 + 1000, "next main must skip the side call")
        self.assertEqual(s["counts"]["non_main_by_stream_column"], {"side": 1})
        self.assertEqual(s["columns"]["unknown"], [], "stream/session are understood, not unknown")
        self.assertTrue(all(p[6] == "main" for p in s["main"]))

    def test_witness_agrees_and_no_disagreement(self):
        c = series(True, witness())["curations"][0]
        self.assertEqual(c["witness"]["curated_request"]["verdict"], "witnessed")
        self.assertEqual(c["witness"]["next_main"]["verdict"], "witnessed")
        self.assertEqual(c["witness"]["first_injected_non_main"]["verdict"], "not_witnessed")
        self.assertEqual(c["witness_disagreements"], [])

    def test_disagreement_is_surfaced(self):
        # the transcript does NOT have the +1000 s call: Ferry says main, the transcript says no
        wit = [p for p in witness() if p[0] != T0 + 1004]
        c = series(True, wit)["curations"][0]
        self.assertEqual(c["witness"]["curated_request"]["verdict"], "not_witnessed")
        self.assertTrue(any(d["field"] == "curated_request" for d in c["witness_disagreements"]))

    def test_side_injection_witnessed_is_a_disagreement(self):
        wit = sorted(witness() + [(T0 + 462, 560000)])   # the transcript's main loop DOES show it
        c = series(True, wit)["curations"][0]
        self.assertTrue(any(d["field"] == "first_injected_non_main" for d in c["witness_disagreements"]))

    def test_no_transcript_says_so(self):
        c = series(True, None)["curations"][0]
        self.assertEqual(c["witness"]["curated_request"]["verdict"], "no_witness")
        self.assertFalse(series(True, None)["witness_rule"]["available"])

    def test_control_old_rule_mislabels_the_side_call(self):
        """CONTROL (the check can fail): with no stream column the v0.2 rule takes the side call as the
        curated request and as the next main reading -- Forge's 3-minute 'relief'."""
        c = series(False, witness())["curations"][0]
        self.assertEqual(c["curated_request"]["t"], T0 + 460)
        self.assertEqual(c["next_main"]["t"], T0 + 460)
        self.assertEqual(c["injected_non_main"], 0)
        # ...and the second witness catches it even then
        self.assertEqual(c["witness"]["curated_request"]["verdict"], "not_witnessed")
        self.assertTrue(c["witness_disagreements"])


class OverHTTP(unittest.TestCase):
    """End to end: /api/v1/series from a real server process on 127.0.0.1, ephemeral port."""

    def test_series_endpoint_carries_the_verdicts(self):
        tmp = tempfile.mkdtemp(prefix="obs-mainchain-http-")
        try:
            data = os.path.join(tmp, "ferry-data")
            os.makedirs(data)
            write_metrics(os.path.join(data, "metrics.csv"))
            tr = os.path.join(tmp, "t.jsonl")
            with open(tr, "w") as f:
                for k, (t, ctx) in enumerate(witness()):
                    f.write(json.dumps({
                        "type": "assistant", "uuid": "a%d" % k, "parentUuid": None, "isSidechain": False,
                        "timestamp": iso(t), "requestId": "req_%d" % k,
                        "message": {"role": "assistant", "model": MODEL, "id": "m%d" % k,
                                    "content": [{"type": "text", "text": "synthetic"}],
                                    "usage": {"input_tokens": 0, "cache_creation_input_tokens": 0,
                                              "cache_read_input_tokens": ctx, "output_tokens": 1}}}) + "\n")
            env = {k: v for k, v in os.environ.items() if not k.startswith("FERRY_UI_")}
            env["HOME"] = tmp
            p = subprocess.Popen([sys.executable, SERVER, "--bind", "127.0.0.1", "--port", "0", "--data-dir", data,
                                  "--transcript", tr, "--profile", "", "--quiet"],
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env)
            try:
                port = int(re.search(r":(\d+)/", p.stdout.readline()).group(1))
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
                c.request("GET", "/api/v1/series")
                d = json.loads(c.getresponse().read())
                cur = d["curations"][0]
                self.assertEqual(cur["curated_request_basis"], "stream column: main")
                self.assertEqual(cur["witness"]["curated_request"]["verdict"], "witnessed")
                self.assertEqual(cur["injected_non_main"], 1)
            finally:
                p.terminate()
                p.wait(10)
                p.stdout.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
