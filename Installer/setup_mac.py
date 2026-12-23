"""RouteBar per-user setup. Only Apple's package installer runs as administrator."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

VERSION = "2.5.2"
APP_ID = "org.routebar.app"
# Match the exact pre-2.4 bundle ID without embedding a local developer identifier.
# This identifies compatible versions only. Signature verification is separate.
LEGACY_ID_SHA256 = "748fe424d42d1e4a927689ad1f8738b24088eb3f19cc3947bea81248093cc443"
LEGACY_VERSIONS = ("2.0", "2.0.0", "2.1", "2.1.0", "2.2", "2.2.0", "2.3.0")
OFFICIAL = "acc5c06c8a06ebe8d7ef99d3472bc0dbc2e15e7651c7a1191de81af668e457d2"
PB = Path("/Applications/ProxyBridge.app")
SHORTCUT = Path("/usr/local/bin/proxybridge")
LABEL = "local.claudemuse.bridge"
DOMAIN = "gui/" + str(os.getuid())
ENV = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(Path.home()), "LC_ALL": "C"}


class Problem(Exception):
    pass


def need(condition, message):
    if not condition:
        raise Problem(message)


def exists(path):
    return os.path.lexists(path)


def private(path):
    return (not path.is_symlink() and path.stat().st_uid == os.getuid()
            and path.stat().st_mode & 0o022 == 0)


def run(*args, timeout=25):
    return subprocess.run(args, capture_output=True, text=True, errors="replace",
                          timeout=timeout, env=ENV)


def verify(path):
    need(not path.is_symlink() and run("/usr/bin/codesign", "--verify", "--strict", "--deep",
                                      str(path)).returncode == 0, "签名校验失败，请重新下载官方安装镜像。")


def check_bridge():
    if not exists(PB):
        need(not exists(SHORTCUT), "已存在独立的 proxybridge 命令。请先核对来源，安装器不会覆盖它。")
        return False
    policy = ('anchor apple generic and identifier "com.interceptsuite.ProxyBridge" '
              'and certificate leaf[subject.OU] = "L4HJT32Z59"')
    need(not PB.is_symlink() and run("/usr/bin/codesign", "--verify", "--deep", "--strict",
                                     "-R="+policy, str(PB)).returncode == 0,
         "无法验证现有 ProxyBridge 开发者签名，已保留原程序。")
    meta = plistlib.loads((PB/"Contents/Info.plist").read_bytes())
    need(meta["CFBundleShortVersionString"] == "4.3.0", "当前仅验证过 ProxyBridge 4.3.0，未覆盖现有版本。")
    return True


def install_bridge(pkg):
    # Never pass a user-editable installer script to the privileged shell. Copy the
    # signed payload to private root-owned storage, then check that exact copy.
    need(hashlib.sha256(pkg.read_bytes()).hexdigest() == OFFICIAL, "ProxyBridge 安装包校验失败。")
    sig = run("/usr/sbin/pkgutil", "--check-signature", str(pkg))
    need(sig.returncode == 0 and "L4HJT32Z59" in sig.stdout, "ProxyBridge 安装包签名异常。")
    command = """set -eu
