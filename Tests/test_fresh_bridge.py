"""Offline checks for a fresh, credential-free ProxyBridge installation."""
from io import BytesIO
import json
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Backend"))
import bindings
import fresh_bridge
import stage_routes as stage


class FreshBridgeTests(unittest.TestCase):
    app_id = "test.example.Demo"
    app = "/Applications/Demo.app/"
    exe = app + "Contents/MacOS/Demo"

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.blank = fresh_bridge.render()
        (self.root / "paused.json").write_text("{}")

    def edit(self, pair, add=False, move=False, remove=False, port=None):
        options = SimpleNamespace(add=[Path(self.app)] if add else [],
                                  move_id=[self.app_id] if move else [],
                                  remove_id=[self.app_id] if remove else [], port=port)
        with patch.object(stage, "get_app", return_value=(self.app_id, self.app)):
            raw, source, changes = stage.candidate_pair(*pair, options)
        self.assertTrue(changes)
        stage.paired(raw, source)
        return raw, source

    def load(self, pair):
        raw, source = pair
        (self.root / "apps.pbprofile").write_bytes(raw)
        scope = {"__name__": "offline_guard", "__file__": str(self.root / "bridge.py")}
        exec(compile(source, "bridge.py", "exec"), scope)
        return SimpleNamespace(**scope)

    def test_only_probe_is_configured(self):
        self.assertEqual(self.blank, fresh_bridge.render())
        profile, apps, proxies = stage.paired(*self.blank)
        self.assertEqual(apps, {})
        self.assertEqual(proxies, {"home-us": 17897})
        self.assertFalse(profile["dnsEnabled"])
        self.assertFalse(profile["trafficLoggingEnabled"])
        self.assertFalse(profile["runAtStartup"])
        self.assertEqual([r["processNames"] for r in profile["proxyRules"]], [stage.PROBE] * 2)
        self.assertEqual([r["action"] for r in profile["proxyRules"]], ["BLOCK", "home-us"])
        self.assertNotIn("/Users/", self.blank[1])
        guard = self.load(self.blank)
        self.assertEqual(guard.PROTECTED_PATHS, ())
        self.assertEqual(guard.EXPECTED_COUNTS, "1 proxies, 2 rules applied")
        with patch.object(subprocess, "run", side_effect=AssertionError("no process scan")):
            guard.guard(True)

    def test_first_binding_swap_and_unbind(self):
        added = self.edit(self.blank, add=True, port=17900)
        guard = self.load(added)
        self.assertEqual(guard.PROTECTED_PATHS, (self.app + "Contents/",))
        self.assertEqual(guard.EXPECTED_COUNTS, "2 proxies, 4 rules applied")
        self.assertEqual(guard.ready_check(), added[0])
        moved = self.edit(added, move=True, port=17902)
        profile, apps, ports = stage.paired(*moved)
        self.assertEqual([r["action"] for r in profile["proxyRules"][-2:]], ["BLOCK", "local-17902"])
        self.assertEqual(ports[apps[self.app_id.lower()][3]], 17902)
        self.assertNotIn(17900, ports.values())
        self.assertEqual(self.edit(moved, remove=True), self.blank)

    def test_probe_cannot_become_an_application_route(self):
        for port in (None, 17896, 17897):
            with self.assertRaisesRegex(ValueError, "fresh installation"):
                self.edit(self.blank, add=True, port=port)

    def test_invalid_pin_or_guard_aborts(self):
        raw, guard = self.blank
        with self.assertRaises(ValueError):
            stage.paired(raw, guard + "\n# unrelated code")
        with self.assertRaises(ValueError):
            stage.paired(raw, guard.replace("PROTECTED_PATHS = ()", "PROTECTED_PATHS = ('/',)"))
        loaded = self.load((raw + b" ", guard))
        with patch.object(subprocess, "Popen") as launch, self.assertRaises(ValueError):
            loaded.run()
        launch.assert_not_called()

    def test_plugin_approval_and_verified_profile(self):
        g = self.load(self.blank)
        # ProxyBridge v4.3.0_Macos always uses "proxies", even with one listener.
        pipe = BytesIO(("\n".join(("Extension: waiting for your approval.",
                                   "Extension: active", "DNS proxy: off (host name rules disabled)",
                                   "Network configuration: setting up",
                                   'Profile "RouteBar": 1 proxies, 2 rules applied',
                                   "Redirecting traffic.", "private-cli-log")) + "\n").encode())
        child = MagicMock(stdout=pipe)
        child.poll.return_value = None
        with patch.object(subprocess, "Popen") as launch, \
                patch.dict(g.run.__globals__, {"publish": MagicMock()}) as scope:
            launch.return_value.__enter__.return_value = child
            g.run()
            self.assertEqual(launch.call_args[0][0], [g.program, "--profile", "-", "--verbose", "0"])
            child.stdin.write.assert_called_once_with(self.blank[0])
            self.assertEqual([c.args[0] for c in scope["publish"].call_args_list],
                             ["WAITING extension approval", "WAITING network configuration",
                              "ACTIVE 2 rules, DNS off", "STOPPED ProxyBridge"])
        self.assertTrue(g.armed.exists())

    def test_partial_or_wrong_handshake_rejected(self):
        g = self.load(self.blank)
        for reports in (["DNS proxy: on"], ["DNS proxy: off"],
                        ["Profile loaded: " + g.EXPECTED_COUNTS],
                        ["DNS proxy: off", "Profile loaded: 11 proxies, 2 rules applied"],
                        ["DNS proxy: off", "Profile loaded: 1 proxies, 6 rules applied"]):
            lines = queue.Queue()
            for data in reports + ["Redirecting traffic.", None]:
                lines.put(data)
            child = MagicMock()
            child.poll.return_value = None
            g.monitor(child, lines)
            self.assertIn(" ERROR ", g.status.read_text())
            self.assertFalse(g.armed.exists())

    def test_only_current_owned_holds_are_released(self):
        g = self.load(self.edit(self.blank, add=True, port=17900))
        uid = os.getuid()
        procs = {101: [uid, "12:01:02", "S", self.exe],
                 102: [uid, "12:01:02", "T", self.exe],
                 103: [uid, "12:01:02", "S", "/Applications/CorpLink.app/Contents/MacOS/CorpLink"],
                 104: [uid + 1, "12:01:02", "S", self.exe],
                 105: [uid, "12:01:02", "S", self.exe],
                 106: [uid, "12:01:02", "S", self.exe.replace("Demo.app", "Demo.app.copy.app")]}

        def ps(cmd, **kwargs):
            self.assertEqual(cmd[0], "/bin/ps")
            text = "\n".join(f"{pid} {user} Tue Dec 22 {start} 2026 {state} {exe}"
                             for pid, (user, start, state, exe) in procs.items()
                             if cmd[1] == "-U" or pid == int(cmd[2]))
            return subprocess.CompletedProcess(cmd, 0, text)

        def send(pid, sig):
            procs[pid][2] = "T" if sig == signal.SIGSTOP else "S"

        with patch.object(subprocess, "run", side_effect=ps), patch.object(os, "kill", side_effect=send) as kill:
            g.guard(True)
            g.guard(True)
            self.assertEqual(set(json.loads(g.paused.read_text())), {"101", "105"})
            procs[105][1] = "12:23:45"  # A later process reused the same PID and path.
            g.guard(False)
            self.assertEqual([c.args for c in kill.call_args_list], [
                (101, signal.SIGSTOP), (105, signal.SIGSTOP), (101, signal.SIGCONT)])
            self.assertEqual(json.loads(g.paused.read_text()), {})

    def test_roll_back_handoff_keeps_process_start_time(self):
        pair = self.edit(self.blank, add=True, port=17900)
        bindings._write_pair(self.root, pair)
        held = bindings._Process(99, 1, "Tue Dec 22 12:01:02 2026", "T", self.exe)
        pending = bindings._Pause({}, self.app)
        pending.held[held.identity] = held
        with patch.object(bindings, "ROOT", self.root), patch.object(bindings, "_processes", return_value=[held]):
            pending.handoff()
        self.assertEqual(json.loads((self.root / "paused.json").read_text()), {"99": [held.start, held.path]})


if __name__ == "__main__":
    unittest.main()
