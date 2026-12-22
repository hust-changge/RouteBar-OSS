"""No installed application or network required."""
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"Backend"))
import routebar_mcp as server
import mcp_settings as policy
from mcp_stdio import ToolError


class ServerTests(unittest.TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        tmp=Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.multiple(policy,STORE=tmp,POLICY=tmp/"access"))
        stack.enter_context(patch.object(server.c,"STORE",tmp))
        self.state=dict(routes=[dict(port=17897,online=True,name="Home",ip="203.•••.•••.42",checked=40),
                                dict(port=17900,online=True,name="Proxy",ip="192.0.*.*",checked=30)],
               apps=[dict(name="Demo",path="/Applications/Demo.app",id="org.example.demo",running=False,
                          warning="",entry=17896,port=17897,active=1)],
               feeds=[dict(name="https://invalid.test?token=hidden",id="hidden",nodes=[dict(secret="hidden")],updated=20,refreshable=True)],
               globalProxy=dict(enabled=False,owned=False,available=True,port=17897),corp=True,tun=False,
               bridge=True,extensionReady=True,engineReady=True,front=True,systemProxy=False,issue="")
        stack.enter_context(patch.object(server.c,"status",return_value=self.state))
        self.perform=stack.enter_context(patch.object(server.c,"request",return_value="untrusted hidden"))
        stack.enter_context(patch.object(server.c,"read",return_value=dict(rules=["DOMAIN-SUFFIX,hidden,DIRECT"])))
        self.mutations=[
            ("routebar_set_global",dict(enabled=True,route_id="home")),
            ("routebar_set_app_route",dict(app_id=server._app_id(self.state["apps"][0]),
                                          route_id=server._route_id(self.state["routes"][1]))),
            ("routebar_refresh_subscription",dict(subscription_id=server._sub_id(self.state["feeds"][0])))]

    def test_default_closed_and_corrupt_state(self):
        self.assertEqual(server.tools(),[])
        policy.configure(True,"control")
        policy.POLICY.chmod(0o644)
        self.assertEqual(server.tools(),[])
        policy.POLICY.chmod(0o600)
        policy.POLICY.write_text("{")
        self.assertEqual(server.tools(),[])
        with self.assertRaises(ToolError):
            server.call("routebar_status",{})

    def test_read_only_and_data_minimization(self):
        policy.configure(True,"read")
        self.assertEqual(len(server.tools()),6)
        for tool in server.tools():
            self.assertTrue(tool["annotations"]["readOnlyHint"])
            if tool["name"]=="routebar_verify_exit":
                continue
            result=json.dumps(server.call(tool["name"],{}))
            for item in ("hidden","https://","org.example.demo","/Applications","17897"):
                self.assertNotIn(item,result)
        for name,payload in self.mutations:
            with self.assertRaises(ToolError):
                server.call(name,payload)
        self.perform.assert_not_called()

    def test_no_extra_fields_or_escalation(self):
        policy.configure(True,"control")
        for name,payload in [("mcp_settings",{"mode":"control"}),("routebar_set_global",{"enabled":1}),
                             ("routebar_set_global",{"enabled":True,"port":7897}),
                             ("routebar_set_global",{"enabled":False,"route_id":"home"}),
                             ("routebar_verify_exit",{"url":"https://invalid.test"}),
                             ("routebar_verify_exit",{"app_id":"a","route_id":"b"}),
                             ("routebar_refresh_subscription",{"subscription_id":"../"}),
                             ("routebar_set_app_route",{"app_id":"unknown","route_id":"home"})]:
            with self.assertRaises(ToolError):
                server.call(name,payload)
        self.perform.assert_not_called()

    def test_labels_filter_personal_data_and_compatibility_characters(self):
        policy.configure(True, "read")
        for label in ("demo＠example。test", "１２３４５６７８９０", "账号 Demo", "api_key abc",
                      "２０３．０．１１３．１", "demo.example线路", "https：／／hidden"):
            self.state["routes"][0]["name"] = label
            result = server.call("routebar_list_routes", {})
            self.assertEqual(result["routes"][0]["name"], "线路")
            self.assertEqual(result["routes"][1]["name"], "Proxy")

    def test_application_entry_probe_is_readonly(self):
        policy.configure(True,"read")
        with patch.object(server.globalproxy,"_expected",return_value="hidden"), \
                patch.object(server.c,"probe_home",return_value=True) as test:
            app=self.mutations[1][1]["app_id"]
            out=server.call("routebar_verify_exit",{"app_id":app})
            test.assert_called_once_with(17896,"hidden")
            self.assertTrue(out["matches_expected_ip"])
            self.assertFalse(out["app_traffic_proven"])
            self.assertNotIn("hidden",str(out))
            self.state["routes"][0]["online"]=False
            with self.assertRaises(ToolError):
                server.call("routebar_verify_exit",{})
            self.assertEqual(test.call_count,1)
        self.perform.assert_not_called()

    def test_control_routes_only_through_checked_actions(self):
        policy.configure(True,"control")
        self.assertEqual(len(server.tools()),9)
        for name,payload in self.mutations:
            result=server.call(name,payload)
            self.assertTrue(result["changed"])
            self.assertNotIn("hidden",repr(result))
        self.assertEqual([q.args[0]["action"] for q in self.perform.call_args_list],["global","bind","refresh"])
        self.assertEqual(self.perform.call_args_list[1].args[0]["port"],17900)
        policy.configure(False,"control")
        self.assertEqual(policy.settings(),(False,"read"))
        self.assertEqual(server.tools(),[])

    def test_no_running_app_change_or_leak(self):
        policy.configure(True,"control")
        self.state["apps"][0]["running"]=True
        with self.assertRaises(ToolError):
            server.call(*self.mutations[1])
        self.perform.assert_not_called()
        self.perform.side_effect=ValueError("hidden")
        with self.assertRaises(ToolError) as e:
            server.call(*self.mutations[0])
        self.assertNotIn("hidden",str(e.exception))

    def test_permission_checked_again_inside_lock(self):
        policy.configure(True,"control")
        def revoke():
            policy.configure(True,"read")
            return self.state
        server.c.status.side_effect=revoke
        with self.assertRaises(ToolError):
            server.call(*self.mutations[0])
        self.perform.assert_not_called()
