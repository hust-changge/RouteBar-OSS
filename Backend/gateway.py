"""RouteBar's loopback-only system proxy. System settings are owned by the caller."""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import plistlib
import re
import stat
import subprocess
import time

import lanes

PORT = 17895
LABEL = "local.routebar.global"
TARGET = lanes.DOMAIN + "/" + LABEL
LOCAL = "127.0.0.1"
LAN = ("localhost", "127.0.0.0/8", "::1", "10.0.0.0/8", "172.16.0.0/12",
       "192.168.0.0/16", "169.254.0.0/16", "fc00::/7", "fe80::/10")
FIRST = [
    "NETWORK,udp,REJECT",
    "PROCESS-PATH-REGEX,^/Applications/CorpLink[.]app/Contents/.*,DIRECT",
    "PROCESS-NAME,CorplinkNe,DIRECT",
    "PROCESS-PATH-REGEX,^/Library/CorpLink/.*,DIRECT",
    "PROCESS-PATH,/usr/local/corplink/corplink-service,DIRECT",
]


def _root():
    return lanes.ROOT.parent / "Global"


def _job():
    return lanes.AGENTS / (LABEL + ".plist")


def _require(ok, message="无法确认全局入口归属，未操作其他服务。"):
    if not ok:
        raise lanes._Error(message)


def _check_port(port, bound=False):
    _require(type(port) is int, "全局出口端口无效。")
    if port == 17897 or (bound and port == 17896):
        _require(not lanes.fresh_install(), "此安装没有原家宽入口，请选择已核验的独立线路。")
        return
    _require(port in lanes.PORTS and port not in (17952, 17954), "请选择已配置的固定出口。")
    lanes._folder(port)


def _exception(entry):
    """Convert a single supported macOS exception. Never interpret rule syntax."""
    if not isinstance(entry, str):
        return None
    value = entry.strip().lower()
    if not value or len(value) > 255 or any(c in value for c in ",%\\"):
        return None
    if value == "<local>":
        return "DOMAIN-REGEX,^[a-z0-9_-]+$,DIRECT"
    if value.startswith("[") and value.endswith("]") and ":" in value:
        value = value[1:-1]
    if re.fullmatch(r"(?:[0-9]{1,3}\.){1,3}\*(?:\.\*){0,2}", value):
        parts = value.split(".")
        if len(parts) > 4:
            return None
        prefix = parts.index("*")
        value = ".".join(parts[:prefix]) + f"/{8 * prefix}"
    if "/" in value or ":" in value or re.fullmatch(r"[0-9.]+", value):
        try:
            address, slash, bits = value.partition("/")
            if slash and ":" not in address and address.count(".") < 3:
                address += ".0" * (3 - address.count("."))
                value = address + slash + bits
            net = ipaddress.ip_network(value, strict=True)
            if net.prefixlen < 8 and str(net) != "fc00::/7":
                return None
            return ("IP-CIDR6," if net.version == 6 else "IP-CIDR,") + str(net) + ",DIRECT,no-resolve"
        except ValueError:
            return None
    value = value.rstrip(".")
    wildcard = value.startswith("*.")
    try:
        domain = lanes._domain(value[2:] if wildcard else value)
    except ValueError:
        return None
    if wildcard:
        if "." not in domain and domain not in ("local", "lan", "internal", "home", "corp", "localdomain"):
            return None
        # A wildcard suffix must not implicitly include the unqualified apex.
        return "DOMAIN-WILDCARD,*." + domain + ",DIRECT"
    return "DOMAIN," + domain + ",DIRECT"


def _app_pattern(raw):
    app = Path(raw)
    _require(isinstance(raw, str) and raw.rstrip("/") == str(app) and app.suffix == ".app"
             and app.parent in (Path("/Applications"), Path.home() / "Applications")
             and raw.isprintable(), "应用路径无效，无法生成全局分流规则。")
    # RE2 accepts hex literals. A literal comma is also mihomo's field separator.
    literal = "".join(c if not c.isascii() or c.isalnum() or c in "/-_"
                      else f"\\x{ord(c):02x}" for c in str(app))
    return "^" + literal + "/Contents/.*"


