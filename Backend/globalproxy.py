"""Global HTTP/HTTPS/SOCKS controls. The caller holds the RouteBar operation lock."""
import concurrent.futures
import ipaddress
import json
import os
from pathlib import Path
import subprocess

import gateway
import lanes
import macproxy as mac

HOME = 17897
STORE = lanes.ROOT.parent
STATE = STORE / "system-proxy.json"
CHOICE = STORE / "global-choice.json"
PORT = gateway.PORT
RECOVERY = "全局代理未完整恢复，请在「全局代理」中重试恢复。"
REVIEW = "网络、入口或规则已变化，请先恢复原系统设置。"


def active_record():
    if not STATE.exists():
        return None
    cfg = json.loads(STATE.read_bytes())
    mac.require(isinstance(cfg,dict) and cfg["version"]==1, RECOVERY)
    return cfg


def preference(routes):
    try:
        port = json.loads(CHOICE.read_bytes())["port"]
        if type(port) is int and any(r["port"]==port for r in routes):
            return port
    except (ValueError,TypeError,OSError,KeyError):
        pass
    if any(r["port"] == HOME for r in routes):
        return HOME
    return next((r["port"] for r in routes if r.get("online")), 0)


def _bindings(apps):
    return sorted((a["path"],a["entry"]) for a in apps)


def _bypass(previous):
    rules = [] if lanes.fresh_install(STORE) else json.loads((lanes.HOME/"app-routing/route.json").read_bytes())["rules"]
    return mac.bypasses(rules, previous["exceptions"])


def status(routes,apps):
    view = dict(enabled=False,owned=STATE.exists(),port=preference(routes),available=False,note="")
    try:
        record = active_record()
        if record is None:
            if not any(r["port"] == HOME or r.get("online") for r in routes):
                view["note"] = "请先添加并核验一条出口线路。"
                return view
            mac.inspect_free()
            view["available"]=True
            return view
        view["port"]=record["port"]
        rules = _bypass(record["before"])
        good = (rules==record["bypass"] and mac.matches(record,PORT)
                and gateway.matches(record["port"],rules,_bindings(apps)))
        view.update(enabled=good,available=good,note="" if good else REVIEW)
    except (ValueError,OSError,KeyError,TypeError,IndexError,subprocess.SubprocessError) as exc:
        note = str(exc) if str(exc) in (mac.EXTERNAL,mac.UNAVAILABLE) else "无法确认当前系统代理。"
        view["note"]=REVIEW if view["owned"] else note
    return view


def _expected(port):
    if port == HOME:
        cfg=json.loads((lanes.HOME/"exit/config.yaml").read_bytes())
        addr,=[n["server"] for n in cfg["proxies"] if n.get("type")=="socks5"]
    else:
        addr=json.loads((lanes._folder(port)/"lane.json").read_bytes())["ip"]
    return str(ipaddress.ip_address(addr))


def _probe(scheme,expected,port=PORT):
    for url in ("https://www.cloudflare.com/cdn-cgi/trace","https://api.ipify.org"):
        try:
            result = subprocess.run(["/usr/bin/curl","-qfsS","--proto","=https","--connect-timeout","4",
                     "--max-time","9","--proxy",f"{scheme}://127.0.0.1:{port}","--noproxy","",url],
                     env=mac.ENV, capture_output=True, timeout=11, check=True)
            body=result.stdout.decode("ascii").strip()
            if "cloudflare.com" in url:
                body,=[s[3:] for s in body.splitlines() if s.startswith("ip=")]
            return str(ipaddress.ip_address(body))==expected
        except (ValueError,OSError,subprocess.SubprocessError):
            continue
    return False


def _prepare(port,bypass,apps):
    rules=_bindings(apps)
    gateway.ensure(port,bypass,rules)
    address=_expected(port)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda scheme:_probe(scheme,address),("http","socks5h")))
    mac.require(all(results) and gateway.matches(port,bypass,rules),
                "全局入口的 HTTP 或 SOCKS5 出口未通过固定 IP 核验。")


def disable():
    record=active_record()
    if not record:
        return "全局系统代理已关闭。"
    # DNS, proxy and rule health are irrelevant to turning off the global switch.
    conflict=mac.restore(record,PORT,persist=lambda r:lanes._write(STATE,r))
    gateway.stop()
    STATE.unlink()
    return ("已移除 RouteBar 的代理设置，保留了外部变更。" if conflict
            else "已恢复原系统代理设置。应用分流继续运行。")


def _activate(data,port):
    identity,before=mac.inspect_free()
    record=dict(version=1,service=list(identity),before=before,bypass=_bypass(before),port=port)
    lanes._write(STATE,record)
    try:
        _prepare(port,record["bypass"],data["apps"])
        mac.apply(record,PORT)
        lanes._write(CHOICE,dict(port=port))
    except BaseException:
        try:
            disable()
        except Exception:
            raise mac._Issue(RECOVERY) from None
        raise
    return "全局代理已开启，HTTP 和 SOCKS5 均已核对固定 IP。"


def _switch(record,data,port):
    original=record["port"]
    bypass=record["bypass"]
    apps=data["apps"]
    mac.require(mac.matches(record,PORT) and gateway.matches(original,bypass,_bindings(apps)),REVIEW)
    try:
        _prepare(port,bypass,apps)
        mac.require(mac.matches(record,PORT),REVIEW)
        lanes._write(CHOICE,dict(port=port))
        lanes._write(STATE,dict(record,port=port))
    except BaseException:
        try:
            gateway.ensure(original,bypass,_bindings(apps))
            lanes._write(CHOICE,dict(port=original))
        except Exception:
            raise mac._Issue(REVIEW) from None
        raise
    return "已切换全局出口。已有应用分流规则保持不变。"


def request(req,data,validate):
    """The off-state popup can pick a default without touching the network."""
    enabled,port=req.get("enabled"),req.get("port")
    mac.require(type(enabled) is bool and type(port) is int, "代理参数无效。")
    saved=active_record()
    if "previouslyOwned" in req:
        mac.require(req["previouslyOwned"] is bool(saved), "全局状态已变化，请刷新后重试。")
    if not enabled and saved:
        return disable()
    selected=next((r for r in data["routes"] if r["port"]==port),None)
    mac.require(selected and selected["online"], "请选择已通过核验的出口线路。")
    if not enabled:
        lanes._write(CHOICE,dict(port=port))
        return "已保存全局出口选择。系统代理保持关闭。"
    mac.require(data["bridge"] and data["extensionReady"] and data["engineReady"]
                and not data["issue"] and not data["tun"], "请先确认独立内核和应用分流保护已就绪。")
    mac.require(data["globalProxy"]["available"],data["globalProxy"]["note"] or REVIEW)
    validate(data,port)
    return _switch(saved,data,port) if saved else _activate(data,port)
