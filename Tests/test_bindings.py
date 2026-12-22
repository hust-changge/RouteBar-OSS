"""Offline transaction tests. All subprocesses and process signals are stubbed."""
import json
import os
import signal
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Backend"))
import bindings as b
import stage_routes as st


CLAUDE = "com.anthropic.claudefordesktop"
MUSE = "com.meta.endo"
CHROME = "com.google.Chrome"
GEMINI = "com.google.GeminiMacOS"
EXTRA = "test.ordinary.Example"
PATHS = {key: "/Applications/" + name + ".app" for key, name in [
    (CLAUDE, "Claude"), (MUSE, "Muse"), (CHROME, "Google Chrome"),
    (GEMINI, "Gemini"), (EXTRA, "Example")]}
TARGET = dict.fromkeys([CLAUDE, CHROME], 17897)
TARGET.update({MUSE: 17896, GEMINI: 17896})
TEMPLATE = f"{st.MARK}\n{st.END}\n"


def fixture():
    ports = {17897: "home-us", 17896: "local-17896", 17954: st.MUSE_DNS}
    proxies = [dict(id=key, host="127.0.0.1", port=port, sendDomain=False,
                    type="socks5" if port == 17954 else "http") for port, key in ports.items()]
    rules = []
    for key, port in list(TARGET.items()) + [(st.PROBE, 17897)]:
        names = key
        if key != st.PROBE:
            if key in (CLAUDE, MUSE):
                names += ";" + key + ".*"
            names += ";" + PATHS[key] + "/*"
            if key == MUSE:
                names += ";EndoCrashpadHandler"
        for proto in ("UDP", "TCP"):
            action = (st.MUSE_DNS if key == MUSE else "BLOCK") if proto == "UDP" else ports[port]
            rules.append(dict(name=key + " " + proto, processNames=names, enabled=True,
                              protocol=proto, action=action, includeLocalhost=False,
                              targetHosts="*", targetPorts="*"))
    p = dict(proxyConfigs=proxies, proxyRules=rules, dnsEnabled=False, defaultProxyId="home-us")
    raw = json.dumps(p).encode()
    seed = TEMPLATE.replace(st.MARK, f"{st.MARK}\nPIN = '{st.digest(raw)}'")
    return raw, st.prepare_guard(seed, raw, raw, p)


