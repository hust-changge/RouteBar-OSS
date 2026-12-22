"""Opt-in upgrade for a supported per-user home guard. Never reload a healthy core."""
from pathlib import Path
import copy
import hashlib
import json
import os
import plistlib
import re
import signal
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lanes
import relay
import subscriptions
import vault

# Only unmodified source files published with the 2.x home worker qualify.
OLDER = {"5952c4ec80f477e9d7dadb11d7d7b02d5fdf7e5f36025ff83fdcc6a10c156afa",
         "095c93badd3910fb498a25b9648d0c92371c6926c36ae47fa6e9639b38d7e3e8"}
LABEL = "local.claudemuse.home"
TARGET = lanes.DOMAIN + "/" + LABEL
KEY = "routebarStandby"


class Problem(ValueError):
    pass


def require(condition, message="原家宽守护不兼容或配置已变化，已停止操作。"):
    if not condition:
        raise Problem(message)


def _owned(path):
    info = path.lstat()
    return (not path.is_symlink() and info.st_uid == os.getuid() and
            not info.st_mode & 0o022 and (path.is_dir() or path.is_file() and info.st_nlink == 1))


def _pid():
    data = subprocess.run(["/bin/launchctl", "print", TARGET], timeout=4, capture_output=True)
    match = re.search(rb"^\s*pid = (\d+)$", data.stdout, re.M)
    return int(match[1]) if not data.returncode and match else None


def _send(pid, sig):
    if _pid() == pid:
        os.kill(pid, getattr(signal, sig))


def transition(root, pid):
    """Request checks from the already running pre-2.5 worker, only for its lifetime."""
    marker = root / "exit.status"
    for _ in range(60):
        if (root/"guard-25/required").is_file():
            break
        time.sleep(0.25)
    else:
        return
    while _pid() == pid:
        if " v25 " in marker.read_text():
            return
        last = marker.stat().st_mtime_ns
        _send(pid, "SIGUSR1")
        for _ in range(65):
            time.sleep(0.5)
            if marker.stat().st_mtime_ns != last:
                break
        else:
            continue
        line = marker.read_text()
        if " v25 " in line or _pid() != pid:
            return
        if " BLOCKED cannot verify exit" in line:
            # The old worker has already selected REJECT and closed its connections.
            # Never take down an open route. KeepAlive boots the verified 2.5 code.
            if _pid() == pid and marker.read_text() == line:
                _send(pid, "SIGTERM")
            return
        time.sleep(15)


def _schedule(root, pid):
    # Bootstrap once for this login only. No persistent login item or TUN setting.
    label = "local.routebar.home-refresh." + str(pid)
    folder = root / "guard-25"
    script = folder / "home_upgrade.py"
    # Use only installed code for the temporary task. Its copy lives beside home.py.
    job = {"Label": label, "RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False},
           "ProgramArguments": ["/usr/bin/python3", "-IB", str(script), str(pid)],
           "StandardErrorPath": "/dev/null", "StandardOutPath": "/dev/null", "Umask": 0o077}
    path = folder / "transition.plist"
    target = lanes.DOMAIN + "/" + label
    loaded = subprocess.run(["/bin/launchctl", "print", target], capture_output=True, timeout=3)
    if loaded.returncode == 0:
        require(path.is_file() and _owned(path) and plistlib.loads(path.read_bytes()) == job)
        require(("path = " + str(path)).encode() in [s.strip() for s in loaded.stdout.splitlines()])
        # A failed migration can leave a registered helper that timed out waiting
        # for the commit marker. Start it on retry, without killing a running job.
        subprocess.run(["/bin/launchctl", "kickstart", target],
                       check=True, timeout=8, capture_output=True)
        return
    lanes._write(path, plistlib.dumps(job))
    subprocess.run(["/bin/launchctl", "bootstrap", lanes.DOMAIN, str(path)],
                   check=True, timeout=8, capture_output=True)


def _adapt_check(script):
    """Keep the bundled legacy diagnostic working without storing the IP separately."""
    line = 'cfg=json.loads((root/"exit/config.yaml").read_text())'
    if line not in script or 'vault.open_sealed(cfg, "home.config")' in script:
        return script
    require(script.count(line) == 1)
    return script.replace(line, line + '''
if "routebarVault" in cfg:
    import sys
    sys.path.insert(0, str(root/"guard-25"))
    import vault
    cfg = vault.open_sealed(cfg, "home.config")''')


def _valid_config(cfg, root):
    node = relay.home_exit(cfg)
    group, = cfg["proxy-groups"]
    listener, = cfg["listeners"]
    require(cfg["port"] == 17897 and listener["port"] == 17898 and
            listener["listen"] == cfg["bind-address"] == "127.0.0.1" and
            listener["proxy"] == node["name"] and len(listener["users"]) == 1 and
            not cfg["allow-lan"] and not cfg["tun"]["enable"] and not cfg["dns"]["enable"] and
            cfg["external-controller-unix"] == str(root/"exit/control.sock") and
            not cfg["external-controller"] and cfg["profile"]["store-selected"] is False and
            group["name"] == "VerifiedHome" and group["type"] == "select" and
            group["proxies"] == ["REJECT", node["name"]] and cfg["rules"][-1] == "MATCH,VerifiedHome")
    return node


