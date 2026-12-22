"""One private, independently verified mihomo instance per RouteBar exit.

This module is also copied to each lane as its LaunchAgent entry point. Keep
its local helpers beside the worker and never import them from the cwd.
"""
import base64
import contextlib
import fcntl
import functools
import ipaddress
import json
import os
from pathlib import Path
import plistlib
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time

if __name__ == "__main__":
    # Isolated Python (-I) does not add the entry script's directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import relay as routing
import vault

LIBRARY = Path.home() / "Library"
ROOT = LIBRARY / "Application Support/RouteBar/Lanes"
HOME = LIBRARY / "Application Support/ClaudeMuseNetwork"
AGENTS = LIBRARY / "LaunchAgents"
CORE = ROOT.parent / "Runtime/mihomo"
DOMAIN = "gui/" + str(os.getuid())
PORTS = range(17900, 18900, 2)
LOOPBACK = "127.0.0.1"
INTERVAL = 15
RETRY = 5
PROBE = "https://www.cloudflare.com/cdn-cgi/trace"
PRIVATE = ("0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
           "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16", "198.18.0.0/15",
           "224.0.0.0/4", "240.0.0.0/4", "::/128", "::1/128", "fc00::/7",
           "fe80::/10", "ff00::/8", "::ffff:0:0/96")


class _Error(ValueError):
    """Only static, safe messages from this class can reach the UI."""


def _safe(message):
    def wrap(fn):
        @functools.wraps(fn)
        def invoke(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except _Error:
                raise
            except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError,
                    subprocess.SubprocessError, OverflowError):
                raise _Error(message) from None
        return invoke
    return wrap


def _write(path, obj):
    data = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False).encode()
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _purpose(path):
    if path.parent.name == "exit" and path.name == "config.yaml":
        return "home.config"
    if path.name not in ("config.yaml", "lane.json") or not path.parent.name.isdecimal():
        raise _Error("线路文件位置无效。")
    return f"lane.{path.parent.name}.{path.name}"


def _store(path, data):
    try:
        purpose = _purpose(path)
        sealed = vault.seal(data, purpose)
        if not vault.is_sealed(sealed) or vault.open_sealed(sealed, purpose) != data:
            raise _Error("无法核对线路密文，未保存配置。")
        _write(path, sealed)
    except vault.VaultError:
        raise _Error("无法使用钥匙串保护线路，未保存配置。") from None


def _read(path, *, require_sealed=False):
    return _decode(path, json.loads(path.read_bytes()), require_sealed)


def _decode(path, raw, require_sealed=False):
    if vault.is_sealed(raw):
        try:
            return vault.open_sealed(raw, _purpose(path))
        except vault.VaultError:
            raise _Error("无法解密线路，请检查钥匙串和配置完整性。") from None
    if require_sealed:
        raise _Error("受保护的线路配置已损坏。")
    # Read-only compatibility for workers deployed before 2.5.
    return raw


def fresh_install(store=None):
    """An explicit marker distinguishes a clean installation from a broken legacy one."""
    return ((store or ROOT.parent) / "fresh-v1").is_file()


def _text(value, limit=255):
    if not isinstance(value, str) or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise _Error("请检查输入，不能包含换行或控制字符。")
    if len(value.encode()) > limit:
        raise _Error("输入内容过长，请检查线路参数。")
    return value


def _domain(value):
    ascii_name = value.encode("idna").decode("ascii").lower()
    if len(ascii_name) > 253 or not all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", s)
        for s in ascii_name.split(".")
    ):
        raise _Error("请填写有效的代理主机名或 IP，不含协议和端口。")
    return ascii_name


