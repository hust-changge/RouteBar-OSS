"""Menu RPC preflight and live-route attribution using synthetic state."""
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"Backend"))
import control as c


class Controls(unittest.TestCase):
    def setUp(self):
        journal = patch.object(c.globalproxy, "STATE")
        journal.start().exists.return_value = False
        self.addCleanup(journal.stop)
        self.app = dict(id="com.anthropic.claudefordesktop", path="/Applications/Claude.app",
                        name="Claude", port=17897, entry=17896, warning="", running=False)
        self.appState = dict(bridge=True, extensionReady=True, issue="", front=True, tun=False,
                            routes=[dict(port=p,online=True) for p in (17897,17900)], apps=[self.app])
        self.bind = dict(action="bind",path=self.app["path"],port=17900,previous=17897)
        self.table = {"1":("0",self.app["path"]+"/Contents/MacOS/Claude")}
        for name, obj, attr, value in (("state",c,"status",self.appState),
                                       ("activate",c.bindings,"set_route",None),
                                       ("verify",c.lanes,"verify",True)):
            p = patch.object(obj,attr,return_value=value)
            setattr(self,name,p.start())
            self.addCleanup(p.stop)

    def test_switch_only_after_verification(self):
        self.verify.return_value = False
        with self.assertRaises(ValueError):
            c.request(self.bind)
        self.activate.assert_not_called()
        self.verify.return_value = True
        c.request(self.bind)
        self.activate.assert_called_once_with(self.app["path"],17900)

    def test_ui_only_shows_reviewed_errors(self):
        for error, expected in [
                (ValueError("无法解析模拟数据 secret.invalid"), "参数或本地配置校验未通过。"),
                (c.subscriptions._Error("订阅内容为空。"), "订阅内容为空。"),
                (c.globalproxy.mac._Issue("请检查代理。"), "请检查代理。")]:
            with patch.object(c, "request", side_effect=error), patch.object(c.os, "umask"), \
                    patch.object(c.sys, "stdin", buffer=BytesIO(b'{"action":"status"}')), \
                    patch.object(c.mcp_settings, "view", return_value={}), redirect_stdout(StringIO()) as output:
                c.main()
            result = json.loads(output.getvalue())
            self.assertFalse(result["ok"])
            self.assertEqual(result["message"], expected)
            self.assertNotIn("secret.invalid", output.getvalue())

    def test_home_chain_discloses_protocol_only(self):
        upstream = "private-relay.example"
        cfg = dict(proxies=[dict(name="Exit", type="socks5", server="1.1.1.1",
                                 **{"dialer-proxy": upstream}),
                            dict(name=upstream, type="anytls")])
        with tempfile.TemporaryDirectory() as tmp, patch.object(c,"ROOT", Path(tmp)), \
                patch.object(c,"read",return_value=cfg):
            home,_ = c.home_info({}, {})
        self.assertIn("AnyTLS", home["chain"])
        self.assertNotIn(upstream, str(home))
        self.assertNotIn("1.1.1.1", str(home))

    def test_block_wrong_or_stale_destination(self):
        for port in (7897,17898,17901,17954):
            with self.assertRaises(ValueError):
                c.request(dict(self.bind,port=port))
        with self.assertRaises(ValueError):
            c.request(dict(self.bind,previous=17902))
        self.activate.assert_not_called()

    def test_running_target_must_exit(self):
        self.app["running"]=True
        with self.assertRaises(ValueError):
            c.request(self.bind)
        self.activate.assert_not_called()

    def test_old_launcher_mismatch(self):
        with patch.object(c,"run",return_value="Claude --proxy-server=http://127.0.0.1:17896"):
            app = c.runtime(self.app,self.table,{"1":[17896]})
            self.assertTrue(app["explicit"])
            self.assertFalse(app["warning"])
            changed = c.runtime(dict(self.app,port=17900),self.table,{"1":[17896]})
            self.assertTrue(changed["warning"])
            self.assertEqual(changed["active"],0)
            self.assertEqual(changed["entry"],17900)

    def test_launch_stale_gate(self):
        req = dict(self.bind, action="launch", port=17897, id=self.app["id"])
        self.assertEqual(c.request(req),"")
        self.appState["routes"][0]["online"] = False
        with self.assertRaises(ValueError):
            c.request(req)

    def test_undeletable_active(self):
        with patch.object(c.lanes,"remove") as remove:
            for port in (17897,17896,17900):
                self.appState["apps"][0]["port"] = port
                with self.assertRaises(ValueError):
                    c.request(dict(action="remove",port=port))
            remove.assert_not_called()

    def test_no_apply_on_tun_or_inactive_extension(self):
        for field,value in (("tun",True),("extensionReady",False),("bridge",False)):
            with patch.dict(self.appState,{field:value}):
                with self.assertRaises(ValueError):
                    c.request(self.bind)
        self.activate.assert_not_called()

    def test_manual_recheck_can_reopen_a_recovered_home(self):
        self.appState["routes"][0]["online"] = False
        def recover():
            self.appState["routes"][0]["online"] = True
        with patch.object(c, "check_home_now", side_effect=recover), \
             patch.object(c, "read", return_value={"proxies":[{"type":"socks5","server":"8.8.8.8"}]}), \
             patch.object(c, "probe_home", return_value=True) as probe:
            c.request(dict(action="verify",port=17897))
            self.assertEqual(probe.call_count, 2)
        with patch.object(c, "check_home_now", side_effect=ValueError), \
             patch.object(c, "probe_home") as probe, self.assertRaises(ValueError):
            c.request(dict(action="verify",port=17897))
        probe.assert_not_called()

    def test_refuse_infrastructure(self):
        for name in ("CorpLink","ProxyBridge","RouteBar","Clash Verge"):
            with self.assertRaises(ValueError):
                c.stage_routes.check_path(Path("/Applications")/(name+".app"))

    def test_muse_reverts_via_dns_aware_front(self):
        self.app.update(id="com.meta.endo",port=17900)
        with patch.object(c,"validate_route"):
            c.request(dict(self.bind,previous=17900,port=17897))
        self.activate.assert_called_once_with(self.app["path"],17896)


if __name__ == "__main__":
    unittest.main()
