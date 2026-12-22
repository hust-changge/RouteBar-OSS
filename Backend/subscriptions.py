"""Private proxy subscriptions. Treat all provider content as untrusted data."""
import base64
from contextlib import contextmanager
import fcntl
import functools
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import time
import unicodedata
from urllib.parse import parse_qs, unquote, urlsplit
import uuid

import vault
import relay

ROOT = Path.home() / "Library/Application Support/RouteBar/Subscriptions"
MAX_BYTES = 4 * 1024 * 1024
MAX_NODES = 4096
KINDS = {"vmess", "vless", "anytls", "hysteria2", "trojan", "ss", "http", "socks5"}
ID = r"[a-f0-9]{32}"
ENV = {"LC_ALL": "en_US.UTF-8", "PATH": "/usr/bin:/bin"}

# Preflight the event stream before Psych builds an object tree. No anchors,
# aliases, arbitrary classes or multiple documents. Output just the node list.
YAML_READER = r"""
class Limits < Psych::Handler
  def initialize
    @depth = @docs = @events = 0
  end
  def start_document(*)
    raise if (@docs += 1) > 1
  end
  def start_mapping(anchor, *)
    raise if anchor || (@depth += 1) > 40 || (@events += 1) > 200000
  end
  alias start_sequence start_mapping
  def end_mapping
    @depth -= 1
  end
  alias end_sequence end_mapping
  def scalar(value, anchor, *)
    raise if anchor || value.bytesize > 65536 || (@events += 1) > 200000
  end
  def alias(*)
    raise
  end
end
s = STDIN.read.force_encoding("UTF-8")
Psych::Parser.new(Limits.new).parse(s)
v = YAML.safe_load(s, permitted_classes: [], permitted_symbols: [], aliases: false)
raise unless v.is_a?(Hash) && v['proxies'].is_a?(Array) && v['proxies'].length <= 4096
STDOUT.write(JSON.generate(v['proxies']))
"""


class _Error(ValueError):
    pass


def _safe(fn):
    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (_Error, vault.VaultError):
            raise
        except (ValueError, OSError, AttributeError, TypeError, IndexError, KeyError,
                OverflowError, RecursionError, subprocess.SubprocessError):
            raise _Error("无法处理订阅，请检查文件、节点格式和本机访问权限。") from None
    return wrapped


def _string(value, maximum=4096):
    if not isinstance(value, str) or not value or len(value) > maximum or not value.isprintable():
        raise _Error("订阅中的节点字段无效。")
    return value


def _display(value, fallback):
    if not isinstance(value, str):
        return fallback
    value = " ".join("".join(c for c in value if unicodedata.category(c)[0] != "C").split())
    # Names can contain marketing links, access tokens or even whole proxy URIs.
    if not value or len(value) > 80 or re.search(
            r"[@/\\?#=]|://|password|passwd|token|secret|\bauth\b|uuid|api[-_ ]?key|"
            r"密码|密钥|凭据|令牌|账号|邮箱|手机|\d{9,}|"
            r"(?:[\w-]+\.)+[a-z]{2,}|(?:\d{1,3}\.){3}\d{1,3}|"
            r"[0-9a-f]*:[0-9a-f]*:|[a-z0-9_-]{24,}|\S+:\S+",
            unicodedata.normalize("NFKC", value), re.I):
        return fallback
    return value


def _node_label(proxy, fallback):
    # Apply on read too so existing subscriptions benefit without a rewrite.
    label = _display(proxy.get("name"), fallback)
    normalized = unicodedata.normalize("NFKC", label).casefold()
    for field in ("server", "password", "username", "uuid", "obfs-password"):
        value = proxy.get(field)
        if value and unicodedata.normalize("NFKC", value).casefold() in normalized:
            return fallback
    return label


def _host(value):
    s = _string(value, 253).strip()
    if "%" in s:
        raise _Error("订阅节点不能指定网络接口。")
    try:
        return str(ipaddress.ip_address(s))
    except ValueError:
        s = s.encode("idna").decode("ascii").lower()
        if not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", k) for k in s.split(".")):
            raise _Error("订阅中存在无效的主机名。")
        return s


def _integer(value, minimum=1, maximum=65535):
    if isinstance(value, str) and re.fullmatch("[0-9]{1,9}", value):
        value = int(value)
    if type(value) is not int or not minimum <= value <= maximum:
        raise _Error("节点端口或数值无效。")
    return value


