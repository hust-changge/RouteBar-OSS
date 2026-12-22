"""Only synthetic subscription data; no network, user files or login services."""
import base64
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Backend"))
import subscriptions as subs

URL = "https://demo.example/private?token=test-token-only"
FEED = """
mixed-port: 12345
rules: [MATCH,DIRECT]
external-controller: "0.0.0.0:9090"
proxy-providers:
  extra: {url: "https://ignored.invalid/", path: "/tmp/ignored"}
proxies:
  - name: 东京 01
    type: anytls
    server: upstream.example
    port: 443
    password: demo-password
    sni: tls.example
    alpn: [h2, http/1.1]
    dialer-proxy: ignored
    external-controller: unsafe
    certificate: /tmp/ignored
    private-key: /tmp/ignored
    interface-name: utun3
    ip-version: dual
    routing-mark: 42
    smux: {enabled: true}
  - name: web
    type: vmess
    server: ws.example
    port: '443'
    uuid: '00000000-0000-4000-8000-000000000001'
    network: ws
    tls: true
    ws-opts:
      path: /socket
      headers: {Host: cdn.example, Cookie: forbidden}
      custom-http: unsafe
  - name: h2
    type: hysteria2
    server: high.example
    port: 443
    password: another-test-password
    up: 400
    down: 800
    skip-cert-verify: true
"""


def b64(value):
    return base64.urlsafe_b64encode(value.encode()).decode().rstrip("=")


