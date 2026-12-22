"""Protocol and fail-closed persistence tests. No production Keychain access."""
import base64
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "Backend"))
import vault


class VaultTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.temp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.root = self.temp / "application"
        self.marker = self.root / "vault-id"
        self.tool = self.temp / "RouteBarVault"
        self.tool.touch(mode=0o700)
        self.identity = os.urandom(32)
        self.table = {}
        self.data = {"name": "仅用于测试", "proxy": "demo.invalid"}
        stack.enter_context(patch.object(vault, "_ROOT", self.root))
        stack.enter_context(patch.object(vault, "_helper", return_value=self.tool))
        self.run = stack.enter_context(patch.object(vault.subprocess, "run", side_effect=self.pipe))

    def pipe(self, args, *, input, stdout, stderr, timeout, env):
        self.assertEqual(args[0], str(self.tool))
        self.assertEqual(len(args), 2)
        self.assertEqual(stdout, subprocess.PIPE)
        self.assertEqual(stderr, subprocess.DEVNULL)
        self.assertEqual(set(env), {"PATH"})
        mode = args[1]
        if mode == "--authorize":
            self.assertEqual(input, b"")
            return subprocess.CompletedProcess(args, 0, self.identity)
        size = int.from_bytes(input[:2], "big")
        purpose, data = input[2:2 + size], input[2 + size:]
        if mode in ("initial-seal", "seal"):
            # Simulate opaque storage via random references, no local test key.
            result = os.urandom(len(data) + 28)
            self.table[(purpose, result)] = data
        else:
            self.assertEqual(mode, "open")
            if (purpose, data) not in self.table:
                return subprocess.CompletedProcess(args, 1, b"")
            result = self.table[(purpose, data)]
        return subprocess.CompletedProcess(args, 0, self.identity + result)

    def test_round_trip_uses_pipes_and_nonsecret_identity(self):
        envelope = vault.seal(self.data, "feed.1")
        self.assertEqual(self.run.call_args.args[0][1], "initial-seal")
        self.assertTrue(vault.is_sealed(envelope))
        self.assertNotIn(self.data["proxy"], json.dumps(envelope))
        self.assertEqual(self.marker.read_bytes(), self.identity)
        self.assertEqual(self.marker.stat().st_mode & 0o077, 0)
        self.assertEqual(vault.open_sealed(envelope, "feed.1"), self.data)
        self.assertEqual(self.run.call_args.args[0][1], "open")
        self.assertNotEqual(vault.seal(self.data, "feed.1"), envelope)
        self.assertEqual(self.run.call_args.args[0][1], "seal")

    def test_malformed_cross_purpose_and_modified_payloads_fail(self):
        envelope = vault.seal(self.data, "feed.1")
        with self.assertRaises(vault.VaultError):
            vault.open_sealed(envelope, "feed.2")
        with self.assertRaises(vault.VaultError):
            vault.open_sealed(dict(envelope, payload=base64.b64encode(b"x" * 31).decode()), "feed.1")
        self.run.reset_mock()
        for value in (dict(envelope, routebarVault=True), dict(envelope, routebarVault=2),
                      dict(envelope, extra=1), dict(envelope, payload="!"),
                      {"routebarVault": 1}, self.data, None):
            with self.assertRaises(vault.VaultError):
                vault.open_sealed(value, "feed.1")
        self.assertTrue(vault.is_sealed({"routebarVault": 2}))
        self.assertFalse(vault.is_sealed(self.data))
        self.run.assert_not_called()

    def test_locked_or_replaced_key_cannot_reset_marker(self):
        envelope = vault.seal(self.data, "lane.1")
        saved = self.marker.read_bytes()
        self.identity = os.urandom(32)
        for op in (lambda: vault.seal(self.data, "lane.1"),
                   lambda: vault.open_sealed(envelope, "lane.1"), vault.authorize):
            with self.assertRaises(vault.VaultError):
                op()
            self.assertNotEqual(self.run.call_args.args[0][1], "initial-seal")
            self.assertEqual(self.marker.read_bytes(), saved)
        self.run.side_effect = None
        self.run.return_value = subprocess.CompletedProcess([], 1, b"")
        with self.assertRaises(vault.VaultError):
            vault.seal(self.data, "lane.1")
        self.assertEqual(self.run.call_args.args[0][1], "seal")
        self.assertEqual(self.marker.read_bytes(), saved)

    def test_no_interactive_retry_or_raw_errors(self):
        self.run.side_effect = OSError("private demo only")
        with self.assertRaises(vault.VaultError) as error:
            vault.seal(self.data, "feed.1")
        self.assertNotIn("private demo", str(error.exception))
        self.assertEqual(self.run.call_count, 1)
        self.assertFalse(self.marker.exists())
        self.run.side_effect = None
        self.run.return_value = subprocess.CompletedProcess([], 0, os.urandom(32))
        with self.assertRaises(vault.VaultError):
            vault.seal(self.data, "feed.1")
        self.assertFalse(self.marker.exists())
        vault.authorize()
        self.assertEqual(self.run.call_args.args[0][1], "--authorize")

    def test_unsafe_files_do_not_trigger_key_creation(self):
        self.root.mkdir(mode=0o700)
        self.marker.write_bytes(b"")
        with self.assertRaises(vault.VaultError):
            vault.seal(self.data, "feed.1")
        self.marker.unlink()
        self.marker.symlink_to(self.temp / "absent")
        with self.assertRaises(vault.VaultError):
            vault.seal(self.data, "feed.1")
        self.marker.unlink()
        self.tool.unlink()
        self.assertFalse(vault.available())
        with self.assertRaises(vault.VaultError):
            vault.seal(self.data, "feed.1")
        self.run.assert_not_called()

    def test_invalid_purpose_does_not_access_helper(self):
        for purpose in ("", None, "中" * 200):
            with self.assertRaises(vault.VaultError):
                vault.seal(self.data, purpose)
        self.run.assert_not_called()


class PackagedVault(unittest.TestCase):
    def test_offline_cryptokit(self):
        helper = PROJECT / "build/RouteBar.app/Contents/Helpers/RouteBarVault"
        if not helper.is_file():
            self.skipTest("Build RouteBar first to exercise the actual offline CryptoKit checks")
        result = subprocess.run([helper, "--crypto-test"], capture_output=True, timeout=10)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))