def _url(url):
    value = _string(url, 8192)
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.fragment or parsed.port == 0 or re.search(r'[\s"\\{}\[\]]', value)):
        raise _Error("订阅必须使用不含用户名和密码的 HTTPS 链接。")
    _host(parsed.hostname)
    return value


def _fetch(url):
    # Pass the URL on stdin. Ignore curlrc and inherited proxy settings,
    # discard diagnostics and never follow a redirect to another origin.
    data = ('url = "' + _url(url) + '"\n').encode()
    try:
        request = subprocess.run([
            "/usr/bin/curl", "-q", "--silent", "--fail", "--globoff", "--proto", "=https",
            "--max-filesize", str(MAX_BYTES), "--max-time", "15", "--connect-timeout", "6",
            "--user-agent", "mihomo/1.19.35", "--write-out", "%{response_code}", "--config", "-"
        ], input=data, env=ENV, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=17, check=True)
    except (OSError, subprocess.SubprocessError):
        raise _Error("下载订阅失败，请检查 HTTPS 链接、网络和 4 MiB 大小限制。") from None
    if request.stdout[-3:] != b"200":
        raise _Error("订阅未直接返回成功响应，请使用最终 HTTPS 链接。")
    if len(request.stdout) - 3 > MAX_BYTES:
        raise _Error("订阅内容超过 4 MiB。")
    return request.stdout[:-3]


def _b64(value):
    raw = "".join(value.split()).encode("ascii")
    return base64.b64decode(raw + b"=" * (-len(raw) % 4), altchars=b"-_", validate=True).decode("utf-8")


def _uri(line):
    scheme, _, rest = line.partition("://")
    kind = "hysteria2" if scheme == "hy2" else scheme
    if kind not in KINDS or kind in ("http", "socks5"):
        return None
    if kind == "vmess":
        data = json.loads(_b64(rest.split("#", 1)[0]))
        node = {"type": kind, "server": data["add"], "port": data["port"], "name": data.get("ps"),
                "uuid": data["id"], "alterId": data.get("aid") or 0, "cipher": data.get("scy") or "auto",
                "network": data.get("net") or "tcp", "tls": data.get("tls") == "tls",
                "servername": data.get("sni") or data.get("host"), "ws-path": data.get("path") or "/",
                "ws-headers": {"Host": data.get("host")}}
        return node
    if kind == "ss" and "@" not in rest.split("#", 1)[0]:
        encoded, _, fragment = rest.partition("#")
        line = "ss://" + _b64(encoded) + "#" + fragment
    u = urlsplit(line)
    opts = {key: values[0] for key, values in parse_qs(u.query, max_num_fields=48).items()}
    if opts.get("plugin") or opts.get("security") == "reality":
        return None
    secret = unquote(u.netloc.rpartition("@")[0])
    node = dict(type=kind, server=u.hostname, port=u.port, name=unquote(u.fragment),
                sni=opts.get("sni"), password=secret,
                alpn=opts["alpn"].split(",") if opts.get("alpn") else None)
    node["skip-cert-verify"] = opts.get("insecure", opts.get("allowInsecure")) in ("1", "true")
    if kind == "ss":
        if ":" not in secret:
            secret = _b64(secret)
        node["cipher"], node["password"] = secret.split(":", 1)
    if kind == "vless":
        node.update(uuid=secret, tls=opts.get("security") == "tls", servername=opts.get("sni"))
    if kind in ("trojan", "vless"):
        node.update(network=opts.get("type", "tcp"))
        node["ws-opts"] = {"path": opts.get("path", "/"), "headers": {"Host": opts.get("host")}}
    if kind == "hysteria2":
        node.update({k: opts[k] for k in ("obfs", "obfs-password") if opts.get(k)})
    return node


def _extract(data):
    if isinstance(data, str):
        if len(data) > MAX_BYTES:
            raise _Error("订阅内容超过 4 MiB。")
        data = data.encode("utf-8")
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_BYTES:
        raise _Error("订阅不能为空或超过 4 MiB。")
    content = data.decode("utf-8-sig").strip()
    if not content:
        raise _Error("订阅内容为空。")
    if re.fullmatch(r"[a-zA-Z0-9_+/=\s-]+", content):
        content = _b64(content).strip()
    if re.match(r"^[a-zA-Z0-9+-]+://", content):
        lines = content.splitlines()
        if len(lines) > MAX_NODES:
            raise _Error("单份订阅最多支持 4096 个节点。")
        return [node for line in lines if (node := _uri(line.strip()))]
    try:
        parsed = subprocess.run(["/usr/bin/ruby", "--disable-gems", "-ryaml", "-rjson", "-e", YAML_READER],
                                input=content.encode(), env=ENV, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=6, check=True)
    except (OSError, subprocess.SubprocessError):
        raise _Error("无法读取订阅。请使用包含顶层 proxies 的 YAML 或 JSON，勿使用锚点或别名。") from None
    return json.loads(parsed.stdout)


