#!/usr/bin/env python3
"""Stage a matched ProxyBridge profile and guard in a NEW directory. Never deploy or restart."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import tempfile
from xml.parsers.expat import ExpatError

LIVE = Path.home() / "Library/Application Support/ClaudeMuseNetwork"
# Only the code outside the generated block is pinned here. Each installation
# computes its own profile PIN locally, including on upgrades from 2.x.
GUARD_TEMPLATE = "f7cfcb813f8a8dec30e40d1f184db41a8db754cdb93dcaf40a35ffda5f96cd0d"
FRESH_TEMPLATE = "936cf5ab31922978b6789b11bf662bc4ce1658b94e285e7c140640f386c76c4f"
PROBE = "ClaudeMuseExitProbe"
MARK = "# mac-app-egress generated v1"
END = "# end mac-app-egress"
RESERVED = {"corplink", "proxybridge", "clash verge", "verge-mihomo", "routebar"}
RESERVED_PORTS = {7897, 17895, 17898, 17953, 17954}  # daily Clash, private verification, scoped DNS
MUSE_DNS = "muse-dns-17954"
MUSE_ID = "com.meta.endo"
LEGACY = {
    "com.anthropic.claudefordesktop": "Claude.app",
    MUSE_ID: "Muse.app",
}


def digest(b):
    return hashlib.sha256(b).hexdigest()

class _Invalid(ValueError):
    """Only static validation messages can be printed by the offline CLI."""

def need(ok, reason):
    if not ok:
        raise _Invalid(reason)

def check_path(p):
    need(p.suffix == ".app" and p.parent in (Path("/Applications"), Path.home()/"Applications"),
         "Use a top-level .app in /Applications or ~/Applications")
    need(not re.search(r"[*?,;\x00-\x1f]",str(p)) and p.stem.lower() not in RESERVED,
         "Unsafe application name or infrastructure app")

def check_id(key):
    need(isinstance(key,str) and re.fullmatch(r"[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+",key),
         "Expected a specific bundle identifier")
    need(not any(x in key.lower() for x in ("corplink","proxybridge","clash-verge","mihomo","routebar"))
         and not key.lower().startswith("local.claudemuse."),
         "Do not route the network infrastructure through itself")

def get_app(path):
    p = path.expanduser().resolve(strict=True)
    check_path(p)
    with (p/"Contents/Info.plist").open("rb") as f:
        key = plistlib.load(f)["CFBundleIdentifier"]
    check_id(key)
    return key, str(p) + "/"

def inspect(profile):
    need(profile.get("dnsEnabled") is False, "DNS configuration needs manual review")
    need(len(profile["proxyConfigs"]) <= 100 and len(profile["proxyRules"]) <= 5000,
         "Profile exceeds the ProxyBridge CLI limits")
    proxies = {}
    for c in profile["proxyConfigs"]:
        port = c["port"]
        dns = c["id"] == MUSE_DNS
        need(c["host"] == "127.0.0.1" and c.get("sendDomain") is False
             and type(port) is int and 1024 <= port <= 65535
             and (c["type"] == "socks5" and port == 17954 if dns
                  else c["type"] == "http" and port not in RESERVED_PORTS)
             and set(c) <= {"id","host","port","name","type","sendDomain"},
             "Unsupported dedicated loopback proxy")
        need((dns or c["id"] == ("home-us" if port == 17897 else f"local-{port}"))
             and port not in proxies.values() and c["id"] not in proxies,
             "Unknown or duplicate proxy")
        proxies[c["id"]] = port
    apps = {}
    pairs = {}
    for rule in profile["proxyRules"]:
        names = rule["processNames"]
        need(rule["enabled"] is True and rule["targetHosts"] == rule["targetPorts"] == "*"
             and rule.get("includeLocalhost") is False, "Unexpected rule scope")
        proto = rule["protocol"]
        need(proto in ("TCP","UDP") and proto not in pairs.setdefault(names, {}), "Duplicate protocol")
        need(rule["action"] in proxies and rule["action"] != MUSE_DNS if proto == "TCP"
             else rule["action"] in ("BLOCK", MUSE_DNS), "Unexpected action")
        pairs[names][proto] = rule["action"]
    for names, actions in pairs.items():
        need(set(actions) == {"TCP","UDP"},"Incomplete protection pair")
        if names == PROBE:
            need(actions == {"TCP": "home-us", "UDP": "BLOCK"}, "Unexpected probe target")
            continue
        tokens = names.split(";")
        key = tokens[0]
        roots = [item[:-1] for item in tokens if item.endswith(".app/*")]
        need(len(roots)==1 and "/" not in key and "*" not in key and key.lower() not in apps,
             "Cannot infer distinct protected bundle paths")
        need(actions["UDP"] == udp_action(key, roots[0], actions["TCP"], proxies),
             "Unexpected DNS proxy or UDP protection")
        apps[key.lower()] = (key, roots[0], names, actions["TCP"])
    need(PROBE in pairs and "home-us" in proxies, "Missing existing home probe")
    validate_matchers(apps)
    return apps, proxies

def udp_action(key, root, dest, ports):
    # The legacy DNS-only SOCKS service is paired with Muse's original 17896 lane.
    if (key == MUSE_ID and Path(root).name == "Muse.app" and dest == "local-17896"
            and MUSE_DNS in ports):
        return MUSE_DNS
    return "BLOCK"

def validate_matchers(apps):
    # Keep legacy matchers intact. A selector shared by two apps is not safe to move.
    paths = set()
    for key, root, names, _ in apps.values():
        bundle = Path(root)
        check_path(bundle)
        check_id(key)
        need(root == str(bundle)+"/" and root.lower() not in paths, "Ambiguous protected path")
        paths.add(root.lower())
        allowed = {key, root+"*"}
        if LEGACY.get(key) == bundle.name:
            allowed.add(key+".*")
            if key == MUSE_ID:
                allowed.add("EndoCrashpadHandler")
        tokens = names.split(";")
        need(len(tokens)==len(set(tokens)) and set(tokens)<=allowed, "Unexpected process selector")
        if key+".*" in tokens:
            need(not any(k.startswith(key.lower()+".") for k in apps), "Overlapping bundle identifiers")


def move_bindings(profile, apps, ids, dest, port, changes):
    selected = {}
    for key in ids:
        item = apps.get(key.lower())
        need(key.lower()!=PROBE.lower() and item, "Expected a registered application bundle ID")
        need(item[2] not in selected, "Duplicate --move-id")
        selected[item[2]] = item[0]
    old = set()
    ports = {p["id"] for p in profile["proxyConfigs"]}
    for rule in profile["proxyRules"]:
        key = selected.get(rule["processNames"])
        if key and rule["protocol"] == "UDP":
            rule["action"] = udp_action(key, apps[key.lower()][1], dest, ports)
        if key and rule["protocol"]=="TCP" and rule["action"]!=dest:
            old.add(rule["action"])
            rule["action"] = dest
            changes.append(f"move {key} -> {port}")
    return old

def replace_once(s, old, new):
    need(s.count(old) == 1, "Unexpected guard structure, inspect the installed version")
    return s.replace(old,new,1)

def prepare_guard(source, previous, incoming, profile):
    apps, ports = inspect(profile)
    # Keep the original process supervision logic. Pin the complete reviewed profile.
    fingerprint = digest(incoming)
    need(MARK in source and ("PIN = "+repr(digest(previous))+"\n") in source,
         "Unknown guard or profile changed independently. Review and adapt manually")
    paths = tuple(item[1]+"Contents/" for item in apps.values())
    labels = [(v[0].lower(),v[1].lower(),Path(v[1]).stem.lower()) for v in apps.values()]
    generated = "\n".join([MARK,"PIN = "+repr(fingerprint),"PROTECTED_PATHS = "+repr(paths),
        "RULE_COUNT = "+repr(len(profile["proxyRules"])),
        "EXPECTED_COUNTS = "+repr(f'{len(ports)} proxies, {len(profile["proxyRules"])} rules applied'),
        "AUDIT_APPS = "+repr(labels), "AUDIT_PORTS = "+repr(tuple(ports.values())),CHECK,END])
    old = source[source.index(MARK):source.index(END)+len(END)]
    template = replace_once(source, old, MARK+"\n"+END)
    identity = digest(template.encode())
    need(identity in (GUARD_TEMPLATE, FRESH_TEMPLATE),
         "Unrecognized supervisor code, review before generating a profile")
    if identity == FRESH_TEMPLATE:
        need(not any(ports[item[3]] in (17896, 17897) for item in apps.values()),
             "A fresh installation requires a verified application-specific listener")
    source = replace_once(source, old, generated)
    compile(source,"bridge.py","exec")
    return source

CHECK = '''
def ready_check():
    import hashlib
    raw = profile.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PIN:
        raise ValueError("Profile changed independently of the reviewed guard")
    return raw
'''

def paired(before, source):
    p=json.loads(before)
    apps,ports=inspect(p)
    # A no-op is safe only after checking both input files, including prior generated code.
    rebuilt = prepare_guard(source,before,before,p)
    need(rebuilt == source, "Guard protection settings differ from the paired profile")
    return p, apps, ports

def candidate_pair(before, source, args):
    p, apps, ports = paired(before, source)
    need(not args.move_id or not (args.remove_id or args.add), "Use --move-id separately from --add and --remove-id")
    need(not args.move_id or args.port is not None, "--move-id requires an explicit --port")
    additions=[get_app(app) for app in args.add]
    need(args.remove_id or additions or args.move_id, "Supply --add, --remove-id or --move-id")
    need(args.port is None or additions or args.move_id, "--port requires --add or --move-id")
    if args.port is None:
        args.port=17897
    need(1024 <= args.port <= 65535 and args.port not in RESERVED_PORTS, "Invalid or reserved port")
    dest="home-us" if args.port==17897 else f"local-{args.port}"
    changes=[]
    old_destinations=set()
    if args.move_id:
        old_destinations = move_bindings(p,apps,args.move_id,dest,args.port,changes)
    for key in args.remove_id:
        item=apps.get(key.lower())
        need(item, "Unknown application")
        old_destinations.add(item[3])
        p["proxyRules"]=[r for r in p["proxyRules"] if r["processNames"]!=item[2]]
        del apps[key.lower()]
        changes.append("remove "+item[0])
    for key,path in additions:
        names=key+";"+path+"*"
        if LEGACY.get(key) == Path(path).name:
            names=key+";"+key+".*;"+path+"*"
            if key == MUSE_ID:
                names+=";EndoCrashpadHandler"
        if key.lower() in apps:
            item=apps[key.lower()]
            need(item[1]==path and item[3]==dest,"Already assigned elsewhere. Review before moving")
            continue
        for other,old,patterns,_ in apps.values():
            need(path.lower()!=old.lower() and not any(t.endswith(".*") and key.lower().startswith(t[:-1].lower()) for t in patterns.split(";")),
                 "The app overlaps an existing match")
        for proto,action in (("UDP",udp_action(key,path,dest,ports)),("TCP",dest)):
            p["proxyRules"].append(dict(name=key+" "+proto,processNames=names,targetHosts="*",targetPorts="*",
                protocol=proto,action=action,enabled=True,includeLocalhost=False))
        apps[key.lower()]=(key,path,names,dest)
        changes.append("add "+key+" -> "+str(args.port))
    if not changes:
        return before, source, changes
    used={r["action"] for r in p["proxyRules"]}
    if dest in used and dest not in ports:
        p["proxyConfigs"].append(dict(id=dest,name=f"Local {args.port}",type="http",host="127.0.0.1",
                                      port=args.port,sendDomain=False))
    # Retain the special Muse DNS endpoint so an unbound app can be restored later.
    used.update(set(ports)-old_destinations)
    used.add(p.get("defaultProxyId"))
    p["proxyConfigs"]=[c for c in p["proxyConfigs"] if c["id"] in used]
    raw=(json.dumps(p,ensure_ascii=False,indent=2)+"\n").encode()
    candidate=prepare_guard(source,before,raw,p)
    return raw, candidate, changes

def stage(args):
    root=args.root.expanduser().resolve(strict=True)
    out=args.out.expanduser().resolve()
    need(".." not in args.out.parts,"Choose an unambiguous output folder")
    need(not out.exists() and not args.out.is_symlink() and out.parent.is_dir(),"Choose a NEW output folder")
    for restricted in (root, LIVE.resolve(), Path.home()/"Library/LaunchAgents"):
        need(restricted not in out.parents,"Stage outside runtime and login folders")
    before=(root/"apps.pbprofile").read_bytes()
    source=(root/"bridge.py").read_text()
    raw, candidate, changes = candidate_pair(before, source, args)
    if not changes:
        print("No change. Application already present. No files written.")
        return
    with tempfile.TemporaryDirectory(dir=out.parent) as td:
        base=Path(td)
        (base/"apps.pbprofile").write_bytes(raw)
        (base/"bridge.py").write_text(candidate)
        base.rename(out)
    print("Staged offline only.", "changes="+str(len(changes)), "rules="+str(len(json.loads(raw)["proxyRules"])))

def main():
    os.umask(0o077)
    pa=argparse.ArgumentParser(description=__doc__)
    pa.add_argument("--root",type=Path,default=LIVE)
    pa.add_argument("--out",type=Path,required=True)
    pa.add_argument("--add",type=Path,action="append",default=[],metavar="/Applications/Foo.app")
    pa.add_argument("--remove-id",action="append",default=[])
    pa.add_argument("--move-id",action="append",default=[],metavar="BUNDLE_ID",
                    help="Move an existing TCP binding to --port, preserving all selectors and UDP blocking (repeatable)")
    pa.add_argument("--port",type=int,action="append",metavar="PORT",
                    help="Dedicated loopback HTTP listener. Required for moves, default 17897 for additions")
    try:
        args=pa.parse_args()
        if args.port:
            need(len(args.port)==1, "Supply only one --port per batch")
            args.port=args.port[0]
        stage(args)
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,SyntaxError,OSError,ExpatError,plistlib.InvalidFileException) as exc:
        pa.error(str(exc) if isinstance(exc, _Invalid) else "Unreadable or unexpected input: "+type(exc).__name__)

if __name__=="__main__":
    main()
