#!/usr/bin/python3
"""Local stdin RPC. No listener, privileged daemon or persistent event history."""
import concurrent.futures
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bindings
import stage_routes
import lanes
import subscriptions
import globalproxy
import mcp_settings
import vault
import home_upgrade
from contextlib import contextmanager

ROOT = Path.home() / "Library/Application Support/ClaudeMuseNetwork"
STORE = ROOT.parent / "RouteBar"
HOME = 17897
FRONT = 17896
SPECIAL = {"com.anthropic.claudefordesktop", "com.google.chrome"}
NATIVE_FRONT = {"com.meta.endo", "com.google.geminimacos"}


def run(*args, timeout=5):
    try:
        p = subprocess.run(args, capture_output=True, text=True, errors="replace",
                           timeout=timeout, env=dict(os.environ, LC_ALL="C"))
        return p.stdout if not p.returncode else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


class _Issue(ValueError):
    """A reviewed message for the management UI."""


def require(value, message):
    if not value:
        raise _Issue(message)


def read(path):
    return lanes._read(ROOT / path)


def pid_of(suffix):
    job = run("/bin/launchctl", "print", f"gui/{os.getuid()}/local.claudemuse.{suffix}")
    pid = re.search(r"^\s*pid = (\d+)$", job, re.M)
    return pid[1] if pid and "state = running" in job else None


def process_table():
    rows = run("/bin/ps", "-U", str(os.getuid()), "-o", "pid=,ppid=,comm=")
    return {r[0]: (r[1], r[2]) for r in (line.split(None, 2) for line in rows.splitlines()) if len(r) == 3}


def sockets(listen=False):
    result = {}
    rows = run("/usr/sbin/lsof", "-nP", "-a", "-u", str(os.getuid()), "-iTCP",
               "-sTCP:" + ("LISTEN" if listen else "ESTABLISHED"), "-Fpn")
    pid = None
    for row in rows.splitlines():
        if row.startswith("p"):
            pid = row[1:]
        elif row.startswith("n") and pid:
            match = re.fullmatch(r"127\.0\.0\.1:(\d+)", row[1:].split("->")[-1])
            if match:
                result.setdefault(pid, []).append(int(match[1]))
    return result


def controller(side, resource):
    body = run("/usr/bin/curl", "-qfsS", "--max-time", "2", "--unix-socket",
               str(ROOT / side), "--noproxy", "*", "http://localhost/" + resource)
    return json.loads(body) if body else {}


def home_info(proc, listen):
    checked = 0
    ip = "未识别"
    chain = "现有固定出口"
    ok = front = False
    try:
        cfg = read("exit/config.yaml")
        node, = [p for p in cfg["proxies"] if p["type"] == "socks5"]
        addr = ipaddress.ip_address(node["server"])
        require(addr.version == 4 and addr.is_global, "出口地址无效")
        ip = f"{addr.packed[0]}.•••.•••.{addr.packed[-1]}"
        relay = next((p for p in cfg["proxies"] if p["name"] == node.get("dialer-proxy")), {})
        chain = ("中转 · AnyTLS → " if relay.get("type") == "anytls" else "") + "美国 · SOCKS5"
        f = ROOT / "exit.status"
        checked = int(f.stat().st_mtime)
        worker = pid_of("home")
        owned = any(HOME in ports and 17898 in ports and proc.get(pid, (None,""))[0] == worker and worker and
                    proc[pid][1] == str(lanes.CORE) for pid, ports in listen.items())
        fast = (ROOT/"guard-25/required").is_file()
        ok = bool(owned and 0 <= time.time()-checked <= (50 if fast else 360) and " OPEN verified" in f.read_text()
                  and controller("exit/control.sock", "proxies/VerifiedHome").get("now") == node["name"])
        app = read("app-routing/route.json")
        job = pid_of("app-routing")
        target = next(p["name"] for p in app["proxies"] if p["server"] == "127.0.0.1" and p["port"] == HOME)
        front = (proc.get(job, (None,""))[1] == str(lanes.CORE) and FRONT in listen.get(job, []) and app["rules"][-1] == "MATCH,"+target and
                 not app.get("allow-lan") and not app.get("tun",{}).get("enable") and
                 all("claude.ai" not in s and "anthropic.com" not in s for s in app["rules"][:-1]))
    except (OSError, KeyError, ValueError, TypeError, StopIteration):
        pass
    return dict(port=HOME,name="美国家宽",ip=ip,chain=chain,online=ok,checked=checked), front