class SubscriptionTests(unittest.TestCase):
    def setUp(self):
        from vault_double import fake_vault
        fake_vault(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "Subscriptions"
        runtime = patch.object(subs, "ROOT", self.root)
        runtime.start()
        self.addCleanup(runtime.stop)
        network = patch.object(subs, "_fetch", side_effect=AssertionError("unexpected fetch"))
        self.fetch = network.start()
        self.addCleanup(network.stop)

    def test_encrypted_writes_and_idempotent_legacy_migration(self):
        sid = subs.add("Demo", url=URL, text=FEED)
        path = self.root/(sid + ".json")
        self.assertEqual(subs.counts(), (1,0))
        self.assertNotIn("demo-password", path.read_text())
        self.assertNotIn(URL, path.read_text())
        before = subs._load(sid)
        path.write_text(json.dumps(before))
        self.assertEqual(subs.counts(), (0,1))
        subs.secure()
        secured = path.read_bytes()
        self.assertEqual(before, subs._load(sid))
        self.assertEqual(subs.counts(), (1,0))
        subs.secure()
        self.assertEqual(path.read_bytes(), secured)

    def test_no_plaintext_fallback_on_keychain_error(self):
        with patch.object(subs.vault, "seal", side_effect=subs.vault.VaultError):
            with self.assertRaises(subs.vault.VaultError):
                subs.add("Demo", text=FEED)
        self.assertFalse(list(self.root.glob("*.json")))
        sid = subs.add("Demo", url=URL, text=FEED)
        path = self.root/(sid + ".json")
        saved = path.read_bytes()
        with patch.object(subs.vault, "open_sealed", side_effect=subs.vault.VaultError):
            with self.assertRaises(subs.vault.VaultError):
                subs.refresh(sid)
        self.assertEqual(saved, path.read_bytes())
        self.fetch.assert_not_called()

    def test_local_yaml_projection_and_permissions(self):
        sid = subs.add("测试", text=FEED.encode())
        row, = subs.catalog()
        self.assertFalse(row["refreshable"])
        self.assertEqual(row["id"], sid)
        self.assertEqual([n["kind"] for n in row["nodes"]], ["anytls", "vmess", "hysteria2"])
        for marker in ("demo-password", "example", "forbidden", "ignored", "unsafe"):
            self.assertNotIn(marker, repr(row))
        first, ws, hy = [subs.node(x["id"]) for x in row["nodes"]]
        self.assertEqual(set(first), {"name", "server", "type", "password", "port", "sni", "alpn", "udp"})
        self.assertEqual(ws["ws-opts"], {"path": "/socket", "headers": {"Host": "cdn.example"}})
        self.assertEqual(ws["port"], 443)
        self.assertTrue(hy["skip-cert-verify"])
        self.assertEqual(hy["down"], 800)
        self.assertEqual(stat.S_IMODE(self.root.stat().st_mode), 0o700)
        for path in self.root.iterdir():
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertNotIn("ignored", path.read_text())
        with self.assertRaises(ValueError):
            subs.refresh(sid)
        subs.remove(sid)
        self.assertEqual(subs.catalog(), [])
        with self.assertRaises(ValueError):
            subs.node(row["nodes"][0]["id"])

    def test_offline_migration_and_refresh(self):
        sid = subs.add("导入", url=URL, text=FEED)
        self.fetch.assert_not_called()
        old, = subs.catalog()
        self.assertTrue(old["refreshable"])
        self.assertNotIn(URL, repr(old))
        self.fetch.side_effect = [FEED.replace("demo-password", "rotated").encode(),
                                  b"not: a-feed", subprocess.TimeoutExpired("private", 1)]
        subs.refresh(sid)
        self.fetch.assert_called_once_with(URL)
        new, = subs.catalog()
        self.assertEqual(old["nodes"], new["nodes"])
        self.assertEqual(subs.node(new["nodes"][0]["id"])["password"], "rotated")
        before = (self.root / (sid + ".json")).read_bytes()
        for _ in range(2):
            with self.assertRaises(ValueError):
                subs.refresh(sid)
            self.assertEqual((self.root / (sid + ".json")).read_bytes(), before)

    def test_unique_ids_redaction_and_refresh_order(self):
        values = [dict(name=n, type="socks5", server="proxy.example", port=1080,
                       password="demo-pass", username="demo-user")
                  for n in [URL, "demo-pass", "sample.example", "valid", "a:b@c"]]
        original = json.dumps(dict(proxies=values))
        self.fetch.side_effect = [original.encode(), json.dumps(dict(proxies=values[::-1])).encode()]
        sid = subs.add("https://hidden.test", url=URL)
        row, = subs.catalog()
        for marker in ("hidden", "token", "example", "demo-pass", "@"):
            self.assertNotIn(marker, repr(row))
        original_ids = [x["id"] for x in row["nodes"]]
        subs.refresh(sid)
        self.assertEqual([x["id"] for x in subs.catalog()[0]["nodes"]], original_ids[::-1])
        subs.add("copy", text=original)
        all_ids = [n["id"] for s in subs.catalog() for n in s["nodes"]]
        self.assertEqual(len(set(all_ids)), 10)

    def test_reject_unsafe_and_unbounded_input(self):
        for text in ("proxies: &foo [*foo]", "proxies: !ruby/object:File {}",
                     "profiles: []", "proxies: []", "proxies: [null]",
                     "proxies: " + "[" * 60 + "]" * 60,
                     FEED + "\n---\nproxies: []", FEED.replace("/socket", "https://other/"),
                     FEED.replace("upstream.example", "/etc/passwd"),
                     FEED.replace("port: 443", "port: 70000"),
                     "x" * (subs.MAX_BYTES + 1), b"\xff\xfe"):
            with self.assertRaises(ValueError) as caught:
                subs.add("demo", text=text)
            self.assertNotIn("demo-password", str(caught.exception))
        self.assertFalse(subs.catalog())
        for name in (" ", "a" * 25):
            with self.assertRaises(ValueError):
                subs.add(name, text=FEED)
        for bad in ("../../path", "", "a.b", "0" * 32 + ".json"):
            with self.assertRaises(ValueError):
                subs.node(bad)
            with self.assertRaises(ValueError):
                subs.remove(bad)

    def test_sensitive_names_in_existing_feeds_hidden_without_rewriting(self):
        node = dict(name="DEMO-PASS", type="hysteria2", server="proxy.example",
                    port=443, password="demo-pass", obfs="salamander",
                    **{"obfs-password":"demo-obfs"})
        sid = subs.add("Demo", text=json.dumps(dict(proxies=[node])))
        record = subs._load(sid)
        key, = record["nodes"]
        self.assertNotIn("DEMO-PASS", record["nodes"][key]["name"])
        record["nodes"][key]["name"] = "DEMO-OBFS"
        path = self.root / (sid + ".json")
        record["name"] = "demo＠example.test"
        path.write_text(json.dumps(record))
        before = path.read_bytes()
        row, = subs.catalog()
        self.assertEqual(row["name"], "订阅")
        self.assertEqual(row["nodes"][0]["name"], "节点")
        self.assertEqual(subs.node(key)["name"], "节点")
        self.assertEqual(path.read_bytes(), before)

    def test_fetch_boundaries_and_secret_transport(self):
        for url in ("http://demo.example/key", "https://name:password@host.example",
                    "https://origin.example/\nurl=other", "file:///tmp/config", "https:///x"):
            with self.assertRaises(ValueError):
                subs.add("bad", url=url)
        self.fetch.assert_not_called()
        with patch.object(subs.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, b"ok200")) as run:
            self.assertEqual(REAL_FETCH(URL), b"ok")
            argv = run.call_args.args[0]
            self.assertNotIn("test-token", repr(argv))
            self.assertNotIn("--location", argv)
            self.assertNotIn("-L", argv)
            self.assertIn(str(subs.MAX_BYTES), argv)
            self.assertIn(URL.encode(), run.call_args.kwargs["input"])
            self.assertLessEqual(run.call_args.kwargs["timeout"], 20)
            run.return_value = subprocess.CompletedProcess([], 0, b"redirect302")
            with self.assertRaises(ValueError):
                REAL_FETCH(URL)

    def test_base64_share_links(self):
        vm = dict(add="vm.example", port="443", id="00000000-0000-4000-8000-000000000001",
                  net="ws", path="/demo", host="ws.example", ps="vm", tls="tls")
        lines = ["vmess://" + b64(json.dumps(vm)),
                 "anytls://test@any.example:443?sni=any.example#an",
                 "hy2://test@hy.example:443#hy",
                 "trojan://test@trojan.example:443#tr",
                 "ss://" + b64("aes-128-gcm:demo") + "@ss.example:443#ss"]
        subs.add("links", text=b64("\n".join(lines)))
        nodes = [subs.node(row["id"]) for row in subs.catalog()[0]["nodes"]]
        self.assertEqual([n["type"] for n in nodes], ["vmess", "anytls", "hysteria2", "trojan", "ss"])
        self.assertEqual(nodes[0]["ws-opts"]["path"], "/demo")
        self.assertEqual(nodes[-1]["cipher"], "aes-128-gcm")


REAL_FETCH = subs._fetch
if __name__ == "__main__":
    unittest.main()