def _plan(port, bypass, routes=()):
    _check_port(port)
    _require(isinstance(bypass, (list, tuple)), "绕行列表格式无效。")
    exceptions = {x.strip().lower() for x in bypass if _exception(x)}
    apps = {}
    for path, dest in routes:
        _check_port(dest, bound=True)
        pattern = _app_pattern(path)
        _require(pattern not in apps or apps[pattern] == dest, "同一应用有多个出口。")
        apps[pattern] = dest
    ports = sorted({port, *apps.values()})
    rules = FIRST + sorted({_exception(x) for x in (*LAN, *exceptions)})
    rules.extend(f"PROCESS-PATH-REGEX,{pattern},Lane{dest}" for pattern, dest in sorted(apps.items()))
    rules.append(f"MATCH,Lane{port}")
    # A named mixed listener permits disabling the SOCKS UDP socket, unlike
    # the legacy mixed-port shorthand. No API, DNS or TUN listener is needed.
    config = {
        "allow-lan": False, "bind-address": LOCAL, "mode": "rule", "ipv6": True,
        "find-process-mode": "strict", "log-level": "silent", "external-controller": "",
        "dns": {"enable": False}, "tun": {"enable": False},
        "listeners": [dict(name="RouteBar", type="mixed", listen=LOCAL, port=PORT, udp=False)],
        "proxies": [dict(name=f"Lane{p}", type="http", server=LOCAL, port=p, udp=False)
                    for p in ports],
        "rules": rules,
    }
    raw = json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    return _root() / (hashlib.sha256(raw).hexdigest() + ".json"), raw


def _agent(profile):
    return {"Label": LABEL, "ProgramArguments": [str(lanes.CORE), "-d", str(_root()), "-f", str(profile)],
            "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 5, "Umask": 0o077,
            "StandardOutPath": "/dev/null", "StandardErrorPath": "/dev/null"}


def _private(path, folder=False):
    entry = path.lstat()
    return (entry.st_uid == os.getuid() and not (entry.st_mode & 0o077)
            and (stat.S_ISDIR(entry.st_mode) if folder else stat.S_ISREG(entry.st_mode)))


def _owner():
    job = _job()
    _require(not job.is_symlink() and not _root().is_symlink() and not lanes.AGENTS.is_symlink())
    if not job.exists():
        return None
    _require(_private(job) and _private(_root(), True))
    record = plistlib.loads(job.read_bytes())
    profile = Path(record["ProgramArguments"][-1])
    _require(profile.parent == _root() and re.fullmatch(r"[0-9a-f]{64}\.json", profile.name)
             and record == _agent(profile))
    return profile


def _active(profile):
    # Distinguish an absent launchd registration from an inaccessible one.
    try:
        body = lanes._command(["/bin/launchctl", "print", TARGET], 3).decode()
    except subprocess.CalledProcessError as exc:
        if exc.returncode == 113:
            return None
        raise
    _require(profile is not None)
    args = re.search(r"(?ms)^[ \t]*arguments = \{\n(.*?)^[ \t]*\}", body)
    _require(args and [line.strip() for line in args[1].splitlines()] == _agent(profile)["ProgramArguments"]
             and re.search(r"(?m)^[ \t]*path = " + re.escape(str(_job())) + r"$", body)
             and re.search(r"(?m)^[ \t]*program = " + re.escape(str(lanes.CORE)) + r"$", body))
    pid = re.search(r"(?m)^[ \t]*pid = (\d+)$", body)
    return int(pid[1]) if pid and "state = running" in body else 0


def _listeners(udp=False):
    args = ["/usr/sbin/lsof", "-nP", "-Fpn"]
    args += [f"-iUDP:{PORT}"] if udp else [f"-iTCP:{PORT}", "-sTCP:LISTEN"]
    try:
        rows = lanes._command(args, 3).decode().splitlines()
    except subprocess.CalledProcessError as exc:
        if exc.returncode == 1:
            return set()
        raise
    sockets = set()
    pid = None
    for line in rows:
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n"):
            address = line[1:].split("->")[0]
            if address.endswith(f":{PORT}"):
                sockets.add((pid, address))
    return sockets


