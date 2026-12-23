"""Exercise the installer in a synthetic home. No macOS commands may run."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "Installer"))
import setup_mac as installer

SAMPLE_OLD_ID = "org.example.old-app"


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(value)


def snapshot(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


class LocalSetup(installer.Setup):
    def files(self, staged, work):
        # Each GUI attempt starts a new interpreter. Load from this staging
        # directory even if the test process has previously imported the backend.
        with patch.dict(sys.modules), patch.object(sys, "path", sys.path.copy()):
            for name in ("fresh_bridge", "stage_routes"):
                sys.modules.pop(name, None)
            return super().files(staged, work)


class SetupTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.callback(os.umask, os.umask(0o077))
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.home = root / "新用户 Account"
        self.home.mkdir(mode=0o700)
        (self.home / "Library").mkdir(mode=0o700)
        app = root / "Read only DMG/RouteBar.app"
        package = root / "Read only DMG/ProxyBridge.pkg"
        self.pb = root / "Applications/ProxyBridge.app"
        self.shortcut = root / "local/bin/proxybridge"
        self.setup = LocalSetup(self.home, app, package)
        self.calls = []
        self.loaded = self.fail_bootstrap = self.deny_admin = False
        self.running = set()
        self.bad_signature = set()
        self.pkg_team = "L4HJT32Z59"
        stack.enter_context(patch.object(Path, "home", return_value=self.home))
        stack.enter_context(patch.object(subprocess, "Popen", side_effect=AssertionError("real command")))
        stack.enter_context(patch.multiple(installer, PB=self.pb, SHORTCUT=self.shortcut,
                                         LEGACY_ID_SHA256=hashlib.sha256(SAMPLE_OLD_ID.encode()).hexdigest(),
                                         run=self.simulate, OFFICIAL=hashlib.sha256(b"pkg").hexdigest()))
        write(package, b"pkg")
        self.app_info(app, installer.VERSION)
        write(app / "Contents/Helpers/mihomo", b"test engine")
        python = app / "Contents/Resources/Python/bin/python3"
        write(python, b"test interpreter")
        python.chmod(0o700)
        for name in ("fresh_bridge.py", "bridge_template.py", "stage_routes.py"):
            write(app / "Contents/Resources/Backend" / name, (PROJECT / "Backend" / name).read_bytes())

    @staticmethod
    def app_info(app, version, identifier=installer.APP_ID):
        write(app / "Contents/Info.plist", plistlib.dumps({
            "CFBundleIdentifier": identifier, "CFBundleShortVersionString": version}))

    def proxybridge(self, version="4.3.0"):
        self.app_info(self.pb, version, "com.interceptsuite.ProxyBridge")

    def simulate(self, *args, **kwargs):
        self.calls.append(args)

        def result(code=0, output=""):
            return subprocess.CompletedProcess(args, code, output, "")

        cmd = args[0]
        if cmd == "/usr/bin/codesign":
            return result(int(Path(args[-1]) in self.bad_signature))
        if cmd == "/usr/sbin/pkgutil":
            return result(0, self.pkg_team)
        if cmd == "/usr/bin/osascript":
            if self.deny_admin:
                return result(1)
            self.proxybridge()
            return result()
        if cmd == "/usr/bin/pgrep":
            return result(0 if args[-1] in self.running else 1)
        if cmd == "/usr/bin/ditto":
            self.assertEqual(Path(args[-2]), self.setup.app)
            self.assertIn(self.home, Path(args[-1]).parents)
            shutil.copytree(*args[-2:])
            return result()
        if cmd == "/bin/launchctl" and args[1] == "print":
            if not self.loaded:
                return result(113)
            return result(0, f"\tpath = {self.setup.agent}\n"
                             f"\targuments = {{\n\t\t{self.setup.python}\n\t\t-IBu\n"
                             f"\t\t{self.setup.base / 'bridge.py'}\n\t}}\n")
        if cmd == "/bin/launchctl" and args[1] == "bootstrap":
            self.assertEqual(args[2:], (installer.DOMAIN, str(self.setup.agent)))
            self.assertTrue(self.setup.agent.is_file())
            self.loaded = not self.fail_bootstrap
            return result(int(self.fail_bootstrap))
        self.fail(f"Unexpected system operation {args[:2]}")

    def count(self, *prefix):
        return sum(args[:len(prefix)] == prefix for args in self.calls)

    def legacy(self, version="2.2.0"):
        setup = self.setup
        self.app_info(setup.dest, version, SAMPLE_OLD_ID)
        with patch.object(sys, "path", [str(PROJECT/"Backend"), *sys.path]):
            import fresh_bridge
            profile, guard = fresh_bridge.render()
        write(setup.base / "apps.pbprofile", profile)
        write(setup.base / "bridge.py", guard.encode())
        write(setup.base / "exit/config.yaml", b"original secret")
        write(setup.store / "Runtime/mihomo", b"original engine")
        write(setup.store / "Subscriptions/account.json", b"original subscription")
        write(setup.store / "mcp-access.json", b"original permissions")
        write(setup.agent, b"original launch agent")

    def test_clean_install_then_repeat(self):
        setup = self.setup
        self.assertEqual(setup.preflight(), "new")
        setup.apply("new")
        self.assertTrue(self.loaded)
        self.assertEqual(self.count("/usr/bin/osascript"), 1)
        self.assertEqual(self.count("/bin/launchctl", "bootstrap"), 1)
        self.assertEqual(plistlib.loads(setup.agent.read_bytes()), setup.job())
        self.assertEqual(setup.job()["ProgramArguments"][0], str(setup.python))
        self.assertTrue(os.access(setup.python, os.X_OK))
        self.assertEqual((setup.store / "Runtime/mihomo").read_bytes(), b"test engine")
        self.assertTrue((setup.store / "fresh-v1").is_file())
        profile = json.loads((setup.base / "apps.pbprofile").read_bytes())
        self.assertFalse(profile["dnsEnabled"])
        self.assertEqual(len(profile["proxyRules"]), 2)
        for p in (setup.agent, setup.base / "apps.pbprofile", setup.base / "bridge.py"):
            self.assertFalse(p.stat().st_mode & 0o077)
        self.assertEqual(setup.preflight(), "installed")
        before = snapshot(self.home)
        self.calls.clear()
        setup.apply("installed")
        self.assertEqual(snapshot(self.home), before)
        self.assertFalse(self.count("/bin/launchctl", "bootstrap") or self.count("/usr/bin/osascript"))

    def test_existing_verified_proxybridge_skips_admin(self):
        self.proxybridge()
        self.setup.apply("new")
        self.assertTrue(self.loaded)
        self.assertFalse(self.count("/usr/bin/osascript"))

    def test_bad_package_or_missing_developer_never_requests_privileges(self):
        for content, team in ((b"modified", self.pkg_team), (b"pkg", "different signer")):
            self.setup.pkg.write_bytes(content)
            self.pkg_team = team
            with self.assertRaises(installer.Problem):
                self.setup.apply("new")
            self.assertFalse(self.count("/usr/bin/osascript"))
            self.assertEqual(snapshot(self.home), {})

    def test_admin_cancel_preserves_clean_state(self):
        self.deny_admin = True
        with self.assertRaises(installer.Problem):
            self.setup.apply("new")
        self.assertEqual(snapshot(self.home), {})
        self.assertEqual(self.setup.preflight(), "new")
        self.assertFalse(self.loaded)

    def test_do_not_take_over_existing_bridge(self):
        self.shortcut.parent.mkdir(parents=True)
        self.shortcut.symlink_to(self.home / "unrelated")
        with self.assertRaises(installer.Problem):
            self.setup.apply("new")
        self.shortcut.unlink()
        self.proxybridge("4.2.0")
        with self.assertRaises(installer.Problem):
            self.setup.apply("new")
        self.proxybridge()
        self.bad_signature.add(self.pb)
        with self.assertRaises(installer.Problem):
            self.setup.apply("new")
        self.bad_signature.clear()
        self.running.add("ProxyBridge")
        with self.assertRaises(installer.Problem):
            self.setup.apply("new")
        self.assertFalse(self.count("/usr/bin/osascript"))
        self.assertEqual(snapshot(self.home), {})

    def test_existing_2x_preserves_profiles_agents_and_runtime(self):
        setup = self.setup
        self.legacy()
        self.running.add("ProxyBridge")
        before = snapshot(setup.support)
        old = snapshot(setup.dest)
        self.assertEqual(setup.preflight(), "upgrade")
        setup.apply("upgrade")
        for name, content in before.items():
            self.assertEqual((setup.support / name).read_bytes(), content)
        self.assertEqual(setup.agent.read_bytes(), b"original launch agent")
        backups = list((setup.store / "Backups").glob("*/RouteBar.app"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(snapshot(backups[0]), old)
        self.assertEqual(snapshot(setup.dest), snapshot(setup.app))
        self.assertFalse(self.count("/bin/launchctl") or self.count("/usr/bin/osascript"))

    def test_upgrade_from_250_preserves_keychain_marker_and_guard(self):
        self.check_upgrade_from_25("2.5.0")

    def test_upgrade_from_251_preserves_keychain_marker_and_guard(self):
        self.check_upgrade_from_25("2.5.1")

    def check_upgrade_from_25(self, version):
        self.legacy(version)
        self.app_info(self.setup.dest, version)
        write(self.setup.store / "vault-id", bytes(32))
        write(self.setup.base / "guard-25/required", b"1\n")
        before = snapshot(self.setup.support)
        self.assertEqual(self.setup.preflight(), "upgrade")
        self.setup.apply("upgrade")
        self.assertEqual(self.setup.preflight(), "installed")
        for name, content in before.items():
            self.assertEqual((self.setup.support / name).read_bytes(), content)
        self.assertFalse(self.count("/bin/launchctl") or self.count("/usr/bin/osascript"))

    def test_upgrade_from_240_keeps_user_data_and_guard(self):
        self.legacy("2.4.0")
        self.app_info(self.setup.dest, "2.4.0")
        before = snapshot(self.setup.support)
        self.assertEqual(self.setup.preflight(), "upgrade")
        self.setup.apply("upgrade")
        self.assertEqual(self.setup.preflight(), "installed")
        for name, content in before.items():
            self.assertEqual((self.setup.support / name).read_bytes(), content)
        self.assertFalse(self.count("/bin/launchctl") or self.count("/usr/bin/osascript"))

    def test_upgrade_from_230_preserves_fresh_install_and_active_job(self):
        setup = self.setup
        self.legacy("2.3.0")
        write(setup.store / "fresh-v1", b"1\n")
        write(setup.agent, plistlib.dumps(setup.job()))
        self.loaded = True
        self.running.add("ProxyBridge")
        before = snapshot(setup.support)
        self.assertEqual(setup.preflight(), "upgrade")
        setup.apply("upgrade")
        self.assertFalse(self.count("/bin/launchctl") or self.count("/usr/bin/osascript"))
        self.assertEqual(setup.preflight(), "installed")
        self.assertEqual(plistlib.loads(setup.agent.read_bytes()), setup.job())
        for name, content in before.items():
            self.assertEqual((setup.support / name).read_bytes(), content)

    def test_upgrade_refuses_unknown_or_mismatched_guard_before_backup(self):
        for name in ("bridge.py", "apps.pbprofile"):
            with self.subTest(name=name):
                self.legacy("2.3.0")
                path = self.setup.base / name
                path.write_bytes(b"old guard" if name == "bridge.py" else path.read_bytes() + b" ")
                before = snapshot(self.home)
                with self.assertRaisesRegex(installer.Problem, "守护不匹配"):
                    self.setup.apply("upgrade")
                self.assertEqual(snapshot(self.home), before)
                self.assertFalse((self.setup.store / "Backups").exists())
                self.assertFalse(self.count("/bin/launchctl") or self.count("/usr/bin/osascript"))

    def test_bundle_identifiers_are_limited_to_their_known_versions(self):
        self.legacy()
        for version in ("2.0", "2.0.0", "2.1", "2.1.0", "2.2", "2.2.0", "2.3.0"):
            with self.subTest(version=version):
                self.app_info(self.setup.dest, version, SAMPLE_OLD_ID)
                self.assertEqual(self.setup.preflight(), "upgrade")
                for unrelated in ("org.example.other", installer.APP_ID):
                    self.app_info(self.setup.dest, version, unrelated)
                    with self.assertRaises(installer.Problem):
                        self.setup.preflight()
        self.app_info(self.setup.dest, installer.VERSION, SAMPLE_OLD_ID)
        with self.assertRaises(installer.Problem):
            self.setup.preflight()
        self.assertFalse(self.count("/usr/bin/ditto"))

    def test_running_2x_and_unknown_versions_remain_intact(self):
        self.legacy()
        self.running.add("RouteBar")
        before = snapshot(self.home)
        with self.assertRaises(installer.Problem):
            self.setup.apply("upgrade")
        self.assertEqual(snapshot(self.home), before)
        self.running.clear()
        self.app_info(self.setup.dest, "9.0.0")
        with self.assertRaises(installer.Problem):
            self.setup.preflight()

    def test_unsafe_paths_and_orphan_jobs_block_install(self):
        setup = self.setup
        for path in (setup.dest.parent, setup.support, setup.agent.parent, setup.dest, setup.base):
            with self.subTest(path=path.name):
                path.parent.mkdir(exist_ok=True, parents=True)
                path.symlink_to(self.home)
                with self.assertRaises(installer.Problem):
                    setup.preflight()
                path.unlink()
        write(setup.agent.parent / "local.routebar.lane.17900.plist", b"orphan service")
        with self.assertRaises(installer.Problem):
            setup.preflight()
        self.assertFalse(self.count("/usr/bin/osascript"))

    def test_existing_configuration_symlink_blocks_upgrade(self):
        self.legacy()
        setup = self.setup
        for p in (setup.agent, setup.base / "bridge.py", setup.base / "apps.pbprofile",
                  setup.store / "Runtime/mihomo", setup.store / "Runtime"):
            with self.subTest(path=p.name):
                saved = p.with_name(p.name + ".saved")
                p.rename(saved)
                p.symlink_to(saved)
                with self.assertRaises(installer.Problem):
                    setup.apply("upgrade")
                self.assertTrue(p.is_symlink())
                p.unlink()
                saved.rename(p)
        self.assertFalse(self.count("/usr/bin/ditto"))

    def test_failed_app_upgrade_restores_old_bundle(self):
        self.legacy()
        rename = Path.rename
        before = snapshot(self.home)

        def move(path, target):
            if target == self.setup.dest and path.parent.parent == self.setup.dest.parent:
                raise OSError("simulated disk failure")
            return rename(path, target)

        with patch.object(Path, "rename", move), self.assertRaises(OSError):
            self.setup.apply("upgrade")
        self.assertEqual(snapshot(self.home), before)

    def test_wrong_payload_version_rejected_before_requesting_privileges(self):
        self.app_info(self.setup.app, "0.1")
        with self.assertRaises(installer.Problem):
            self.setup.apply("new")
        self.assertFalse(self.count("/usr/bin/osascript"))
        self.assertEqual(snapshot(self.home), {})

    def test_failed_publish_rolls_back_own_files(self):
        self.proxybridge()
        rename = Path.rename

        def move(path, target):
            if target == self.setup.store:
                raise OSError("simulated disk failure")
            return rename(path, target)

        with patch.object(Path, "rename", move), self.assertRaises(OSError):
            self.setup.apply("new")
        self.assertEqual(snapshot(self.home), {})
        self.assertEqual(self.setup.preflight(), "new")
        self.assertFalse(self.count("/bin/launchctl", "bootstrap"))

    def test_denied_login_item_is_resumable_without_reinstall(self):
        setup = self.setup
        self.fail_bootstrap = True
        with self.assertRaises(installer.Problem):
            setup.apply("new")
        self.assertEqual(setup.preflight(), "resume")
        before = snapshot(self.home)
        self.calls.clear()
        self.fail_bootstrap = False
        setup.apply("resume")
        self.assertEqual(snapshot(self.home), before)
        self.assertTrue(self.loaded)
        self.assertEqual(setup.preflight(), "installed")
        self.assertEqual(self.count("/bin/launchctl", "bootstrap"), 1)
        self.assertFalse(self.count("/usr/bin/ditto") or self.count("/usr/bin/osascript"))

    def test_resume_refuses_modified_login_item(self):
        self.fail_bootstrap = True
        with self.assertRaises(installer.Problem):
            self.setup.apply("new")
        self.setup.agent.write_bytes(plistlib.dumps({"Label": "different"}))
        self.calls.clear()
        with self.assertRaises(installer.Problem):
            self.setup.apply("resume")
        self.assertFalse(self.count("/bin/launchctl", "bootstrap"))
