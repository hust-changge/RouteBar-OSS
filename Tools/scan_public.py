#!/usr/bin/env python3
"""Offline preflight for the Git index and working tree. Never print paths or matches."""
import hashlib
import ipaddress
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 4 * 1024 * 1024
# Replace a hash only after reviewing the displayed image and metadata for personal data.
DEMO_IMAGES = {
    "protection.png": "c856d3d68c10e779a83ae4e4244bd0cec084ba75d3d60274a266e1582dca06c2",
    "standby.png": "0e165d38c4268aba5a95de631379ffcfa683601b5165ea55063c913e966325a2",
    "apps-dark.png": "e45434a1fee6845456f582562e0a27e448d889f54a3a93103dd0c3d7aaf21273",
    "apps.png": "250f8d59ca5ef245555fe603ec0f838b298dac026421478f64adda27833d770b",
    "chain.png": "4017385b06fc951aa72c6b532c7df9c0b0f43465fd5f0ba297e3a0630edbd153",
    "global.png": "45b6692621ccbcd1b6f6bdcf5e946dc6fc2a65cd74652395a8fd23a5c6789694",
    "health.png": "a83ef7f4e13974d56d37586a4d3760030fbd73d31e172ef2e105f71e00434db9",
    "import.png": "671162f82a0d44584900d8dadce9f36d3a6b997f6ec0a97631b035f3cd0728e8",
    "install.png": "405f8383e78f8bdceecb1fff177883e7cb0a7eb958af9fce08017be65256ef6a",
    "mcp.png": "e1d871734f75f0e7a1802ccc994d27e66187867bfd2b63143c41beb21edc40a2",
    "menu.png": "35e9d84beab28ed28cc67adf54c280b5a34c369ead8c0437d95a79ea62cf13a2",
    "permission.png": "a08d0cc2ac5a363e7cd00f679456a06d4a1dce497e4223bfa591320d1f4e0c09",
    "routebar.png": "14bde28c4fd827b654452bb90fd61077336301af5db65acf83d7c740f25113ea",
    "routes.png": "6ed97e16c33a0c03673f1f645de2c9bbc430eba3a7538576d65df08b804dd50f",
    "subscriptions.png": "7afe016234be118d133b0ce26f87f6c7ba1e296ae29cd66ab04763e8535f1bc7",
    "welcome.png": "887030340c001850dd149c45a1869afa063b47083523d347fd7cec1ed0542bd6",
}
LOCAL = re.compile(r"/(?:Users|home)/(?!YOUR_NAME(?:/|$))[\w.-]+", re.I)
EMAIL = re.compile(r"[\w.%+-]+@([\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,})")
ADDRESS = re.compile(r"(?<!\d)(?:\d{1,3}\.){3}\d{1,3}(?!\d)")
URL = re.compile(r"""\b(?:https?|socks5h?|anytls|ssr?|vmess|vless|trojan|hysteria2|hy2)://(?!{)[^\s<>'"()]+""", re.I)
FEED = re.compile(r"(?:[?&](?:token|access_token|auth|key|password|secret)=|/subscribe/|/client/subscribe\b)", re.I)
SERVER = re.compile(r"""(?:^|[\s{,'"])server['"]?\s*(?::\s*['"]?|=\s*['"])([\w-]+(?:\.[\w-]+)+)""", re.I)
CREDENTIAL = re.compile(
    r"""(?:^|[\s,{])['"]?(?:password|passwd|secret|token|uuid|username|obfs-password)['"]?\s*[:=]\s*['"](?!,\s*['"])([^'"]+)['"]"""
    r"""|^\s*(?:password|username|passwd|secret|token|uuid):\s*([^'"\s]+)""", re.I)
SAMPLE_VALUES = {"legacy", "test-only", "unused", "demo", "fake", "fake-secret", "demo-secret", "hidden",
                 "demo-password", "another-test-password", "demo-pass", "demo-user", "demo-obfs",
                 "00000000-0000-4000-8000-000000000001"}
# DNS resolver IPs and parser test values in the existing offline test suite.
TEST_IPS = {"1.1.1.1", "1.1.1.2", "1.2.3.4", "8.8.8.8", "8.8.4.4"}


