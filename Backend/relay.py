"""Local Mihomo launch and relay selection shared by the two types of guard.

Only the dialer of a fixed last hop may switch. The caller must close its
normal gate before changing the selector and re-probe before opening it.
"""
import json
import subprocess

POOL = "RelayPool"
RESERVED = {"DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE", "GLOBAL", POOL}


def eligible(node):
    """Allow automatic use only for authenticated TLS transports."""
    kind = node.get("type")
    return (node.get("tls", True) is True and not node.get("skip-cert-verify") and
            (kind in ("anytls", "trojan", "hysteria2") or
             (kind in ("vmess", "vless", "http", "socks5") and node.get("tls") is True)))


def home_exit(cfg):
    # A backup can itself use SOCKS5. The verification listener identifies
    # the unique final hop even when more than one SOCKS5 node is present.
    candidates = [p for p in cfg["proxies"] if p["type"] == "socks5"]
    if cfg.get("listeners"):
        listener, = cfg["listeners"]
        candidates = [p for p in candidates if p.get("name") == listener["proxy"]]
    node, = candidates
    return node


def _named(cfg, name):
    if not name or name in RESERVED:
        raise ValueError("Invalid hop")
    node, = [p for p in cfg["proxies"] if p["name"] == name]
    return node


def _endpoint(node):
    return node["server"].lower().rstrip("."), node["port"]


def _validate(final, primary, backups):
    if (final["type"] not in ("http", "socks5") or not 1 <= len(backups) <= 2 or
            primary.get("skip-cert-verify") or not all(map(eligible, backups))):
        raise ValueError("Invalid automatic relay")
    nodes = [primary, *backups]
    if (any("dialer-proxy" in n for n in nodes) or
            len({_endpoint(n) for n in [final, *nodes]}) != 1 + len(nodes)):
        raise ValueError("Recursive or duplicate relay")


def add_pool(cfg, backups, exit_name="Exit"):
    """Attach snapshots from subscriptions.node(). Never import display names."""
    if not backups:
        return []
    final = _named(cfg, exit_name)
    primary = _named(cfg, final["dialer-proxy"])
    _validate(final, primary, backups)
    extra = [dict(p, name=f"Standby{i}") for i, p in enumerate(backups, 1)]
    names = [primary["name"], *(p["name"] for p in extra)]
    existing = {p["name"] for p in cfg["proxies"] + cfg["proxy-groups"]}
    if (existing.intersection([POOL, *names[1:]]) or
            cfg["profile"]["store-selected"] is not False):
        raise ValueError("Unexpected relay configuration")
    cfg["proxies"].extend(extra)
    cfg["proxy-groups"].append({"name": POOL, "type": "select", "proxies": names,
                                "empty-fallback": "REJECT"})
    final["dialer-proxy"] = POOL
    return names


def pool(cfg, exit_name="Exit"):
    final = _named(cfg, exit_name)
    groups = [g for g in cfg["proxy-groups"] if g["name"] == POOL]
    if not groups and final.get("dialer-proxy") != POOL:
        return []
    group, = groups
    if (final.get("dialer-proxy") != POOL or group["type"] != "select" or
            group.get("empty-fallback") != "REJECT" or
            cfg["profile"]["store-selected"] is not False):
        raise ValueError("Unbound relay selector")
    names = group["proxies"]
    primary, *backups = [_named(cfg, name) for name in names]
    _validate(final, primary, backups)
    return names


def select(control, name):
    # Legacy labels may contain private data. Use stdin for both the label
    # and the core configuration, and keep controller responses off stderr.
    args = ["/usr/bin/curl", "-qfsS", "--unix-socket", str(control), "--noproxy", "*",
            "--max-time", "2", "http://localhost/proxies/" + POOL]
    options = dict(check=True, capture_output=True, timeout=3, env={"PATH": "/usr/bin:/bin"})
    subprocess.run(args + ["-X", "PUT", "-H", "Content-Type: application/json",
                           "--data-binary", "@-"], input=json.dumps({"name": name}).encode(), **options)
    state = json.loads(subprocess.run(args, **options).stdout)
    if state.get("type") != "Selector" or state.get("now") != name:
        raise ValueError("Could not confirm relay")


def start(core, directory, cfg, control=None):
    """Mihomo reads -f - until EOF. Avoid argv, env and plaintext config files."""
    raw = json.dumps(cfg, ensure_ascii=False, allow_nan=False).encode()
    args = [str(core), "-d", str(directory), "-f", "-"]
    if control is not None:
        args += ["-ext-ctl-unix", str(control)]
    # In particular, never inherit CLASH_CONFIG_STRING or CLASH_CONFIG_FILE.
    child = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin"})
    try:
        with child.stdin as stream:
            stream.write(raw)
        return child
    except BaseException:
        child.kill()
        child.wait()
        raise