def _bound(pid):
    return bool(pid and _listeners() == {(pid, f"{LOCAL}:{PORT}")} and not _listeners(True))


def _intent(profile):
    # The hash in launchd's live argv identifies the bytes this process was
    # given. Rebuild from the narrow input schema before trusting the file.
    intent = _root() / "intent.json"
    _require(_private(profile) and _private(intent))
    saved = json.loads(intent.read_bytes())
    expected, raw = _plan(saved["port"], saved["bypass"], saved["routes"])
    _require(profile == expected and profile.read_bytes() == raw)
    return saved["port"]


def current():
    try:
        profile = _owner()
        if profile and _bound(_active(profile)):
            return _intent(profile)
    except (ValueError, OSError, KeyError, TypeError, IndexError, AttributeError,
            plistlib.InvalidFileException, subprocess.SubprocessError, RecursionError):
        pass
    return None


def matches(port, bypass, routes=()):
    try:
        return current() == port and _owner() == _plan(port, bypass, routes)[0]
    except (ValueError, OSError, KeyError, TypeError, IndexError, AttributeError,
            plistlib.InvalidFileException):
        return False


def _unload(profile):
    _require(_owner() == profile and _active(profile) is not None)
    lanes._command(["/bin/launchctl", "bootout", TARGET], 8)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if _active(profile) is None and not _listeners():
            return
        time.sleep(0.1)
    raise lanes._Error("全局入口尚未退出，未继续切换。")


def _discard(profile):
    if profile and profile.is_file() and _private(profile):
        if hashlib.sha256(profile.read_bytes()).hexdigest() == profile.stem:
            profile.unlink()


@lanes._safe("启用全局入口失败，请检查独立内核、登录项和本地端口。")
def ensure(port, bypass, routes=()):
    routes = list(routes)
    target, raw = _plan(port, bypass, routes)
    _require(lanes.CORE.is_file() and not lanes.CORE.is_symlink() and os.access(lanes.CORE, os.X_OK),
             "未找到 RouteBar 独立内核。")
    old = _owner()
    pid = _active(old)
    if old == target and _bound(pid) and _intent(old) == port:
        return
    tcp = _listeners()
    _require(not _listeners(True) and (not tcp or (pid and tcp == {(pid, f"{LOCAL}:{PORT}")})),
             "全局入口端口已被占用，未修改其他服务。")
    _root().mkdir(mode=0o700, parents=True, exist_ok=True)
    lanes.AGENTS.mkdir(mode=0o700, parents=True, exist_ok=True)
    _require(_private(_root(), True) and not target.is_symlink())
    if target.exists():
        _require(_private(target) and target.read_bytes() == raw)
    else:
        lanes._write(target, raw)
    if pid is not None:
        _unload(old)
    _require(_owner() == old and _active(old) is None)
    lanes._write(_root() / "intent.json", dict(port=port, bypass=[b for b in bypass if _exception(b)], routes=routes))
    lanes._write(_job(), plistlib.dumps(_agent(target)))
    try:
        lanes._command(["/bin/launchctl", "bootstrap", lanes.DOMAIN, str(_job())], 8)
        deadline = time.monotonic() + 9
        while time.monotonic() < deadline:
            if _bound(_active(target)) and _intent(target) == port:
                if old != target:
                    _discard(old)
                return
            time.sleep(0.15)
        raise lanes._Error("全局入口未能仅在本机监听，请检查端口占用。")
    except Exception:
        if _owner() == target:
            stop()
        raise


@lanes._safe("关闭全局入口失败，请检查登录项状态。")
def stop():
    profile = _owner()
    if profile is None:
        return
    if _active(profile) is not None:
        _unload(profile)
    _require(_owner() == profile and _active(profile) is None)
    _job().unlink()
    _discard(profile)
    (_root() / "intent.json").unlink(missing_ok=True)