class Bindings(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.stub(b, "ROOT", self.root)
        self.stub(st, "GUARD_TEMPLATE", st.digest(TEMPLATE.encode()))
        self.stub(st, "get_app", lambda app: (next(k for k, v in PATHS.items() if v == str(app)),
                                               str(app) + "/"))
        resolve = Path.resolve

        def fake_resolve(p, strict=False):
            if str(p) in PATHS.values():
                return p
            return resolve(p, strict)
        self.stub(Path, "resolve", fake_resolve)
        self.signals = []
        self.stub(b.os, "kill", self.send)
        self.stub(b, "_run", self.command)
        self.stub(b.time, "sleep", lambda _: None)
        self.pid = 700
        self.cli = 701
        self.restarts = 0
        self.procs = {}
        self.reject = False
        self.old = fixture()
        b._write_pair(self.root, self.old)
        (self.root/"protection.enabled").touch()
        (self.root/"paused.json").write_text("{}")
        self.active()

    def stub(self, module, name, value):
        obj = patch.object(module, name, value)
        obj.start()
        self.addCleanup(obj.stop)

    def active(self):
        _, profile, _, _ = b._load()
        n = len(profile["proxyRules"])
        b._write(self.root/"bridge.status", f"timestamp ACTIVE {n} rules, DNS off\n".encode())

    def command(self, cmd, *args):
        if cmd == "/bin/launchctl":
            self.assertEqual(args[-1], b.JOB)
            if args[0] == "print":
                return f"\tstate = running\n\t\t{b.ROOT / 'bridge.py'}\n\tpid = {self.pid}\n"
            self.assertEqual(args[0:2], ("kill", "SIGTERM"))
            self.restarts += 1
            if self.reject and self.restarts == 1:
                raise b._Issue("模拟拒绝")
            self.pid += 10
            self.cli += 10
            self.active()
            return ""
        if cmd == "/usr/bin/systemextensionsctl":
            return "com.interceptsuite.ProxyBridge.extension (4.3) [activated enabled]"
        if cmd == "/bin/ps":
            rows = [*self.procs.values(), b._Process(self.cli, self.pid,
                    "Mon Dec 21 12:44:03 2026", "S", b.CLI)]
            return "\n".join(f"{p.pid} {p.parent} {os.getuid()} {p.start} {p.state} {p.path}"
                             for p in rows if args[0] == "-U" or str(p.pid) == args[1])
        raise AssertionError("Unexpected subprocess")

    def send(self, pid, sig):
        self.assertIn(sig, [signal.SIGSTOP, signal.SIGCONT])
        self.signals.append((pid, sig))
        self.procs[pid] = self.procs[pid]._replace(state="T" if sig == signal.SIGSTOP else "S")

    def add_process(self, pid, app, state="S"):
        self.procs[pid] = b._Process(pid, 1, "Mon Dec 21 12:42:11 2026", state,
                                     app + "/Contents/MacOS/Helper")

    def app_rules(self, key):
        return [r for r in b._load()[1]["proxyRules"] if r["processNames"].split(";")[0] == key]

    def test_add_rebind_and_remove(self):
        old = {k: self.app_rules(k) for k in TARGET}
        b.set_route(PATHS[EXTRA], 19321)
        self.assertEqual(len(b.current()), 5)
        self.assertEqual(b.current()[-1], dict(name="Example", path=PATHS[EXTRA], id=EXTRA,
                                               running=False, port=19321))
        self.assertIn("RULE_COUNT = 12", b._read_pair()[1])
        b.set_route(PATHS[EXTRA], 19321)
        self.assertEqual(self.restarts, 1)
        b.set_route(PATHS[EXTRA], 19322)
        self.assertNotIn(19321, b._load()[3].values())
        b.set_route(PATHS[EXTRA], 0)
        self.assertNotIn(PATHS[EXTRA], b._read_pair()[1])
        self.assertEqual({k: self.app_rules(k) for k in TARGET}, old)
        self.assertEqual(self.restarts, 3)
        backups = list((self.root/"backup").iterdir())
        self.assertEqual(len(backups), 3)
        self.assertTrue(any((folder / "apps.pbprofile").read_bytes() == self.old[0] for folder in backups))

    def test_each_legacy_route_preserves_matchers(self):
        for key, port in TARGET.items():
            original = self.app_rules(key)
            others = {k: self.app_rules(k) for k in (*TARGET, st.PROBE) if k != key}
            b.set_route(PATHS[key], 19322)
            moved = self.app_rules(key)
            self.assertEqual([r["action"] for r in moved], ["BLOCK", "local-19322"])
            self.assertEqual(moved[0]["processNames"], original[0]["processNames"])
            b.set_route(PATHS[key], 0)
            self.assertFalse(self.app_rules(key))
            self.assertNotIn(PATHS[key], b._read_pair()[1])
            b.set_route(PATHS[key], port)
            self.assertEqual(original, self.app_rules(key))
            self.assertEqual(others, {k: self.app_rules(k) for k in others})

    def test_muse_only_dns_and_reject_reserved_listener(self):
        for value in (17954, 17953, 17898, 7897, 1, -1, 65536, True):
            with self.assertRaises(ValueError):
                b.set_route(PATHS[EXTRA], value)
        p = b._load()[1]
        p["proxyRules"][0]["action"] = st.MUSE_DNS
        with self.assertRaises(ValueError):
            st.inspect(p)
        self.assertEqual(self.restarts, 0)

    def test_running_app_rejected_and_other_app_paused(self):
        self.add_process(40, PATHS[CLAUDE])
        self.add_process(41, PATHS[CHROME], "T")
        self.add_process(42, "/Applications/CorpLink.app")
        self.assertTrue(b.current()[0]["running"])
        with self.assertRaisesRegex(ValueError, "退出"):
            b.set_route(PATHS[CLAUDE], 0)
        self.assertFalse(self.signals)
        b.set_route(PATHS[MUSE], 0)
        self.assertEqual(self.signals, [(40, signal.SIGSTOP), (40, signal.SIGCONT)])

    def test_recycled_pid_does_not_resume(self):
        self.add_process(40, PATHS[CLAUDE])
        pause = b._Pause(b._load()[2], PATHS[MUSE] + "/")
        pause.check()
        self.procs[40] = self.procs[40]._replace(start="Mon Dec 21 13:44:01 2026")
        pause.release()
        self.assertEqual(self.signals, [(40, signal.SIGSTOP)])

    def test_reload_rejected_restores_pair(self):
        self.add_process(40, PATHS[CLAUDE])
        self.reject = True
        with self.assertRaisesRegex(ValueError, "恢复"):
            b.set_route(PATHS[CHROME], 19321)
        self.assertEqual(b._read_pair(), self.old)
        self.assertEqual(self.procs[40].state, "S")
        self.assertEqual(self.restarts, 2)

    def test_failure_halfway_restores_profile_and_guard(self):
        write = b._write
        failed = []
        def temporary_error(path, data):
            if path == self.root / "bridge.py" and not failed:
                failed.append(True)
                raise OSError("dummy-secret")
            write(path, data)
        self.stub(b, "_write", temporary_error)
        with self.assertRaisesRegex(ValueError, "恢复") as caught:
            b.set_route(PATHS[MUSE], 0)
        self.assertNotIn("dummy-secret", str(caught.exception))
        self.assertEqual(b._read_pair(), self.old)
        self.assertEqual(self.restarts, 0)

    def test_protected_app_launch_mid_switch_rolls_back(self):
        trigger = self.active
        def during_activation():
            if self.restarts == 1:
                self.add_process(40, PATHS[MUSE])
            trigger()
        self.active = during_activation
        with self.assertRaisesRegex(ValueError, "退出"):
            b.set_route(PATHS[MUSE], 0)
        self.assertEqual(self.procs[40].state, "S")
        self.assertEqual(b._read_pair(), self.old)
        self.assertEqual(self.restarts, 2)

    def test_offline_cli_stages_without_modifying_input(self):
        with tempfile.TemporaryDirectory() as dest:
            out = Path(dest) / "new"
            args = SimpleNamespace(root=self.root, out=out, add=[], remove_id=[MUSE],
                                   move_id=[], port=None)
            with redirect_stdout(StringIO()) as output:
                st.stage(args)
            self.assertNotIn(str(out), output.getvalue())
            self.assertNotIn(MUSE, output.getvalue())
            self.assertIn("changes=1", output.getvalue())
            pair = ((out / "apps.pbprofile").read_bytes(), (out / "bridge.py").read_text())
            _, apps, ports = st.paired(*pair)
            self.assertNotIn(MUSE, apps)
            self.assertIn(st.MUSE_DNS, ports)
            self.assertEqual(self.old, b._read_pair())
            self.assertEqual(self.restarts, 0)

    def test_bad_pin_or_ambiguous_guard_rejected(self):
        for file, change in (("apps.pbprofile", b" "), ("bridge.py", b"\n# changed\n")):
            b._write_pair(self.root, self.old)
            path = self.root / file
            path.write_bytes(path.read_bytes() + change)
            with self.assertRaisesRegex(ValueError, "不匹配"):
                b.set_route(PATHS[MUSE], 0)
        self.assertEqual(self.restarts, 0)

    def test_status_requires_refreshed_guard_child_and_file(self):
        old = b._active(10)
        self.pid += 1
        self.cli += 2
        with self.assertRaises(ValueError):
            b._active(10, old)
        self.active()
        b._active(10, old)
        with self.assertRaises(ValueError):
            b._active(8)

    def test_concurrent_update_rejected(self):
        with b._locked():
            with self.assertRaisesRegex(ValueError, "稍后"):
                b.set_route(PATHS[CHROME], 0)
        self.assertEqual(b._read_pair(), self.old)


if __name__ == "__main__":
    unittest.main()
