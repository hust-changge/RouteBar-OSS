"""Failover and in-memory startup tests. Use local test doubles, never the user's proxies."""
import base64
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import socket
import socketserver
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "Backend"))
import lanes
import relay
import subscriptions
import vault
from vault_double import fake_vault

ENGINE = PROJECT / "build/Engine/mihomo"


class Relays(unittest.TestCase):
    def setUp(self):
        fake_vault(self)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.temp = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir="/tmp")))
        self.stack.enter_context(patch.multiple(lanes, ROOT=self.temp / "Lanes",
                                                AGENTS=self.temp / "Agents", HOME=self.temp / "Old"))
        self.spec = dict(name="Chain", kind="socks5", host="exit.invalid", port=1234,
                         user="demo", password="test-only", ip="1.1.1.1",
                         relay="node", nodeID="first", backupNodeIDs=["next", "last"])
        self.nodes = {key: dict(type="anytls", name=key, password="demo", server=key + ".invalid",
                                port=443) for key in ("first", "next", "last")}
        self.stack.enter_context(patch.object(subscriptions, "node", side_effect=lambda key: self.nodes[key].copy()))

    def test_pool_changes_only_the_dialer_and_accepts_private_legacy_names(self):
        name = "Test Relay / 1"
        primary = dict(self.nodes["first"], name=name)
        final = dict(name="Home", type="socks5", server="exit.invalid", port=1080,
                     username="demo", password="test-only", **{"dialer-proxy": name})
        cfg = {"proxies": [primary, final.copy()], "listeners": [{"proxy": "Home"}],
               "profile": {"store-selected": False}, "proxy-groups": []}
        backup = dict(self.nodes["next"], type="socks5", tls=True)
        ids = relay.add_pool(cfg, [backup], "Home")
        self.assertEqual(ids, relay.pool(cfg, "Home"))
        self.assertEqual(ids, [name, "Standby1"])
        self.assertEqual(relay.home_exit(cfg), dict(final, **{"dialer-proxy": "RelayPool"}))
        self.assertEqual(cfg["proxies"][0], primary)
        self.assertEqual(backup["name"], "next")
        self.assertEqual(cfg["proxy-groups"][0]["empty-fallback"], "REJECT")
        cfg["proxy-groups"][0]["proxies"].append("DIRECT")
        with self.assertRaises(ValueError):
            relay.pool(cfg, "Home")

    def test_backup_restrictions(self):
        for change in ({"relay": "none"}, {"backupNodeIDs": "last"}, {"backupNodeIDs": ["next", "next"]},
                       {"backupNodeIDs": ["first"]}, {"backupNodeIDs": ["next", "last", "other"]}):
            with self.assertRaises(lanes._Error):
                lanes._configuration(dict(self.spec, **change), 17900)
        with self.assertRaises(lanes._Error):
            lanes._configuration(dict(name="direct", exitNodeID="first", backupNodeIDs=["last"]), 17900)
        for node, change in (("first", {"skip-cert-verify": True}), ("last", {"skip-cert-verify": True}),
                             ("next", {"type": "vless"}), ("next", {"type": "ss"}),
                             ("last", {"server": "first.invalid"}), ("last", {"dialer-proxy": "DIRECT"})):
            with patch.dict(self.nodes[node], change), self.assertRaises(lanes._Error):
                lanes._configuration(self.spec, 17900)
        self.assertTrue(relay.eligible(dict(type="vmess", tls=True)))
        self.assertFalse(relay.eligible(dict(type="vmess", tls=False)))

    def test_recheck_after_failure_does_not_repin_or_use_direct(self):
        info, cfg = lanes._configuration(self.spec, 17900)
        self.assertEqual(info["relayCount"], 3)
        self.assertEqual(cfg["proxy-groups"][0]["proxies"], ["REJECT", "Exit"])
        self.assertEqual(cfg["proxies"][0]["dialer-proxy"], relay.POOL)
        control = self.temp / "api"
        control.touch()
        child = Mock()
        child.poll.return_value = None
        now = [100]
        active = ["Relay"]
        gate = [False]
        events = []
        # OK, failed primary + wrong IP on first backup + matched second backup,
        # manual check on the second backup, all fail, first backup returns.
        replies = iter(["1.1.1.1", None, "1.1.1.2", "1.1.1.1", "1.1.1.1",
                        None, "1.1.1.2", None, "1.1.1.1"])

        def probe(_):
            value = next(replies)
            events.append(("probe", now[0], active[0], value))
            return value

        def choose(_, name):
            self.assertFalse(gate[0])
            active[0] = name

        def enable(_, allowed):
            if allowed:
                self.assertEqual(events[-1][-1], self.spec["ip"])
            gate[0] = allowed

        def tick(_):
            now[0] += 1
            if now[0] == 116:
                lanes._write(self.temp / "check", "manual")
            if now[0] == 117:
                self.assertEqual(lanes._read(self.temp / "status")["token"], "manual")
            if now[0] == 132:
                self.assertFalse(gate[0])

        with patch.object(lanes, "_listening", return_value=True), patch.object(lanes, "_select", enable), \
                patch.object(lanes, "_probe_address", probe), patch.object(relay, "select", choose), \
                patch.object(time, "time", side_effect=lambda: now[0]), patch.object(time, "sleep", tick):
            lanes._supervise(self.temp, child, control, lambda: now[0] >= 137, cfg, info["ip"])
        self.assertTrue(gate[0])
        self.assertEqual([r[1] for r in events], [100, 115, 115, 115, 116, 131, 131, 131, 136])
        self.assertEqual([r[2] for r in events],
                         ["Relay", "Relay", "Standby1", "Standby2", "Standby2", "Standby2",
                          "Relay", "Standby1", "Standby1"])
        self.assertEqual(lanes._read(self.temp / "status")["activeRelay"], 1)

    def test_wrong_selector_readback_cannot_open_gate(self):
        name = "private name"
        reply = Mock(stdout=json.dumps({"type": "Selector", "now": "other"}).encode())
        with patch.object(subprocess, "run", return_value=reply) as run, self.assertRaises(ValueError):
            relay.select(self.temp / "api", name)
        self.assertEqual(len(run.call_args_list), 2)
        self.assertNotIn(name, repr([c.args for c in run.call_args_list]))
        self.assertEqual(json.loads(run.call_args_list[0].kwargs["input"]), {"name": name})

    def test_secret_files_are_authenticated_by_lane_and_role(self):
        folder = lanes.ROOT / "17900"
        folder.mkdir(parents=True)
        info, cfg = lanes._configuration(self.spec, 17900)
        for name, obj in (("lane.json", info), ("config.yaml", cfg)):
            path = folder / name
            lanes._store(path, obj)
            self.assertEqual(lanes._read(path, require_sealed=True), obj)
            self.assertTrue(vault.is_sealed(json.loads(path.read_bytes())))
            for credential in ("test-only", "exit.invalid", "1.1.1.1", "first.invalid"):
                self.assertNotIn(credential, path.read_text())
        (folder / "config.yaml").write_bytes((folder / "lane.json").read_bytes())
        with self.assertRaises(ValueError):
            lanes._read(folder / "config.yaml", require_sealed=True)
        lanes._write(folder / "config.yaml", cfg)
        with self.assertRaises(ValueError):
            lanes._read(folder / "config.yaml", require_sealed=True)
        self.assertEqual(lanes._read(folder / "config.yaml"), cfg)  # pre-2.5 read support

    def test_unavailable_keychain_does_not_fall_back_to_plaintext(self):
        folder = lanes.ROOT / "17900"
        folder.mkdir(parents=True)
        with patch.object(vault, "seal", side_effect=vault.VaultError()) as seal, self.assertRaises(lanes._Error):
            lanes._store(folder / "config.yaml", self.spec)
        seal.assert_called_once()
        self.assertFalse((folder / "config.yaml").exists())

    def test_invalid_ciphertext_and_wrong_gate_readback_fail_closed(self):
        folder = lanes.ROOT / "17900"
        folder.mkdir(parents=True)
        with patch.object(vault, "open_sealed", return_value={"unrelated": True}), self.assertRaises(lanes._Error):
            lanes._store(folder / "config.yaml", self.spec)
        self.assertFalse((folder / "config.yaml").exists())
        with patch.object(lanes, "_command", side_effect=[b"", b'{"type":"Selector","now":"Exit"}']), \
                self.assertRaises(ValueError):
            lanes._select(self.temp / "api", False)

    def test_legacy_status_and_new_metadata(self):
        now = int(time.time())
        with patch.object(lanes, "_running", return_value=True):
            folder = lanes.ROOT / "17900"
            folder.mkdir(parents=True)
            info, _ = lanes._configuration(self.spec, 17900)
            lanes._write(folder / "lane.json", info)
            lanes._write(folder / "status", {"online": True, "checked": now - 40})
            old, = lanes.list_lanes()
            self.assertTrue(old["online"])
            self.assertFalse(old["encrypted"])
            self.assertEqual(old["interval"], 60)
            lanes._store(folder / "lane.json", info)
            lanes._status(folder, True, now - 40, active=1)
            row, = lanes.list_lanes()
            self.assertFalse(row["online"])
            self.assertTrue(row["encrypted"])
            self.assertEqual((row["interval"], row["relayCount"], row["activeRelay"]), (15, 3, 1))

    @unittest.skipUnless(ENGINE.is_file(), "build the bundled engine for the real loopback test")
    def test_real_mihomo_pinned_tls_relay_switch_preserves_final_hop(self):
        # Loopback relays emulate the same HTTP final proxy on their second
        # CONNECT. Both destinations are inert; the fixture never dials out.
        cert, key = self.temp / "test.crt", self.temp / "test.key"
        subprocess.run(["/usr/bin/openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                        "-subj", "/CN=localhost", "-days", "1", "-keyout", key, "-out", cert],
                       capture_output=True, timeout=15, check=True)
        fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).hexdigest()
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert, key)
        seen = []

        class Hop(socketserver.StreamRequestHandler):
            def handle(self):
                self.connection.settimeout(3)
                for _ in range(2):
                    line = self.rfile.readline()
                    if not line:
                        return
                    seen.append((self.server.label, line.split()[1]))
                    while self.rfile.readline().strip():
                        pass
                    self.wfile.write(b"HTTP/1.1 200 OK\r\n\r\n")
                self.wfile.write(self.server.label)
                self.connection.recv(1)

        def create(label, use_tls):
            service = self.stack.enter_context(socketserver.ThreadingTCPServer(("127.0.0.1", 0), Hop))
            service.label = label
            if use_tls:
                service.socket = tls.wrap_socket(service.socket, server_side=True)
            threading.Thread(target=service.serve_forever, daemon=True).start()
            self.stack.callback(service.shutdown)
            return service.server_address[1]

        primary = create(b"primary", False)
        secondary = create(b"standby", True)
        self.nodes["next"] = dict(type="http", name="test", server="127.0.0.1", port=secondary,
                                  tls=True, fingerprint=fingerprint)
        spec = dict(self.spec, kind="http", host="127.0.0.1", relay="http", relayHost="127.0.0.1",
                    relayPort=primary, backupNodeIDs=["next"])
        port = next(p for p in range(39000, 43000, 2) if lanes._free(p) and lanes._free(p + 1))
        _, cfg = lanes._configuration(spec, port)
        names = relay.pool(cfg)
        control = self.temp / "api"
        child = relay.start(ENGINE, self.temp, cfg, control)
        self.stack.callback(child.wait, timeout=5)
        self.stack.callback(child.terminate)
        for _ in range(100):
            if control.exists() and lanes._listening(child.pid, port):
                break
            time.sleep(0.05)
        else:
            self.fail("Mihomo did not open its loopback listeners")
        self.assertFalse((self.temp / "config.yaml").exists())
        self.assertNotIn("test-only", repr(child.args))

        def request(probe):
            header = b""
            if probe:
                secret = cfg["listeners"][0]["users"][0]["password"].encode()
                header = b"Proxy-Authorization: Basic " + base64.b64encode(b"check:" + secret) + b"\r\n"
            target = b"192.0.2.10:444"
            with socket.create_connection(("127.0.0.1", port + int(probe)), timeout=3) as sock:
                sock.sendall(b"CONNECT " + target + b" HTTP/1.1\r\nHost: " + target + b"\r\n" + header + b"\r\n")
                with sock.makefile("rb") as stream:
                    while stream.readline().strip():
                        pass
                    return stream.read(7)

        for name, label in zip(names, (b"primary", b"standby")):
            lanes._select(control, False)
            relay.select(control, name)
            self.assertEqual(request(False), b"")
            self.assertEqual(request(True), label)
            lanes._select(control, True)
            self.assertEqual(request(False), label)
            self.assertEqual(seen[-4:], [(label, b"127.0.0.1:1234"), (label, b"192.0.2.10:444")] * 2)
        self.assertEqual(len(seen), 8)
