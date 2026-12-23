"""Menu RPC preflight and live-route attribution using synthetic state."""
from contextlib import nullcontext, redirect_stdout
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

    def test_latency_reports_verified_median_in_ms_without_guard_changes(self):
        self.appState["routes"][0]["activeRelay"] = 1
        outputs = [c.subprocess.CompletedProcess([], 0, stdout=b"ip=192.0.2.1\nloc=US\n\n200 " + raw)
                   for raw in (b"0.199500", b"1.235999", b"0.250499")]
        with patch.object(c.globalproxy, "_expected", return_value="192.0.2.1"), \
             patch.object(c.subprocess, "run", side_effect=outputs) as curl, \
             patch.object(c, "check_home_now") as check:
            result = c.request(dict(action="latency", port=17897))
        self.assertEqual(result, dict(port=17897, activeRelay=1, ms=250, samples=[200,1236,250]))
        check.assert_not_called()
        self.verify.assert_not_called()
        self.assertEqual(curl.call_count, 3)
        for call in curl.call_args_list:
            args = call.args[0]
            self.assertEqual(args[:2], ["/usr/bin/curl", "-q"])
            self.assertEqual(args[args.index("--proxy")+1], "http://127.0.0.1:17897")
            self.assertEqual(args[args.index("--noproxy")+1], "")
            self.assertIn("%{time_starttransfer}", args[args.index("--write-out")+1])
            self.assertEqual(args[-1], c.lanes.PROBE)
            self.assertNotIn("192.0.2.1", repr(call))
            self.assertEqual(set(call.kwargs["env"]), {"PATH", "LC_ALL"})

    def test_latency_uses_standard_lane_port_and_normalizes_ipv6(self):
        output = c.subprocess.CompletedProcess([], 0, stdout=b"ip=2001:db8:0:0::1\nloc=JP\n200 0.082000")
        with patch.object(c.globalproxy, "_expected", return_value="2001:db8::1"), \
             patch.object(c.subprocess, "run", return_value=output) as curl:
            result = c.request(dict(action="latency", port=17900))
        self.assertEqual(result["ms"], 82)
        self.assertIn("http://127.0.0.1:17900", curl.call_args.args[0])
        self.verify.assert_not_called()

    def test_latency_refuses_unprotected_targets_and_offline_routes(self):
        with patch.object(c, "_latency_sample") as send, patch.object(c.globalproxy, "_expected") as read:
            for port in (17896,17898,17901,17902,7897,True,"17897"):
                with self.assertRaises(ValueError):
                    c.request(dict(action="latency",port=port))
            for tun in (True, None):
                with patch.dict(self.appState, tun=tun), self.assertRaises(ValueError):
                    c.request(dict(action="latency",port=17897))
            self.appState["routes"][0]["online"] = False
            with self.assertRaises(ValueError):
                c.request(dict(action="latency",port=17897))
            send.assert_not_called()
            read.assert_not_called()

    def test_latency_rejects_invalid_or_ambiguous_responses(self):
        base = b"ip=192.0.2.1\nloc=US\n200 0.128000"
        for raw in (b"ip=192.0.2.1\n"+base, b"loc=CA\n"+base, base.replace(b"US", b"CA"),
                    base.replace(b"192.0.2.1", b"192.0.2.2"), base.replace(b"200 ", b"302 "),
                    base[:-8], base[:-8]+b"0.000000",base[:-8]+b"NaN", b"\xff"):
            with patch.object(c.subprocess, "run", return_value=c.subprocess.CompletedProcess([], 0, raw)), \
                 self.assertRaises(c._Issue):
                c._latency_sample(17897,"192.0.2.1")

    def test_latency_rejects_partial_timeout_and_redacts_details(self):
        good = c.subprocess.CompletedProcess([], 0, b"ip=192.0.2.1\nloc=US\n200 0.121000")
        for error in (c.subprocess.TimeoutExpired("hidden", 10), c.subprocess.CalledProcessError(28, "hidden")):
            with patch.object(c.globalproxy, "_expected", return_value="192.0.2.1"), \
                 patch.object(c.subprocess, "run", side_effect=[good, error]) as send, \
                 self.assertRaisesRegex(c._Issue, "超时") as failure:
                c.request(dict(action="latency",port=17897))
            self.assertNotIn("hidden", str(failure.exception))
            self.assertEqual(send.call_count, 2)

    def test_latency_discards_samples_on_relay_or_ip_change(self):
        for relay, expected, online in ((1, "192.0.2.1", True), (0, "192.0.2.2", True), (0, "192.0.2.1", False)):
            self.appState["routes"][0]["activeRelay"] = 0
            after = dict(self.appState, routes=[dict(port=17897,online=online,activeRelay=relay)])
            with patch.object(c, "status", return_value=after), patch.object(c, "_latency_sample", return_value=30), \
                 patch.object(c.globalproxy, "_expected", side_effect=["192.0.2.1", expected]), \
                 self.assertRaises(c._Issue):
                c.measure_latency(self.appState, 17897)

    def test_latency_rpc_only_exposes_timing_on_success(self):
        result = dict(port=17900, activeRelay=None, ms=123, samples=[114,123,125])
        with patch.object(c, "operation", return_value=nullcontext()), \
             patch.object(c.os, "umask"), patch.object(c.mcp_settings, "view", return_value={}):
            for ok in (True, False):
                with patch.object(c.sys, "stdin", buffer=BytesIO(b'{"action":"latency","port":17900}')), \
                     patch.object(c, "measure_latency", return_value=result,
                                  side_effect=None if ok else c._Issue("超时")), redirect_stdout(StringIO()) as out:
                    c.main()
                response = json.loads(out.getvalue())
                self.assertEqual(response["ok"], ok)
                self.assertEqual(response.get("latency"), result if ok else None)
                self.assertIsInstance(response["message"], str)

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