def fixture(host):
    return host.lower().rstrip(".").endswith((".example", ".invalid", ".test", ".example.com"))


def check_line(line, test=False):
    line = unquote(line.replace(r"\/", "/"))
    if LOCAL.search(line):
        return "personal path"
    if any(not fixture(host) for host in EMAIL.findall(line)):
        return "email address"
    for raw in ADDRESS.findall(line):
        try:
            ip = ipaddress.IPv4Address(raw)
        except ValueError:
            continue
        if ip.is_global and not ip.is_multicast and not (test and raw in TEST_IPS):
            return "public IPv4"
    for raw in URL.findall(line):
        try:
            u = urlsplit(raw)
            if fixture(u.hostname or ""):
                continue
            if u.scheme not in ("http", "https") or u.username is not None or FEED.search(raw):
                return "proxy or subscription URL"
        except ValueError:
            return "malformed URL"
    for host in SERVER.findall(line):
        if not fixture(host) and not ADDRESS.fullmatch(host):
            return "proxy server"
    for quoted, bare in CREDENTIAL.findall(line):
        value = quoted or bare
        if value != "check" and not (test and value in SAMPLE_VALUES):
            return "literal credential"
    return None


def allowed(path):
    if check_line(path.as_posix()):
        return False
    if path.as_posix() in {".gitignore", "LICENSE", ".github/workflows/security.yml"}:
        return True
    if path.parent == Path("docs/images") and path.name in DEMO_IMAGES:
        return True
    if path.parent != Path(".") and path.parts[0] not in {"Backend", "Installer", "Sources", "Tests", "Tools", "docs"}:
        return False
    return path.suffix in {".md", ".py", ".sh", ".swift", ".txt"}


def inspect(path, data):
    if path.suffix == ".png":
        if hashlib.sha256(data).hexdigest() != DEMO_IMAGES.get(path.name):
            return "unreviewed image"
        return None
    if b"\0" in data:
        return "binary"
    test = path.parts[0] == "Tests" or path.as_posix() == "Tools/scan_public.py"
    for number, line in enumerate(data.decode("utf-8").splitlines(), 1):
        rule = check_line(line, test=test)
        if rule:
            return f"{rule}, line {number}"
    return None


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, stderr=subprocess.DEVNULL)


def entries(root):
    for row in git(root, "ls-files", "--stage", "-z").split(b"\0")[:-1]:
        meta, name = row.split(b"\t", 1)
        mode, oid, stage = meta.split()
        if mode not in (b"100644", b"100755") or stage != b"0":
            raise ValueError("invalid index")
        yield "index", Path(os.fsdecode(name)), oid.decode("ascii")
    for name in git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split(b"\0")[:-1]:
        yield "worktree", Path(os.fsdecode(name)), None


def scan(root=ROOT):
    failed = False
    count = 0
    try:
        for count, (area, path, oid) in enumerate(entries(root), 1):
            if not allowed(path):
                rule = "forbidden file"
            elif oid:
                if int(git(root, "cat-file", "-s", oid)) > LIMIT:
                    raise ValueError("oversize")
                rule = inspect(path, git(root, "cat-file", "blob", oid))
            else:
                target = root / path
                if any((root / part).is_symlink() for part in (*path.parents, path)):
                    raise ValueError("symlink")
                if not target.exists():  # An unstaged deletion. Index was checked above.
                    continue
                if not target.is_file() or target.stat().st_size > LIMIT:
                    raise ValueError("invalid file")
                rule = inspect(path, target.read_bytes())
            if rule:
                print(f"Blocked {area} entry #{count} ({rule})", file=sys.stderr)
                failed = True
    except (OSError, ValueError, subprocess.CalledProcessError):
        print(f"Scan incomplete near entry #{count}. Check Git, file type, size and encoding.", file=sys.stderr)
        return 2
    if not count or failed:
        return 1
    print(f"Public file checks passed ({count} entries across index and worktree).")
    return 0


if __name__ == "__main__":
    sys.exit(scan())