def _transport(src, out):
    network = src.get("network") or "tcp"
    if network not in ("ws", "tcp"):
        raise _Error("暂不支持该节点传输方式。")
    out["network"] = network
    if network != "ws":
        return
    ws = src.get("ws-opts", {})
    path = _string(ws.get("path") or src.get("ws-path") or "/")
    if not path.startswith("/") or path.startswith("//") or "\\" in path or " " in path:
        raise _Error("WebSocket 请求路径无效。")
    options = {"path": path}
    headers = ws.get("headers", src.get("ws-headers", {}))
    host = headers.get("Host") or headers.get("host")
    if host:
        options["headers"] = {"Host": _host(host)}
    out["ws-opts"] = options


def _proxy(src, kind, label):
    # Positive projection only. In particular never copy dialer-proxy, paths,
    # plugin options, arbitrary headers, DNS / interface / routing settings.
    out = dict(type=kind, name=label, server=_host(src["server"]), port=_integer(src["port"]))
    if kind in ("vmess", "vless"):
        out["uuid"] = str(uuid.UUID(_string(src["uuid"], 40)))
        if kind == "vmess":
            out.update(alterId=_integer(src.get("alterId", 0), 0),
                       cipher=_string(src.get("cipher", "auto"), 64))
    elif kind in ("socks5", "http"):
        for k in ("username", "password"):
            if src.get(k):
                out[k] = _string(src[k])
    else:
        out["password"] = _string(src["password"])
    if kind == "ss":
        out["cipher"] = _string(src["cipher"], 64)
    if kind == "hysteria2":
        for key in ("up", "down"):
            if key in src:
                out[key] = _integer(src[key], 0, 100000000)
        if src.get("obfs") == "salamander":
            out.update(obfs="salamander", **{"obfs-password": _string(src["obfs-password"])})
    if kind in ("vmess", "vless", "trojan"):
        _transport(src, out)
    if kind != "ss":
        for k in ("tls", "skip-cert-verify"):
            if k in src:
                if type(src[k]) is not bool:
                    raise _Error("节点的 TLS 设置无效。")
                out[k] = src[k]
        for k in ("sni", "servername"):
            if src.get(k):
                out[k] = _host(src[k])
        if src.get("client-fingerprint"):
            fp = _string(src["client-fingerprint"], 48)
            if not re.fullmatch(r"[A-Za-z0-9_-]+", fp):
                raise _Error("节点的客户端指纹无效。")
            out["client-fingerprint"] = fp
        if src.get("fingerprint"):
            fp = _string(src["fingerprint"], 95)
            if not re.fullmatch(r"(?:[0-9A-Fa-f]{2}:?){31}[0-9A-Fa-f]{2}", fp):
                raise _Error("节点的证书指纹无效。")
            out["fingerprint"] = fp
        if src.get("alpn"):
            if not isinstance(src["alpn"], list) or len(src["alpn"]) > 16:
                raise _Error("节点的 ALPN 设置无效。")
            out["alpn"] = [_string(s, 64) for s in src["alpn"]]
    # RouteBar provides an HTTP/TCP entrance only. No UDP pass-through.
    out["udp"] = False
    return out


def _parse(data, sid):
    result = {}
    for src in _extract(data):
        if not isinstance(src, dict):
            continue
        kind = src.get("type")
        if kind not in KINDS or src.get("plugin") or src.get("reality-opts"):
            continue
        if src.get("network") not in (None, "ws", "tcp"):
            continue
        original = src.get("name") or ""
        if not isinstance(original, str):
            raise _Error("节点名称无效。")
        fallback = f"{kind.upper()} {len(result) + 1}"
        # Keep a region and number when providers append a full URI to it.
        prefix = re.split(r"\s+[^\s:]+://", original, maxsplit=1)[0]
        proxy = _proxy(src, kind, prefix)
        proxy["name"] = _node_label(proxy, fallback)
        # Stable across reordered feeds, credential rotation and display-name
        # redaction. Never include a raw label or endpoint in public IDs.
        identity = [sid, kind, original or (proxy["server"], proxy["port"])]
        key = sid + "." + hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:32]
        if key in result:
            raise _Error("订阅内存在同协议同名节点，请先区分节点名称。")
        result[key] = proxy
    if not result:
        raise _Error("订阅中未找到支持的代理节点。")
    return result


