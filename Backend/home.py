"""Run an isolated local proxy. The normal listener starts blocked after every restart."""
import base64, json, os, signal, subprocess, sys, time, hashlib
from pathlib import Path

os.umask(0o077)
root = Path(__file__).resolve().parent
sys.path.insert(0, str(root / "guard-25"))
import relay
import vault

directory = root / "exit"
controller = str(directory / "control.sock")
core = str(root.parent / "RouteBar" / "Runtime" / "mihomo")
config_path = directory / "config.yaml"
raw = config_path.read_text()
revision = hashlib.sha256(raw.encode()).hexdigest()[:16]
cfg = json.loads(raw)
if vault.is_sealed(cfg):
    cfg = vault.open_sealed(cfg, "home.config")
elif (root / "guard-25/required").exists():
    raise ValueError("Unexpected unprotected configuration")
node = relay.home_exit(cfg)
standby = cfg.pop("routebarStandby", {})
names = relay.add_pool(cfg, standby.get("nodes", []), node["name"])
active = 0
expected = node["server"]
check, = cfg["listeners"]
user, = check["users"]
if (cfg["port"] != 17897 or check["port"] != 17898 or check["listen"] != "127.0.0.1"
        or check["proxy"] != node["name"] or cfg["allow-lan"] or cfg["tun"]["enable"]
        or cfg["profile"]["store-selected"] or cfg["proxy-groups"][0]["proxies"][0] != "REJECT"):
    raise ValueError("Unexpected home configuration")
status = root / "exit.status"
quit_requested = False
check_now = True

def publish(message):
    tmp = status.with_suffix(".new")
    tmp.write_text(time.strftime("%Y-%m-%d %H:%M:%S ") + message + f" v25 {revision} {active}\n")
    tmp.replace(status)

def command(args, timeout=10, data=b""):
    p = subprocess.run(["/usr/bin/curl", "-q", "-fsS", "--connect-timeout", "3",
                        "--max-time", str(timeout)] + args, input=data, stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, timeout=timeout + 2, check=True)
    return p.stdout.decode("utf-8").strip()

def select(allow):
    args = ["--unix-socket", controller, "--noproxy", "*", "-X", "PUT",
            "-H", "Content-Type: application/json", "--data-binary",
            "@-", "http://localhost/proxies/VerifiedHome"]
    # Private labels belong on stdin, never in the process list.
    command(args, 3, data=json.dumps({"name": node["name"] if allow else "REJECT"}).encode())
    if not allow:
        command(["--unix-socket", controller, "--noproxy", "*", "-X", "DELETE",
                 "http://localhost/connections"], 3)

def confirmed(allow):
    select(allow)
    state = json.loads(command(["--unix-socket", controller, "--noproxy", "*",
                                "http://localhost/proxies/VerifiedHome"], 2))
    if state["now"] != (node["name"] if allow else "REJECT"):
        raise RuntimeError("Unconfirmed gate")


def owns_ports(pid):
    try:
        check = subprocess.run(["/usr/sbin/lsof", "-nP", "-a", "-p", str(pid),
                                "-iTCP", "-sTCP:LISTEN", "-Fn"],
                               capture_output=True, text=True, timeout=3, check=True)
        return {s[1:] for s in check.stdout.splitlines() if s.startswith("n")} == {
            "127.0.0.1:17897", "127.0.0.1:17898"}
    except (OSError, subprocess.SubprocessError):
        return False

def verify():
    auth = (user["username"] + ":" + user["password"]).encode()
    header = b"Proxy-Authorization: Basic " + base64.b64encode(auth) + b"\n"
    for url in ["https://www.cloudflare.com/cdn-cgi/trace", "https://api.ipify.org"]:
        try:
            data = command(["--noproxy", "", "--proxy", "http://127.0.0.1:17898",
                            "--proxy-header", "@-", "--proto", "=https", url], timeout=4, data=header)
            if "cloudflare" in url:
                addresses = [s[3:] for s in data.splitlines() if s.startswith("ip=")]
                regions = [s[4:] for s in data.splitlines() if s.startswith("loc=")]
                return addresses == [expected] and regions == ["US"]
            return data == expected
        except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
            continue
    return False

def cycle(child):
    """Close the gate, clear connections and prove the same exit after every change."""
    global active
    for attempt in range(len(names) or 1):
        if quit_requested or child.poll() is not None:
            return False
        if attempt:
            active = (active + 1) % len(names)
            relay.select(controller, names[active])
        start = time.time()
        ok = owns_ports(child.pid) and verify()
        if quit_requested or child.poll() is not None:
            return False
        ok = ok and 0 <= time.time() - start <= 10
        if ok:
            confirmed(True)
            publish("OPEN verified")
            return True
        confirmed(False)
        publish("BLOCKED cannot verify exit")
        # Defer a changed relay configuration until a blocked transition.
        # launchd then starts a new REJECT-only instance with the new pool.
        if config_path.read_text() != raw:
            raise RuntimeError("Reload after closed gate")
    return False


def finish(*unused):
    global quit_requested
    quit_requested = True

def retry(*unused):
    global check_now
    check_now = True

if __name__ == "__main__":
    import fcntl
    instance = (root / "home.lock").open("a")
    fcntl.flock(instance, fcntl.LOCK_EX | fcntl.LOCK_NB)
    signal.signal(signal.SIGTERM, finish)
    signal.signal(signal.SIGINT, finish)
    signal.signal(signal.SIGUSR1, retry)
    publish("BLOCKED starting")
    Path(controller).unlink(missing_ok=True)
    if (cfg.get("external-controller-unix") != controller or cfg.get("external-controller") or
            cfg.get("bind-address") != "127.0.0.1" or cfg["dns"]["enable"] or
            cfg["proxy-groups"][0]["proxies"] != ["REJECT", node["name"]] or
            cfg["proxy-groups"][0]["name"] != "VerifiedHome" or cfg["rules"][-1] != "MATCH,VerifiedHome"):
        raise RuntimeError("Unsupported local controller")
    with relay.start(core, directory, cfg) as child:
        try:
            for i in range(150):
                if child.poll() is not None or quit_requested:
                    sys.exit(1)
                if os.path.exists(controller) and owns_ports(child.pid):
                    try:
                        confirmed(False)
                        break
                    except (subprocess.SubprocessError, OSError):
                        pass
                time.sleep(0.1)
            else:
                raise RuntimeError("no private controller")
            if names:
                relay.select(controller, names[0])
            last = time.time()
            next_check = 0
            while not quit_requested and child.poll() is None:
                now = time.time()
                if now < last or now - last > 5:
                    confirmed(False)
                    check_now = True
                last = now
                if check_now or now >= next_check:
                    check_now = False
                    ok = cycle(child)
                    last = time.time()
                    next_check = last + (15 if ok else 5)
                time.sleep(1)
        finally:
            publish("BLOCKED service stopped")
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    child.kill()
