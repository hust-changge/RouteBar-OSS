"""Template for a user-owned ProxyBridge guard. Render before installing as bridge.py."""
import json
import os
from pathlib import Path
import queue
import re
import signal
import subprocess
import tempfile
import threading
import time

root = Path(__file__).resolve().parent
profile = root / "apps.pbprofile"
armed = root / "protection.enabled"
paused = root / "paused.json"
status = root / "bridge.status"
program = "/Applications/ProxyBridge.app/Contents/MacOS/ProxyBridge"
stopping = False
HOLD_START_TIME = True

# mac-app-egress generated v1
# end mac-app-egress


def writefile(path, data):
    with tempfile.NamedTemporaryFile(dir=root, mode="w", delete=False) as stream:
        try:
            stream.write(data)
            stream.flush()
            os.replace(stream.name, path)
        finally:
            Path(stream.name).unlink(missing_ok=True)


def publish(message):
    writefile(status, time.strftime("%Y-%m-%d %H:%M:%S ") + message + "\n")


def targets(pid=None):
    """Bound bundles of this user only. Re-check start time before each signal."""
    selector = ["-U", str(os.getuid())] if pid is None else ["-p", str(pid)]
    result = subprocess.run(["/bin/ps", *selector, "-ww", "-o",
                             "pid=,uid=,lstart=,state=,comm="],
                            capture_output=True, text=True, timeout=5, env={"LC_ALL": "C"})
    if pid is None:
        result.check_returncode()
    for row in result.stdout.splitlines():
        fields = row.split(None, 8)
        if len(fields) != 9 or fields[1] != str(os.getuid()) or "Z" in fields[7]:
            continue
        if fields[8].startswith(PROTECTED_PATHS):
            yield int(fields[0]), fields[7], [" ".join(fields[2:7]), fields[8]]


def guard(hold):
    if not PROTECTED_PATHS:
        return
    known = json.loads(paused.read_bytes()) if paused.exists() else {}
    if not hold and not known:
        return
    remaining = {}
    for pid, state, identity in targets():
        key = str(pid)
        held = known.get(key) == identity
        if "T" in state:
            if hold and held:
                remaining[key] = identity
            if hold or not held:
                continue
        elif not hold:
            continue
        if not any(p == pid and value == identity and ("T" in current) != hold
                   for p, current, value in targets(pid)):
            continue
        try:
            os.kill(pid, signal.SIGSTOP if hold else signal.SIGCONT)
            if hold:
                remaining[key] = identity
        except ProcessLookupError:
            pass
    if remaining != known:
        writefile(paused, json.dumps(remaining))


def consume(pipe, lines):
    try:
        for raw in pipe:
            lines.put(raw.decode("utf-8", "replace").strip())
    finally:
        lines.put(None)


def monitor(child, lines):
    """Publish only fixed status messages. Never record traffic or raw CLI output."""
    dns_off = complete = active = False
    while not stopping:
        if not active and armed.exists():
            guard(True)
        try:
            line = lines.get(timeout=0.4)
        except queue.Empty:
            if child.poll() is not None:
                break
            # A failed binding rollback can transfer a hold just after ACTIVE.
            if active and PROTECTED_PATHS and paused.exists() and paused.stat().st_size > 2:
                guard(False)
            continue
        if line is None:
            break
        if line.startswith("DNS proxy:"):
            dns_off = line.startswith("DNS proxy: off")
            if not dns_off:
                publish("ERROR unexpected DNS mode")
                return
        elif line.startswith("Profile ") and line.endswith(" rules applied"):
            complete = re.search(r"(?<!\d)" + re.escape(EXPECTED_COUNTS) + "$", line) is not None
            if not complete:
                publish("ERROR unexpected rule count")
                return
        elif line.startswith("Redirecting traffic."):
            if not (dns_off and complete) or child.poll() is not None or stopping:
                publish("ERROR incomplete profile")
                return
            armed.touch(exist_ok=True)
            guard(False)
            active = True
            publish(f"ACTIVE {RULE_COUNT} rules, DNS off")
        elif line.startswith(("Extension: waiting", "Network configuration:")):
            active = False
            publish("WAITING extension approval" if line.startswith("Extension:")
                    else "WAITING network configuration")
        elif line.startswith(("Stopping...", "ERROR:", "Rules cleared")):
            publish("STOPPED ProxyBridge")
            return
    if active:
        publish("STOPPED ProxyBridge")


def run():
    data = ready_check()
    lines = queue.Queue()
    with subprocess.Popen([program, "--profile", "-", "--verbose", "0"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as child:
        try:
            threading.Thread(target=consume, args=(child.stdout, lines), daemon=True).start()
            child.stdin.write(data)
            child.stdin.close()
            monitor(child, lines)
        finally:
            try:
                if not stopping and armed.exists():
                    guard(True)
            finally:
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        child.kill()


def shutdown(*unused):
    global stopping
    stopping = True


def main():
    os.umask(0o077)
    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    while not stopping:
        publish("STARTING")
        try:
            if armed.exists():
                guard(True)
            run()
        except Exception as exc:
            publish("ERROR " + type(exc).__name__)
        for _ in range(12 if armed.exists() else 120):
            if stopping:
                break
            if armed.exists():
                guard(True)
            time.sleep(0.25)
    # An intentional reload is coordinated by bindings. The replacement guard
    # releases only its own recorded holds after validating the new rules.
    publish("STOPPED")


if __name__ == "__main__":
    if "PIN" not in globals():
        raise SystemExit("This template must be rendered before use.")
    main()
