"""First-run routing without any of the private 2.2 services or machine settings."""
from contextlib import ExitStack
import json
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Backend"))
import control as c
import gateway
import globalproxy
import lanes
import routebar_mcp as mcp


class FreshInstall(unittest.TestCase):
    def setUp(self):
        from vault_double import fake_vault
        fake_vault(self)
        ctx = ExitStack()
        self.addCleanup(ctx.close)
        self.user = Path(ctx.enter_context(tempfile.TemporaryDirectory()))
        store = self.user / "RouteBar"
        legacy = self.user / "ClaudeMuseNetwork"
        core = store / "Runtime/mihomo"
        core.parent.mkdir(parents=True)
        core.touch(mode=0o700)
        self.marker = store / "fresh-v1"
        self.marker.touch()
        ctx.enter_context(patch.object(Path, "home", return_value=self.user))
        ctx.enter_context(patch.multiple(c, STORE=store, ROOT=legacy))
        ctx.enter_context(patch.multiple(lanes, ROOT=store / "Lanes", HOME=legacy, CORE=core,
                                         AGENTS=self.user / "LaunchAgents"))
        ctx.enter_context(patch.object(c.subscriptions, "ROOT", store / "Subscriptions"))
        ctx.enter_context(patch.multiple(globalproxy, STORE=store, CHOICE=store / "choice",
                                         STATE=store / "journal"))
        ctx.enter_context(patch.object(c, "run", return_value=""))
        ctx.enter_context(patch.object(c.bindings, "current", return_value=[]))
        ctx.enter_context(patch.object(c, "bridge_ok", return_value=True))
        ctx.enter_context(patch.object(c, "extension_ok", return_value=True))
        ctx.enter_context(patch.object(mcp, "settings", return_value=(True, "control")))
        ctx.enter_context(patch.object(globalproxy.mac, "inspect_free", return_value=None))
        ctx.enter_context(patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected OS command")))
        self.python = self.user / "Applications/RouteBar.app/Contents/Resources/Python/bin/python3"
        self.python.parent.mkdir(parents=True)
        self.python.touch(mode=0o700)

    def test_empty_install_has_no_inherited_home_or_global_proxy(self):
        with patch.object(c, "controller", side_effect=AssertionError("legacy socket")), \
             patch.object(c, "read", side_effect=AssertionError("legacy configuration")):
            state = c.status()
            self.assertTrue(state["fresh"] and state["engineReady"])
            self.assertFalse(state["front"] or state["tun"] or state["issue"])
            self.assertEqual(state["routes"], [])
            self.assertFalse(state["globalProxy"]["available"])
            self.assertEqual(state["globalProxy"]["port"], 0)
            summary = mcp.call("routebar_status", {})
            self.assertTrue(summary["fresh"])
            self.assertFalse(summary["home_configured"] or summary["home_verified"])
            self.assertEqual(mcp.call("routebar_list_routes", {}), {"routes": []})
            self.assertIsNone(summary["global_proxy"]["selected_route_id"])
            office = mcp.call("routebar_check_office", {})
            self.assertFalse(office["intranet_tested"])
            self.assertEqual(office["configured_direct_rules"], 0)
            for name, args in [("routebar_verify_exit", {}), ("routebar_set_global", {"enabled": True})]:
                with self.assertRaises(mcp.ToolError):
                    mcp.call(name, args)
            with patch.object(c, "check_home_now") as signal:
                for port in (17896, 17897):
                    with self.assertRaises(ValueError):
                        c.request(dict(action="verify", port=port))
                signal.assert_not_called()
            self.assertFalse(globalproxy.STATE.exists())
            lanes.CORE.unlink()
            self.assertFalse(c.status()["engineReady"])

    def test_missing_marker_does_not_hide_a_broken_legacy_install(self):
        self.marker.unlink()
        with patch.object(c, "controller", return_value={}):
            state = c.status()
        self.assertFalse(state["fresh"] or state["engineReady"])
        self.assertEqual([route["port"] for route in state["routes"]], [c.HOME])
        self.assertFalse(state["routes"][0]["online"])

    def test_no_legacy_reuse_even_if_stale_files_exist(self):
        (lanes.HOME / "exit").mkdir(parents=True)
        (lanes.HOME / "app-routing").mkdir()
        lanes._write(lanes.HOME / "exit/config.yaml", dict(proxies=[
            dict(type="socks5", server="1.1.1.1", port=8000),
            dict(type="anytls", server="relay.example", port=443, password="legacy"),
        ]))
        lanes._write(lanes.HOME / "app-routing/route.json", dict(rules=["DOMAIN-SUFFIX,old.example,DIRECT"]))
        for port in (17896, 17897):
            with self.assertRaises(ValueError):
                lanes._saved_exit(port)
            with self.assertRaises(ValueError):
                gateway._check_port(port, bound=True)
        with self.assertRaises(ValueError):
            lanes._home_relay()
        self.assertNotIn("old.example", repr(lanes._rules()))
        self.assertIn("IP-CIDR,10.0.0.0/8,REJECT,no-resolve", lanes._rules())

    def test_first_custom_lane_and_node_exit_use_bundled_python(self):
        c.request(dict(action="subscribe", name="Demo", text="anytls://fixture@relay.invalid:443#AnyTLS"))
        node = c.status()["feeds"][0]["nodes"][0]
        custom = dict(name="Custom", kind="socks5", host="proxy.invalid", port=1080, ip="1.1.1.1",
                      relay="node", nodeID=node["id"])
        direct = dict(name="Direct", exitNodeID=node["id"])

        def launch(args, timeout):
            self.assertEqual(args[0], "/bin/launchctl")
            if args[1] == "print":
                raise subprocess.CalledProcessError(113, args)
            self.assertEqual(args[1], "bootstrap")
            self.assertEqual(Path(args[-1]).parent, lanes.AGENTS)
            return b""

        def verified(folder):
            lanes._status(folder, True, int(time.time()))
            return True

        with patch.object(lanes, "_free", return_value=True), \
             patch.object(lanes, "_command", side_effect=launch), \
             patch.object(lanes, "_discover", return_value="8.8.8.8"), \
             patch.object(lanes, "_wait", side_effect=verified), \
             patch.object(lanes, "_running", return_value=True):
            for spec in (custom, direct):
                c.request(dict(action="create", spec=spec))
            first, second = c.status()["routes"]
            self.assertFalse(first["nodeExit"])
            self.assertTrue(second["nodeExit"])
            for row in (first, second):
                args = plistlib.loads(lanes._job(row["port"]).read_bytes())["ProgramArguments"]
                self.assertEqual(args[0], str(self.python))
                self.assertNotIn("fixture", repr(args))
                cfg = lanes._read(lanes._folder(row["port"]) / "config.yaml")
                self.assertFalse(cfg["dns"]["enable"] or cfg["tun"]["enable"])
                self.assertEqual(cfg["proxy-groups"][0]["proxies"][0], "REJECT")
            self.assertEqual(c.status()["globalProxy"]["port"], first["port"])
            self.assertFalse(mcp.call("routebar_status", {})["home_verified"])
            with patch.object(globalproxy, "_probe", return_value=True) as probe:
                out = mcp.call("routebar_verify_exit", {})
                probe.assert_called_once_with("http", custom["ip"], port=first["port"])
                self.assertEqual(out["route_id"], mcp._route_id(first))
            lanes._status(lanes._folder(first["port"]), False, int(time.time()))
            self.assertEqual(c.status()["globalProxy"]["port"], second["port"])
            self.assertFalse(globalproxy.STATE.exists() or globalproxy.CHOICE.exists())
            _, raw = gateway._plan(second["port"], ["*.saved.example"])
            rules = json.loads(raw)["rules"]
            self.assertIn("PROCESS-NAME,CorplinkNe,DIRECT", rules)
            self.assertIn("IP-CIDR,192.168.0.0/16,DIRECT,no-resolve", rules)
            self.assertEqual(rules[-1], "MATCH,Lane" + str(second["port"]))


if __name__ == "__main__":
    unittest.main()