def bridge_ok(proc):
    try:
        profile = (ROOT / "apps.pbprofile").read_bytes()
        count = len(json.loads(profile)["proxyRules"])
        pin = repr(hashlib.sha256(profile).hexdigest())
        job = pid_of("bridge")
        return bool(job and any(pp == job and exe == "/Applications/ProxyBridge.app/Contents/MacOS/ProxyBridge"
                    for pp,exe in proc.values()) and ("PIN = " + pin + "\n") in (ROOT/"bridge.py").read_text()
                    and f" ACTIVE {count} rules, DNS off" in (ROOT/"bridge.status").read_text()
                    and (ROOT/"protection.enabled").exists())
    except (OSError, KeyError, ValueError, TypeError):
        return False


def extension_ok():
    return any("com.interceptsuite.ProxyBridge.extension" in s and "activated enabled" in s for s in
               run("/usr/bin/systemextensionsctl", "list").splitlines())


def runtime(row, table, tcp):
    path = row["path"].rstrip("/")
    key = row["id"].lower()
    ids = [pid for pid,(_,exe) in table.items() if exe.startswith(path + "/Contents/")]
    configured = row["port"]
    expected = FRONT if configured == HOME and key in SPECIAL else configured
    allowed = {HOME, FRONT} if configured in (HOME, FRONT) else {configured}
    observed = [p for pid in ids for p in tcp.get(pid,[]) if p in allowed]
    warning = ""
    explicit = False
    if key in SPECIAL:
        for pid in ids:
            if table[pid][1] != path + "/Contents/MacOS/" + Path(path).stem:
                continue
            argv = run("/bin/ps","-ww","-p",pid,"-o","command=").split()
            flags = [s for s in argv if s.startswith("--proxy-server=")]
            explicit = flags == [f"--proxy-server=http://127.0.0.1:{expected}"]
            if (flags and not explicit) or "--no-proxy-server" in argv or not argv:
                warning = "启动参数与分配的线路不符，请保存后退出并从此处重新打开。"
    if any(p in (FRONT,HOME,7897,17898) and p not in allowed for pid in ids for p in tcp.get(pid,[])):
        warning = "发现指向其他代理的本机连接，请核对应用代理设置。"
    return dict(id=row["id"], path=path, name=row["name"], port=configured, running=bool(ids or row["running"]),
                entry=expected, active=len(observed), explicit=explicit, warning=warning)


def status():
    table = process_table()
    tcp = sockets()
    fresh = lanes.fresh_install(STORE)
    healthy = bridge_ok(table)
    active = extension_ok()
    issue = ""
    try:
        apps = [runtime(row,table,tcp) for row in bindings.current()]
    except Exception:
        apps, healthy, issue = [],False,"当前规则无法安全识别，请检查 ProxyBridge 配置和守护程序。"
    try:
        extras = lanes.list_lanes()
    except Exception:
        extras,issue = [],"附加线路读取失败，请检查本地服务。"
    proxy = run("/usr/sbin/scutil","--proxy")
    try:
        feeds = subscriptions.catalog()
    except (OSError, ValueError):
        feeds = []
        issue = issue or "订阅列表读取失败，请检查本地存储。"
    if fresh:
        # Fresh installs start one supervised core per saved route, on demand.
        # There is no legacy 17896 listener, private home config or DNS service.
        routes = extras
        front = tun = False
        engine = lanes.CORE.is_file() and not lanes.CORE.is_symlink() and os.access(lanes.CORE, os.X_OK)
    else:
        listen = sockets(True)
        home,front = home_info(table,listen)
        routes = [home] + extras
        try:
            cfg = controller("exit/control.sock", "configs")
        except (OSError, ValueError):
            cfg = {}
        tun = cfg.get("tun",{}).get("enable")
        def owned(job, port):
            pid = pid_of(job)
            return table.get(pid,(None,""))[1] == str(lanes.CORE) and port in listen.get(pid,[])
        engine = (front and any(HOME in ports and table.get(pid,(None,""))[1] == str(lanes.CORE)
                                for pid, ports in listen.items()) and
                  owned("service-dns",17953) and owned("muse-dns",17954))
    security = dict(homeUpgraded=False, homeEncrypted=False, backupNodeIDs=[], plainFeeds=0, protectedFeeds=0)
    try:
        protected, plain = subscriptions.counts()
        security.update(protectedFeeds=protected, plainFeeds=plain)
        if not fresh and (ROOT/"exit/config.yaml").is_file():
            extra, details = home_upgrade.details(ROOT, read("exit/config.yaml"), feeds)
            security.update(extra)
            home.update(details)
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        issue = "无法确认加密配置，检查钥匙串授权和配置文件。"
    return dict(fresh=fresh, security=security, globalProxy=globalproxy.status(routes,apps),
                feeds=feeds, engineReady=engine, routes=routes, apps=apps, bridge=healthy, extensionReady=active, front=front,
                systemProxy=bool(re.search(r"Enable\s*:\s*1\b",proxy)), tun=tun,
                corp=any(e.endswith("/CorpLink.app/Contents/MacOS/CorpLink") for _,e in table.values()),
                issue=issue, time=int(time.time()))

