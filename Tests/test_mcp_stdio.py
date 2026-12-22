"""Protocol tests in isolated subprocesses with an in-memory mock backend."""
import json
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest

BACKEND = Path(__file__).resolve().parents[1] / "Backend"
FIXTURE = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import mcp_stdio as m
m.POLL = 0.04
policy = Path(sys.argv[2])

class Backend:
    def settings(self):
        if not policy.exists():
            raise IOError('not-for-client')
        state = policy.read_text()
        return state != 'off',state
    def tools(self):
        names = ['status','long','hidden','reviewed']
        if self.settings()[1] == 'control':
            names.append('set_route')
        return [dict(name=s, inputSchema=dict(type='object')) for s in names]
    def call(self,name,args):
        if name == 'hidden':
            raise RuntimeError('not-for-client')
        if name == 'reviewed':
            raise m.ToolError('当前不可用。')
        if name == 'long':
            time.sleep(.25)
        if name == 'set_route':
            policy.with_name('write').touch()
        return {'message': '本机状态', 'ok': True}
m.serve(Backend())
"""
NS = "io.modelcontextprotocol/"
META = {NS + "protocolVersion":"2026-07-28", NS + "clientInfo":dict(name="test", version="1"),
        NS + "clientCapabilities":{}}


def req(rid, method, **params):
    msg = dict(jsonrpc="2.0", method=method, params=params)
    if rid is not None:
        msg["id"] = rid
    return json.dumps(msg, ensure_ascii=False).encode() + b"\n"


def init(ver="2025-11-25"):
    return req(1, "initialize", protocolVersion=ver, clientInfo=dict(name="test",version="1"),
               capabilities={}) + req(None,"notifications/initialized")


class WireTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.policy = Path(tmp.name)/"policy"
        self.policy.write_text("read")
        self.cmd = [sys.executable,"-IBu","-c",FIXTURE,str(BACKEND),str(self.policy)]

    def exchange(self, payload):
        r = subprocess.run(self.cmd, input=payload, capture_output=True, check=True, timeout=6)
        self.assertEqual(r.stderr,b"")
        self.assertNotIn(b"not-for-client", r.stdout)
        return [json.loads(line) for line in r.stdout.splitlines()]

    def test_supported_legacy_revisions_and_fallback(self):
        for version in ("2024-11-05","2025-03-26","2025-06-18","2025-11-25","2099-01-01"):
            with self.subTest(version=version):
                out=self.exchange(init(version) + req(2,"ping") + req(3,"tools/list")
                                  + req("call","tools/call",name="status"))
                self.assertEqual(len(out),4)
                hello = out[0]["result"]
                self.assertEqual(hello["protocolVersion"],min(version,"2025-11-25"))
                self.assertEqual(hello["serverInfo"],dict(name="routebar",version="2.5.0"))
                self.assertTrue(hello["capabilities"]["tools"]["listChanged"])
                self.assertEqual(out[1]["result"],{})
                self.assertNotIn("set_route",[t["name"] for t in out[2]["result"]["tools"]])
                self.assertEqual(out[3]["id"],"call")
                result=out[3]["result"]
                self.assertFalse(result["isError"])
                self.assertEqual(json.loads(result["content"][0]["text"])["message"],"本机状态")

    def test_notifications_do_not_invoke_tools_or_get_replies(self):
        self.policy.write_text("control")
        out = self.exchange(init() + req(None,"tools/call",name="set_route")
                            + req(None,"notifications/roots/list_changed") + req(2,"ping"))
        self.assertEqual([o["id"] for o in out],[1,2])
        self.assertFalse(self.policy.with_name("write").exists())

    def test_disabled_stays_connected_and_policy_errors_fail_closed(self):
        for state in ("off", "unexpected", None):
            if state is None:
                self.policy.unlink()
            else:
                self.policy.write_text(state)
            hello, listing, call = self.exchange(init() + req("a","tools/list")
                                                + req("b","tools/call",name="set_route"))
            self.assertIn("result",hello)
            self.assertEqual(listing["result"]["tools"],[])
            self.assertTrue(call["result"]["isError"])
        self.assertFalse(self.policy.with_name("write").exists())

    def test_call_and_protocol_errors_are_distinct_and_redacted(self):
        out = self.exchange(init() + req(2,"tools/call",name="hidden") + req(3,"tools/call",name="reviewed")
                            + req(4,"tools/call",name="not-for-client")
                            + req(5,"tools/call",name="set_route")
                            + req(6,"tools/call",name="status",arguments=[])
                            + req(7,"not-for-client") + req(8,"tools/list",cursor="unsupported"))
        by_id={o["id"]:o for o in out}
        self.assertTrue(by_id[2]["result"]["isError"])
        self.assertEqual(by_id[3]["result"]["content"][0]["text"],"当前不可用。")
        self.assertEqual([by_id[n]["error"]["code"] for n in range(4,9)],[-32602]*3+[-32601,-32602])
        self.assertFalse(self.policy.with_name("write").exists())

    def test_bad_frames_oversize_and_incomplete_request(self):
        self.policy.write_text("control")
        invalid = (b"not-for-client\n"+b"\xff\n"+b'{"id":3,"id":3}\n'+b"[]\n"+b"NaN\n"
                   +b"a"*280000+b"\n"+req(True,"ping"))
        out = self.exchange(invalid + init() + req(2,"ping") + req(3,"tools/call",name="set_route").rstrip())
        self.assertEqual([r["error"]["code"] for r in out[:-2]],
                         [-32700,-32700,-32700,-32600,-32700,-32600,-32600])
        self.assertEqual(out[-1]["id"],2)
        self.assertFalse(self.policy.with_name("write").exists())

    def test_malformed_ids_do_not_break_following_frames(self):
        invalid = b'{"jsonrpc":"2.0","method":"ping","id":"\\ud800"}\n' + b'9'*150 + b'\n1e500\n'
        out=self.exchange(invalid + req(2,"ping"))
        self.assertEqual([o["error"]["code"] for o in out[:-1]],[-32600,-32700,-32700])
        self.assertEqual(out[-1]["id"],2)

    def test_modern_request_metadata_and_version_error(self):
        out=self.exchange(req(1,"server/discover",_meta=META) + req(2,"tools/list",_meta=META)
                          + req(3,"tools/call",_meta=META,name="status")
                          + req(4,"tools/list",_meta={**META,NS+"protocolVersion":"2099-01-01"})
                          + req(5,"tools/list"))
        by_id={o["id"]:o for o in out}
        hello=by_id[1]["result"]
        self.assertEqual(hello["_meta"][NS+"serverInfo"]["name"],"routebar")
        self.assertIn("2026-07-28",hello["supportedVersions"])
        for i in (1,2):
            self.assertEqual(by_id[i]["result"]["ttlMs"],0)
            self.assertEqual(by_id[i]["result"]["cacheScope"],"private")
        for n in (1,2,3):
            self.assertEqual(by_id[n]["result"]["resultType"],"complete")
        self.assertEqual(by_id[4]["error"]["code"],-32022)
        self.assertIn("error",by_id[5])

    def test_cancellation_drops_queued_write_and_responses(self):
        self.policy.write_text("control")
        out=self.exchange(init() + req(2,"tools/call",name="long")
                          + req(3,"tools/call",name="set_route")
                          + req(None,"notifications/cancelled",requestId=3)
                          + req(None,"notifications/cancelled",requestId=2)
                          + req(4,"ping"))
        self.assertEqual([o["id"] for o in out],[1,4])
        self.assertFalse(self.policy.with_name("write").exists())

    def test_live_policy_notifications_for_both_eras(self):
        for modern in (False, True):
            self.policy.write_text("read")
            with subprocess.Popen(self.cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE,bufsize=0) as child:
                def read():
                    self.assertTrue(select.select([child.stdout],[],[],3)[0])
                    return json.loads(child.stdout.readline())
                try:
                    extra={"_meta":META} if modern else {}
                    if modern:
                        child.stdin.write(req(1,"subscriptions/listen",notifications={"toolsListChanged":True},**extra))
                        self.assertEqual(read()["method"],"notifications/subscriptions/acknowledged")
                    else:
                        child.stdin.write(init())
                        self.assertEqual(read()["id"],1)
                    for current in ("control","off"):
                        tmp=self.policy.with_suffix(".tmp")
                        tmp.write_text(current)
                        tmp.replace(self.policy)
                        changed=read()
                        self.assertEqual(changed["method"],"notifications/tools/list_changed")
                        if modern:
                            self.assertEqual(changed["params"]["_meta"][NS+"subscriptionId"],1)
                        child.stdin.write(req(current,"tools/list",**extra))
                        names=[t["name"] for t in read()["result"]["tools"]]
                        self.assertEqual("set_route" in names,current=="control")
                    if modern:
                        child.stdin.write(req(None,"notifications/cancelled", requestId=1))
                    child.stdin.close()
                    self.assertEqual(child.wait(timeout=3),0)
                    self.assertEqual(child.stdout.read(),b"")
                    self.assertEqual(child.stderr.read(),b"")
                finally:
                    if child.poll() is None:
                        child.kill()


if __name__=="__main__":
    unittest.main()
