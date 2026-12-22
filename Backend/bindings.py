"""Transactional changes for the local ProxyBridge profile. No route or DNS edits."""
import fcntl
import json
import os
import re
import signal
import stat
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

if __package__:
    from . import stage_routes as stage
else:
    import stage_routes as stage


ROOT = stage.LIVE
FILES = ("apps.pbprofile", "bridge.py")
JOB = f"gui/{os.getuid()}/local.claudemuse.bridge"
CLI = "/Applications/ProxyBridge.app/Contents/MacOS/ProxyBridge"
CLOSE = "请先完全退出要切换的应用及其辅助进程，再试一次。切换后请从 RouteBar 打开。"
INVALID = "现有应用规则和守护脚本不匹配，或格式已改变。已停止操作，请检查分流配置。"
BUSY = "正在更新应用分流，请稍后再试。"


class _Issue(ValueError):
    """Only reviewed messages cross the UI boundary."""


def _require(condition, reason):
    if not condition:
        raise _Issue(reason)


def _private(path, directory=False):
    st = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    _require(kind(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o022,
             "分流配置的路径或权限异常，已取消操作。")


@contextmanager
def _locked():
    _private(ROOT, True)
    fd = os.open(ROOT / ".routebar.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise _Issue(BUSY) from None
        yield
    finally:
        os.close(fd)


def _read_pair():
    for filename in FILES:
        _private(ROOT / filename)
    return (ROOT / FILES[0]).read_bytes(), (ROOT / FILES[1]).read_bytes().decode("utf-8")


def _load():
    try:
        pair = _read_pair()
        profile, apps, ports = stage.paired(*pair)
        return pair, profile, apps, ports
    except FileNotFoundError:
        raise _Issue("未找到本机 ProxyBridge 分流配置。") from None
    except Exception:
        raise _Issue(INVALID) from None


def _run(*args):
    p = subprocess.run(args, timeout=5, capture_output=True, text=True,
                       errors="replace", env={"LC_ALL": "C", "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"})
    _require(p.returncode == 0, "无法确认后台服务或应用进程状态。")
    return p.stdout


class _Process(NamedTuple):
    pid: int
    parent: int
    start: str
    state: str
    path: str

    @property
    def identity(self):
        return self.pid, self.start, self.path


def _processes(pid=None):
    selector = ("-p", str(pid)) if pid is not None else ("-U", str(os.getuid()))
    try:
        text = _run("/bin/ps", *selector, "-ww", "-o", "pid=,ppid=,uid=,lstart=,state=,comm=")
    except _Issue:
        if pid is not None:
            return []
        raise
    rows = []
    for line in text.splitlines():
        fields = line.split(None, 9)
        if len(fields) == 10 and fields[2] == str(os.getuid()):
            rows.append(_Process(int(fields[0]), int(fields[1]), " ".join(fields[3:8]),
                                 fields[8], fields[9]))
    if pid is None:
        _require(rows, "无法读取当前用户的进程状态。")
    return rows


def _inside(proc, prefix):
    return proc.path.casefold().startswith(prefix.casefold()) and "Z" not in proc.state


def current():
    """Read only. The disk profile describes configured, not necessarily live, routes."""
    try:
        _, _, apps, ports = _load()
        processes = _processes()
        return [{"id": key, "path": str(Path(root)), "name": Path(root).stem,
                 "port": ports[dest], "running": any(_inside(p, root) for p in processes)}
                for key, root, _, dest in apps.values()]
    except _Issue:
        raise
    except Exception:
        raise _Issue("读取应用绑定失败，请检查本机分流服务。") from None


def _plan(path, port, before, apps, ports):
    _require(type(port) is int and (port == 0 or 1024 <= port <= 65535
                                   and port not in stage.RESERVED_PORTS), "请选择已验证的独立出口。")
    try:
        p = Path(path)
        _require(p.is_absolute() and p.resolve(strict=True) == p,
                 "请选择应用程序目录中的原始应用。")
        key, root = stage.get_app(p)
    except Exception:
        raise _Issue("请选择应用程序目录中的原始应用，不能选择代理、网络组件或快捷启动器。") from None
    old = apps.get(key.lower())
    _require(not old or old[1] == root, "该应用标识已绑定到另一个路径，无法安全切换。")
    if (ports[old[3]] if old else 0) == port:
        return None
    _require(not any(_inside(proc, root) for proc in _processes()), CLOSE)
    args = SimpleNamespace(add=[] if old else [p], remove_id=[key] if not port else [],
                           move_id=[key] if old and port else [], port=port or None)
    try:
        raw, guard, changes = stage.candidate_pair(*before, args)
        profile, updated, mapped = stage.paired(raw, guard)
        unrelated = lambda items: {k: v for k, v in items.items() if k != key.lower()}
        _require(changes and unrelated(updated) == unrelated(apps), INVALID)
        target = updated.get(key.lower())
        _require((mapped[target[3]] if target else 0) == port, INVALID)
        return (raw, guard), len(profile["proxyRules"]), root
    except Exception:
        raise _Issue("无法安全生成该应用的独立规则，请检查标识冲突和出口配置。") from None


def _write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def _write_pair(directory, pair):
    _write(directory / FILES[0], pair[0])
    _write(directory / FILES[1], pair[1].encode("utf-8"))


def _backup(pair):
    directory = ROOT / "backup"
    directory.mkdir(mode=0o700, exist_ok=True)
    _private(directory, True)
    name = time.strftime("routebar-%Y%m%d-%H%M%S-")
    saved = Path(tempfile.mkdtemp(prefix=name, dir=directory))
    _write_pair(saved, pair)
    return saved


def _agent():
    s = _run("/bin/launchctl", "print", JOB)
    pid = re.search(r"(?m)^\tpid = (\d+)$", s)
    _require(pid and "\tstate = running\n" in s and str(ROOT / "bridge.py") in [line.strip() for line in s.splitlines()],
             "守护服务未就绪或运行位置不一致。")
    return int(pid[1])


def _status():
    with (ROOT / "bridge.status").open("rb") as f:
        st = os.fstat(f.fileno())
        return (st.st_ino, st.st_mtime_ns), f.read(512).decode("utf-8", "replace").strip()


def _active(count, previous=None):
    pid = _agent()
    stamp, text = _status()
    _require(text.endswith(f" ACTIVE {count} rules, DNS off"), "守护服务尚未确认完整规则。")
    processes = _processes()
    children = [p for p in processes if p.path == CLI]
    _require(len(children) == 1 and children[0].parent == pid and "T" not in children[0].state,
             "请关闭 ProxyBridge 主窗口，确认后台服务已就绪。")
    live = (pid, children[0].pid, stamp)
    _require(not previous or all(a != b for a, b in zip(live, previous)), "分流服务尚未完成重载。")
    ext = _run("/usr/bin/systemextensionsctl", "list")
    _require(any("com.interceptsuite.ProxyBridge.extension " in line and "[activated enabled]" in line
                 for line in ext.splitlines()), "请先在系统设置中启用 ProxyBridge 网络扩展。")
    return live


class _Pause:
    """Stop only existing protected apps. Never resume a reused PID or an external hold."""

    def __init__(self, apps, target):
        self.paths = tuple({a[1] for a in apps.values()} | {target})
        self.target = target
        self.held = {}
        self.target_started = False

    def check(self, applying=False):
        for p in _processes():
            if not any(_inside(p, prefix) for prefix in self.paths):
                continue
            if _inside(p, self.target):
                if not applying:
                    raise _Issue(CLOSE)
                self.target_started = True
            if "T" in p.state:
                continue
            for found in _processes(p.pid):
                if found.identity == p.identity and "T" not in found.state:
                    try:
                        os.kill(p.pid, signal.SIGSTOP)
                        self.held[p.identity] = p
                    except ProcessLookupError:
                        pass
        for _ in range(3):
            if all("T" in p.state for p in _processes()
                   if any(_inside(p, prefix) for prefix in self.paths)):
                return
            time.sleep(.05)
        raise _Issue("无法安全暂停其他已绑定应用，请退出这些应用后重试。")

    def release(self):
        for p in _processes():
            if p.identity in self.held and "T" in p.state:
                for found in _processes(p.pid):
                    if found.identity == p.identity and "T" in found.state:
                        try:
                            os.kill(p.pid, signal.SIGCONT)
                        except ProcessLookupError:
                            pass

    def handoff(self):
        # If the runtime cannot recover, let the existing guard resume our holds
        # only once it has confirmed a known-good profile.
        path = ROOT / "paused.json"
        pending = json.loads(path.read_bytes())
        identify = "\nHOLD_START_TIME = True\n" in (ROOT / "bridge.py").read_text()
        for proc in _processes():
            if proc.identity in self.held and "T" in proc.state:
                pending[str(proc.pid)] = [proc.start, proc.path] if identify else proc.path
        _write(path, json.dumps(pending).encode())


def _reload(count, pause, previous):
    pause.check(applying=True)
    _run("/bin/launchctl", "kill", "SIGTERM", JOB)
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        time.sleep(.25)
        pause.check(applying=True)
        try:
            return _active(count, previous)
        except (_Issue, OSError):
            pass
    raise _Issue("等待分流服务确认超时。")


def _rollback(before, after, count, pause, previous, reload_started):
    # A failed second rename may have left a mixed pair. Don't overwrite a third-party edit.
    actual = _read_pair()
    _require(all(a in (b, c) for a, b, c in zip(actual, before, after)), INVALID)
    for i, name in enumerate(FILES):
        if actual[i] != before[i]:
            _write(ROOT / name, before[i] if i == 0 else before[i].encode("utf-8"))
    _require(_read_pair() == before, INVALID)
    if not reload_started and _active(count) == previous:
        return
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        try:
            pid = _agent()
            break
        except (_Issue, OSError):
            pause.check(applying=True)
            time.sleep(.25)
    else:
        raise _Issue("无法恢复原守护服务。")
    _reload(count, pause, (pid, previous[1], _status()[0]))


def _deploy(before, after, old_count, new_count, pause):
    previous = _active(old_count)
    _require((ROOT / "protection.enabled").is_file() and
             json.loads((ROOT / "paused.json").read_bytes()) == {},
             "守护服务正在保护其他应用，请待其恢复后重试。")
    _backup(before)
    release = True
    try:
        pause.check()
        _require(_read_pair() == before and _active(old_count) == previous, BUSY)
        reload_started = False
        try:
            # Same-directory atomic replacements. A transient mixed pair fails the guard PIN.
            _write_pair(ROOT, after)
            _require(_read_pair() == after, INVALID)
            reload_started = True
            _reload(new_count, pause, previous)
            pause.check(applying=True)
            _require(_read_pair() == after and not pause.target_started, CLOSE)
        except BaseException:
            try:
                _rollback(before, after, old_count, pause, previous, reload_started)
            except BaseException:
                release = False
                pause.handoff()
                raise _Issue("无法确认回滚。已保留备份和进程保护，请检查分流后台服务。") from None
            if pause.target_started:
                raise _Issue(CLOSE) from None
            raise _Issue("分流切换失败，已恢复并验证原有规则。") from None
    finally:
        if release:
            pause.release()


def set_route(path: str, port: int):
    """Caller verifies the dedicated listener. Zero unbinds the selected app."""
    try:
        with _locked():
            before, profile, apps, ports = _load()
            plan = _plan(path, port, before, apps, ports)
            if plan:
                after, count, target = plan
                _deploy(before, after, len(profile["proxyRules"]), count, _Pause(apps, target))
    except _Issue:
        raise
    except Exception:
        raise _Issue("无法安全切换分流，请检查配置和后台服务状态。") from None