def probe_home(port, target):
    for url in ("https://www.cloudflare.com/cdn-cgi/trace","https://api.ipify.org"):
        output = run("/usr/bin/curl","-qfsS","--connect-timeout","4","--max-time","10",
                     "--noproxy","","--proxy",f"http://127.0.0.1:{port}",url,timeout=12)
        if not output:
            continue
        if "cloudflare" in url:
            fields = dict(line.split("=",1) for line in output.splitlines() if "=" in line)
            if not fields.get("ip"):
                continue
            return fields["ip"] == target and fields.get("loc") == "US"
        return output.strip() == target
    return False


def _latency_sample(port, expected):
    # Measure the same request that proves the exit. Never use the guard's
    # privileged listener, inherited proxy settings or a direct fallback.
    args = ["/usr/bin/curl", "-q", "-fsS", "--proto", "=https",
            "--proxy", f"http://127.0.0.1:{port}", "--noproxy", "",
            "--connect-timeout", "4", "--max-time", "7", "--max-filesize", "16384",
            "--write-out", "\n%{http_code} %{time_starttransfer}", lanes.PROBE]
    try:
        result = subprocess.run(args, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
                                capture_output=True, check=True, timeout=9)
        body, _, timing = result.stdout.decode("ascii").rpartition("\n")
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
        if isinstance(exc, subprocess.TimeoutExpired) or exc.returncode == 28:
            raise _Issue("测延迟超时，请稍后重试。") from None
        raise _Issue("无法通过这条线路连接测速站点，请检查线路。") from None
    except (OSError, UnicodeError):
        raise _Issue("未能获取测速结果，请稍后重试。") from None
    match = re.fullmatch(r"200 ([0-9]\.[0-9]{6})", timing)
    require(match, "测速站点响应异常，请稍后重试。")
    lines = body.splitlines()
    addresses = [s[3:] for s in lines if s.startswith("ip=")]
    regions = [s[4:] for s in lines if s.startswith("loc=")]
    try:
        matched = len(addresses) == 1 and str(ipaddress.ip_address(addresses[0])) == expected
    except ValueError:
        matched = False
    require(matched and (port != HOME or regions == ["US"]),
            "测速时无法确认固定出口，请先核验线路。")
    micros = int(match[1].replace(".", ""))
    require(0 < micros <= 7_000_000, "测速时间无效，请重试。")
    return max(1, (micros + 500) // 1000)


def measure_latency(data, port):
    def checked(snapshot):
        item = route(snapshot, port)
        require(item["port"] == port and (port == HOME or port in lanes.PORTS),
                "请从出口线路选择测速入口。")
        require(item["online"] and snapshot["tun"] is False,
                "线路未就绪或虚拟网卡状态异常，请先核验线路。")
        return item.get("activeRelay")

    active = checked(data)
    expected = globalproxy._expected(port)
    samples = [_latency_sample(port, expected) for _ in range(3)]
    require(checked(status()) == active and globalproxy._expected(port) == expected,
            "测速期间线路发生变化，请重新测量。")
    return dict(port=port, activeRelay=active, ms=sorted(samples)[1], samples=samples)


def norm(port):
    return HOME if port == FRONT else port


def route(data, port):
    item = next((r for r in data["routes"] if r["port"] == norm(port)),None)
    require(item, "找不到指定线路，请刷新。")
    return item


def validate_route(data,port):
    selected = route(data,port)
    if norm(port) != HOME:
        require(lanes.verify(port), "线路未通过固定 IP 核验，未切换应用。")
        return "已核对实际出口，固定 IP 匹配。"
    require(selected["online"], "家宽守护未就绪，请等待自动复查。")
    target, = [p["server"] for p in read("exit/config.yaml")["proxies"] if p["type"]=="socks5"]
    ports = [HOME, FRONT] if data["front"] else [HOME]
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        good = list(pool.map(lambda p: probe_home(p,target),ports))
    require(all(good), "无法确认实际出口匹配，请暂停使用此线路并检查上游。")
    require(data["front"], "家宽本身匹配，但应用入口未就绪。")
    return "应用入口与家宽入口均命中指定的美国 IP。"


def check_home_now():
    """A manual check must also update the guard and be able to recover a blocked gate."""
    marker = ROOT/"exit.status"
    previous = marker.stat().st_mtime_ns
    try:
        subprocess.run(["/bin/launchctl", "kill", "SIGUSR1", f"gui/{os.getuid()}/local.claudemuse.home"],
                       timeout=3, check=True, capture_output=True)
    except (OSError,subprocess.SubprocessError):
        raise _Issue("无法通知家宽守护，请检查后台服务。") from None
    end = time.monotonic()+28
    while time.monotonic() < end:
        if marker.stat().st_mtime_ns != previous:
            require(" OPEN verified" in marker.read_text(), "家宽未通过核验，已阻断连接。")
            return
        time.sleep(0.2)
    raise _Issue("暂未收到家宽守护的复核结果，请稍后重试。")


@contextmanager
def operation():
    """Serialize menu and MCP changes. Verify permission again after entry."""
    STORE.mkdir(mode=0o700,parents=True,exist_ok=True)
    fd=os.open(STORE/"operation.lock",os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR,0o600)
    with os.fdopen(fd,"a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise _Issue("另一个操作仍在执行。") from None
        yield


def request(req):
    action = req["action"]
    if action == "status":
        return ""
    if action == "authorizeVault":
        vault.authorize()
        return "已核对本机钥匙串密钥。"
    if action in ("homeRelays", "secureStorage"):
        fresh = lanes.fresh_install(STORE)
        if action == "homeRelays":
            require(not fresh and isinstance(req.get("backupNodeIDs"),list), "此安装没有可配置的原家宽。")
        if not fresh:
            home_upgrade.enable(ROOT, req.get("backupNodeIDs") if action == "homeRelays" else None)
        if action == "secureStorage":
            subscriptions.secure()
            return "已加密现有订阅及兼容的原家宽。独立旧线路和历史备份保持原样。"
        return "已保存，当前健康连接不会中断。新的中转顺序在守护下次启动或原线路阻断后生效。"
    if action == "mcp_settings":
        return mcp_settings.configure(req.get("enabled"),req.get("mode"))
    if action == "global":
        return globalproxy.request(req,status(),validate_route)
    if action == "subscribe":
        url, text = req.get("url",""), req.get("text","")
        require(isinstance(url,str) and isinstance(text,str) and bool(url) != bool(text),
                "请提供 HTTPS 订阅链接或本地订阅内容。")
        subscriptions.add(req.get("name"), url=url, text=text)
        return "已导入订阅。可选择节点直出，也可搭配家宽出口。"
    if action == "refresh":
        subscriptions.refresh(req.get("id"))
        return "节点已更新。现有线路保留创建时的参数。"
    if action == "unsubscribe":
        subscriptions.remove(req.get("id"))
        return "订阅已移除。已创建的线路继续独立运行。"
    if action == "create":
        spec = req["spec"]
        require(isinstance(spec.get("name"), str) and 0 < len(spec["name"].strip()) <= 24
                and not any(c in spec["name"] for c in "\n\r\t"), "请输入 1 至 24 个字符的线路名称。")
        require(spec["name"].strip() not in [r["name"] for r in status()["routes"]],"线路名称重复。")
        lanes.create(spec)
        if "exitNodeID" in spec:
            return "已锁定节点出口 IP。请在全局出口中选择新线路。"
        return "已核对固定 IP，新线路可以分配给应用。"
    data = status()
    port = req["port"]
    require(type(port) is int and 0 <= port <= 65535, "端口不合法。")
    if action == "latency":
        return measure_latency(data, port)
    if action == "verify":
        if norm(port) == HOME:
            route(data,port)
            check_home_now()
            data = status()
        return validate_route(data,port)
    if action == "remove":
        require(port not in (FRONT, HOME) and not data["issue"], "不能删除原有线路或当前状态不明的线路。")
        route(data,port)
        require(not any(a["port"] == port for a in data["apps"]), "请先将关联应用移至其他线路。")
        require(not any(port in v for v in sockets().values()),"此线路仍有活动连接。")
        require(data.get("globalProxy",{}).get("port")!=port or not globalproxy.STATE.exists(),
                "请先切换全局出口或关闭全局代理。")
        lanes.remove(port)
        if data.get("globalProxy",{}).get("port")==port:
            globalproxy.CHOICE.unlink(missing_ok=True)
        return "已移除线路及本机保存的对应配置。"
    if action in ("bind", "launch"):
        require(data["extensionReady"] and data["bridge"] and not data["issue"], "应用分流保护未就绪。请先检查保护状态。")
        require(data["tun"] is not True, "检测到家宽内核的虚拟网卡运行中，请先确认网络范围。")
        path = req["path"]
        item = next((r for r in data["apps"] if r["path"] == path), None)
        if action == "launch":
            require(item and item["id"] == req["id"] and item["port"] == port, "应用分配已改变，请刷新。")
            require(not item["warning"], item["warning"])
            require(route(data,port)["online"], "固定出口尚未通过核验。")
            require(item["entry"] != FRONT or data["front"],"应用入口尚未就绪。")
            return ""
        require(not globalproxy.STATE.exists(), "请先关闭全局代理再更改应用分流，以便同步各应用的出口。")
        require(item is not None or port, "这款应用还未加入分流。")
        require(not item or not item["running"], "请先保存工作并完全退出目标应用和它的助手，再切换线路。")
        require(Path(path).name != "RouteBar.app" and "· 美国家宽.app" not in path,
                "请选择原版应用，不能选择专用启动器或 RouteBar。")
        try:
            bundle = item["id"] if item else stage_routes.get_app(Path(path))[0]
        except (ValueError, OSError, KeyError):
            raise _Issue("请选择应用程序目录下的原版应用。飞连、RouteBar、Clash 和代理组件不能加入。") from None
        if port:
            validate_route(data,port)
        if port == HOME and bundle.lower() in NATIVE_FRONT:
            port = FRONT
        if item:
            require(item["port"] == req.get("previous"), "原有规则已更改。请刷新后再操作。")
        if port:
            require(route(status(),port)["online"], "线路状态已改变，未执行切换。")
        bindings.set_route(path,port)
        return "已应用规则。请从 RouteBar 打开应用。" if port else "已解除该应用的分流，原版应用将沿用系统网络。"
    raise _Issue("未知操作。")


def main():
    os.umask(0o077)
    message, ok, latency = "", False, None
    try:
        req = json.loads(sys.stdin.buffer.read(30 * 1024 * 1024))
        if req.get("action") in ("authorizeVault","secureStorage","homeRelays","create","bind","remove","verify","latency","global","subscribe","refresh","unsubscribe","mcp_settings"):
            with operation():
                result = request(req)
        else:
            result = request(req)
        if req.get("action") == "latency":
            latency = result
        else:
            message = result
        ok = True
    except (_Issue, vault.VaultError, home_upgrade.Problem, bindings._Issue, lanes._Error, subscriptions._Error,
            globalproxy.mac._Issue, mcp_settings._Issue) as e:
        message = str(e)
    except ValueError:
        # Parser errors can include private input in any language.
        message = "参数或本地配置校验未通过。"
    except Exception:
        message = "未能完成操作，请核对本机服务、文件和权限。"
    response = dict(ok=ok, message=message)
    try:
        response["data"] = status()
        response["data"]["mcp"] = mcp_settings.view()
        if ok and latency is not None:
            response["latency"] = latency
    except Exception:
        if ok:
            response["message"] = "未能刷新状态，请重新检查。"
            response["ok"] = False
    print(json.dumps(response,ensure_ascii=False))


if __name__ == "__main__":
    main()
