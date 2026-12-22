#!/usr/bin/python3
"""RouteBar local MCP service. Run via Python -IBu; no network listener."""
import concurrent.futures
import hashlib
import os
from pathlib import Path
import re
import sys
import unicodedata

sys.path.insert(0,str(Path(__file__).resolve().parent))
import control as c
import globalproxy
import mcp_settings
import mcp_stdio
from mcp_stdio import ToolError

settings = mcp_settings.settings
HOME = c.HOME
WRITES = frozenset(("routebar_set_global","routebar_set_app_route","routebar_refresh_subscription"))
ID = {"type":"string","minLength":1,"maxLength":48}
APP = dict(ID,description="Copy app_id from routebar_list_apps.")
ROUTE = dict(ID,description="Copy route_id from routebar_list_routes. Only legacy installations offer home.")
SUB = dict(ID,description="Copy subscription_id from routebar_list_subscriptions.")


def _tool(name,description,fields=None,required=(),external=False):
    write=name in WRITES
    return dict(name=name,description=description,
                inputSchema=dict(type="object",properties=fields or {},required=list(required),
                                 additionalProperties=False),
                annotations=dict(readOnlyHint=not write,destructiveHint=write,
                                 idempotentHint=not write,openWorldHint=external))


TOOLS = [
    _tool("routebar_status","Read local RouteBar health, global switch and guard status. No external requests."),
    _tool("routebar_list_apps","List managed apps with assigned route, process state and observed local TCP counts. Counts do not prove an exit IP."),
    _tool("routebar_list_routes","List saved route IDs, names, masked IPs, guard status and last check time (Unix seconds)."),
    _tool("routebar_list_subscriptions","List subscriptions, node counts and update times. Never returns subscription URLs or node secrets."),
    _tool("routebar_check_office","Read CorpLink process and local bypass status. Does not visit the intranet or assert VPN connectivity."),
    _tool("routebar_verify_exit","Check the fixed IP by HTTPS probe through an existing protected entry. Supply only one of app_id, route_id or global_proxy=true. Default is the legacy home if present, otherwise the selected route. A probe does not prove the app sent any traffic.",
          {"app_id":APP,"route_id":ROUTE,"global_proxy":{"type":"boolean"}},external=True),
    _tool("routebar_set_global","Only when explicitly requested: turn the macOS system proxy on or off. Affects other applications. Optional route_id from routebar_list_routes when enabling. Never changes VPN or DNS.",
          {"enabled":{"type":"boolean"},"route_id":ROUTE},("enabled",),True),
    _tool("routebar_set_app_route","Only when explicitly requested: switch a managed, fully closed app to an existing verified route. Updates shared rules and may briefly pause managed apps. Never removes protection.",
          {"app_id":APP,"route_id":ROUTE},("app_id","route_id"),True),
    _tool("routebar_refresh_subscription","Only when explicitly requested: update a saved subscription from its existing provider. Does not automatically change routes.",
          {"subscription_id":SUB},("subscription_id",),True),
]
SCHEMAS = {t["name"]:t["inputSchema"] for t in TOOLS}


def tools():
    enabled,mode=settings()
    if not enabled:
        return []
    return [t for t in TOOLS if mode=="control" or t["name"] not in WRITES]


def _require(ok,reason="参数无效，请使用 RouteBar 列表返回的标识。"):
    if not ok:
        raise ToolError(reason)


def _permitted(name):
    enabled,mode=settings()
    _require(enabled,"MCP 已在 RouteBar 中关闭。")
    _require(name not in WRITES or mode=="control","当前为只读模式。如需修改，请在 RouteBar 的 MCP 管理页手动授权。")


def _validate(name,args):
    _require(isinstance(name,str) and name in SCHEMAS and isinstance(args,dict))
    schema=SCHEMAS[name]
    _require(set(schema["required"]) <= set(args) <= set(schema["properties"]))
    for key,value in args.items():
        if schema["properties"][key]["type"]=="boolean":
            _require(type(value) is bool)
        else:
            _require(isinstance(value,str) and re.fullmatch(r"[a-z0-9_]{1,48}",value))
    if name=="routebar_verify_exit":
        _require(sum(k in args for k in ("app_id","route_id")) + int(args.get("global_proxy",False)) <= 1)
    if name=="routebar_set_global":
        _require(args["enabled"] or "route_id" not in args)