umask 077
test ! -e /Applications/ProxyBridge.app && test ! -L /Applications/ProxyBridge.app || exit 3
test ! -e /usr/local/bin/proxybridge && test ! -L /usr/local/bin/proxybridge || exit 3
tmp=$(/usr/bin/mktemp -d /private/tmp/routebar.pkg.XXXXXXXX)
trap '/bin/unlink "$tmp/PB.pkg" 2>/dev/null || true; /bin/rmdir "$tmp"' EXIT
/bin/cp %s "$tmp/PB.pkg"
test "$(/usr/bin/shasum -a 256 "$tmp/PB.pkg" | /usr/bin/awk '{print $1}')" = %s
/usr/sbin/installer -pkg "$tmp/PB.pkg" -target /
""" % (shlex.quote(str(pkg)), OFFICIAL)
    # osascript reads only the constant AppleScript. The shell command is a data argument.
    script = ('on run argv\n do shell script (item 1 of argv) with administrator privileges '
              'with prompt "安装已验证的 ProxyBridge 4.3.0 网络扩展"\nend run')
    approved = run("/usr/bin/osascript", "-e", script, command, timeout=300)
    need(approved.returncode == 0 and check_bridge(), "ProxyBridge 未安装或授权已取消。可重新打开安装器再试。")


class Setup:
    def __init__(self, home, app, package):
        self.home, self.app, self.pkg = home, app, package
        self.dest = home/"Applications/RouteBar.app"
        self.support = home/"Library/Application Support"
        self.base = self.support/"ClaudeMuseNetwork"
        self.store = self.support/"RouteBar"
        self.agent = home/"Library/LaunchAgents"/(LABEL+".plist")
        self.python = self.dest/"Contents/Resources/Python/bin/python3"

    def job(self):
        return {"Label": LABEL, "ProgramArguments": [str(self.python), "-IBu", str(self.base/"bridge.py")],
                "KeepAlive": True, "RunAtLoad": True, "ThrottleInterval": 12,
                "ProcessType": "Background", "Umask": 0o077}

    def registered(self):
        job = run("/bin/launchctl", "print", DOMAIN+"/"+LABEL)
        if not job.returncode:
            fields = {line.strip() for line in job.stdout.splitlines()}
            need("path = "+str(self.agent) in fields and str(self.base/"bridge.py") in fields,
                 "同名登录服务已存在且来源不明，已停止。")
            return True
        need(job.returncode in (3, 113) or "could not find service" in job.stderr.lower(),
             "无法确认用户登录服务，请在本机图形会话中重试。")
        return False

    def preflight(self):
        need(os.getuid() != 0, "请通过当前用户的图形桌面运行安装器。")
        for p in (self.home, self.home/"Library", self.support, self.dest.parent, self.agent.parent):
            if exists(p):
                need(p.is_dir() and private(p), "安装路径不属于当前用户、可被其他用户写入或使用了符号链接。")
        if exists(self.dest):
            need(self.dest.is_dir() and private(self.dest), "已有应用路径不安全，未覆盖。")
            verify(self.dest)
            info = plistlib.loads((self.dest/"Contents/Info.plist").read_bytes())
            version = info.get("CFBundleShortVersionString","")
            identifier = info.get("CFBundleIdentifier")
            legacy = (version in LEGACY_VERSIONS and isinstance(identifier, str) and
                      hashlib.sha256(identifier.encode()).hexdigest() == LEGACY_ID_SHA256)
            need(legacy or (identifier == APP_ID and version in ("2.4.0", "2.5.0", "2.5.1", VERSION)),
                 "请先核对已有应用版本，安装器不会覆盖未知版本或降级。")
            need(all(p.is_dir() and private(p) for p in (self.store,self.base)) and
                 (self.store/"Runtime").is_dir() and private(self.store/"Runtime") and
                 all(p.is_file() and private(p) for p in (self.base/"apps.pbprofile", self.base/"bridge.py",
                                                           self.store/"Runtime/mihomo", self.agent)),
                 "检测到部分安装或旧版配置，已保留原文件。请先核对备份和后台服务。")
            if version != VERSION:
                return "upgrade"
            marker = self.store/"fresh-v1"
            if exists(marker):
                need(marker.is_file() and private(marker) and marker.read_bytes()==b"1\n", "安装记录异常，已保留原文件。")
            if exists(marker) and not self.registered():
                need(private(self.agent) and plistlib.loads(self.agent.read_bytes())==self.job(),
                     "已有后台任务与安装记录不匹配，无法继续。")
                return "resume"
            return "installed"
        need(not any(exists(p) for p in (self.base,self.store,self.agent)) and
             not any(self.agent.parent.glob("local.claudemuse.*.plist")) and
             not any(self.agent.parent.glob("local.routebar.*.plist")) and not self.registered(),
             "发现原有配置或登录任务。为保护现有分流，已停止新建。")
        return "new"

    def bridge_free(self):
        result = run("/usr/bin/pgrep", "-x", "ProxyBridge")
        need(result.returncode == 1, "请先正常退出正在运行的 ProxyBridge。不会接管其他分流服务。")

    def start(self):
        need(not self.registered(), "已存在后台任务。")
        result = run("/bin/launchctl", "bootstrap", DOMAIN, str(self.agent))
        need(result.returncode == 0 and self.registered(),
             "后台任务未能加载。已保留安装文件，请检查「登录项与扩展」后重新打开安装器继续。")

    def stage(self, work):
        target = work/"RouteBar.app"
        need(run("/usr/bin/ditto", str(self.app), str(target), timeout=100).returncode == 0,
             "复制应用失败，请检查磁盘空间。")
        verify(target)
        meta = plistlib.loads((target/"Contents/Info.plist").read_bytes())
        need(meta.get("CFBundleIdentifier")==APP_ID and meta.get("CFBundleShortVersionString")==VERSION,
             "应用版本与安装器不匹配。")
        need(os.access(target/"Contents/Resources/Python/bin/python3", os.X_OK), "缺少内置 Python。")
        return target

    def upgrade(self, staged):
        # No stop, restart or writes to either network configuration directory.
        need(run("/usr/bin/pgrep", "-x", "RouteBar").returncode == 1,
             "请先从菜单栏退出旧版 RouteBar，再点重试。后台分流将继续运行。")
        # Validate using only the verified release code. Never run the installed guard.
        try:
            validator = staged/"Contents/Resources/Backend/stage_routes.py"
            paired = runpy.run_path(str(validator))["paired"]
            paired((self.base/"apps.pbprofile").read_bytes(), (self.base/"bridge.py").read_text())
        except Exception:
            raise Problem("现有规则与守护不匹配或版本过早，已保留原应用和配置。请核对同一批次的备份。") from None
        folder = self.home/"Library/Application Support/RouteBar/Backups"
        folder.mkdir(mode=0o700,exist_ok=True)
        need(private(folder), "无法安全备份旧版应用。")
        saved = Path(tempfile.mkdtemp(prefix="app-"+time.strftime("%Y%m%d-"),dir=folder))/"RouteBar.app"
        self.dest.rename(saved)
        try:
            staged.rename(self.dest)
        except BaseException:
            if not exists(self.dest):
                saved.rename(self.dest)
            raise

    def files(self, staged, work):
        sys.path.insert(0,str(staged/"Contents/Resources/Backend"))
        import fresh_bridge
        import stage_routes
        raw, guard = fresh_bridge.render()
        stage_routes.paired(raw,guard)
        verify(staged)
        base,store = work/"ClaudeMuseNetwork",work/"RouteBar"
        base.mkdir(mode=0o700)
        (store/"Runtime").mkdir(mode=0o700,parents=True)
        (base/"apps.pbprofile").write_bytes(raw)
        (base/"bridge.py").write_text(guard)
        (base/"paused.json").write_text("{}\n")
        core=store/"Runtime/mihomo"
        shutil.copyfile(staged/"Contents/Helpers/mihomo",core)
        core.chmod(0o700)
        verify(core)
        (store/"fresh-v1").write_text("1\n")
        plist = work/self.agent.name
        plist.write_bytes(plistlib.dumps(self.job()))
        return [(staged,self.dest),(base,self.base),(store,self.store),(plist,self.agent)]

    def apply(self, mode):
        need(self.preflight()==mode, "安装环境发生变化，请重新检查。")
        verify(self.app)
        if mode=="installed":
            return
        if mode=="resume":
            self.bridge_free()
            need(check_bridge(), "未找到原 ProxyBridge 安装，请先恢复。")
            self.start()
            return
        self.dest.parent.mkdir(mode=0o700,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.dest.parent,prefix=".routebar-") as temp:
            work=Path(temp)
            staged=self.stage(work)
            if mode=="upgrade":
                self.upgrade(staged)
                return
            need(mode=="new", "未知安装模式。")
            self.bridge_free()
            pairs=self.files(staged,work)
            if not check_bridge():
                install_bridge(self.pkg)
            self.bridge_free()
            need(self.preflight()=="new", "原配置已发生变化，取消创建。")
            self.support.mkdir(mode=0o700,parents=True,exist_ok=True)
            self.agent.parent.mkdir(mode=0o700,exist_ok=True)
            done=[]
            try:
                for source,target in pairs:
                    need(not exists(target), "目标位置已有文件，已停止。")
                    source.rename(target)
                    done.append((source,target))
            except BaseException:
                for source,target in reversed(done):
                    target.rename(source)
                raise
            # A denied background item is resumable. Never delete files under a live service.
            self.start()


def main():
    os.umask(0o077)
    root=Path(__file__).resolve().parent
    setup=Setup(Path.home(),root.parent/"Helpers/RouteBar.app",root/"ProxyBridge.pkg")
    try:
        action,=sys.argv[1:]
        if action=="check":
            mode=setup.preflight()
            if mode=="new":
                check_bridge()
                setup.bridge_free()
        else:
            need(action in ("new","resume","installed","upgrade"),"未知安装操作。")
            lockpath = Path(tempfile.gettempdir())/("local.routebar.setup-"+str(os.getuid())+".lock")
            fd = os.open(lockpath, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "a") as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                setup.apply(action)
            mode="done"
        print(json.dumps({"mode":mode,"message":""}))
    except Exception as exc:
        msg=str(exc) if isinstance(exc,Problem) else "未完成安装。请核对文件权限、磁盘空间和系统后台项目，再重试。"
        print(json.dumps({"mode":"error","message":msg}))
        return 1
    return 0


if __name__=="__main__":
    sys.exit(main())