def _path(sid):
    if not isinstance(sid, str) or not re.fullmatch(ID, sid):
        raise _Error("无效的订阅标识。")
    path = ROOT / (sid + ".json")
    if ROOT.is_symlink() or path.is_symlink():
        raise _Error("订阅目录或文件不安全。")
    return path


@contextmanager
def _editing():
    if ROOT.is_symlink():
        raise _Error("订阅目录不安全。")
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    ROOT.chmod(0o700)
    fd = os.open(ROOT / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+b") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def _save(sid, name, url, nodes):
    record = dict(name=name, url=url, nodes=nodes, updated=int(time.time()))
    _store(sid, record)


def _store(sid, record):
    dest = _path(sid)
    purpose = "feed." + sid
    sealed = vault.seal(record, purpose)
    if not vault.is_sealed(sealed) or vault.open_sealed(sealed, purpose) != record:
        raise _Error("无法核对加密订阅，原文件未改变。")
    fd, temp = tempfile.mkstemp(dir=ROOT)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(json.dumps(sealed, ensure_ascii=False).encode())
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, dest)
    finally:
        Path(temp).unlink(missing_ok=True)


def _load(sid):
    try:
        record = json.loads(_path(sid).read_bytes())
        if vault.is_sealed(record):
            record = vault.open_sealed(record, "feed." + sid)
        if not isinstance(record, dict) or not isinstance(record.get("nodes"), dict):
            raise _Error("订阅格式异常，已保留原文件。")
        return record
    except FileNotFoundError:
        raise _Error("找不到订阅，请刷新后重试。") from None


def _records():
    for path in sorted(ROOT.glob("*.json")):
        if re.fullmatch(ID, path.stem):
            yield path.stem, json.loads(_path(path.stem).read_bytes())


def counts():
    states = [vault.is_sealed(record) for _, record in _records()]
    return sum(states), len(states) - sum(states)


@_safe
def secure():
    with _editing():
        for sid, raw in _records():
            if not vault.is_sealed(raw):
                _store(sid, _load(sid))


@_safe
def catalog() -> list:
    result = []
    for path in sorted(ROOT.glob("*.json")):
        sid = path.stem
        if not re.fullmatch(ID, sid):
            continue
        record = _load(sid)
        nodes = [dict(id=key, name=_node_label(p, "节点"), kind=p["type"], relayEligible=relay.eligible(p), insecure=bool(p.get("skip-cert-verify")))
                 for key, p in record["nodes"].items()]
        result.append(dict(id=sid, name=_display(record["name"], "订阅"), updated=record["updated"],
                           refreshable=bool(record["url"]), nodes=nodes))
    return sorted(result, key=lambda row: (row["name"], row["id"]))


@_safe
def add(name: str, url: str = "", text: str = "") -> str:
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 24:
        raise _Error("请输入 1 至 24 个字符的订阅名称。")
    label = _display(name.strip(), "订阅")
    if url:
        url = _url(url.strip())
    sid = secrets.token_hex(16)
    data = text if text or not url else _fetch(url)
    nodes = _parse(data, sid)
    with _editing():
        _save(sid, label, url, nodes)
    return sid


@_safe
def refresh(id: str):
    with _editing():
        record = _load(id)
        if not record["url"]:
            raise _Error("本地订阅没有刷新链接，请重新导入。")
        nodes = _parse(_fetch(record["url"]), id)
        _save(id, record["name"], record["url"], nodes)


@_safe
def remove(id: str):
    with _editing():
        _load(id)
        _path(id).unlink()


@_safe
def node(id: str) -> dict:
    if not isinstance(id, str) or not re.fullmatch(ID + r"\." + ID, id):
        raise _Error("无效的订阅节点标识。")
    src = _load(id.split(".")[0])["nodes"].get(id)
    if not src or src["type"] not in KINDS:
        raise _Error("该节点已不存在，请重新选择。")
    return _proxy(src, src["type"], _node_label(src, "节点"))