def _id(category,value):
    return category+"_"+hashlib.sha256(value.encode()).hexdigest()[:16]


def _label(value,default):
    # Check display names too, including full-width punctuation in imported labels.
    if not isinstance(value,str) or not value.isprintable() or len(value)>60:
        return default
    normalized = unicodedata.normalize("NFKC", value)
    if re.search(r"[/\\:@#=%?<>]|(?:\d+\.){3}\d+|\d{9,}|[\w-]{20,}|[a-z0-9-]+\.[a-z]{2,}|"
                 r"token|password|passwd|secret|uuid|api[-_ ]?key|密码|密钥|凭据|令牌|账号|邮箱|手机",
                 normalized,re.I):
        return default
    return value.strip() or default


def _route_id(row):
    if row["port"]==HOME:
        return "home"
    return _id("route",str(row["port"])+"\0"+row["name"]+"\0"+row["ip"])


def _route_ref(d,port):
    return next((_route_id(r) for r in d["routes"] if r["port"]==c.norm(port)),None)


def _find(items,key,ref):
    found=[r for r in items if key(r)==ref]
    _require(len(found)==1,"找不到唯一匹配的项目，请刷新列表。")
    return found[0]


def _app_id(row):
    return _id("app",row["id"])


def _sub_id(row):
    return _id("sub",row["id"])


def _masked(row):
    ip=row.get("ip","")
    return ip if re.fullmatch(r"\d{1,3}\.•••\.•••\.\d{1,3}|\d{1,3}\.\d{1,3}\.\*\.\*|[a-f0-9]{4}:[a-f0-9]{4}:…",ip) else None


def _global(d):
    state=d["globalProxy"]
    return dict(enabled=bool(state["enabled"]),available=bool(state["available"]),
                needs_restore=bool(state["owned"] and not state["enabled"]),
                selected_route_id=_route_ref(d,state["port"]),system_proxy=bool(d["systemProxy"]))


def _verify(d,args):
    app=None
    global_entry=args.get("global_proxy",False)
    if global_entry:
        _require(d["globalProxy"]["enabled"],"RouteBar 的全局代理未生效，未发送探针。")
        port=d["globalProxy"]["port"]
    elif "app_id" in args:
        app=_find(d["apps"],_app_id,args["app_id"])
        _require(d["bridge"] and d["extensionReady"] and not d["issue"] and not app["warning"],
                 "应用分流未就绪，未发送探针。")
        port=app["entry"]
    else:
        default=_route_ref(d,HOME) or _route_ref(d,d["globalProxy"]["port"])
        selected=args.get("route_id",default)
        _require(selected,"请先在 RouteBar 添加并核验一条出口线路。")
        port=_find(d["routes"],_route_id,selected)["port"]
    route=c.route(d,port)
    _require(route["online"] and not d["tun"],"线路未通过守护检查，未发送探针。")
    _require(port!=c.FRONT or d["front"],"应用入口未就绪。")
    expected=globalproxy._expected(route["port"])
    if global_entry:
        # A probe addresses only the configured RouteBar gateway, never the default network.
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as workers:
            success=all(list(workers.map(lambda s:globalproxy._probe(s,expected),("http","socks5h"))))
    elif route["port"]==HOME:
        success=c.probe_home(port,expected)
    else:
        success=globalproxy._probe("http",expected,port=port)
    return dict(route_id=_route_id(route),matches_expected_ip=success,expected_masked=_masked(route),
                probe="global" if global_entry else "app_entry" if app else "route",
                app_id=args.get("app_id"),app_traffic_proven=False,
                result="match" if success else "mismatch_or_unreachable")