def _hop(spec, relay=False):
    def field(key, default=""):
        k = "relay" + key.capitalize() if relay else key
        return spec.get(k, default)

    kind = spec.get("relay" if relay else "kind")
    if kind not in ("http", "socks5"):
        raise _Error("仅支持 HTTP 和 SOCKS5 代理。")
    port = field("port")
    if type(port) is not int or not 1 <= port <= 65535:
        raise _Error("代理端口必须是 1 至 65535 之间的整数。")
    host = _text(field("host")).strip()
    try:
        host = str(ipaddress.ip_address(host))
    except ValueError:
        host = _domain(host)
    obj = dict(name="Relay" if relay else "Exit", type=kind, server=host, port=port, udp=False)
    user, password = _text(field("user")), _text(field("password"))
    if password and not user:
        raise _Error("请为代理密码填写对应的用户名。")
    if user:
        obj.update(username=user, password=password)
    return obj


def _home_relay():
    if fresh_install():
        raise _Error("此安装没有原家宽中转，请从订阅选择节点或手动填写中转。")
    try:
        cfg = _read(HOME / "exit/config.yaml")
        nodes = cfg["proxies"]
        if any(g["name"] == routing.POOL for g in cfg.get("proxy-groups", [])):
            names = routing.pool(cfg, routing.home_exit(cfg)["name"])
            nodes = [n for n in nodes if n["name"] == names[0]]
        relay, = [p for p in nodes if p.get("type") == "anytls"]
        keys = ("server", "port", "password", "sni", "skip-cert-verify", "alpn", "client-fingerprint")
        node = {k: relay[k] for k in keys if k in relay}
        if not all(node.get(k) for k in ("server", "port", "password")):
            raise ValueError
        return dict(node, name="Relay", type="anytls", udp=False)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise _Error("未找到唯一可用的家宽中转，请检查配置或改用自定义中转。") from None


def _rules():
    # Never copy arbitrary routes or proxy credentials from the existing service.
    suffixes = {"local", "localhost", "home.arpa", "internal", "lan"}
    path = HOME / "app-routing/route.json"
    if not fresh_install() and path.exists():
        for rule in _read(path)["rules"]:
            parts = rule.split(",")
            if len(parts) == 3 and parts[0] == "DOMAIN-SUFFIX" and parts[2] == "DIRECT":
                suffixes.add(_domain(parts[1]))
    rules = ["DOMAIN-SUFFIX," + s + ",REJECT" for s in sorted(suffixes)]
    for net in PRIVATE:
        rules.append(("IP-CIDR6," if ":" in net else "IP-CIDR,") + net + ",REJECT,no-resolve")
    return rules + ["MATCH,Gate"]


def _saved_exit(port):
    """Only copy the final hop. Do not carry the previous relay or routing policy."""
    if type(port) is not int:
        raise _Error("请选择现有出口。")
    if port in (17896, 17897):
        if fresh_install():
            raise _Error("此安装没有原家宽，请选择已保存的独立出口。")
        cfg = _read(HOME / "exit/config.yaml")
        final = routing.home_exit(cfg)
        ip = final["server"]
    else:
        folder = _folder(port)
        final, = [n for n in _read(folder / "config.yaml")["proxies"] if n.get("name") == "Exit"]
        meta = _read(folder / "lane.json")
        if meta.get("nodeExit"):
            raise _Error("订阅节点直出线路不能作为家宽复用。")
        ip = meta["ip"]
    spec = dict(kind=final["type"], host=final["server"], port=final["port"],
                user=final.get("username", ""), password=final.get("password", ""))
    return _hop(spec), _text(ip)


