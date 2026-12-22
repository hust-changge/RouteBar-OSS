"""Manage one macOS physical service with networksetup. No VPN, DNS or routing writes."""
import ipaddress
from pathlib import Path
import plistlib
import re
import subprocess
import time

PREFS = Path("/Library/Preferences/SystemConfiguration/preferences.plist")
PROTOCOLS = {"HTTP": "webproxy", "HTTPS": "securewebproxy", "SOCKS": "socksfirewallproxy"}
LOCAL = "127.0.0.1"
ENV = {"LC_ALL": "C", "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
EXTERNAL = "已有其他系统代理或自动配置，请先在原软件中关闭。"
CHANGED = "网络或代理设置已变化，未覆盖其他软件的设置。"
UNAVAILABLE = "未找到可用的活动物理网卡。不会修改 VPN 或虚拟网卡。"


class _Issue(ValueError):
    """Static system proxy messages suitable for display."""


def require(ok, message):
    if not ok:
        raise _Issue(message)


def _scutil(*args, data=""):
    r = subprocess.run(["/usr/sbin/scutil", *args], input=data, text=True, env=ENV,
                       capture_output=True, timeout=4, check=True)
    return r.stdout


def primary():
    # Never descend from a VPN/default tunnel into its underlying physical service.
    keys = []
    for version in ("IPv4", "IPv6"):
        s = _scutil(data=f"show State:/Network/Global/{version}\n")
        sid = re.search(r"^\s*PrimaryService : ([a-fA-F0-9-]+)$", s, re.M)
        dev = re.search(r"^\s*PrimaryInterface : (\S+)$", s, re.M)
        if dev:
            require(sid and re.fullmatch(r"en[0-9]+", dev[1]), UNAVAILABLE)
            keys.append((sid[1],dev[1]))
    require(len(set(keys)) == 1, UNAVAILABLE)
    return keys[0]


def service(identity):
    sid,device = identity
    data = plistlib.loads(PREFS.read_bytes())
    services = data["NetworkServices"]
    item = services.get(sid, {})
    label = item.get("UserDefinedName","")
    interface = item.get("Interface", {})
    active = data["Sets"][data["CurrentSet"].rsplit("/",1)[-1]]["Network"]["Service"]
    require(sid in active and re.fullmatch(r"en[0-9]+",device) and interface.get("DeviceName")==device
            and interface.get("Type") in ("Ethernet","IEEE80211") and label and not label.startswith("-")
            and all(k==sid or services.get(k,{}).get("UserDefinedName")!=label for k in active)
            and isinstance(item.get("Proxies"),dict), UNAVAILABLE)
    return label, item["Proxies"]


def part(cfg, key):
    return [cfg.get(key+"Proxy",""),int(cfg.get(key+"Port") or 0),bool(cfg.get(key+"Enable",0))]


def snapshot(cfg):
    # Retain only the fields we change. Never persist a PAC URL, password or username.
    return {**{k:part(cfg,k) for k in PROTOCOLS}, "exceptions":cfg.get("ExceptionsList",[])}


def _authenticated(cfg,key):
    return bool(cfg.get(key+"User") or cfg.get(key+"Password"))


def external(cfg):
    return (any(cfg.get(key+"Enable") for key in ("ProxyAutoConfig","ProxyAutoDiscovery"))
            or any(_authenticated(cfg,k) for k in PROTOCOLS)
            or "__INACTIVE__" in cfg)


def effective():
    raw = _scutil("--proxy")
    require("<dictionary>" in raw, "无法读取生效中的系统代理。")
    values = dict(re.findall(r"^  ([A-Za-z]+) : ([^\n]*)$",raw,re.M))
    for key in list(values):
        if key.endswith(("Enable","Port")):
            values[key] = int(values[key]) if values[key].isdigit() else -1
    return values


def idle(cfg):
    return not external(cfg) and not any(part(cfg,k)[2] for k in PROTOCOLS)


def ours(cfg,port):
    return not external(cfg) and all(part(cfg,k)==[LOCAL,port,True] for k in PROTOCOLS)


def inspect_free():
    identity = primary()
    _,cfg = service(identity)
    require(idle(cfg) and idle(effective()), EXTERNAL)
    return identity,snapshot(cfg)


def bypasses(rules, original):
    # Expand each office suffix both for the apex and its subdomains.
    result = list(original) + ["localhost","*.localhost","*.local","<local>",LOCAL,"::1",
                               "127.0.0.0/8","10.0.0.0/8","172.16.0.0/12","192.168.0.0/16",
                               "169.254.0.0/16","100.64.0.0/10","fc00::/7","fe80::/10"]
    for rule in rules:
        parts = rule.split(",")
        if len(parts) < 3 or parts[2]!="DIRECT":
            continue
        key,value = parts[:2]
        if key in ("DOMAIN-SUFFIX","DOMAIN"):
            require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*",value), "办公域名例外格式不正确。")
            result.append(value)
            if key=="DOMAIN-SUFFIX":
                result.append("*."+value)
        elif key in ("IP-CIDR","IP-CIDR6"):
            result.append(str(ipaddress.ip_network(value,strict=False)))
    require(all(isinstance(s,str) and s and not s.startswith("-") and "\0" not in s
                and "\n" not in s and s not in ("*","Empty","*.*","0.0.0.0/0","::/0") for s in result),
            "系统代理例外过宽或格式不受支持，已取消开启。")
    return list(dict.fromkeys(result))


def _change(label, option, *args):
    try:
        p = subprocess.run(["/usr/sbin/networksetup","-set"+option,label,*map(str,args)],
                           env=ENV, capture_output=True, timeout=15)
        require(p.returncode==0 and b"** Error" not in p.stdout, "系统未允许更新代理，请检查网络设置权限。")
    except (OSError, subprocess.SubprocessError):
        raise _Issue("系统代理设置操作未完成。") from None


def matches(record,port):
    identity = tuple(record["service"])
    if primary()!=identity:
        return False
    _,cfg=service(identity)
    return (ours(cfg,port) and cfg.get("ExceptionsList",[])==record["bypass"]
            and ours(effective(),port))


def wait_for(check):
    end=time.monotonic()+4
    while not check():
        if time.monotonic()>=end:
            raise _Issue("系统未应用预期的代理设置，请检查其他代理和网络服务。")
        time.sleep(0.1)


def apply(record,port):
    identity=tuple(record["service"])
    previous=record["before"]
    require(inspect_free()==(identity,previous),CHANGED)
    expected=previous.copy()
    for key in ["exceptions",*PROTOCOLS]:
        label,cfg=service(identity)
        require(primary()==identity and not external(cfg) and snapshot(cfg)==expected,CHANGED)
        if key=="exceptions":
            _change(label,"proxybypassdomains",*record["bypass"])
            expected[key]=record["bypass"]
        else:
            _change(label,PROTOCOLS[key],LOCAL,port,"off")
            expected[key]=[LOCAL,port,True]
        require(snapshot(service(identity)[1])==expected,CHANGED)
    wait_for(lambda: matches(record,port))


def restore(record,port,persist=None):
    """Undo only settings still identifiable as ours, including partial transactions."""
    identity=tuple(record["service"])
    before=record["before"]
    conflict=False
    def pending(key=None):
        if key is None:
            record.pop("pending",None)
        else:
            record["pending"]=key
        if persist:
            persist(record)

    # networksetup may enable the dormant endpoint while restoring its values.
    # Only finish our interrupted action if the same service and endpoint match.
    interrupted=record.get("pending")
    if interrupted in PROTOCOLS:
        label,cfg=service(identity)
        host,number,was_enabled=before[interrupted]
        if (not was_enabled and part(cfg,interrupted)==[host,number,True]
                and not _authenticated(cfg,interrupted)):
            _change(label,PROTOCOLS[interrupted]+"state","off")
            require(part(service(identity)[1],interrupted)==before[interrupted],CHANGED)
        pending()
    # Deactivate our endpoints before attempting to restore any dormant values.
    for key,option in reversed(list(PROTOCOLS.items())):
        label,cfg=service(identity)
        if part(cfg,key)==[LOCAL,port,True] and not _authenticated(cfg,key):
            _change(label,option+"state","off")
    for key,option in reversed(list(PROTOCOLS.items())):
        label,cfg=service(identity)
        current=part(cfg,key)
        if current==before[key]:
            continue
        if current[:2]!=[LOCAL,port] or _authenticated(cfg,key):
            conflict=True
            continue
        host,number,enabled=before[key]
        require(not enabled,CHANGED)
        if current[2]:
            _change(label,option+"state","off")
        label,cfg=service(identity)
        require(part(cfg,key)==[LOCAL,port,False],CHANGED)
        pending(key)
        try:
            _change(label,option,host,number,"off")
        finally:
            label,cfg=service(identity)
            if part(cfg,key)==[host,number,True] and not _authenticated(cfg,key):
                _change(label,option+"state","off")
        require(part(service(identity)[1],key)==before[key], "代理已停用，尚未完整恢复原端口。")
        pending()
    label,cfg=service(identity)
    bypass=cfg.get("ExceptionsList",[])
    if bypass==record["bypass"] and bypass!=before["exceptions"]:
        _change(label,"proxybypassdomains",*(before["exceptions"] or ["Empty"]))
        require(service(identity)[1].get("ExceptionsList",[])==before["exceptions"],CHANGED)
    elif bypass!=before["exceptions"]:
        conflict=True
    cfg=service(identity)[1]
    require(not any(part(cfg,k)==[LOCAL,port,True] for k in PROTOCOLS),CHANGED)
    def released():
        live=effective()
        return not any(part(live,k)==[LOCAL,port,True] for k in PROTOCOLS)
    wait_for(released)
    return conflict or not idle(cfg)