def _read(name,d,args):
    if name=="routebar_status":
        home=next((r for r in d["routes"] if r["port"]==HOME),None)
        return dict(version=mcp_stdio.INFO["version"],mode=settings()[1],engine_ready=bool(d["engineReady"]),
                    bridge_ready=bool(d["bridge"] and d["extensionReady"] and not d["issue"]),
                    fresh=bool(d.get("fresh")),app_entry=bool(d["front"]),
                    home_configured=home is not None,home_verified=bool(home and home["online"]),
                    apps=len(d["apps"]),routes=len(d["routes"]),subscriptions=len(d["feeds"]),
                    global_proxy=_global(d),corplink_running=bool(d["corp"]),tun=d["tun"])
    if name=="routebar_list_apps":
        return dict(apps=[dict(app_id=_app_id(a),name=_label(a["name"],"应用"),
                               route_id=_route_ref(d,a["port"]),running=bool(a["running"]),
                               local_tcp_count=int(a["active"]),conflict=bool(a["warning"])) for a in d["apps"]])
    if name=="routebar_list_routes":
        return dict(routes=[dict(route_id=_route_id(r),name=_label(r["name"],"线路"),ip_masked=_masked(r),
                                 online=bool(r["online"]),checked_at=int(r["checked"]),
                                 standalone_node=bool(r.get("nodeExit"))) for r in d["routes"]])
    if name=="routebar_list_subscriptions":
        return dict(subscriptions=[dict(subscription_id=_sub_id(f),name=_label(f["name"],"订阅"),
                                        nodes=len(f["nodes"]),updated=int(f["updated"]),
                                        refreshable=bool(f["refreshable"])) for f in d["feeds"]])
    if name=="routebar_check_office":
        rules=[] if d.get("fresh") else c.read("app-routing/route.json")["rules"]
        return dict(corplink_running=bool(d["corp"]),vpn_connected=None,intranet_tested=False,
                    configured_direct_rules=sum(r.split(",")[2:3]==["DIRECT"] for r in rules),
                    app_entry_ready=bool(d["front"]),global_proxy=_global(d),routebar_tun=d["tun"])
    if name=="routebar_verify_exit":
        return _verify(d,args)
    raise ToolError("未知工具。")


def _write(name,d,args):
    if name=="routebar_set_global":
        state=d["globalProxy"]
        enable=args["enabled"]
        if not enable:
            if not state["owned"]:
                return dict(changed=False,global_proxy=_global(d))
            port=state["port"]
        else:
            selected=args.get("route_id",_route_ref(d,state["port"]))
            _require(selected,"请先在 RouteBar 添加并核验一条出口线路。")
            port=_find(d["routes"],_route_id,selected)["port"]
            if state["enabled"] and port==state["port"]:
                return dict(changed=False,global_proxy=_global(d))
        req=dict(action="global",enabled=enable,port=port,previouslyOwned=state["owned"])
    elif name=="routebar_set_app_route":
        app=_find(d["apps"],_app_id,args["app_id"])
        route=_find(d["routes"],_route_id,args["route_id"])
        if c.norm(app["port"])==route["port"]:
            return dict(changed=False,route_id=_route_id(route))
        _require(not app["running"],"请保存工作并完全退出目标应用及助手后再切换。")
        _require(not d["globalProxy"]["owned"],"请先关闭 RouteBar 全局代理，再切换应用线路。")
        _require(route["online"],"线路未通过固定 IP 核验。")
        req=dict(action="bind",path=app["path"],port=route["port"],previous=app["port"])
    elif name=="routebar_refresh_subscription":
        feed=_find(d["feeds"],_sub_id,args["subscription_id"])
        _require(feed["refreshable"],"本地文件导入的订阅没有刷新链接。")
        req=dict(action="refresh",id=feed["id"])
    else:
        raise ToolError("该操作未开放。")
    _permitted(name)
    c.request(req)
    return dict(changed=True,**args)


def call(name,arguments):
    _validate(name,arguments)
    _permitted(name)
    try:
        if name in WRITES:
            with c.operation():
                _permitted(name)
                return _write(name,c.status(),arguments)
        data=c.status()
        _permitted(name)
        return _read(name,data,arguments)
    except ToolError:
        raise
    except Exception:
        raise ToolError("无法完成请求，请在 RouteBar 核对权限、网络和线路状态。") from None


if __name__=="__main__":
    os.umask(0o077)
    mcp_stdio.serve(sys.modules[__name__])