def _configuration(spec, port):
    name = _text(spec.get("name"), 128).strip()
    if not name:
        raise _Error("请填写线路名称。")
    standalone = "exitNodeID" in spec
    if standalone:
        if set(spec) != {"name","exitNodeID"}:
            raise _Error("请选择独立节点，不能同时指定其他中转或出口。")
        import subscriptions
        final = subscriptions.node(spec["exitNodeID"])
        if final.get("skip-cert-verify"):
            raise _Error("请选择启用证书校验的订阅节点作为独立出口。")
        chain = final["name"] + " · " + final["type"].upper() + " 直出"
        final["name"] = "Exit"
        final.pop("dialer-proxy",None)
        ip = None
    else:
        if "exitPort" in spec:
            final, raw = _saved_exit(spec["exitPort"])
        else:
            final = _hop(spec)
            raw = _text(spec.get("ip")).strip()
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError:
            raise _Error("请填写需要锁定的公网 IP 地址。") from None
        if not ip.is_global or ip.is_multicast or ip.is_reserved or "%" in raw:
            raise _Error("目标地址必须是单个公网 IP。")
        chain = final["type"].upper()
    nodes = [final]
    relay = spec.get("relay", "none")
    if relay != "none":
        if relay == "node":
            # Workers use an immutable snapshot and need no subscription access.
            import subscriptions
            via = subscriptions.node(spec.get("nodeID"))
            label = via["name"] + " · " + via["type"].upper()
            via["name"] = "Relay"
            via.pop("dialer-proxy", None)
        else:
            via = _home_relay() if relay == "home" else _hop(spec, True)
            label = "家宽中转" if relay == "home" else relay.upper()
        final["dialer-proxy"] = via["name"]
        nodes.append(via)
        chain = label + " → " + chain
    info = {"ip": str(ip) if ip else "", "name": name, "chain": chain}
    ids = spec.get("backupNodeIDs", [])
    if (not isinstance(ids, list) or len(ids) > 2 or not all(isinstance(i, str) and i for i in ids)
            or len(set(ids)) != len(ids) or (ids and (relay == "none" or spec.get("nodeID") in ids))):
        raise _Error("请选择主中转和最多两个互不重复的备用节点。")
    if relay != "none":
        info["relayCount"] = 1 + len(ids)
    if standalone:
        info["nodeExit"] = True
    # The verification listener bypasses Gate, so require an independent
    # random password. Never expose its port to an application binding.
    listener = dict(name="Check", type="http", listen=LOOPBACK, port=port + 1,
                    proxy="Exit", users=[dict(username="check", password=secrets.token_hex(32))])
    settings = {
        "port": port, "allow-lan": False, "bind-address": LOOPBACK,
        "mode": "rule", "log-level": "silent", "ipv6": True, "find-process-mode": "off",
        "profile": {"store-selected": False}, "external-controller": "",
        "dns": {"enable": False}, "tun": {"enable": False},
        "sniffer": {"enable": True, "parse-pure-ip": True, "override-destination": True,
                    "skip-dst-address": list(PRIVATE), "sniff": {"TLS": {"ports": [443, 8443]}}},
        "listeners": [listener], "proxies": nodes,
        "proxy-groups": [{"name": "Gate", "type": "select", "proxies": ["REJECT", "Exit"]}],
        "rules": _rules(),
    }
    if ids:
        import subscriptions
        backups = [subscriptions.node(i) for i in ids]
        try:
            routing.add_pool(settings, backups)
        except (ValueError, KeyError, TypeError):
            raise _Error("备用节点须使用可信 TLS，且各中转和出口地址不能重复。") from None
    return info, settings


def _command(args, timeout, data=b""):
    result = subprocess.run(args, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            timeout=timeout, check=True, env={"PATH": "/usr/bin:/bin"})
    return result.stdout


def _probe_address(listener):
    # Feed the proxy header over stdin, never argv. Do not inherit system
    # proxy variables, follow redirects or retry via another network path.
    auth = b"check:" + listener["users"][0]["password"].encode()
    header = b"Proxy-Authorization: Basic " + base64.b64encode(auth) + b"\n"
    try:
        body = _command(["/usr/bin/curl", "-q", "-fsS", "--max-time", "6",
                         "--connect-timeout", "3", "--proxy", f"http://{LOOPBACK}:{listener['port']}",
                         "--noproxy", "", "--proxy-header", "@-", "--proto", "=https", PROBE],
                        8, header)
        address, = [line[3:] for line in body.decode("ascii").splitlines() if line.startswith("ip=")]
        ip = ipaddress.ip_address(address)
        if ip.is_global and not ip.is_multicast and not ip.is_reserved and "%" not in address:
            return str(ip)
    except (ValueError, OSError, subprocess.SubprocessError):
        pass
    return None


def _probe(listener, expected):
    return bool(expected) and _probe_address(listener) == expected


