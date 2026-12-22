"""Offline global switch regressions. All files and OS interactions are synthetic."""
from contextlib import ExitStack
import json
from pathlib import Path
import plistlib
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Backend"))
import globalproxy as switch
import macproxy as mac

HOME, CUSTOM = 17897, 17900
ADDRESSES = {HOME: "192.0.2.42", CUSTOM: "2001:db8::42"}
SID = "AABBCCDD-EEEE-0000-1111-222233334444"
SERVICE = "Test Wi-Fi"
DORMANT = "dormant.example"


class GlobalProxyTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        store = base / "RouteBar"
        store.mkdir(mode=0o700)
        stack.enter_context(patch.multiple(switch, STORE=store, STATE=store / "system-proxy.json",
                                            CHOICE=store / "global-choice.json"))
        stack.enter_context(patch.multiple(switch.lanes, HOME=base / "Home", ROOT=store / "Lanes"))
        stack.enter_context(patch.object(mac, "PREFS", base / "preferences.plist"))
        # The subprocess mock is shared by macproxy and globalproxy. No command
        # other than a specifically modeled operation is ever permitted.
        self.command = stack.enter_context(patch.object(subprocess, "run", side_effect=self.fake_run))
        stack.enter_context(patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected process")))
        self.gate = Mock(spec=["ensure", "matches", "stop", "current"])
        self.gate.ensure.side_effect = self.ensure
        self.gate.matches.side_effect = lambda *args: args == self.active
        self.gate.stop.side_effect = self.stop
        self.gate.current.side_effect = lambda: self.active and self.active[0]
        stack.enter_context(patch.object(switch, "gateway", self.gate))
        self.active = None
        self.validate = Mock()
        self.actions = []
        self.checks = []
        self.takeover_at = None
        self.fail_at = set()
        self.fail_dormant_off = False
        self.mismatch = None
        self.timeout = None
        self.effective_override = None
        self.primary = {"IPv4": (SID, "en0"), "IPv6": (SID, "en0")}
        self.network = {"HTTPProxy": DORMANT, "HTTPPort": 8080, "HTTPEnable": 0,
                        "HTTPSProxy": "", "HTTPSPort": 0, "HTTPSEnable": 0,
                        "SOCKSProxy": "", "SOCKSPort": 0, "SOCKSEnable": 0,
                        "ExcludeSimpleHostnames": 1, "ExceptionsList": ["*.saved.example"],
                        "ProxyAutoConfigEnable": 0, "ProxyAutoConfigURLString": "unused-pac-value"}
        self.before = mac.snapshot(self.network)
        self.write_preferences()
        self.rules = switch.lanes.HOME / "app-routing/route.json"
        self.rules.parent.mkdir(parents=True)
        self.rules.write_text(json.dumps({"rules": [
            "DOMAIN-SUFFIX,office.example,DIRECT", "DOMAIN,login.example,DIRECT",
            "IP-CIDR,10.0.0.0/8,DIRECT,no-resolve", "DOMAIN,blocked.example,REJECT", "MATCH,Exit"
        ]}))
        root = switch.lanes.HOME / "exit"
        root.mkdir()
        (root / "config.yaml").write_text(json.dumps({"proxies": [
            {"type": "socks5", "server": ADDRESSES[HOME]}
        ]}))
        folder = switch.lanes.ROOT / str(CUSTOM)
        folder.mkdir(parents=True)
        (folder / "lane.json").write_text(json.dumps({"ip": ADDRESSES[CUSTOM]}))
        self.data = dict(bridge=True, extensionReady=True, engineReady=True, issue="", tun=False,
                         routes=[dict(port=port, online=True) for port in (HOME, CUSTOM)],
                         apps=[dict(path="/Applications/Zed.app", entry=17896),
                               dict(path="/Applications/Alpha.app", entry=CUSTOM)],
                         globalProxy=dict(available=True, note=""))

    def write_preferences(self):
        service = {"Interface": {"Type": "IEEE80211", "DeviceName": "en0"},
                   "UserDefinedName": SERVICE, "Proxies": self.network}
        prefs = {"NetworkServices": {SID: service}, "CurrentSet": "/Sets/demo",
                 "Sets": {"demo": {"Network": {"Service": {SID: {}}}}}}
        mac.PREFS.write_bytes(plistlib.dumps(prefs))

    def ensure(self, port, bypass, routes):
        self.assertTrue(switch.STATE.is_file(), "capture recovery state before starting the gateway")
        self.active = (port, bypass, routes)

    def stop(self):
        for key in mac.PROTOCOLS:
            self.assertNotEqual(mac.part(self.network, key), [mac.LOCAL, switch.PORT, True])
        self.active = None

    def fake_run(self, argv, **kwargs):
        executable, *args = argv
        if executable == "/usr/sbin/scutil":
            if args:
                self.assertEqual(args, ["--proxy"])
                cfg = self.effective_override if self.effective_override is not None else self.network
                values = [f"  {key} : {v}" for key, v in cfg.items() if isinstance(v, (int, str))]
                body = "<dictionary> {\n" + "\n".join(values) + "\n}"
            else:
                family = kwargs["input"].strip().split("/")[-1]
                self.assertIn(family, ("IPv4", "IPv6"))
                sid, dev = self.primary[family]
                body = f"  PrimaryService : {sid}\n  PrimaryInterface : {dev}\n"
            return subprocess.CompletedProcess(argv, 0, stdout=body)
        if executable == "/usr/sbin/networksetup":
            flag, label, *params = args
            self.assertEqual(label, SERVICE)
            self.assertTrue(flag.startswith("-set"))
            return self.networksetup(argv, flag[4:], params)
        if executable == "/usr/bin/curl":
            scheme, address = args[args.index("--proxy") + 1].split("://")
            self.assertIn(scheme, ("http", "socks5h"))
            self.assertEqual(address, f"127.0.0.1:{switch.PORT}")
            self.assertEqual(args[args.index("--noproxy") + 1], "")
            self.assertEqual(args[args.index("--proto") + 1], "=https")
            trace = "cloudflare.com" in args[-1]
            self.checks.append((scheme, trace))
            if trace and self.timeout == scheme:
                raise subprocess.TimeoutExpired("curl", 9)
            ip = "192.0.2.99" if scheme == self.mismatch else ADDRESSES[self.active[0]]
            body = f"ip={ip}\nloc=ZZ\n" if trace else ip
            return subprocess.CompletedProcess(argv, 0, stdout=body.encode())
        self.fail("unexpected OS command")

    def networksetup(self, argv, option, params):
        self.actions.append((option, params))
        if len(self.actions) in self.fail_at:
            return subprocess.CompletedProcess(argv, 0, stdout=b"** Error: simulated rejection")
        if option == "proxybypassdomains":
            self.network["ExceptionsList"] = [] if params == ["Empty"] else params
        else:
            state_only = option.endswith("state")
            proxy = option[:-5] if state_only else option
            key, = [k for k, value in mac.PROTOCOLS.items() if proxy == value]
            if state_only:
                self.assertEqual(params, ["off"])
                if self.fail_dormant_off and self.network.get(key + "Proxy") == DORMANT:
                    self.fail_dormant_off = False
                    return subprocess.CompletedProcess(argv, 1, stdout=b"")
                self.network[key + "Enable"] = 0
            else:
                host, port, auth = params
                self.assertEqual(auth, "off")
                # networksetup's final 'off' disables authentication only.
                self.network.update({key + "Proxy": host, key + "Port": int(port),
                                     key + "Enable": int(bool(host))})
        if self.takeover_at == len(self.actions):
            self.network.update(HTTPProxy="another.example", HTTPPort=8888, HTTPEnable=1)
        self.write_preferences()
        return subprocess.CompletedProcess(argv, 0, stdout=b"")

    def request(self, enabled=True, port=HOME, **extra):
        return switch.request(dict(enabled=enabled, port=port, **extra), self.data, self.validate)

    def view(self):
        return switch.status(self.data["routes"], self.data["apps"])

    def assert_restored(self):
        self.assertEqual(mac.snapshot(self.network), self.before)
        self.assertEqual(self.network["ProxyAutoConfigURLString"], "unused-pac-value")
        self.assertEqual(self.network["ExcludeSimpleHostnames"], 1)
        self.assertFalse(switch.STATE.exists())
        self.assertIsNone(self.active)

    def test_off_choice_never_touches_network_and_falls_back(self):
        self.assertEqual(switch.preference(self.data["routes"]), HOME)
        self.request(False, CUSTOM, previouslyOwned=False)
        self.assertEqual(switch.preference(self.data["routes"]), CUSTOM)
        self.assertEqual(switch.preference(self.data["routes"][:1]), HOME)
        self.data["routes"][1]["online"] = False
        with self.assertRaises(ValueError):
            self.request(False, CUSTOM)
        switch.CHOICE.write_text("not-json")
        self.assertEqual(switch.preference(self.data["routes"]), HOME)
        self.command.assert_not_called()
        self.validate.assert_not_called()
        self.gate.ensure.assert_not_called()

    def test_enable_switch_and_disable_after_route_files_disappear(self):
        self.assertTrue(self.view()["available"])
        self.request(previouslyOwned=False)
        self.assertEqual(self.view(), dict(enabled=True, owned=True, available=True, port=HOME, note=""))
        self.assertCountEqual(self.checks, [("http", True), ("socks5h", True)])
        saved = switch.active_record()
        self.assertEqual(saved["before"], self.before)
        self.assertEqual(saved["service"], [SID, "en0"])
        self.assertNotIn("unused-pac-value", switch.STATE.read_text())
        self.assertEqual(stat.S_IMODE(switch.STATE.stat().st_mode), 0o600)
        self.assertEqual(self.active[2], [("/Applications/Alpha.app", CUSTOM), ("/Applications/Zed.app", 17896)])
        self.assertIn("*.saved.example", self.active[1])
        self.assertIn("office.example", self.active[1])
        self.assertIn("*.office.example", self.active[1])
        self.assertNotIn("blocked.example", self.active[1])
        self.assertEqual(self.active[1].count("10.0.0.0/8"), 1)
        self.assertTrue(mac.ours(self.network, switch.PORT))
        self.assertEqual(len(self.actions), 4)
        self.request(True, CUSTOM, previouslyOwned=True)
        self.assertEqual(len(self.actions), 4, "switching lanes leaves system settings alone")
        self.assertEqual(self.view()["port"], CUSTOM)
        self.assertEqual(switch.active_record()["before"], self.before)
        self.rules.unlink()
        self.data.update(tun=True, bridge=False, routes=[])
        self.request(False, CUSTOM, previouslyOwned=True)
        self.assert_restored()
        self.assertEqual(switch.preference([dict(port=CUSTOM)]), CUSTOM)

    def test_external_pac_auth_and_vpn_are_not_overwritten(self):
        for setting in ({"HTTPEnable": 1}, {"ProxyAutoConfigEnable": 1}, {"ProxyAutoDiscoveryEnable": 1},
                        {"HTTPUser": "simulated"}, {"SOCKSPassword": "simulated"}, {"__INACTIVE__": 1}):
            with patch.dict(self.network, setting):
                self.write_preferences()
                self.assertEqual(self.view()["note"], mac.EXTERNAL)
                with self.assertRaises(ValueError):
                    self.request()
        self.write_preferences()
        self.effective_override = {"HTTPEnable": 1}
        self.assertEqual(self.view()["note"], mac.EXTERNAL)
        self.effective_override = None
        for device in ("utun8", "en3"):
            self.primary["IPv6"] = (SID, device)
            self.assertEqual(self.view()["note"], mac.UNAVAILABLE)
            with self.assertRaises(ValueError):
                self.request()
        self.assertFalse(self.actions)
        self.gate.ensure.assert_not_called()

    def test_new_mac_can_use_only_a_saved_exit_and_restore_existing_exceptions(self):
        (switch.STORE / "fresh-v1").touch()
        self.rules.unlink()
        self.data.update(routes=self.data["routes"][1:], apps=[])
        self.assertEqual(self.view()["port"], CUSTOM)
        self.assertFalse(self.actions)
        self.request(True, CUSTOM)
        self.assertTrue(self.view()["enabled"])
        self.assertIn("*.saved.example", self.active[1])
        self.assertIn("10.0.0.0/8", self.active[1])
        self.assertNotIn("office.example", self.active[1])
        self.request(False, CUSTOM)
        self.assert_restored()

    def test_stale_intent_failed_validate_and_unsafe_rules(self):
        for field, value in (("engineReady", False), ("extensionReady", False),
                             ("bridge", False), ("tun", True), ("issue", "changed")):
            with patch.dict(self.data, {field: value}), self.assertRaises(ValueError):
                self.request()
        with self.assertRaises(ValueError):
            self.request(previouslyOwned=True)
        self.validate.side_effect = ValueError("simulated failed validation")
        with self.assertRaises(ValueError):
            self.request()
        self.validate.side_effect = None
        for invalid in ("*", "0.0.0.0/0", "::/0", "-flag", "Empty"):
            with self.assertRaises(ValueError):
                mac.bypasses([], [invalid])
        self.assertFalse(self.actions)
        self.gate.ensure.assert_not_called()

    def test_httpproxy_probe_can_retry_but_address_mismatch_cannot(self):
        self.timeout = "http"
        self.mismatch = "socks5h"
        with self.assertRaises(ValueError):
            self.request()
        self.assertCountEqual(self.checks, [("http", True), ("http", False), ("socks5h", True)])
        self.assertFalse(self.actions)
        self.assertFalse(switch.CHOICE.exists())
        self.assert_restored()

    def test_switch_mismatch_rolls_back_without_system_changes(self):
        self.request()
        previous = switch.STATE.read_bytes()
        self.mismatch = "http"
        with self.assertRaises(ValueError):
            self.request(True, CUSTOM)
        self.assertEqual([c.args[0] for c in self.gate.ensure.call_args_list], [HOME, CUSTOM, HOME])
        self.assertEqual(switch.STATE.read_bytes(), previous)
        self.assertEqual(switch.preference(self.data["routes"]), HOME)
        self.assertEqual(len(self.actions), 4)
        self.assertTrue(self.view()["enabled"])

    def test_rules_and_app_drift_disable_switching(self):
        self.request()
        self.data["apps"][0]["entry"] = CUSTOM
        self.assertFalse(self.view()["available"])
        with self.assertRaises(ValueError):
            self.request(True, CUSTOM)
        self.data["apps"][0]["entry"] = 17896
        self.rules.write_text(json.dumps({"rules": []}))
        self.assertEqual(self.view()["note"], switch.REVIEW)
        self.request(False)
        self.assert_restored()

    def test_partial_enable_reverts_bypass_and_dormant_endpoint(self):
        self.fail_at = {3}  # bypass and HTTP succeeded; HTTPS was denied
        with self.assertRaises(ValueError):
            self.request()
        self.assert_restored()
        self.assertFalse(switch.CHOICE.exists())
        self.gate.stop.assert_called_once()

    def test_interrupted_rollback_keeps_journal_and_gateway(self):
        self.fail_at = {3, 4}  # deny HTTPS and then deny disabling HTTP
        with self.assertRaisesRegex(ValueError, switch.RECOVERY):
            self.request()
        self.assertTrue(self.view()["owned"])
        self.assertFalse(self.view()["enabled"])
        self.gate.stop.assert_not_called()
        self.request(False)
        self.assert_restored()

    def test_stop_failure_retries_without_rewriting_already_restored_network(self):
        self.network["ExceptionsList"] = []
        self.before = mac.snapshot(self.network)
        self.write_preferences()
        self.request()
        self.gate.stop.side_effect = ValueError("simulated stop failure")
        with self.assertRaises(ValueError):
            self.request(False)
        self.assertEqual(self.actions[-1], ("proxybypassdomains", ["Empty"]))
        self.assertEqual(mac.snapshot(self.network), self.before)
        self.assertTrue(switch.STATE.exists())
        writes = len(self.actions)
        self.gate.stop.side_effect = self.stop
        self.request(False)
        self.assertEqual(len(self.actions), writes)
        self.assert_restored()

    def test_malformed_state_requires_review_without_resetting_system(self):
        switch.STATE.write_text("bad-data")
        view = self.view()
        self.assertTrue(view["owned"])
        self.assertFalse(view["available"] or view["enabled"])
        self.assertEqual(view["note"], switch.REVIEW)
        with self.assertRaises(ValueError):
            self.request(False)
        self.command.assert_not_called()
        self.gate.stop.assert_not_called()
        self.assertTrue(switch.STATE.exists())

    def test_external_takeover_preserves_other_endpoint_and_exceptions(self):
        self.request()
        self.network.update(HTTPSProxy="external.example", HTTPSPort=3128, HTTPSEnable=1,
                            ExceptionsList=["external-only.example"])
        self.write_preferences()
        self.assertFalse(self.view()["available"])
        with self.assertRaises(ValueError):
            self.request(True, CUSTOM)
        self.request(False)
        self.assertEqual(mac.part(self.network, "HTTPS"), ["external.example", 3128, True])
        self.assertEqual(self.network["ExceptionsList"], ["external-only.example"])
        self.assertEqual(mac.part(self.network, "HTTP"), self.before["HTTP"])
        self.assertEqual(mac.part(self.network, "SOCKS"), self.before["SOCKS"])
        self.assertFalse(switch.STATE.exists())
        self.gate.stop.assert_called_once()

    def test_takeover_during_activation_does_not_overwrite_external_proxy(self):
        self.takeover_at = 1  # a second app claims HTTP while writing bypass
        with self.assertRaises(ValueError):
            self.request()
        self.assertEqual(mac.part(self.network, "HTTP"), ["another.example", 8888, True])
        self.assertEqual(self.network["ExceptionsList"], self.before["exceptions"])
        self.assertFalse(switch.STATE.exists())
        self.assertIsNone(self.active)

    def interrupt_dormant_restore(self):
        self.request()
        self.fail_dormant_off = True
        with self.assertRaises(ValueError):
            self.request(False)
        self.assertEqual(mac.part(self.network, "HTTP"), [DORMANT, 8080, True])
        self.assertTrue(switch.active_record().get("pending"))
        self.gate.stop.assert_not_called()

    def test_resume_interrupted_restore_of_dormant_address(self):
        self.interrupt_dormant_restore()
        self.request(False)
        self.assert_restored()

    def test_interrupted_restore_respects_subsequent_external_change(self):
        self.interrupt_dormant_restore()
        self.network.update(HTTPProxy="replacement.example", HTTPPort=9000, HTTPEnable=1)
        self.write_preferences()
        self.request(False)
        self.assertEqual(mac.part(self.network, "HTTP"), ["replacement.example", 9000, True])
        self.assertFalse(switch.STATE.exists())
        self.assertIsNone(self.active)


if __name__ == "__main__":
    unittest.main()
