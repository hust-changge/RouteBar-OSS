"""Regression tests for the hand-off from feed to independent lane."""
import json
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Backend"))
import control as c
import lanes
import subscriptions as sub


class MigrationTests(unittest.TestCase):
    def setUp(self):
        from vault_double import fake_vault
        fake_vault(self)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for obj, key, val in ((lanes, "HOME", root/"Home"), (lanes, "ROOT", root/"Lanes"),
                              (lanes, "AGENTS", root/"LaunchAgents"),
                              (sub, "ROOT", root/"Feeds")):
            stub = patch.object(obj, key, val)
            stub.start()
            self.addCleanup(stub.stop)
        (lanes.HOME/"exit").mkdir(parents=True)
        old = dict(type="socks5", name="Old", server="8.8.8.8", port=1234,
                   username="fake", password="fake-secret",
                   interface="blocked", **{"dialer-proxy": "Obsolete"})
        lanes._write(lanes.HOME/"exit/config.yaml", dict(proxies=[old]))
        doc = dict(proxies=[dict(name="测试节点 官网https://invalid.example", type="anytls",
                                 server="demo.invalid", port=443, password="demo-secret",
                                 **{"dialer-proxy": "old", "skip-cert-verify": True})])
        c.request(dict(action="subscribe", name="测试", text=json.dumps(doc)))
        self.feed, = sub.catalog()
        self.node, = self.feed["nodes"]
        self.spec = dict(name="copy", exitPort=17897, relay="node", nodeID=self.node["id"])

    def test_legacy_controller_keeps_private_label_out_of_argv(self):
        name = "private-exit.example"
        cfg = dict(proxies=[dict(type="socks5", name=name, server="192.0.2.1")],
                   listeners=[dict(port=17898, listen="127.0.0.1", proxy=name, users=[{}])],
                   port=17897, tun={"enable":False}, profile={"store-selected":False},
                   **{"allow-lan":False, "proxy-groups":[{"proxies":["REJECT"]}]})
        with patch.object(c.os, "umask"), patch.object(Path, "read_text", return_value=json.dumps(cfg)), \
                patch.object(c.subprocess, "run") as run:
            select = runpy.run_path(str(Path(c.__file__).with_name("home.py")))["select"]
            select(True)
            select(False)
        enable, block, disconnect = run.call_args_list
        for call, expected in [(enable, name), (block, "REJECT")]:
            self.assertNotIn(name, repr(call.args))
            self.assertIn("@-", call.args[0])
            self.assertEqual(json.loads(call.kwargs["input"]), {"name":expected})
        self.assertIn("DELETE", disconnect.args[0])

    def test_standalone_node_pins_only_an_explicit_selection(self):
        spec = dict(name="direct",exitNodeID=self.node["id"])
        with self.assertRaises(ValueError):
            lanes._configuration(spec,17900)  # unverified TLS
        node = dict(name="test",server="example.invalid",port=443,type="anytls",password="demo")
        with patch.object(sub,"node",side_effect=lambda _:node.copy()):
            info,cfg = lanes._configuration(spec,17900)
            self.assertEqual(info["ip"],"")
            self.assertTrue(info["nodeExit"])
            self.assertEqual(cfg["proxies"][0]["name"],"Exit")
            self.assertEqual(cfg["proxy-groups"][0]["proxies"][0],"REJECT")
            with self.assertRaises(ValueError):
                lanes._configuration(dict(spec,exitPort=17897),17900)
            with patch.object(lanes,"_command",side_effect=lanes.subprocess.CalledProcessError(113,"print")), \
                 patch.object(lanes,"_free",return_value=True), patch.object(lanes,"CORE",Path("/usr/bin/true")), \
                 patch.object(lanes,"_discover",return_value="1.1.1.1") as discover, \
                 patch.object(lanes,"_install"),patch.object(lanes,"_wait",return_value=True):
                port=lanes.create(spec)
                self.assertEqual(discover.call_count,1)
                self.assertEqual(lanes._read(lanes.ROOT/str(port)/"lane.json")["ip"],"1.1.1.1")
                with self.assertRaises(ValueError):
                    lanes._saved_exit(port)

    def test_standalone_node_never_pins_invalid_addresses(self):
        listener={"port":17901,"users":[{"password":"demo"}]}
        for answer in (b"ip=127.0.0.1",b"ip=10.0.0.1",b"ip=1.1.1.1\\nip=8.8.8.8",b"invalid"):
            with patch.object(lanes,"_command",return_value=answer):
                self.assertIsNone(lanes._probe_address(listener))

    def test_relay_replacement(self):
        self.assertEqual(self.node["name"], "测试节点")
        self.assertTrue(self.node["insecure"])
        info, cfg = lanes._configuration(self.spec, 17900)
        self.assertEqual(info["ip"], "8.8.8.8")
        self.assertEqual(cfg["proxy-groups"][0]["proxies"][0], "REJECT")
        final, relay = cfg["proxies"]
        self.assertEqual(final["dialer-proxy"], relay["name"])
        self.assertEqual(final["password"], "fake-secret")
        self.assertNotIn("interface", final)
        self.assertNotIn("dialer-proxy", relay)
        self.assertNotIn("secret", repr(info) + repr(self.feed))
        c.request(dict(action="unsubscribe", id=self.feed["id"]))
        with self.assertRaises(ValueError):
            lanes._configuration(self.spec, 17902)
        self.assertEqual(relay["password"], "demo-secret")

    def test_existing_custom_exit_and_invalid_ports(self):
        info, cfg = lanes._configuration(dict(name="A", kind="http", host="proxy.invalid", port=8888,
                                               relay="none", ip="8.8.4.4"), 17900)
        saved = lanes.ROOT/"17900"
        saved.mkdir(parents=True)
        lanes._write(saved/"lane.json", info)
        lanes._write(saved/"config.yaml", cfg)
        result, config = lanes._configuration(dict(self.spec, exitPort=17900), 17902)
        self.assertEqual(result["ip"], "8.8.4.4")
        self.assertEqual(config["proxies"][0]["server"], "proxy.invalid")
        for port in [17898, 17901, 7897, True, 17897.0, "../"]:
            with self.assertRaises(ValueError):
                lanes._configuration(dict(self.spec, exitPort=port), 17902)

    def test_no_ambiguous_or_empty_source(self):
        for args in [{},dict(url="https://example.invalid",text="proxies: []")]:
            with self.assertRaises(ValueError):
                c.request(dict(action="subscribe", name="conflict", **args))

    def test_legacy_app_binary_not_used(self):
        self.assertEqual(lanes.CORE, Path.home()/"Library/Application Support/RouteBar/Runtime/mihomo")
        self.assertFalse(any("Clash Verge.app/" in (Path(m.__file__).read_text())
                             for m in (c, lanes, sub)))
