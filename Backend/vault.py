"""Local Keychain-backed encryption for RouteBar JSON. No plaintext fallback.

The application and the independently installed lane workers use the same
signed helper. Only a key fingerprint, never the key, is sent to Python.
"""
import base64
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile

_ROOT = Path.home() / "Library/Application Support/RouteBar"
_LIMIT = 32 * 1024 * 1024
_MESSAGE = "无法使用本机钥匙串或验证密文。请检查钥匙串授权与原有密钥。"


class VaultError(ValueError):
    def __init__(self):
        super().__init__(_MESSAGE)


def _helper():
    folder = Path(__file__).resolve().parent
    if folder.name == "Backend":
        # Never silently use a different app's helper when a bundle is incomplete.
        if folder.parent.name != "Resources" or folder.parent.parent.name != "Contents":
            return None  # Source checkout, not an installed package.
        return folder.parent.parent / "Helpers/RouteBarVault"
    return Path.home() / "Applications/RouteBar.app/Contents/Helpers/RouteBarVault"


def available():
    """Presence only. A present helper can still be denied access by the OS."""
    try:
        path = _helper()
        if path is None:
            return False
        meta = path.lstat()
        return (stat.S_ISREG(meta.st_mode) and meta.st_uid in (0, os.getuid())
                and not meta.st_mode & 0o022 and os.access(path, os.X_OK))
    except OSError:
        return False


def _pinned():
    _ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = _ROOT.lstat()
    if (not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.getuid()
            or directory.st_mode & 0o077):
        raise VaultError()
    try:
        fd = os.open(_ROOT / "vault-id", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        meta = os.fstat(fd)
        if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid()
                or meta.st_mode & 0o077 or meta.st_size != 32):
            raise VaultError()
        return stream.read(33)


def _pin(identity):
    """Atomically publish the first fingerprint. Never replace an existing one."""
    fd, temp = tempfile.mkstemp(dir=_ROOT)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(identity)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temp, _ROOT / "vault-id")
        except FileExistsError:
            pass
    finally:
        Path(temp).unlink(missing_ok=True)
    if _pinned() != identity:
        raise VaultError()


def _transform(action, payload, purpose):
    if not available():
        raise VaultError()
    request = b""
    if action != "--authorize":
        if not isinstance(purpose, str) or not 1 <= len(purpose.encode()) <= 512:
            raise VaultError()
        if len(payload) > _LIMIT + (28 if action == "open" else 0):
            raise VaultError()
        aad = purpose.encode()
        request = len(aad).to_bytes(2, "big") + aad + payload
    previous = _pinned()
    # "open" and "--authorize" only read keys, even if the local marker is lost.
    if action == "seal" and previous is None:
        action = "initial-seal"
    result = subprocess.run([str(_helper()), action], input=request, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin"},
                            timeout=90 if action == "--authorize" else 10)
    # The combined AES-GCM representation adds a 12-byte nonce and 16-byte tag.
    output_size = 0 if action == "--authorize" else len(payload) + (-28 if action == "open" else 28)
    if result.returncode or output_size < 0 or len(result.stdout) != 32 + output_size:
        raise VaultError()
    identity, data = result.stdout[:32], result.stdout[32:]
    if previous is not None and identity != previous:
        raise VaultError()
    if previous is None:
        _pin(identity)
    return data


def authorize():
    """For an explicit UI action only. Never invoked by workers or on a timer."""
    try:
        _transform("--authorize", b"", "")
    except (OSError, subprocess.SubprocessError, ValueError):
        raise VaultError() from None


def is_sealed(obj):
    # Treat broken and unknown versions as envelopes, so open_sealed rejects
    # them instead of allowing a caller to parse them as legacy plaintext.
    return isinstance(obj, dict) and "routebarVault" in obj


def seal(obj, purpose):
    try:
        data = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        encrypted = _transform("seal", data, purpose)
        return {"routebarVault": 1, "payload": base64.b64encode(encrypted).decode("ascii")}
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, RecursionError, OverflowError):
        raise VaultError() from None


def open_sealed(envelope, purpose):
    try:
        if (not is_sealed(envelope) or set(envelope) != {"routebarVault", "payload"}
                or type(envelope["routebarVault"]) is not int or envelope["routebarVault"] != 1
                or not isinstance(envelope["payload"], str) or len(envelope["payload"]) > 45 * 1024 * 1024):
            raise VaultError()
        packed = base64.b64decode(envelope["payload"], validate=True)
        return json.loads(_transform("open", packed, purpose))
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, RecursionError, OverflowError):
        raise VaultError() from None
