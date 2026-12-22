"""Run an isolated local proxy. The normal listener starts blocked after every restart."""
import base64, json, os, signal, subprocess, sys, time
from pathlib import Path

os.umask(0o077)
root = Path(__file__).resolve().parent
directory = root / "exit"
controller = str(directory / "control.sock")
core = str(root.parent / "RouteBar" / "Runtime" / "mihomo")
cfg = json.loads((directory / "config.yaml").read_text())
node = next(p for p in cfg["proxies"] if p["type"] == "socks5")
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
    tmp.write_text(time.strftime("%Y-%m-%d %H:%M:%S ") + message + "\n")
    tmp.replace(status)

def command(args, timeout=10, data=b""):
    p = subprocess.run(["/usr/bin/curl", "-q", "-fsS", "--connect-timeout", "5",
                        "--max-time", str(timeout)] + args, input=data, stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, timeout=timeout + 2, check=True)
    return p.stdout.decode("ascii", errors="ignore").strip()

def select(allow):
    args = ["--unix-socket", controller, "--noproxy", "*", "-X", "PUT",
            "-H", "Content-Type: application/json", "--data-binary",
            "@-", "http://localhost/proxies/VerifiedHome"]
    # Private labels belong on stdin, never in the process list.
    command(args, 3, data=json.dumps({"name": node["name"] if allow else "REJECT"}).encode())
    if not allow:
        command(["--unix-socket", controller, "--noproxy", "*", "-X", "DELETE",
                 "http://localhost/connections"], 3)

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
                            "--proxy-header", "@-", "--proto", "=https", url], data=header)
            if "cloudflare" in url:
                fields = dict(line.split("=", 1) for line in data.splitlines() if "=" in line)
                return fields.get("ip") == expected and fields.get("loc") == "US"
            return data == expected
        except (OSError, subprocess.SubprocessError):
            continue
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
    with subprocess.Popen([core, "-d", str(directory)], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as child:
        try:
            for i in range(150):
                if child.poll() is not None or quit_requested:
                    sys.exit(1)
                if os.path.exists(controller) and owns_ports(child.pid):
                    try:
                        select(False)
                        break
                    except (subprocess.SubprocessError, OSError):
                        pass
                time.sleep(0.1)
            else:
                raise RuntimeError("no private controller")
            last = time.time()
            next_check = 0
            while not quit_requested and child.poll() is None:
                now = time.time()
                if now < last or now - last > 10:
                    select(False)
                    check_now = True
                last = now
                if check_now or now >= next_check:
                    check_now = False
                    start = time.time()
                    ok = owns_ports(child.pid) and verify()
                    if quit_requested or child.poll() is not None:
                        break
                    ok = ok and 0 <= time.time() - start <= 26
                    select(ok)
                    publish("OPEN verified" if ok else "BLOCKED cannot verify exit")
                    last = time.time()
                    next_check = last + (300 if ok else 45)
                time.sleep(1)
        finally:
            publish("BLOCKED service stopped")
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    child.kill()
