"""Install only RouteBar's stdio registrations on this Mac (Python 3.11+)."""
import copy
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import tomllib

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"Backend"))
import mcp_settings as access


def check(ok,msg):
    if not ok:
        raise RuntimeError(msg)


def merge(name,old):
    """Verify semantic identity of every previous value; preserve original formatting."""
    text=old.decode("utf-8")
    codex=name=="Codex"
    decode=tomllib.loads if codex else json.loads
    key="mcp_servers" if codex else "mcpServers"
    original=decode(text)
    services=original.get(key,{})
    check(not any(k.casefold()=="routebar" for k in services),"同名服务已存在，未覆盖")
    entry={"command":access.COMMAND,"args":access.ARGS}
    if codex:
        entry.update(startup_timeout_sec=15,tool_timeout_sec=120)
    if name=="Claude Code":
        entry["type"]="stdio"
    expected=copy.deepcopy(original)
    expected.setdefault(key,{})["routebar"]=entry
    if codex:
        appendix="\n\n[mcp_servers.routebar]\n"+"".join(
            f"{k} = {json.dumps(v,ensure_ascii=False)}\n" for k,v in entry.items())
        result=text+appendix
    else:
        line=json.dumps(entry,ensure_ascii=False)
        if key not in original:
            i=text.index("{")+1
            result=text[:i]+'\n  "mcpServers": {"routebar": '+line+'}'+("," if original else "")+text[i:]
        else:
            for m in re.finditer(r'"mcpServers"\s*:\s*\{',text):
                i=m.end()
                candidate=text[:i]+'\n    "routebar": '+line+("," if services else "")+text[i:]
                try:
                    if decode(candidate)==expected:
                        result=candidate
                        break
                except ValueError:
                    continue
            else:
                raise RuntimeError("无法无损更新客户端配置")
    check(decode(result)==expected,"客户端配置校验失败")
    return result.encode("utf-8")


def replace(path,old,new):
    fd,tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as out:
            out.write(new)
            out.flush()
            os.fsync(out.fileno())
        check(not path.is_symlink() and path.read_bytes()==old,"客户端文件发生变化，请重试")
        os.replace(tmp,path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def connect(backup):
    check(access.ENTRY.is_file(),"请先安装新版 RouteBar")
    backup.mkdir(mode=0o700,parents=True,exist_ok=False)
    changes=[]
    for name,path in access.CLIENTS.items():
        if access.registered(name,path):
            continue
        check(path.is_file() and not path.is_symlink() and path.stat().st_uid==os.getuid(),
              "无法确认客户端配置文件归属")
        old=path.read_bytes()
        new=merge(name,old)
        (backup/path.name).write_bytes(old)
        changes.append((name,path,old,new))
    written=[]
    try:
        for name,path,old,new in changes:
            replace(path,old,new)
            written.append((name,path,old,new))
            check(access.registered(name,path),"客户端登记回读失败")
            print(name,"registered",flush=True)
    except BaseException:
        for name,path,old,new in reversed(written):
            if path.read_bytes()==new:
                replace(path,new,old)
        raise


if __name__=="__main__":
    os.umask(0o077)
    try:
        if sys.argv[1:]==["--connect"]:
            base=access.STORE/"Backups"/time.strftime("clients-%Y%m%d-%H%M%S")
            connect(base)
            print("backup",base.name)
        else:
            for name,path in access.CLIENTS.items():
                if not access.registered(name,path):
                    merge(name,path.read_bytes())
                    print(name,"ready to connect")
                else:
                    print(name,"registered")
    except Exception as exc:
        print(str(exc) if isinstance(exc,RuntimeError) else "未能安全更新客户端配置。")
        sys.exit(1)
