"""Build-time only. Prepare the relocatable, offline Apple Silicon runtime."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


RELEASE = "20261215"
VERSION = "3.12.16"
ARCHIVE = f"cpython-{VERSION}+{RELEASE}-aarch64-apple-darwin-pgo+lto-full.tar.zst"
URL = ("https://github.com/astral-sh/python-build-standalone/releases/download/"
       + RELEASE + "/" + ARCHIVE.replace("+", "%2B"))
SHA256 = "048c169011966390a1532ff083434b22a8e2fbbf8d70d8a315f4ed1b65152ba2"
CACHE = Path(__file__).resolve().parents[1] / "build/PythonCache"
NOTICE = "RouteBar bundled CPython\n"


def verified(path):
    if path.is_symlink() or not path.is_file():
        return False
    digest = hashlib.sha256()
    with path.open("rb") as fp:
        for part in iter(lambda: fp.read(1024 * 1024), b""):
            digest.update(part)
    return digest.hexdigest() == SHA256


def download():
    CACHE.mkdir(parents=True, exist_ok=True)
    archive = CACHE / ARCHIVE
    if not verified(archive):
        with tempfile.TemporaryDirectory(dir=CACHE) as folder:
            tmp = Path(folder) / "payload"
            subprocess.run(["/usr/bin/curl", "-qfsSL", "--proto", "=https",
                            "--proto-redir", "=https", "--max-time", "180",
                            "--retry", "2", "-o", str(tmp), URL], check=True)
            if not verified(tmp):
                raise SystemExit("CPython SHA-256 校验失败。")
            os.replace(tmp, archive)
    return archive


def extract(archive, folder):
    # The full distribution includes dependency notices. The executable links
    # libpython statically. Keep its original signature and stdlib extensions.
    omit = ("site-packages*", "config-3.12-darwin*", "test/*", "ensurepip*",
            "idlelib*", "tkinter*", "turtledemo*", "lib-dynload/_tkinter.*",
            "lib-dynload/_test*", "lib-dynload/_xxtest*", "lib-dynload/xxsubtype*")
    subprocess.run(["/usr/bin/tar", "-xf", str(archive), "-C", str(folder),
                    "--exclude=*/__pycache__/*",
                    *("--exclude=*/lib/python3.12/" + pat for pat in omit),
                    "python/licenses", "python/install/bin/python3.12",
                    "python/install/lib/python3.12"], check=True)
    runtime = folder / "python/install"
    (runtime / "bin/python3.12").rename(runtime / "bin/python3")
    (folder / "python/licenses").rename(runtime / "licenses")
    (runtime / "NOTICE.txt").write_text(
        NOTICE + f"Python {VERSION} · Astral python-build-standalone {RELEASE}\n"
        f"Source archive: {URL}\nSHA-256: {SHA256}\n"
        "See licenses/ for the original Python and third-party notices.\n"
        "Runtime subset without pip, IDLE, Tk, developer headers or test suite.\n",
        encoding="utf-8")
    if not (runtime / "licenses/LICENSE.cpython.txt").is_file():
        raise SystemExit("未找到 CPython 许可文件。")
    for binary in [runtime / "bin/python3", *runtime.glob("lib/python3.12/lib-dynload/*.so")]:
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(binary)], check=True)
    return runtime


def smoke_test(runtime):
    check = """
import ctypes, fcntl, hashlib, ipaddress, json, os, plistlib, select, socket
import ssl, subprocess, sys, tempfile, tomllib, xml.parsers.expat, zlib
from importlib.util import find_spec
assert os.path.samefile(sys.prefix, sys.argv[1])
assert sys.version.split()[0] == sys.argv[2]
assert find_spec('pip') is None and find_spec('idlelib') is None
assert subprocess.check_output(['/usr/bin/true']) == b''
"""
    subprocess.run([str(runtime / "bin/python3"), "-IBu", "-c", check,
                    str(runtime), VERSION], check=True, env={"PATH": "/usr/bin:/bin"})


def bundle(dest):
    if not shutil.which("zstd"):
        raise SystemExit("构建机需要 zstd，请先安装后再试。")
    if dest.is_symlink() or (dest.exists() and (
            not (dest / "NOTICE.txt").is_file() or
            not (dest / "NOTICE.txt").read_text(encoding="utf-8").startswith(NOTICE))):
        raise SystemExit("拒绝替换未知目录，请指定新的 Python 构建目录。")
    archive = download()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".python-runtime-", dir=dest.parent) as tmp:
        scratch = Path(tmp)
        runtime = extract(archive, scratch)
        smoke_test(runtime)
        old = scratch / "prior"
        if dest.exists():
            dest.rename(old)
        try:
            runtime.rename(dest)
            smoke_test(dest)
        except BaseException:
            if dest.exists():
                dest.rename(runtime)
            if old.exists():
                old.rename(dest)
            raise
    print(f"已验证内置 CPython {VERSION} arm64 运行环境。")


if __name__ == "__main__":
    os.umask(0o077)
    if len(sys.argv) != 2:
        raise SystemExit("Usage: Tools/bundle-python.sh <app>/Contents/Resources/Python")
    bundle(Path(sys.argv[1]).absolute())
