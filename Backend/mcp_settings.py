"""Local MCP access policy, separate from connection and subscription credentials."""
import json
import os
from pathlib import Path
import re
import stat
import tempfile

STORE = Path.home() / "Library/Application Support/RouteBar"
POLICY = STORE / "mcp-access.json"
ENTRY = Path.home() / "Applications/RouteBar.app/Contents/Resources/Backend/routebar_mcp.py"
PYTHON = ENTRY.parents[1]/"Python/bin/python3"
COMMAND = str(PYTHON) if PYTHON.is_file() and os.access(PYTHON, os.X_OK) else "/usr/bin/python3"
ARGS = ["-IBu",str(ENTRY)]
CLIENTS = {
    "Codex": Path.home()/".codex/config.toml",
    "Claude Desktop": Path.home()/"Library/Application Support/Claude/claude_desktop_config.json",
    "Claude Code": Path.home()/".claude.json",
}


def settings():
    # No implicit access on a missing policy, permission change or damaged file.
    try:
        for path,check in ((STORE,stat.S_ISDIR),(POLICY,stat.S_ISREG)):
            info=path.lstat()
            if not check(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:
                return False,"read"
        if info.st_size>1024:
            return False,"read"
        value=json.loads(POLICY.read_bytes())
        if value["enabled"] is True and value["mode"] in ("read","control"):
            return True,value["mode"]
    except (KeyError,ValueError,TypeError,OSError):
        pass
    return False,"read"


class _Issue(ValueError):
    """Static policy messages suitable for display."""


def configure(enabled,mode):
    if type(enabled) is not bool or mode not in ("read","control"):
        raise _Issue("无效的 MCP 设置。")
    STORE.mkdir(mode=0o700,parents=True,exist_ok=True)
    if STORE.is_symlink() or STORE.stat().st_uid!=os.getuid() or STORE.stat().st_mode & 0o077:
        raise _Issue("请检查 RouteBar 目录权限。")
    value=dict(enabled=enabled,mode=mode if enabled else "read")
    fd,tmp=tempfile.mkstemp(dir=STORE)
    try:
        with os.fdopen(fd,"w") as out:
            json.dump(value,out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp,POLICY)
    finally:
        Path(tmp).unlink(missing_ok=True)
    if settings()!=(enabled,value["mode"]):
        raise _Issue("无法验证 MCP 设置。")
    return "MCP 已关闭。" if not enabled else ("MCP 只读模式已开启。" if mode=="read" else "MCP 操作模式已开启。")


def _codex(text):
    try:
        import tomllib
    except ImportError:
        # macOS Python 3.9. Recognize just our explicit table and JSON-style TOML values.
        match=re.search(r"(?ms)^\s*\[mcp_servers\.routebar\][ \t]*\n(.*?)(?=^\s*\[|\Z)",text)
        if not match:
            return {}
        table=match.group(1)
        data={}
        for key in ("command","args","enabled"):
            item=re.search(r"(?m)^[ \t]*"+key+r"\s*=\s*",table)
            if item:
                data[key]=json.JSONDecoder().raw_decode(table[item.end():])[0]
        return data
    return tomllib.loads(text).get("mcp_servers",{}).get("routebar",{})


def registered(name,path):
    # Read only for the management UI. Never send the config, env or other entries to MCP.
    try:
        if path.stat().st_size>16*1024*1024 or path.is_symlink():
            return False
        if name=="Codex":
            service=_codex(path.read_text())
        else:
            service=json.loads(path.read_bytes()).get("mcpServers",{}).get("routebar",{})
        return (service.get("enabled",True) is True and service.get("disabled",False) is False and
                service.get("type","stdio")=="stdio" and service.get("command") in (COMMAND, "/usr/bin/python3") and
                service.get("args")==ARGS)
    except (OSError,ValueError,AttributeError,KeyError,TypeError,RecursionError):
        return False


def view():
    enabled,mode=settings()
    return dict(enabled=enabled,mode=mode,
                clients=[name for name,path in CLIENTS.items() if registered(name,path)])
