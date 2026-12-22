"""Global gateway tests. All OS calls mocked except an optional mihomo -t."""
import json
from pathlib import Path
import plistlib
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
ENGINE = PROJECT / "build/Engine/mihomo"
sys.path.insert(0, str(PROJECT / "Backend"))
import gateway as gw
import lanes

APP = "/Applications/Example (2), 中文+.app"
BYPASS = ["<local>", "LOCALHOST", "192.168.*", "169.254/16", "*.office.example",
          "login.example", "203.0.113.16/28", "[::1]", "2001:db8::42"]


class GatewayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name) / "RouteBar"
        core = base / "Runtime/mihomo"
        core.parent.mkdir(parents=True)
        core.touch(mode=0o700)
        local = patch.multiple(lanes, CORE=core, AGENTS=base / "LaunchAgents", ROOT=base / "Lanes")
        local.start()
        self.addCleanup(local.stop)
        fake = patch.object(lanes, "_command", side_effect=self.command)
        fake.start()
        self.addCleanup(fake.stop)
        self.loaded = None
        self.tcp = b""
        self.udp = b""
        self.actions = []
        self.fail_start = False
        self.pid = 123
        folder = lanes.ROOT / "17900"
        folder.mkdir(parents=True)
        (folder / "lane.json").write_text("{}")

    def command(self, args, _timeout):
        if args[0] == "/usr/sbin/lsof":
            self.assertIn("-Fpn", args)
            self.assertIn(f"-i{('TCP' if '-sTCP:LISTEN' in args else 'UDP')}:17895", args)
            return self.tcp if "-sTCP:LISTEN" in args else self.udp
        self.assertEqual(args[0], "/bin/launchctl")
        if args[1] == "bootstrap":
            self.assertEqual(args[2:], [lanes.DOMAIN, str(gw._job())])
            self.assertIsNone(self.loaded)
            self.actions.append("bootstrap")
            if self.fail_start:
                raise subprocess.CalledProcessError(5, args)
            self.loaded = plistlib.loads(gw._job().read_bytes())
            self.assertEqual(self.loaded["Label"], "local.routebar.global")
            self.assertTrue(self.loaded["RunAtLoad"] and self.loaded["KeepAlive"])
            self.assertEqual(self.loaded["ProgramArguments"][0], str(lanes.CORE))
            self.pid += 1
            self.tcp = f"p{self.pid}\nn127.0.0.1:17895\n".encode()
            return b""
        self.assertEqual(args[2:], [lanes.DOMAIN + "/local.routebar.global"])
        if args[1] == "bootout":
            self.assertIsNotNone(self.loaded)
            self.actions.append("bootout")
            self.loaded = None
            self.tcp = b""
            return b""
        self.assertEqual(args[1], "print")
        if self.loaded is None:
            raise subprocess.CalledProcessError(113, args)
        argv = "\n".join(self.loaded["ProgramArguments"])
        return (f"path = {gw._job()}\nprogram = {lanes.CORE}\narguments = {{\n"
                f"{argv}\n}}\nstate = running\npid = {self.pid}\n").encode()

    def test_single_tcp_listener_and_process_policy(self):
        _, raw = gw._plan(17897, BYPASS, [(APP, 17896), ("/Applications/Other.app/", 17900)])
        cfg = json.loads(raw)
        self.assertEqual(cfg["listeners"], [
            dict(name="RouteBar", type="mixed", listen="127.0.0.1", port=17895, udp=False)
        ])
        self.assertFalse(cfg["allow-lan"] or cfg["dns"]["enable"] or cfg["tun"]["enable"])
        self.assertFalse(cfg["external-controller"])
        self.assertEqual(cfg["find-process-mode"], "strict")
        self.assertEqual([p["port"] for p in cfg["proxies"]], [17896, 17897, 17900])
        self.assertTrue(all(p["type"] == "http" and p["server"] == "127.0.0.1" and not p["udp"]
                            for p in cfg["proxies"]))
        rules = cfg["rules"]
        self.assertEqual(rules[0], "NETWORK,udp,REJECT")
        self.assertEqual(rules[1:5], [
            "PROCESS-PATH-REGEX,^/Applications/CorpLink[.]app/Contents/.*,DIRECT",
            "PROCESS-NAME,CorplinkNe,DIRECT",
            "PROCESS-PATH-REGEX,^/Library/CorpLink/.*,DIRECT",
            "PROCESS-PATH,/usr/local/corplink/corplink-service,DIRECT",
        ])
        bound = next(r for r in rules if r.endswith(",Lane17896"))
        kind, pattern, _ = bound.split(",")
        self.assertEqual(kind, "PROCESS-PATH-REGEX")
        self.assertRegex(APP + "/Contents/MacOS/Main", pattern)
        self.assertFalse(re.search(pattern, APP + ".copy/Contents/MacOS/Main"))
        self.assertEqual(rules[-1], "MATCH,Lane17897")
        self.assertFalse(any(r.startswith("MATCH,") for r in rules[:-1]))

    def test_bypass_conversion_is_narrow(self):
        _, raw = gw._plan(17897, BYPASS + ["*", "0.0.0.0/0", "::/0", "*.com", "a,DIRECT",
                                             "https://domain.example", "1.2.3.4:443", "<bad>"])
        rules = json.loads(raw)["rules"]
        self.assertIn("IP-CIDR,203.0.113.16/28,DIRECT,no-resolve", rules)
        self.assertIn("IP-CIDR6,2001:db8::42/128,DIRECT,no-resolve", rules)
        self.assertIn("DOMAIN,login.example,DIRECT", rules)
        self.assertIn("DOMAIN-WILDCARD,*.office.example,DIRECT", rules)
        self.assertIn("DOMAIN-REGEX,^[a-z0-9_-]+$,DIRECT", rules)
        self.assertEqual(rules.count("IP-CIDR,192.168.0.0/16,DIRECT,no-resolve"), 1)
        self.assertEqual(gw._exception("192.168.*"), gw._exception("192.168.0.0/16"))
        self.assertEqual(gw._exception("169.254/16"), gw._exception("169.254.0.0/16"))
        self.assertEqual(raw, gw._plan(17897, BYPASS)[1])

    def test_idempotence_change_and_stop(self):
        self.assertIsNone(gw.current())
        gw.ensure(17897, BYPASS, [(APP, 17896)])
        self.assertTrue(gw.matches(17897, BYPASS, [(APP, 17896)]))
        self.assertFalse(gw.matches(17897, BYPASS, []))
        gw.ensure(17897, BYPASS[::-1], [(APP, 17896)])
        self.assertEqual(self.actions, ["bootstrap"])
        self.assertEqual(stat.S_IMODE(gw._root().stat().st_mode), 0o700)
        for f in [gw._job(), *gw._root().iterdir()]:
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        gw.ensure(17900, BYPASS)
        self.assertEqual(gw.current(), 17900)
        self.assertEqual(self.actions, ["bootstrap", "bootout", "bootstrap"])
        gw.stop()
        gw.stop()
        self.assertIsNone(gw.current())
        self.assertFalse(gw._job().exists())
        self.assertEqual(self.actions[-1], "bootout")
        self.assertEqual(len(self.actions), 4)

    def test_bad_ports_and_paths_do_not_disrupt_existing_gateway(self):
        gw.ensure(17897, [])
        for port in (17895, 17896, 17898, 17901, 17902, 17952, 17954, 7897, True):
            with self.assertRaises(ValueError):
                gw.ensure(port, [])
        for routes in ([(APP, 17898)], [("/tmp/Unrelated.app", 17897)], [(APP, 17897), (APP, 17900)]):
            with self.assertRaises(ValueError):
                gw.ensure(17897, [], routes)
        self.assertEqual(gw.current(), 17897)
        self.assertEqual(self.actions, ["bootstrap"])

    def test_foreign_socket_or_job_never_stopped(self):
        self.tcp = b"p456\nn127.0.0.1:17895\n"
        with self.assertRaises(ValueError):
            gw.ensure(17897, [])
        self.tcp = b""
        self.udp = b"p456\nn*:17895\n"
        with self.assertRaises(ValueError):
            gw.ensure(17897, [])
        self.udp = b""
        self.loaded = {"ProgramArguments": ["/unrelated"]}
        with self.assertRaises(ValueError):
            gw.ensure(17897, [])
        gw.stop()
        self.assertEqual(self.actions, [])
        self.assertIsNone(gw.current())

    def test_loaded_identity_and_unsafe_configuration(self):
        gw.ensure(17897, [])
        self.tcp = f"p{self.pid}\nn*:17895\n".encode()
        self.assertIsNone(gw.current())
        self.tcp = f"p{self.pid}\nn127.0.0.1:17895\n".encode()
        self.udp = self.tcp
        self.assertIsNone(gw.current())
        self.udp = b""
        profile = gw._owner()
        profile.write_bytes(profile.read_bytes().replace(b"MATCH,Lane17897", b"MATCH,DIRECT"))
        self.assertIsNone(gw.current())
        self.loaded["ProgramArguments"][-1] = "/unrelated"
        with self.assertRaises(ValueError):
            gw.stop()
        self.assertTrue(gw._job().exists())
        self.assertEqual(self.actions, ["bootstrap"])

    def test_failed_switch_allows_caller_rollback(self):
        gw.ensure(17897, BYPASS)
        self.fail_start = True
        with self.assertRaises(ValueError):
            gw.ensure(17900, [])
        self.assertIsNone(gw.current())
        self.assertFalse(gw._job().exists())
        self.fail_start = False
        gw.ensure(17897, BYPASS)
        self.assertTrue(gw.matches(17897, BYPASS))

    @unittest.skipUnless(ENGINE.is_file(), "bundled engine not built")
    def test_engine_syntax_only(self):
        target, raw = gw._plan(17897, BYPASS, [(APP, 17896), ("/Applications/工具.app", 17900)])
        target.parent.mkdir(mode=0o700)
        lanes._write(target, raw)
        subprocess.run([str(ENGINE), "-t", "-d", str(target.parent), "-f", str(target)],
                       cwd=target.parent, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=8, check=True)


if __name__ == "__main__":
    unittest.main()