def _discover(cfg):
    """Pin once in an isolated REJECT-only core. The real worker must match again."""
    with tempfile.TemporaryDirectory(dir="/tmp",prefix="routebar.pin.") as directory:
        root = Path(directory)
        worker = routing.start(CORE, root, cfg)
        try:
            deadline = time.monotonic()+6
            while worker.poll() is None and time.monotonic()<deadline:
                try:
                    listening = _listening(worker.pid,cfg["port"])
                except subprocess.SubprocessError:
                    listening = False
                if listening:
                    ip = _probe_address(cfg["listeners"][0])
                    if ip and worker.poll() is None:
                        return ip
                    break
                time.sleep(0.15)
            raise _Error("未能确认该节点的公网出口，未创建线路。")
        finally:
            if worker.poll() is None:
                worker.terminate()
                try:
                    worker.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    worker.kill()
                    worker.wait()


def _select(control, allow):
    args = ["/usr/bin/curl", "-q", "-fsS", "--max-time", "2", "--unix-socket",
            str(control), "--noproxy", "*"]
    name = "Exit" if allow else "REJECT"
    url = "http://localhost/proxies/Gate"
    _command(args + ["-X", "PUT", "-H", "Content-Type: application/json", "--data-binary",
                     json.dumps({"name": name}), url], 3)
    state = json.loads(_command(args + [url], 3))
    if state.get("type") != "Selector" or state.get("now") != name:
        raise ValueError("Could not confirm gate")
    if not allow:
        _command(args + ["-X", "DELETE", "http://localhost/connections"], 3)


def _status(folder, online, checked, token="", active=0):
    _write(folder / "status", {"online": online, "checked": checked, "token": token,
                               "interval": INTERVAL, "activeRelay": active})


def _fresh(folder):
    try:
        data = _read(folder / "status")
    except FileNotFoundError:
        return {"online": False, "checked": 0}
    # Pre-2.5 workers still check every minute, until replaced by their owner.
    ttl = INTERVAL + 10 if data.get("interval") == INTERVAL else 75
    if not 0 <= time.time() - data["checked"] <= ttl or not _running(folder):
        data["online"] = False
    return data


