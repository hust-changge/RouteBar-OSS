"""Offline regression tests. No application, login service or external proxy is used."""
import base64
from contextlib import ExitStack
import json
from pathlib import Path
import plistlib
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Backend"))
import lanes


class LaneTests(unittest.TestCase):
    def setUp(self):
        from vault_double import fake_vault
        fake_vault(self)
        ctx = ExitStack()
        self.addCleanup(ctx.close)
        self.temp = Path(ctx.enter_context(tempfile.TemporaryDirectory(dir="/tmp")))
        ctx.enter_context(patch.multiple(lanes, ROOT=self.temp / "Lanes",
                                         AGENTS=self.temp / "LaunchAgents", HOME=self.temp / "Legacy"))
        self.spec = dict(name="Demo", kind="socks5", host="demo.invalid", port=1024,
                         user="test-user", password="test-only", ip="1.1.1.1")

    def test_exact_exit_and_minimal_relay(self):
        (lanes.HOME / "exit").mkdir(parents=True)
        (lanes.HOME / "app-routing").mkdir()
        lanes._write(lanes.HOME / "app-routing/route.json", {"rules": [
            "DOMAIN-SUFFIX,office.example,DIRECT", "MATCH,DIRECT", "DOMAIN-SUFFIX,drop.example,Other"
        ]})
        lanes._write(lanes.HOME / "exit/config.yaml", {"proxies": [
            dict(type="socks5", server="unrelated.invalid", password="unused"),
            dict(type="anytls", server="relay.invalid", port=443, password="demo",
                 name="original", extra="do not inherit"),
        ]})
        info, cfg = lanes._configuration(dict(self.spec, relay="home"), 17900)
        self.assertEqual(info["chain"], "家宽中转 → SOCKS5")
        self.assertNotIn("unused", json.dumps(cfg))
        self.assertNotIn("extra", cfg["proxies"][1])
        self.assertEqual(cfg["proxies"][0]["dialer-proxy"], "Relay")
        self.assertFalse(cfg["allow-lan"] or cfg["tun"]["enable"] or cfg["dns"]["enable"])
        self.assertFalse(cfg["profile"]["store-selected"])
        self.assertEqual(cfg["proxy-groups"][0]["proxies"], ["REJECT", "Exit"])
        self.assertEqual(cfg["rules"][-1], "MATCH,Gate")
        self.assertIn("DOMAIN-SUFFIX,office.example,REJECT", cfg["rules"])
        self.assertNotIn("DIRECT", json.dumps(cfg))
        self.assertEqual(cfg["listeners"][0]["port"], 17901)
        self.assertEqual(cfg["listeners"][0]["listen"], "127.0.0.1")
        self.assertTrue(cfg["listeners"][0]["users"])

    def test_custom_hops(self):
        for kind, relay in (("socks5", "http"), ("http", "socks5"), ("http", "none")):
            spec = dict(self.spec, kind=kind, relay=relay, relayHost="relay.invalid",
                        relayPort=8000, relayUser="relay-user", relayPassword="relay-test")
            info, cfg = lanes._configuration(spec, 17900)
            self.assertNotIn("invalid", info["chain"])
            self.assertEqual(cfg["proxies"][0]["type"], kind)
            if relay == "none":
                self.assertNotIn("dialer-proxy", cfg["proxies"][0])
                self.assertEqual(len(cfg["proxies"]), 1)
            else:
                self.assertEqual(cfg["proxies"][1]["username"], "relay-user")
                self.assertEqual(cfg["proxies"][1]["type"], relay)

    def test_bad_spec_does_not_echo(self):
        with patch.object(lanes, "CORE", Path("/usr/bin/true")), patch.object(lanes, "_free", return_value=True):
            for bad in (dict(name=""), dict(host="https://invalid/"), dict(ip="127.0.0.1"),
                        dict(kind="direct"), dict(port=False), dict(port=65536), dict(relay="home"),
                        dict(ip="not-an-ip"), dict(user=""), dict(relay="socks5")):
                with self.subTest(fields=list(bad)), self.assertRaises(ValueError) as exc:
                    lanes.create(dict(self.spec, **bad))
                self.assertNotIn("test-only", str(exc.exception))
                self.assertNotIn("invalid", str(exc.exception))
        self.assertEqual(lanes.list_lanes(), [])

    def test_probe_requires_one_exact_address(self):
        listener = lanes._configuration(self.spec, 17900)[1]["listeners"][0]
        for reply, result in [(b"ip=1.1.1.1\nloc=ZZ\n", True), (b"ip=1.1.1.2\n", False),
                              (b"ip=1.1.1.1\nip=1.1.1.2\n", False), (b"error", False)]:
            with patch.object(lanes, "_command", return_value=reply) as run:
                self.assertIs(lanes._probe(listener, "1.1.1.1"), result)
                args, _, stdin = run.call_args.args
                self.assertNotIn(listener["users"][0]["password"], repr(args))
                self.assertIn(b"Proxy-Authorization:", stdin)
                self.assertIn("http://127.0.0.1:17901", args)
        with patch.object(lanes, "_command", side_effect=subprocess.TimeoutExpired("curl", 1)):
            self.assertFalse(lanes._probe(listener, "1.1.1.1"))

    @staticmethod
    def launchctl(args, *_):
        if args[1] == "print":
            raise subprocess.CalledProcessError(113, args)
        return b""

    def test_create_status_verify_remove(self):
        def verified(folder, token=""):
            if token:
                self.assertEqual(token, lanes._read(folder / "check"))
            lanes._status(folder, True, int(time.time()), token)
            return True

        with patch.object(lanes, "CORE", Path("/usr/bin/true")), \
                patch.object(lanes, "_command", side_effect=self.launchctl), \
                patch.object(lanes, "_free", side_effect=lambda p: p != 17901), \
                patch.object(lanes, "_wait", side_effect=verified):
            p = lanes.create(self.spec)
            self.assertEqual(p, 17902)
            folder = lanes.ROOT / str(p)
            self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
            for f in [*folder.iterdir(), lanes._job(p)]:
                self.assertEqual(f.stat().st_mode & 0o777, 0o600)
            job = plistlib.loads(lanes._job(p).read_bytes())
            self.assertNotIn("test-only", repr(job))
            self.assertIn(str(folder / "worker.py"), job["ProgramArguments"])
            with patch.object(lanes, "_running", return_value=True):
                self.assertTrue(lanes.verify(p))
                row, = lanes.list_lanes()
                self.assertTrue(row["online"])
                for hidden in ["1.1.1.1", "demo.invalid", "test-user", "test-only"]:
                    self.assertNotIn(hidden, repr(row))
                lanes._status(folder, True, int(time.time()) - 100)
                self.assertFalse(lanes.list_lanes()[0]["online"])
            lanes.remove(p)
            self.assertFalse(lanes._job(p).exists() or folder.exists())
            self.assertEqual(lanes.list_lanes(), [])

    def test_first_mismatch_unwinds_job_and_config(self):
        with patch.object(lanes, "CORE", Path("/usr/bin/true")), \
                patch.object(lanes, "_free", return_value=True), \
                patch.object(lanes, "_wait", return_value=False), \
                patch.object(lanes, "_command", side_effect=self.launchctl) as commands:
            with self.assertRaises(ValueError):
                lanes.create(self.spec)
            self.assertEqual([c.args[0][1] for c in commands.call_args_list],
                             ["print", "bootstrap", "bootout"])
            self.assertEqual(lanes.list_lanes(), [])
            self.assertFalse(any(lanes.AGENTS.iterdir()))
            self.assertFalse(list(lanes.ROOT.rglob("config.yaml")))

    def test_wake_blocks_first_then_rechecks_and_recovers(self):
        folder = self.temp
        info, cfg = lanes._configuration(self.spec, 17900)
        lanes._write(folder / "lane.json", info)
        lanes._write(folder / "config.yaml", cfg)
        control = folder / "sock"
        control.touch()
        child = Mock()
        child.poll.return_value = None
        now = [1000]
        snapshots = []

        def tick(_):
            snapshots.append(lanes._read(folder / "status")["online"])
            if len(snapshots) == 1:
                now[0] += 300
            else:
                lanes._write(folder / "check", "manual")
                now[0] += 1

        with patch.object(lanes, "_listening", return_value=True), \
                patch.object(lanes, "_probe", side_effect=[True, False, True]), \
                patch.object(lanes, "_select") as selector, \
                patch.object(lanes.time, "time", side_effect=lambda: now[0]), \
                patch.object(lanes.time, "sleep", side_effect=tick):
            lanes._supervise(folder, child, control, lambda: len(snapshots) >= 3)
            self.assertEqual(snapshots, [True, False, True])
            self.assertEqual(selector.call_args_list,
                             [call(control, b) for b in (False, True, False, False, True)])

    @unittest.skipUnless(lanes.CORE.is_file(), "requires installed mihomo")
    def test_local_only_mihomo(self):
        # A temporary core and an in-process loopback CONNECT server. Even
        # when the gate opens, the mock upstream never contacts a target.
        requests = []

        class Echo(socketserver.StreamRequestHandler):
            def handle(self):
                self.connection.settimeout(3)
                requests.append(self.rfile.readline())
                while self.rfile.readline().strip():
                    pass
                self.wfile.write(b"HTTP/1.1 200 OK\r\n\r\nverified")
                self.connection.recv(1)

        with ExitStack() as stack:
            server = stack.enter_context(socketserver.ThreadingTCPServer(("127.0.0.1", 0), Echo))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            stack.callback(server.shutdown)
            port = next(p for p in range(35000, 45000, 2) if lanes._free(p) and lanes._free(p + 1))
            spec = dict(self.spec, host="127.0.0.1", port=server.server_address[1], kind="http")
            _, cfg = lanes._configuration(spec, port)
            control = self.temp / "api"
            lanes._write(self.temp / "config.yaml", cfg)
            core = subprocess.Popen([str(lanes.CORE), "-d", str(self.temp), "-ext-ctl-unix", str(control)],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            stack.callback(core.wait, timeout=5)
            stack.callback(core.terminate)
            for _ in range(100):
                if control.exists() and lanes._listening(core.pid, port):
                    break
                time.sleep(0.05)
            else:
                self.fail("isolated core did not bind loopback listeners")

            def connect(p, target="192.0.2.10", auth=False):
                sock = stack.enter_context(socket.create_connection(("127.0.0.1", p), timeout=3))
                header = b""
                if auth:
                    password = cfg["listeners"][0]["users"][0]["password"].encode()
                    header = b"Proxy-Authorization: Basic " + base64.b64encode(b"check:" + password) + b"\r\n"
                host = target.encode() + b":444"
                sock.sendall(b"CONNECT " + host + b" HTTP/1.1\r\nHost: " + host + b"\r\n" + header + b"\r\n")
                stream = stack.enter_context(sock.makefile("rb"))
                response = stream.readline()
                while stream.readline().strip():
                    pass
                return response, stream

            self.assertEqual(connect(port)[1].read(8), b"")
            self.assertIn(b"407", connect(port + 1)[0])
            self.assertEqual(requests, [])
            self.assertEqual(connect(port + 1, auth=True)[1].read(8), b"verified")
            lanes._select(control, True)
            self.assertEqual(connect(port, "192.168.2.2")[1].read(8), b"")
            self.assertEqual(connect(port, "service.internal")[1].read(8), b"")
            stream = connect(port)[1]
            self.assertEqual(stream.read(8), b"verified")
            lanes._select(control, False)
            self.assertEqual(stream.read(1), b"")
            self.assertEqual(connect(port)[1].read(8), b"")
            self.assertEqual(len(requests), 2)


if __name__ == "__main__":
    unittest.main()
