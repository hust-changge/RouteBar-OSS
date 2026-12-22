"""Prepare a credential-free, unbound profile. No runtime or network access."""
import json
from pathlib import Path

if __package__:
    from . import stage_routes as stage
else:
    import stage_routes as stage


def render():
    # The legacy probe is the sole initial selector. No actual application uses
    # its reserved destination. Normal bindings add their own verified listeners.
    proxy = dict(id="home-us", name="Local verification", host="127.0.0.1",
                 type="http", port=17897, sendDomain=False)
    rules = [dict(name="Local verification " + protocol, processNames=stage.PROBE,
                  targetHosts="*", targetPorts="*", protocol=protocol, action=action,
                  enabled=True, includeLocalhost=False)
             for protocol, action in (("UDP", "BLOCK"), ("TCP", proxy["id"]))]
    profile = dict(name="RouteBar", trafficLoggingEnabled=False, closeToMenuBar=True,
                   runAtStartup=False, dnsEnabled=False, logAutoClear=True,
                   defaultProxyId=proxy["id"], proxyConfigs=[proxy], proxyRules=rules)
    raw = (json.dumps(profile, indent=2) + "\n").encode()
    template = Path(__file__).with_name("bridge_template.py").read_text(encoding="utf-8")
    seed = stage.replace_once(template, stage.MARK, stage.MARK + "\nPIN = " + repr(stage.digest(raw)))
    guard = stage.prepare_guard(seed, raw, raw, profile)
    stage.paired(raw, guard)
    return raw, guard