def prepare(cfg, root, ids):
    node = _valid_config(cfg, root)
    upgraded = copy.deepcopy(cfg)
    if ids is not None:
        require(isinstance(ids, list) and len(ids) <= 2 and all(isinstance(i, str) for i in ids)
                and len(set(ids)) == len(ids), "最多选择两个不同的备用中转。")
        upgraded[KEY] = {"ids": ids, "nodes": [subscriptions.node(i) for i in ids]}
    try:
        projected = copy.deepcopy(upgraded)
        standby = projected.pop(KEY, {})
        relay.add_pool(projected, standby.get("nodes", []), node["name"])
    except (ValueError, KeyError, TypeError):
        raise Problem("请使用校验证书的备用中转，且主、备和家宽地址不能重复。") from None
    return upgraded


def _replace(path, data, executable=False):
    lanes._write(path, data)
    if executable:
        path.chmod(0o700)


def enable(root, ids=None):
    """Stage compatible readers before publishing the encrypted config last."""
    guard = root / "home.py"
    path = root / "exit/config.yaml"
    agent = lanes.AGENTS / (LABEL + ".plist")
    for item in (root, root/"exit", path, guard, agent):
        require(_owned(item))
    spec = plistlib.loads(agent.read_bytes())
    require(spec["Label"] == LABEL and spec.get("KeepAlive") is True and
            spec["ProgramArguments"] == ["/usr/bin/python3", "-I", "-B", str(guard)])
    original = guard.read_bytes()
    new = (HERE/"home.py").read_bytes()
    require(original == new or hashlib.sha256(original).hexdigest() in OLDER)
    before = path.read_bytes()
    secured = vault.is_sealed(json.loads(before))
    require(secured or not (root/"guard-25/required").exists())
    cfg = lanes._read(path)
    upgraded = prepare(cfg, root, ids)
    if secured and upgraded == cfg and new == original and (root/"guard-25/required").is_file():
        return
    line = (root/"exit.status").read_text()
    require(not re.search(r" v25 [0-9a-f]+ [12]$", line.strip()) or upgraded == cfg,
            "当前正在使用备用中转。请在主中转恢复并启用后再修改。")
    envelope = vault.seal(upgraded, "home.config")
    require(vault.is_sealed(envelope) and vault.open_sealed(envelope, "home.config") == upgraded)
    # No unencrypted backup or new secret-bearing file is written during migration.
    folder = root/"guard-25"
    folder.mkdir(mode=0o700, exist_ok=True)
    require(_owned(folder))
    for name in ("vault.py", "relay.py", "lanes.py", "subscriptions.py", "home_upgrade.py"):
        data = (HERE/name).read_bytes()
        existing = folder/name
        if existing.exists():
            require(_owned(existing) and existing.read_bytes() == data)
        else:
            _replace(existing, data)
    checks = {}
    for file in root.glob("*.command"):
        require(_owned(file))
        src = file.read_text()
        result = _adapt_check(src)
        if src != result:
            checks[file] = (src, result)
    pid = _pid()
    require(pid and path.read_bytes() == before and guard.read_bytes() == original)
    if " v25 " not in line:
        _schedule(root, pid)
    # Publishing the sealed config is the commit point. New readers also
    # understand the old input until then. Do not leave a plaintext backup.
    undo = []
    try:
        for file, (src, result) in checks.items():
            require(file.read_text() == src)
            _replace(file, result.encode(), True)
            undo.append((file, result.encode(), src.encode(), True))
        if new != original:
            require(guard.read_bytes() == original)
            _replace(guard, new)
            undo.append((guard, new, original, False))
        require(path.read_bytes() == before)
        _replace(path, json.dumps(envelope).encode())
    except BaseException:
        if path.read_bytes() == before:
            for file, ours, old, executable in reversed(undo):
                if _owned(file) and file.read_bytes() == ours:
                    _replace(file, old, executable)
        raise
    _replace(folder/"required", b"1\n")


def details(root, cfg, feeds):
    path = root/"exit/config.yaml"
    data = path.read_bytes()
    secured = vault.is_sealed(json.loads(data))
    line = (root/"exit.status").read_text()
    revision = hashlib.sha256(data).hexdigest()[:16]
    marker = re.search(r" v25 ([a-f0-9]{16}) ([012])$", line.strip())
    pending = secured and (not marker or marker[1] != revision)
    standby = cfg.get(KEY, {})
    node = relay.home_exit(cfg)
    primary, = [p for p in cfg["proxies"] if p["name"] == node.get("dialer-proxy")]
    matches = []
    for feed in feeds:
        # Read each encrypted feed only once, never one Keychain operation per node.
        for key, candidate in subscriptions._load(feed["id"])["nodes"].items():
            if (candidate["server"], candidate["port"]) == (primary["server"], primary["port"]):
                matches.append(key)
    return (dict(homeEncrypted=secured, homeUpgraded=secured, homePending=pending,
                 homePrimaryIDs=matches, homeInsecure=bool(primary.get("skip-cert-verify")),
                 backupNodeIDs=standby.get("ids", [])),
            dict(interval=15 if secured or marker else 300, encrypted=secured,
                 relayCount=1+len(standby.get("nodes", [])), activeRelay=int(marker[2]) if marker else 0))


if __name__ == "__main__":
    if len(sys.argv) != 2 or not sys.argv[1].isdecimal():
        sys.exit(1)
    transition(HERE.parent, int(sys.argv[1]))
