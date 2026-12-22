#!/usr/bin/python3
"""Migrate the four per-user RouteBar 1 services. Never unload ProxyBridge."""
from pathlib import Path
import fcntl
import json
import os
import plistlib
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT/"Backend"))
import control as c
import lanes
import stage_routes

SOURCE = PROJECT/"build/RouteBar.app"
APP = Path.home()/"Applications/RouteBar.app"
CORE = lanes.CORE
ROOT = c.ROOT
BACKUP = c.STORE/"Backups"/time.strftime("v1-%Y%m%d-%H%M%S")
OLD = "/Applications/Clash Verge.app/Contents/MacOS/verge-mihomo"
DOMAIN = "gui/" + str(os.getuid())
PORTS = {"home": 17897, "app-routing": 17896, "service-dns": 17953, "muse-dns": 17954}


def run(*args, timeout=15):
    return subprocess.run(args, capture_output=True, check=True, timeout=timeout).stdout


def must(value, message):
    if not value:
        raise RuntimeError(message)


def agent(name):
    return lanes.AGENTS / ("local.claudemuse." + name + ".plist")


def wait_until(condition, seconds, reason):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.15)
    raise RuntimeError(reason)


def install_file(path, data, mode=0o600):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(fd, mode)
            stream.write(data)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def ready(name, executable):
    pid = c.pid_of(name)
    if not pid:
        return False
    table = c.process_table()
    listeners = c.sockets(True)
    if name == "home":
        return (" OPEN verified" in (ROOT/"exit.status").read_text() and
                any({17897, 17898} <= set(ports) and table.get(p) == (pid, executable)
                    for p, ports in listeners.items()))
    return (PORTS[name] in listeners.get(pid, []) and table.get(pid, ("",""))[1] == executable)


def restart(name, executable):
    service = DOMAIN + "/" + agent(name).stem
    if c.pid_of(name) or c.run("/bin/launchctl", "print", service):
        run("/bin/launchctl", "bootout", service)
    ports = {PORTS[name]}
    if name == "home":
        ports.add(17898)
    wait_until(lambda: not any(ports.intersection(row) for row in c.sockets(True).values()),
               28, "Listener still active")
    def start():
        if c.pid_of(name):
            return True
        try:
            run("/bin/launchctl", "bootstrap", DOMAIN, str(agent(name)))
            return True
        except subprocess.CalledProcessError:
            return False
    wait_until(start, 10, "Cannot start " + name)
    wait_until(lambda: ready(name, executable), 100 if name == "home" else 32, "Service did not verify " + name)
    print(name, "ready", flush=True)


def snapshot():
    table = c.process_table()
    result = {}
    for name in ("CorpLink", "ProxyBridge"):
        result[name] = sorted(p for p, (_, e) in table.items() if e.endswith("/Contents/MacOS/"+name))
    for flag in ("--proxy", "--dns"):
        result[flag] = run("/usr/sbin/scutil",flag)
    result["route"] = tuple(l for l in run("/sbin/route","-n","get","default").splitlines()
                            if b"interface:" in l or b"gateway:" in l)
    for n in ["bridge.py","apps.pbprofile","app-routing/route.json",
              "muse-dns/muse-dns.json","service-dns/service-dns.json"]:
        result[n] = (ROOT/n).read_bytes()
    return result


def app_pids():
    return [int(p) for p, (_, exe) in c.process_table().items() if exe == str(APP/"Contents/MacOS/RouteBar")]


def stop_menu():
    for pid in app_pids():
        os.kill(pid,signal.SIGTERM)
    wait_until(lambda: not app_pids(), 6, "Close the RouteBar window before upgrading")


