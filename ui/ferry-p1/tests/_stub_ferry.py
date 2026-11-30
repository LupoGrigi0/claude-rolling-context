"""A stand-in for Ferry, for O15 only: python3 _stub_ferry.py <data-dir>
GET /health -> a Ferry-shaped health JSON; POST /v1/messages -> appends one `request` row to <data-dir>/metrics.csv
(like Ferry does for each request it forwards); GET /quit -> exits. Prints http://127.0.0.1:PORT on stdout."""
import csv
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DATA = sys.argv[1]
N = [0]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/health":
            return self._send({"status": "ok", "enabled": True, "curation_mode": "ferry", "trigger_tokens": 800000,
                               "target_tokens": 600000, "compression_count": 0, "pid": os.getpid()})
        if self.path == "/quit":
            self._send({"bye": True})
            threading.Thread(target=lambda: (time.sleep(0.2), os._exit(0))).start()
            return
        self._send({"error": "not found"}, 404)

    def do_POST(self):
        if self.path != "/v1/messages":
            return self._send({"error": "not found"}, 404)
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        N[0] += 1
        p = os.path.join(DATA, "metrics.csv")
        with open(p, "a", newline="") as f:
            csv.writer(f).writerow([time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()), "request", "",
                                    str(100000 + N[0]), "", "", "", "", "", "claude-test", "", "", str(1000 + N[0])])
        self._send({"ok": True, "n": N[0]})


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
print("http://127.0.0.1:%d" % srv.server_address[1], flush=True)
srv.serve_forever()
