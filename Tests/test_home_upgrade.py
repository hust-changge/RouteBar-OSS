"""Only synthetic homes, fake process identities and loopback API doubles."""
from contextlib import ExitStack
import copy
import hashlib
import json
import os
from pathlib import Path
import plistlib
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, call, patch

BACKEND = Path(__file__).resolve().parents[1] / "Backend"
sys.path.insert(0, str(BACKEND))
import home_upgrade as upgrade
import lanes
import relay
import subscriptions
import vault
from vault_double import fake_vault


class HomeUpgrade(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        enter = self.stack.enter_context
        fake_vault(self)
        enter(patch.object(subprocess, "Popen", side_effect=AssertionError("real process")))
        enter(patch.object(os, "kill", side_effect=AssertionError("real signal")))
        self.pid = 101
        self.getpid = enter(patch.object(upgrade, "_pid", return_value=self.pid))
        self.send = enter(patch.object(upgrade, "_send"))
        self.schedule_real = upgrade._schedule
        self.schedule = enter(patch.object(upgrade, "_schedule"))
        temp = Path(enter(tempfile.TemporaryDirectory()))
        self.root = temp / "Example"
        self.guard = self.root / "home.py"
        self.config = self.root / "exit/config.yaml"
        self.required = self.root / "guard-25/required"
        self.status = self.root / "exit.status"
        self.agent = temp / "LaunchAgents" / (upgrade.LABEL + ".plist")
        self.config.parent.mkdir(parents=True)
        self.agent.parent.mkdir()
        enter(patch.object(lanes, "AGENTS", self.agent.parent))
        self.agent.write_bytes(plistlib.dumps({
            "Label": upgrade.LABEL, "KeepAlive": True,
            "ProgramArguments": ["/usr/bin/python3", "-I", "-B", str(self.guard)]}))
        legacy = b"# legacy fixture"
        self.guard.write_bytes(legacy)
        enter(patch.object(upgrade, "OLDER", {hashlib.sha256(legacy).hexdigest()}))
        self.status.write_text("00:00:00 OPEN verified\n")
        self.old = {
            "port": 17897, "bind-address": "127.0.0.1", "allow-lan": False,
            "tun": {"enable": False}, "dns": {"enable": False},
            "profile": {"store-selected": False}, "external-controller": "",
            "external-controller-unix": str(self.root / "exit/control.sock"),
            "listeners": [{"port": 17898, "listen": "127.0.0.1", "proxy": "Final",
                           "users": [{"username": "check", "password": "demo-secret"}]}],
            "proxies": [
                {"type": "socks5", "name": "Final", "server": "192.0.2.10", "port": 1080,
                 "dialer-proxy": "Primary", "username": "demo", "password": "demo-password"},
                {"type": "anytls", "name": "Primary", "server": "primary.example",
                 "port": 443, "password": "demo-secret"}],
            "proxy-groups": [{"name": "VerifiedHome", "type": "select",
                              "proxies": ["REJECT", "Final"]}],
            "rules": ["MATCH,VerifiedHome"]}
        lanes._write(self.config, self.old)
        self.backups = {
            "a": dict(type="anytls", server="a.example", port=443, name="Sample A"),
            "b": dict(type="trojan", server="b.example", port=443, name="Sample B")}
        enter(patch.object(subscriptions, "node", side_effect=lambda k: self.backups[k].copy()))

    def details(self):
        nodes = dict(self.backups, main=self.old["proxies"][1])
        with patch.object(subscriptions, "_load", return_value={"nodes": nodes}):
            return upgrade.details(self.root, lanes._read(self.config), [{"id": "sample"}])

    def test_known_guard_migrates_without_disrupting_services(self):
        prefs, state = self.details()
        self.assertFalse(prefs["homeEncrypted"] or prefs["homePending"])
        self.assertEqual(prefs["homePrimaryIDs"], ["main"])
        self.assertEqual(state["interval"], 300)
        job = self.agent.read_bytes()
        diagnostic = self.root / "check.command"
        diagnostic.write_text('import sys\ncfg=json.loads((root/"exit/config.yaml").read_text())\n')
        upgrade.enable(self.root, ["a", "b"])
        self.schedule.assert_called_once_with(self.root, self.pid)
        self.send.assert_not_called()
        self.assertEqual(self.agent.read_bytes(), job)
        self.assertEqual(self.guard.read_bytes(), (BACKEND / "home.py").read_bytes())
        self.assertTrue(self.required.is_file())
        self.assertIn("vault.open_sealed", diagnostic.read_text())
        self.assertTrue(vault.is_sealed(json.loads(self.config.read_bytes())))
        self.assertNotIn("demo-password", self.config.read_text())
        upgraded = lanes._read(self.config)
        self.assertEqual(upgraded.pop(upgrade.KEY)["ids"], ["a", "b"])
        self.assertEqual(upgraded, self.old)
        prefs, state = self.details()
        self.assertTrue(prefs["homeEncrypted"] and prefs["homePending"])
        self.assertEqual((state["interval"], state["relayCount"]), (15, 3))
        previous = self.config.read_bytes()
        upgrade.enable(self.root)
        self.assertEqual(previous, self.config.read_bytes())
        self.assertEqual(self.schedule.call_count, 1)
        revision = hashlib.sha256(previous).hexdigest()[:16]
        self.status.write_text(f"00:01:00 OPEN verified v25 {revision} 1\n")
        prefs, state = self.details()
        self.assertFalse(prefs["homePending"])
        self.assertEqual(state["activeRelay"], 1)
        with self.assertRaises(upgrade.Problem):
            upgrade.enable(self.root, [])
        self.assertEqual(previous, self.config.read_bytes())

    def test_rejects_unsafe_backup_or_config_before_install(self):
        before = self.config.read_bytes()
        for candidate in (self.old["proxies"][1], dict(self.backups["b"], **{"skip-cert-verify": True})):
            with patch.dict(self.backups, a=candidate), self.assertRaises(upgrade.Problem):
                upgrade.enable(self.root, ["a"])
        for invalid in (["a", "a"], ["a", "b", "c"], "a"):
            with self.assertRaises(upgrade.Problem):
                upgrade.enable(self.root, invalid)
        invalid = copy.deepcopy(self.old)
        invalid["proxy-groups"][0]["proxies"].reverse()
        with self.assertRaises(upgrade.Problem):
            upgrade.prepare(invalid, self.root, ["a"])
        self.schedule.assert_not_called()
        self.assertEqual(self.config.read_bytes(), before)

    def test_no_publish_when_vault_or_scheduler_fails(self):
        before = self.config.read_bytes(), self.guard.read_bytes(), self.agent.read_bytes()
        with patch.object(vault, "open_sealed", return_value={}), self.assertRaises(upgrade.Problem):
            upgrade.enable(self.root, ["a"])
        self.schedule.assert_not_called()
        self.schedule.side_effect = OSError("offline simulation")
        with self.assertRaises((OSError, upgrade.Problem)):
            upgrade.enable(self.root, ["a"])
        self.assertFalse(self.required.exists())
        self.assertEqual(before, (self.config.read_bytes(), self.guard.read_bytes(), self.agent.read_bytes()))

    def test_failed_commit_restores_guard_and_diagnostic(self):
        diagnostic = self.root / "check.command"
        diagnostic.write_text('import sys\ncfg=json.loads((root/"exit/config.yaml").read_text())\n')
        files = (self.config, self.guard, diagnostic, self.agent)
        before = [p.read_bytes() for p in files]
        publish = upgrade._replace

        def fail_commit(path, *args):
            if path == self.config:
                self.assertNotEqual(self.guard.read_bytes(), before[1])
                self.assertIn("vault.open_sealed", diagnostic.read_text())
                raise OSError("simulated disk failure")
            publish(path, *args)

        with patch.object(upgrade, "_replace", side_effect=fail_commit), self.assertRaises(OSError):
            upgrade.enable(self.root, ["a"])
        self.assertEqual([p.read_bytes() for p in files], before)
        self.assertFalse(self.required.exists())

    def worker(self):
        with patch.object(os, "umask"), patch.object(sys, "path", sys.path.copy()):
            return runpy.run_path(str(self.guard))["cycle"].__globals__

    def test_gate_round_trip_preserves_unicode_exit_label(self):
        label = "示例出口 🇺🇸"
        self.old["listeners"][0]["proxy"] = label
        self.old["proxies"][0]["name"] = label
        self.old["proxy-groups"][0]["proxies"][1] = label
        lanes._write(self.config, self.old)
        upgrade.enable(self.root, ["a"])
        worker = self.worker()
        reply = json.dumps({"now": label}, ensure_ascii=False).encode()
        with patch.object(subprocess, "run", return_value=Mock(stdout=reply)) as run:
            worker["confirmed"](True)
            self.assertEqual(json.loads(run.call_args_list[0].kwargs["input"])["name"], label)
            self.assertNotIn(label, str(run.call_args_list[0].args))
            with self.assertRaises(RuntimeError):
                worker["confirmed"](False)

    def test_no_plaintext_downgrade(self):
        upgrade.enable(self.root)
        lanes._write(self.config, self.old)
        with self.assertRaises(upgrade.Problem):
            upgrade.enable(self.root)
        with self.assertRaises(ValueError):
            self.worker()

    def cycle(self, results, change_config=False):
        upgrade.enable(self.root, ["a", "b"])
        worker = self.worker()
        self.assertEqual(worker["expected"], self.old["proxies"][0]["server"])
        events = []
        answers = iter(results)

        def command(args, timeout=0, data=b""):
            if "--proxy" in args:
                self.assertIn("http://127.0.0.1:17898", args)
                self.assertNotIn("demo-secret", repr(args))
                self.assertTrue(data.startswith(b"Proxy-Authorization:"))
                events.append("verify")
                if change_config:
                    lanes._write(self.config, vault.seal(self.old, "home.config"))
                return next(answers)
            if "DELETE" in args:
                events.append("disconnect")
            elif "PUT" in args:
                events.append(json.loads(data)["name"])
            else:
                self.assertIn("http://localhost/proxies/VerifiedHome", args)
                return json.dumps({"now": "REJECT" if events[-1] == "disconnect" else events[-1]})

        def change(control, selected):
            self.assertEqual(events[-2:], ["REJECT", "disconnect"])
            events.append(selected)

        child = Mock(pid=1234)
        child.poll.return_value = None
        worker.update(command=command, owns_ports=lambda pid: pid == child.pid)
        with patch.object(relay, "select", side_effect=change):
            if change_config:
                with self.assertRaises(RuntimeError):
                    worker["cycle"](child)
            else:
                self.assertEqual(worker["cycle"](child), "Final" in events)
        return events

    def test_standby_reopens_only_after_exact_us_ip_match(self):
        events = self.cycle(["ip=192.0.2.11\nloc=US", "ip=192.0.2.10\nloc=CA",
                             "ip=192.0.2.10\nloc=US"])
        self.assertEqual(events, ["verify", "REJECT", "disconnect", "Standby1", "verify",
                                  "REJECT", "disconnect", "Standby2", "verify", "Final"])
        self.assertIn(" OPEN verified ", self.status.read_text())
        self.assertEqual(self.details()[1]["activeRelay"], 2)

    def test_ambiguous_or_missing_ip_never_reopens(self):
        events = self.cycle(["ip=192.0.2.11\nip=192.0.2.10\nloc=US",
                             "ip=192.0.2.10\nloc=CA\nloc=US", "loc=US"])
        self.assertNotIn("Final", events)
        self.assertEqual(events.count("disconnect"), 3)
        self.assertIn(" BLOCKED ", self.status.read_text())

    def test_changed_config_reloads_only_after_block_and_disconnect(self):
        events = self.cycle(["ip=192.0.2.11\nloc=US"], change_config=True)
        self.assertEqual(events, ["verify", "REJECT", "disconnect"])
        self.assertIn(" BLOCKED ", self.status.read_text())

    def test_unconfirmed_block_does_not_select_a_standby(self):
        upgrade.enable(self.root, ["a"])
        worker = self.worker()
        worker.update(command=lambda *args, **kwargs: '{"now":"Final"}',
                      owns_ports=lambda _: True, verify=lambda: False)
        child = Mock(pid=1234)
        child.poll.return_value = None
        with patch.object(relay, "select") as switch, self.assertRaises(RuntimeError):
            worker["cycle"](child)
        switch.assert_not_called()

    def test_retry_rearms_only_our_registered_transition_job(self):
        self.required.parent.mkdir()
        path = self.required.parent / "transition.plist"
        target = lanes.DOMAIN + "/local.routebar.home-refresh." + str(self.pid)
        with patch.object(subprocess, "run") as run:
            run.return_value = Mock(returncode=1)
            self.schedule_real(self.root, self.pid)
            self.assertTrue(path.is_file())
            run.return_value = Mock(returncode=0, stdout=f"  path = {path}\n".encode())
            self.schedule_real(self.root, self.pid)
            self.assertEqual(run.call_args.args[0], ["/bin/launchctl", "kickstart", target])
            run.return_value = Mock(returncode=0, stdout=b"path = /unrelated/job\n")
            with self.assertRaises(upgrade.Problem):
                self.schedule_real(self.root, self.pid)
            self.assertEqual(run.call_args.args[0], ["/bin/launchctl", "print", target])
            self.send.assert_not_called()

    def test_unpublished_upgrade_never_signals_old_worker(self):
        with patch.object(upgrade.time, "sleep"):
            upgrade.transition(self.root, self.pid)
        self.send.assert_not_called()

    def transition(self, line, replaced=False):
        self.required.parent.mkdir(exist_ok=True)
        self.required.write_bytes(b"1\n")
        self.getpid.return_value = self.pid
        self.send.reset_mock()

        def notify(pid, sig):
            self.assertEqual(pid, self.pid)
            if sig == "SIGUSR1":
                before = self.status.stat().st_mtime_ns
                self.status.write_text("00:10:10 " + line + "\n")
                os.utime(self.status, ns=(before, before + 1000000000))
                if replaced:
                    self.getpid.return_value = pid + 1

        def wait(seconds):
            if seconds >= 15:
                self.getpid.return_value = self.pid + 1
            if self.send.call_count > 3:
                self.fail("unbounded transition")

        self.send.side_effect = notify
        with patch.object(upgrade.time, "sleep", side_effect=wait):
            upgrade.transition(self.root, self.pid)
        return self.send.call_args_list

    def test_only_original_pid_after_fresh_block_can_be_restarted(self):
        check = call(self.pid, "SIGUSR1")
        self.assertEqual(self.transition("OPEN verified"), [check])
        self.assertEqual(self.transition("BLOCKED starting"), [check])
        blocked = "BLOCKED cannot verify exit"
        self.assertEqual(self.transition(blocked, replaced=True), [check])
        self.assertEqual(self.transition(blocked), [check, call(self.pid, "SIGTERM")])
        self.assertEqual(self.transition(blocked + " v25 0123456789abcdef 0"), [check])
        self.assertEqual(self.transition("OPEN verified"), [])
