"""A stand-in for Ferry's tags endpoints, for the K rows only: python3 _stub_tags_ferry.py <config.json>
config: {"view": <ferry-tags-view/1 body> | null (-> 404), "view_status": 200, "health": <body> | null (-> 404)}
GET /tags/view, GET /health, GET /quit. Prints http://127.0.0.1:PORT on stdout. SYNTHETIC data only."""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

with open(sys.argv[1]) as f:
    CFG = json.load(f)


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
        if self.path == "/tags/view":
            v = CFG.get("view")
            return self._send(v, CFG.get("view_status", 200)) if v is not None else self._send({"error": "not found"}, 404)
        if self.path == "/health":
            h = CFG.get("health")
            return self._send(h) if h is not None else self._send({"error": "not found"}, 404)
        if self.path == "/quit":
            self._send({"bye": True})
            threading.Thread(target=lambda: (time.sleep(0.2), os._exit(0))).start()
            return
        self._send({"error": "not found"}, 404)


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
print("http://127.0.0.1:%d" % srv.server_address[1], flush=True)
srv.serve_forever()
