"""Mount the signed payload read-only. Exercise actual files in a temporary home.

No admin script, real ProxyBridge, launchctl writes, TUN, DNS or system proxy changes.
The only stand-ins are the system installer, login domain and network extension.
"""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import time


def check(*args, **opts):
    return subprocess.run(args, check=True, capture_output=True, timeout=120, **opts).stdout


def verify(mount, temp):
    installer = mount/"安装 RouteBar.app/Contents"
    app = installer/"Helpers/RouteBar.app"
    resources = installer/"Resources"
    sys.path.insert(0, str(resources))
    import setup_mac as setup
    setup.verify(installer.parent)
    setup.verify(app)
    for contents, identifier in ((installer, "org.routebar.installer"), (app/"Contents", "org.routebar.app")):
        meta = plistlib.loads((contents/"Info.plist").read_bytes())
        assert meta["CFBundleIdentifier"] == identifier
        assert meta["CFBundleShortVersionString"] == setup.VERSION
        assert meta["CFBundleVersion"] == "9"
    assert setup.VERSION == "2.5.2" and setup.APP_ID == "org.routebar.app"
    helper = app/"Contents/Helpers/RouteBarVault"
    check("/usr/bin/codesign", "--verify", "--strict", helper)
    check(helper, "--crypto-test")
    pkg = resources/"ProxyBridge.pkg"
    assert hashlib.sha256(pkg.read_bytes()).hexdigest() == setup.OFFICIAL
    assert b"L4HJT32Z59" in check("/usr/sbin/pkgutil", "--check-signature", pkg)
    assert (resources/"LICENSE-ProxyBridge.txt").is_file()
    for name in ("LICENSE", "THIRD_PARTY.md", "LICENSE-mihomo.txt", "Python/NOTICE.txt"):
        assert (app/"Contents/Resources"/name).read_bytes().strip()
    for name in ("LICENSE", "THIRD_PARTY.md"):
        bundled = app/"Contents/Resources"/name
        assert bundled.read_bytes() == (Path(__file__).resolve().parents[1]/name).read_bytes(), name
    for path in installer.rglob("*"):
        if path.is_symlink():
            assert app in path.resolve().parents
        if path.is_file():
            assert path.name not in ("apps.pbprofile", "bridge.py", "mcp-access.json", "config.yaml")
            assert str(Path.home()).encode() not in path.read_bytes()
    print("DMG signatures, package digest, paths and notices OK",flush=True)
    allowed=("/usr/bin/codesign","/usr/bin/ditto")
    original=setup.run
    def safe_run(*args,**kwargs):
        assert args[0] in allowed
        return original(*args,**kwargs)
    setup.run=safe_run
    setup.check_bridge=lambda: True
    class Trial(setup.Setup):
        loaded=False
        def registered(self): return self.loaded
        def bridge_free(self): pass
        def start(self):
            assert plistlib.loads(self.agent.read_bytes()) == self.job()
            self.loaded=True

    home = temp/"临时用户 Account"
    (home/"Library").mkdir(parents=True)
    trial = Trial(home,app,pkg)
    assert trial.preflight()=="new"
    trial.apply("new")
    assert trial.preflight()=="installed"
    trial.apply("installed")
    assert trial.python.is_file()
    setup.verify(trial.dest)
    print("New install, repeat detection, plist and installed signatures OK",flush=True)
    env={"HOME":str(home),"PATH":"/usr/bin:/bin:/usr/sbin:/sbin","LC_ALL":"en_US.UTF-8"}
    backend=trial.dest/"Contents/Resources/Backend"
    # The packaged connector must be usable without a separate checkout.
    connect = trial.dest/"Contents/Resources/Tools/connect_mcp.py"
    for file, empty in ((".codex/config.toml",""),(".claude.json","{}"),
                        ("Library/Application Support/Claude/claude_desktop_config.json","{}")):
        config=home/file
        config.parent.mkdir(parents=True,exist_ok=True)
        config.write_text(empty)
    check(trial.python,"-IB",connect,"--connect",env=env)
    assert check(trial.python,"-IB",connect,env=env).count(b"registered")==3
    assert json.loads((home/".claude.json").read_text())["mcpServers"]["routebar"]["command"]==str(trial.python)
    print("MCP local registration in temporary home OK",flush=True)

    def rpc(request):
        result=json.loads(check(trial.python,"-IBu",backend/"control.py",
                                input=json.dumps(request).encode(),env=env))
        assert result["ok"],result.get("message")
        return result["data"]

    data=rpc({"action":"status"})
    assert data["fresh"] and data["engineReady"] and not data["apps"] and not data["routes"]
    assert not data["mcp"]["enabled"] and not data["globalProxy"]["enabled"] and not data["tun"]
    assert not data["issue"]
    # No production Keychain item in an installer smoke test. A separate
    # self-test uses a disposable account. Here, import into a memory-only
    # vault inside one isolated process and verify the stored envelope.
    trial_code = """
import sys, json
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import control, vault, subscriptions
from unittest.mock import patch
saved = {}
def seal(obj, purpose):
    saved[purpose] = obj
    return {"routebarVault":1,"payload":"test"}
with patch.object(vault, "seal", seal), patch.object(vault, "open_sealed", lambda obj, key: saved[key]):
    control.request(dict(action="subscribe", name="Demo", text="proxies: [{name: Test, type: socks5, server: relay.example.com, port: 443}]"))
    assert subscriptions.counts() == (1,0)
    print(json.dumps(control.status()))
"""
    data=json.loads(check(trial.python,"-IB","-c",trial_code,str(backend),env=env))
    assert data["security"]["protectedFeeds"] == 1 and not (trial.store/"vault-id").exists()
    assert len(data["feeds"])==1 and len(data["feeds"][0]["nodes"])==1
    assert not data["routes"] and not data["apps"]
    assert (trial.store/"Subscriptions").is_dir()
    print("Embedded runtime, empty setup, offline import and default-off checks OK",flush=True)

    # Exercise the exact generated job and guard with a local CLI double; no socket is opened.
    dummy=temp/"test-cli"
    dummy.write_text('''#!/bin/sh
/bin/cat >/dev/null
echo "Extension: waiting for approval"
echo "DNS proxy: off"
echo 'Profile "RouteBar": 1 proxies, 2 rules applied'
echo 'Redirecting traffic.'
exec /bin/sleep 15
''')
    dummy.chmod(0o700)
    script=trial.base/"bridge.py"
    source=script.read_text()
    original_path='/Applications/ProxyBridge.app/Contents/MacOS/ProxyBridge'
    assert source.count(original_path)==1 and source.count('PROTECTED_PATHS = ()')==1
    script.write_text(source.replace(original_path,str(dummy)))
    assert original_path not in script.read_text()
    args=trial.job()["ProgramArguments"]
    with subprocess.Popen(args,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) as worker:
        try:
            for _ in range(70):
                marker=trial.base/"bridge.status"
                if marker.is_file() and "ACTIVE 2 rules, DNS off" in marker.read_text():
                    break
                time.sleep(.1)
            else:
                raise RuntimeError("Guard did not activate")
            assert (trial.base/"protection.enabled").exists()
        finally:
            worker.terminate()
            worker.wait(timeout=12)
    setup.verify(trial.dest)
    print("Isolated guard job with simulated extension handshake OK",flush=True)


def main():
    os.umask(0o077)
    image=Path(sys.argv[1]).resolve(strict=True)
    expected=image.with_name(image.name+".sha256").read_text().split()[0]
    assert hashlib.sha256(image.read_bytes()).hexdigest()==expected
    check("/usr/bin/hdiutil","verify","-quiet",image)
    with tempfile.TemporaryDirectory(prefix="routebar-dmg-") as directory:
        temp=Path(directory)
        mount=temp/"disk"
        mount.mkdir()
        check("/usr/bin/hdiutil","attach","-readonly","-nobrowse","-noautoopen",
              "-mountpoint",mount,image)
        try:
            verify(mount,temp)
        finally:
            check("/usr/bin/hdiutil","detach",mount)


if __name__=="__main__":
    if not __debug__:
        raise SystemExit("Run without Python -O")
    main()