def plan():
    must(APP.is_dir() and not APP.is_symlink() and SOURCE.is_dir(), "Missing installed app or release")
    must(plistlib.loads((APP/"Contents/Info.plist").read_bytes())["CFBundleVersion"]=="1",
         "Only installed RouteBar 1 is supported")
    run("/usr/bin/codesign","--verify","--strict","--deep",str(SOURCE))
    try:
        stage_routes.paired((ROOT/"apps.pbprofile").read_bytes(), (ROOT/"bridge.py").read_text())
    except Exception:
        raise RuntimeError("The legacy guard and profile must be a supported pair. No changes made.") from None
    files = {}
    for name in PORTS:
        must(ready(name, OLD), "Original service not ready " + name)
        if name == "home":
            must(OLD in (ROOT/"home.py").read_text(), "Unknown home service")
            files[ROOT/"home.py"] = (SOURCE/"Contents/Resources/Backend/home.py").read_bytes()
            cfg = c.read("exit/config.yaml")
            probe, = cfg["listeners"]
            must(not probe.get("users") and probe["port"] == 17898 and cfg["port"]==17897 and
                 cfg["proxy-groups"][0]["proxies"][0]=="REJECT", "Unexpected probe configuration")
            probe["users"] = [dict(username="check", password=secrets.token_hex(32))]
            files[ROOT/"exit/config.yaml"] = json.dumps(cfg, ensure_ascii=False,indent=2).encode()
        else:
            for path in (agent(name), ROOT/name/agent(name).name):
                obj = plistlib.loads(path.read_bytes())
                must(obj["Label"] == agent(name).stem and obj["ProgramArguments"][0] == OLD,
                     "Unexpected launch agent")
                obj["ProgramArguments"][0] = str(CORE)
                files[path] = plistlib.dumps(obj)
    must(not lanes.list_lanes(), "Migrate existing custom workers before using this v1 upgrader")
    must(c.bridge_ok(c.process_table()) and c.extension_ok(), "Bridge is not ready")
    must(not CORE.is_symlink() and (not CORE.exists() or
         CORE.read_bytes() == (SOURCE/"Contents/Helpers/mihomo").read_bytes()), "Unknown installed runtime")
    return files


def change():
    files = plan()
    before = snapshot()
    BACKUP.mkdir(parents=True, mode=0o700)
    print("Backup", BACKUP.name, flush=True)
    app_copy = BACKUP/"RouteBar.app"
    run("/usr/bin/ditto", str(APP), str(app_copy))
    originals = {p:p.read_bytes() for p in files}
    for path, data in originals.items():
        install_file(BACKUP/path.relative_to(Path.home()),data)
    if not CORE.exists():
        install_file(CORE,(SOURCE/"Contents/Helpers/mihomo").read_bytes(),0o700)
    run("/usr/bin/codesign","--verify","--strict",str(CORE))
    changed = []
    with tempfile.TemporaryDirectory(prefix=".upgrade-", dir=APP.parent) as tmp:
        staged = Path(tmp)/"RouteBar.app"
        previous = Path(tmp)/"previous.app"
        run("/usr/bin/ditto",str(SOURCE),str(staged))
        run("/usr/bin/codesign","--verify","--deep","--strict",str(staged))
        was_open = bool(app_pids())
        helpers = ROOT / "guard-25"
        helpers.mkdir(mode=0o700, exist_ok=True)
        must(not helpers.is_symlink() and not (helpers/"required").exists(), "Check guard helpers")
        for item in ("vault.py", "relay.py"):
            expected = (SOURCE/"Contents/Resources/Backend"/item).read_bytes()
            helper = helpers/item
            if os.path.lexists(helper):
                must(not helper.is_symlink() and helper.read_bytes()==expected, "Unrecognized helper")
            else:
                install_file(helper, expected)
        stop_menu()
        try:
            for path, data in files.items():
                must(path.read_bytes()==originals[path], "File changed during installation")
                install_file(path,data)
            for name in PORTS:
                changed.append(name)
                restart(name,str(CORE))
            status = c.status()
            must(status["engineReady"] and status["bridge"] and status["extensionReady"]
                 and not status["issue"] and status["tun"] is False, "Integration preflight failed")
            print(c.validate_route(status,c.HOME), flush=True)
            after = snapshot()
            print("Unchanged", {k: v==after[k] for k,v in before.items()},flush=True)
            must(before["apps.pbprofile"]==after["apps.pbprofile"],"Bridge profile changed")
            APP.rename(previous)
            staged.rename(APP)
            print(run(str(APP/"Contents/MacOS/RouteBar"),"--check").decode().strip(),flush=True)
            run("/usr/bin/open",str(APP),"--args","--manage")
            wait_until(app_pids,7,"Cannot launch menu app")
        except BaseException:
            print("Restoring previous services",flush=True)
            if previous.exists():
                stop_menu()
                if APP.exists():
                    APP.rename(staged)
                previous.rename(APP)
            for path, data in originals.items():
                if path.read_bytes() == files[path]:
                    install_file(path,data)
            for name in reversed(changed):
                try:
                    restart(name,OLD)
                except Exception:
                    print("Check service",name,flush=True)
            if was_open:
                run("/usr/bin/open",str(APP))
            raise
    print("Installed",flush=True)


if __name__=="__main__":
    os.umask(0o077)
    if sys.argv[1:]==["--install"]:
        c.STORE.mkdir(mode=0o700,exist_ok=True)
        with (c.STORE/"operation.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            change()
    else:
        print("Ready for migration",len(plan()),"private files. Use --install to apply.")
