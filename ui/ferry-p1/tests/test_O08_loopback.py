"""O8 -- Loopback by default; non-loopback refused without --allow-remote.

1. No --bind: the server prints http://127.0.0.1:PORT/ and answers there; on this host's non-loopback
   address the port has no listener.
2. --bind <this host's non-loopback address> (a tailnet/LAN IP; else 0.0.0.0), no --allow-remote:
   the process exits non-zero within 10 s and nothing listens on that address:port.
(--allow-remote itself is not exercised: it would expose a listener.)
CONTROL O8: every --bind treated as loopback.
"""
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest

import fixture as F


def non_loopback_ip():
    try:
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=5).stdout.split()
    except Exception:
        out = []
    for ip in out:
        if ":" not in ip and not ip.startswith("127."):
            return ip
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        if not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return "0.0.0.0"


def launch(args):
    home = tempfile.mkdtemp(prefix="obs-proof-home-")
    env = {k: v for k, v in os.environ.items() if not k.startswith("FERRY_UI_")}
    env["HOME"] = home
    prog = F.CONTROL_SERVER if F.control() else F.SERVER
    data = os.path.join(home, "ferry-data")
    os.makedirs(data)
    return subprocess.Popen([sys.executable, prog, "--data-dir", data, "--profile", "", "--quiet"] + args,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env), home


def stop(p, home):
    if p.poll() is None:
        p.terminate()
        p.wait(10)
    p.stdout.close()
    p.stderr.close()
    import shutil
    shutil.rmtree(home, ignore_errors=True)


class O8Loopback(unittest.TestCase):
    def test_default_is_loopback(self):
        ip = non_loopback_ip()
        port = F.free_port()
        p, home = launch(["--port", str(port)])
        try:
            line = p.stdout.readline()
            self.assertRegex(line, r"^http://127\.0\.0\.1:%d/" % port)
            self.assertTrue(F.port_open("127.0.0.1", port))
            remote = F.port_open(ip, port) if ip != "0.0.0.0" else False
            print("O8 default: URL %s; listening on %s:%d: %s" % (line.strip().replace(str(port), "PORT"), ip, port, remote))
            self.assertFalse(remote, "the default bind is reachable on a non-loopback address")
        finally:
            stop(p, home)

    def test_non_loopback_refused_without_flag(self):
        ip = non_loopback_ip()
        port = F.free_port()
        p, home = launch(["--bind", ip, "--port", str(port)])
        try:
            try:
                rc = p.wait(10)
            except subprocess.TimeoutExpired:
                rc = None
            listening = F.port_open(ip if ip != "0.0.0.0" else "127.0.0.1", port)
            print("O8 --bind %s without --allow-remote: exit %s, listener %s" % (ip, rc, listening))
            self.assertIsNotNone(rc, "the server kept running on a non-loopback bind")
            self.assertNotEqual(rc, 0)
            self.assertFalse(listening)
        finally:
            stop(p, home)


if __name__ == "__main__":
    unittest.main()