def _running(folder):
    try:
        with (folder / "worker.lock").open("rb") as fp:
            fcntl.flock(fp, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except FileNotFoundError:
        pass
    return False


def _listening(pid, port):
    # mihomo may stay alive after an individual listener fails to bind. Do
    # not trust a successful probe on an unrelated process's reused port.
    rows = _command(["/usr/sbin/lsof", "-nP", "-a", "-p", str(pid),
                     "-iTCP", "-sTCP:LISTEN", "-Fn"], 3).decode().splitlines()
    return {row[1:] for row in rows if row.startswith("n")} == {
        f"{LOOPBACK}:{port}", f"{LOOPBACK}:{port + 1}"
    }


def _supervise(folder, child, control, stopping, config=None, expected=None):
    if config is None:
        expected = _read(folder / "lane.json")["ip"]
        config = _read(folder / "config.yaml")
    listener, = config["listeners"]
    names = routing.pool(config)
    active = 0
    # A new core always starts on REJECT. Wait for a *new*, private controller.
    deadline = time.monotonic() + 8
    while not stopping() and child.poll() is None and time.monotonic() < deadline:
        try:
            if control.exists() and _listening(child.pid, config["port"]):
                _select(control, False)
                break
        except (OSError, subprocess.SubprocessError):
            pass
        time.sleep(0.1)
    else:
        raise RuntimeError
    if names:
        routing.select(control, names[active])
    last, due, token = time.time(), 0, ""
    while not stopping() and child.poll() is None:
        now = time.time()
        if now < last or now - last > 5:  # wake or a discontinuous clock
            _select(control, False)
            _status(folder, False, 0, active=active)
            due = 0
        request = folder / "check"
        new = _read(request) if request.exists() else ""
        if new != token or now >= due:
            token = new
            # Probe the current hop first. Hold the public gate closed for
            # all retries and never repin the expected address on mismatch.
            count = len(names) or 1
            for attempt in range(count):
                if stopping() or child.poll() is not None:
                    return
                if attempt:
                    active = (active + 1) % count
                    routing.select(control, names[active])
                start = time.time()
                ok = _listening(child.pid, config["port"]) and _probe(listener, expected)
                end = time.time()
                if stopping() or child.poll() is not None:
                    return
                ok = ok and 0 <= end - start <= 8
                _select(control, ok)
                if ok:
                    break
                # No completion token until all candidates have failed.
                if attempt + 1 < count:
                    _status(folder, False, 0, active=active)
            _status(folder, ok, int(end), token, active)
            due = end + (INTERVAL if ok else RETRY)
        last = time.time()
        time.sleep(0.5)


def _worker(port):
    folder = _folder(port)
    os.umask(0o077)
    done = False

    def stop(*_):
        nonlocal done
        done = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    with (folder / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _status(folder, False, 0)
        # macOS limits AF_UNIX addresses to 104 bytes. Keep even long home
        # directory names out of that path and isolate each core restart.
        with tempfile.TemporaryDirectory(prefix="routebar.", dir="/tmp") as tmp:
            control = Path(tmp) / "api"
            cfg = _read(folder / "config.yaml", require_sealed=True)
            meta = _read(folder / "lane.json", require_sealed=True)
            if (cfg["port"] != port or cfg["listeners"][0]["proxy"] != "Exit"
                    or cfg["proxy-groups"][0]["proxies"] != ["REJECT", "Exit"]
                    or cfg["profile"]["store-selected"] or not meta["ip"]):
                raise ValueError("Unsafe worker configuration")
            child = routing.start(CORE, tmp, cfg, control)
            try:
                _supervise(folder, child, control, lambda: done, cfg, meta["ip"])
            finally:
                # If controller commands fail, terminating the private core
                # shuts down its listener and every connection, even mid-probe.
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
                _status(folder, False, 0)


def _label(port):
    return f"local.routebar.lane.{port}"


def _job(port):
    return AGENTS / (_label(port) + ".plist")


def _folder(port):
    if type(port) is not int or port not in PORTS:
        raise _Error("无效的独立线路端口。")
    folder = ROOT / str(port)
    if folder.is_symlink() or not (folder / "lane.json").is_file():
        raise _Error("找不到这条独立线路。")
    return folder


def _install(folder, port):
    worker = folder / "worker.py"
    _write(worker, Path(__file__).read_bytes())
    for helper in ("relay.py", "vault.py"):
        _write(folder / helper, Path(__file__).with_name(helper).read_bytes())
    bundled = Path.home() / "Applications/RouteBar.app/Contents/Resources/Python/bin/python3"
    python = str(bundled) if bundled.is_file() and os.access(bundled, os.X_OK) else "/usr/bin/python3"
    agent = {"Label": _label(port),
             "ProgramArguments": [python, "-IB", str(worker), str(port)],
             "RunAtLoad": True, "KeepAlive": True, "Umask": 0o077, "ThrottleInterval": 5,
             "StandardOutPath": "/dev/null", "StandardErrorPath": "/dev/null"}
    _write(_job(port), plistlib.dumps(agent))
    _command(["/bin/launchctl", "bootstrap", DOMAIN, str(_job(port))], 8)


def _uninstall(folder, port):
    target = DOMAIN + "/" + _label(port)
    if _job(port).exists() or _running(folder):
        try:
            _command(["/bin/launchctl", "bootout", target], 10)
        except subprocess.CalledProcessError:
            # A previous bootstrap may have failed before registering the job.
            try:
                _command(["/bin/launchctl", "print", target], 3)
            except subprocess.CalledProcessError:
                pass
            else:
                raise _Error("线路仍在运行，已保留配置。")
        until = time.monotonic() + 8
        while _running(folder) and time.monotonic() < until:
            time.sleep(0.1)
        if _running(folder):
            raise _Error("线路尚未停止，请稍后重试删除。")
        _job(port).unlink(missing_ok=True)
    shutil.rmtree(folder)


@contextlib.contextmanager
def _change():
    ROOT.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    ROOT.mkdir(parents=True, mode=0o700, exist_ok=True)
    ROOT.chmod(0o700)
    with (ROOT / "change.lock").open("a") as fp:
        os.fchmod(fp.fileno(), 0o600)
        fcntl.flock(fp, fcntl.LOCK_EX)
        yield


def _free(port):
    try:
        with socket.socket() as sock:
            sock.bind((LOOPBACK, port))
        return True
    except OSError:
        return False


def _wait(folder, token=""):
    deadline = time.monotonic() + 27
    while time.monotonic() < deadline:
        status = _fresh(folder)
        if status.get("token") == token and status["checked"]:
            return status["online"]
        time.sleep(0.2)
    raise _Error("线路验证超时，请检查代理服务和网络连接。")


@_safe("无法建立独立线路，请检查配置、代理内核及登录项权限。")
def create(spec: dict) -> int:
    if not os.access(CORE, os.X_OK):
        raise _Error("未找到 RouteBar 独立内核，请修复本机安装。")
    with _change():
        AGENTS.mkdir(mode=0o700, parents=True, exist_ok=True)
        for port in PORTS:
            if port in (17952, 17954):  # scoped DNS ports, even if their services are momentarily off
                continue
            folder = ROOT / str(port)
            if (folder.exists() or _job(port).exists() or _job(port).is_symlink()
                    or not _free(port) or not _free(port + 1)):
                continue
            if any(p in (port, port + 1) for p in (spec.get("port"), spec.get("relayPort"))):
                continue
            info, cfg = _configuration(spec, port)
            try:
                _command(["/bin/launchctl", "print", DOMAIN + "/" + _label(port)], 3)
            except subprocess.CalledProcessError:
                pass
            else:
                continue
            if info.get("nodeExit"):
                info["ip"] = _discover(cfg)
                if not info["ip"]:
                    raise _Error("无法锁定该节点的公网出口。")
            folder.mkdir(mode=0o700)
            try:
                _store(folder / "lane.json", info)
                _store(folder / "config.yaml", cfg)
                _install(folder, port)
                if not _wait(folder):
                    raise _Error("无法确认指定出口 IP，已拒绝启用。请检查代理和目标 IP。")
                return port
            except BaseException:
                _uninstall(folder, port)
                raise
        raise _Error("没有可用的本地端口。")


@_safe("无法读取独立线路状态。")
def list_lanes() -> list:
    result = []
    if not ROOT.is_dir():
        return result
    for folder in sorted(ROOT.iterdir()):
        if not folder.name.isdecimal() or int(folder.name) not in PORTS or folder.is_symlink():
            continue
        try:
            path = folder / "lane.json"
            raw = json.loads(path.read_bytes())
            info = _decode(path, raw)
            encrypted = vault.is_sealed(raw)
            status = _fresh(folder)
        except FileNotFoundError:
            continue
        ip = ipaddress.ip_address(info["ip"])
        masked = (".".join(str(ip).split(".")[:2]) + ".*.*" if ip.version == 4 else
                  ":".join(ip.exploded.split(":")[:2]) + ":…")
        row = dict(port=int(folder.name), name=info["name"], chain=info["chain"],
                   ip=masked, nodeExit=bool(info.get("nodeExit")), online=status["online"],
                   checked=status["checked"], interval=status.get("interval", INTERVAL if encrypted else 60),
                   encrypted=encrypted)
        if info.get("relayCount"):
            row.update(relayCount=info["relayCount"], activeRelay=status.get("activeRelay", 0))
        result.append(row)
    return result


@_safe("无法启动线路验证。")
def verify(port: int) -> bool:
    with _change():
        folder = _folder(port)
        if not _running(folder):
            raise _Error("独立线路服务未启动，请检查登录项。")
        token = secrets.token_hex(12)
        _write(folder / "check", token)
        return _wait(folder, token)


@_safe("删除独立线路失败，请检查登录项状态。")
def remove(port: int):
    with _change():
        _uninstall(_folder(port), port)


if __name__ == "__main__":
    try:
        _worker(int(sys.argv[1]))
    except Exception:
        # launchd restarts the job. Never send private config errors to logs.
        sys.exit(1)
