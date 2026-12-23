"""Local newline-delimited MCP for handshake and per-request metadata clients.

Only the main loop writes protocol traffic. Calls run serially on one worker so
long probes don't block ping, cancellation or tool permission notifications.
"""
import concurrent.futures
import json
import math
import os
import re
import select
import sys
import time

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
INFO = {"name": "routebar", "version": "2.5.1"}
CAPABILITIES = {"tools": {"listChanged": True}}
PREFIX = "io.modelcontextprotocol/"
SUB = PREFIX + "subscriptionId"
MAX_LINE = 256 * 1024
MAX_PENDING = 16
POLL = 1.0


class ToolError(Exception):
    """Only raise this with a reviewed, non-sensitive user-facing message."""


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _send(data):
    stream = sys.stdout.buffer
    stream.write(_json(dict(data, jsonrpc="2.0")).encode("utf-8") + b"\n")
    stream.flush()


def _error(request_id, code, message, **detail):
    _send(dict(id=request_id, error=dict(code=code, message=message, **detail)))


def _result(request_id, result, revision):
    if revision == MODERN:
        result = dict(result, resultType="complete")
    _send(dict(id=request_id, result=result))


def _failure(message):
    return dict(isError=True, content=[dict(type="text", text=message)])


def _settings(backend):
    try:
        enabled, mode = backend.settings()
        if enabled is True and mode in ("read", "control"):
            return mode
    except Exception:
        pass
    return None


def _invoke(backend, name, args, revision, mode):
    try:
        # A queued request must never inherit a subsequent increase in privileges.
        if mode is None or _settings(backend) != mode:
            raise ToolError("RouteBar 权限已变化，请刷新工具列表。")
        response = backend.call(name, args)
        if not isinstance(response, dict):
            raise TypeError()
        text = _json(response)
        text.encode("utf-8")  # reject unpaired surrogates before writing to the pipe
        result = dict(content=[dict(type="text", text=text)], isError=False)
        if revision not in ("2024-11-05", "2025-03-26"):
            result["structuredContent"] = response
        return result
    except ToolError as exc:
        return _failure(str(exc))
    except Exception:
        return _failure("RouteBar 未能完成操作，请检查菜单栏中的服务状态。")


def _reject_constant(_):
    raise ValueError()


def _integer(value):
    # Bound decimal conversion work on the system-provided Python 3.9.
    if len(value) > 128:
        raise ValueError()
    return int(value)


def _number(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError()
    return number


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError()
    return result


class _Session:
    def __init__(self, backend, pool):
        self.backend, self.pool = backend, pool
        self.legacy = None
        self.ready = False
        self.subscriptions = {}
        self.calls = {}
        self.mode = _settings(backend)
        self.next_poll = 0

    def tick(self, closing=False):
        now = time.monotonic()
        if not closing and (self.ready or self.subscriptions) and now >= self.next_poll:
            self.next_poll = now + POLL
            current = _settings(self.backend)
            if current != self.mode:
                self.mode = current
                method = "notifications/tools/list_changed"
                if self.ready:
                    _send(dict(method=method))
                for rid, notify in self.subscriptions.items():
                    if notify:
                        _send(dict(method=method, params={"_meta": {SUB: rid}}))
        for rid, (future, revision, mode) in list(self.calls.items()):
            if future.done():
                del self.calls[rid]
                if _settings(self.backend) != mode:
                    value = _failure("RouteBar 权限已变化，请刷新工具列表并检查操作结果。")
                else:
                    value = future.result()
                _result(rid, value, revision)

    def notification(self, method, params):
        if method == "notifications/initialized" and self.legacy:
            self.ready = True
        if method == "notifications/cancelled":
            rid = params.get("requestId")
            if type(rid) in (str, int):
                self.subscriptions.pop(rid, None)
                job = self.calls.pop(rid, None)
                if job:
                    # Never forcibly interrupt an active settings transaction.
                    job[0].cancel()

    def request(self, rid, method, params):
        if rid in self.calls or rid in self.subscriptions:
            return _error(rid, -32600, "Duplicate active request ID")
        meta = params.get("_meta", {})
        if not isinstance(meta, dict):
            return _error(rid, -32602, "Invalid metadata")
        if method == "initialize":
            requested = params.get("protocolVersion")
            if not isinstance(requested, str) or self.legacy:
                return _error(rid, -32602, "Invalid initialization")
            self.legacy = requested if requested in LEGACY else LEGACY[0]
            return _result(rid, dict(protocolVersion=self.legacy, capabilities=CAPABILITIES,
                                     serverInfo=INFO), self.legacy)
        revision = self.legacy
        if PREFIX + "protocolVersion" in meta:
            revision = meta[PREFIX + "protocolVersion"]
            if not isinstance(revision, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", revision):
                return _error(rid, -32602, "Invalid protocol version")
            if revision != MODERN:
                return _error(rid, -32022, "Unsupported protocol version",
                              data=dict(requested=revision, supported=[MODERN, *LEGACY]))
            if not (isinstance(meta.get(PREFIX+"clientInfo"), dict)
                    and isinstance(meta.get(PREFIX+"clientCapabilities"), dict)):
                return _error(rid, -32602, "Missing required client metadata")
        if method == "ping":
            return _result(rid, {}, revision)
        if not revision:
            return _error(rid, -32600, "Initialize or provide MCP request metadata")
        if method == "server/discover" and revision == MODERN:
            return _result(rid, dict(supportedVersions=[MODERN,*LEGACY], capabilities=CAPABILITIES,
                                     ttlMs=0,cacheScope="private",
                                     _meta={PREFIX+"serverInfo": INFO}), revision)
        if method == "subscriptions/listen" and revision == MODERN:
            filters = params.get("notifications")
            if not isinstance(filters, dict) or len(self.subscriptions) >= MAX_PENDING:
                return _error(rid, -32602, "Invalid subscription")
            self.subscriptions[rid] = active = filters.get("toolsListChanged") is True
            _send(dict(method="notifications/subscriptions/acknowledged",
                       params={"_meta": {SUB: rid}, "notifications": {"toolsListChanged": True} if active else {}}))
            return
        if method not in ("tools/list", "tools/call"):
            return _error(rid, -32601, "Method not found")
        mode = _settings(self.backend)
        tools = self.backend.tools() if mode else []
        if method == "tools/list":
            if params.get("cursor") not in (None, ""):
                return _error(rid, -32602, "Invalid cursor")
            # Do not cache permission-dependent tool lists across modes.
            policy = dict(ttlMs=0,cacheScope="private") if revision == MODERN else {}
            return _result(rid, dict(tools=tools,**policy), revision)
        name, args = params.get("name"), params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(args, dict):
            return _error(rid, -32602, "Invalid tool arguments")
        if not mode:
            return _result(rid, _failure("RouteBar MCP 已关闭，请检查菜单栏设置。"), revision)
        if not any(t["name"] == name for t in tools):
            return _error(rid, -32602, "Unknown or unavailable tool")
        if len(self.calls) >= MAX_PENDING:
            return _result(rid, _failure("请求过多，请稍后重试。"), revision)
        future = self.pool.submit(_invoke, self.backend, name, args, revision, mode)
        self.calls[rid] = (future, revision, mode)

    def line(self, raw):
        try:
            msg = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant,
                             object_pairs_hook=_object, parse_int=_integer, parse_float=_number)
        except (ValueError, RecursionError):
            return _error(None, -32700, "Parse error")
        if (not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0"
                or not isinstance(msg.get("method"), str) or "result" in msg or "error" in msg):
            return _error(None, -32600, "Invalid request")
        params, method = msg.get("params", {}), msg["method"]
        if "id" not in msg:
            if isinstance(params, dict):
                self.notification(method, params)
            return
        rid = msg["id"]
        if type(rid) not in (str, int) or (isinstance(rid, str) and re.search(r"[\ud800-\udfff]", rid)):
            return _error(None, -32600, "Invalid request ID")
        if not isinstance(params, dict):
            return _error(rid, -32602, "Invalid parameters")
        try:
            self.request(rid, method, params)
        except Exception:
            _error(rid, -32603, "Internal error")


def serve(backend):
    """Serve exactly one stdio client. Ignore truncated final frames on EOF."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        session = _Session(backend, pool)
        buf, oversized = bytearray(), False
        fd = sys.stdin.fileno()
        try:
            while True:
                session.tick()
                timeout = 0.04 if session.calls else POLL
                if not select.select([fd], [], [], timeout)[0]:
                    continue
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                fragments = chunk.split(b"\n")
                for idx, piece in enumerate(fragments):
                    if len(buf) + len(piece) > MAX_LINE:
                        oversized = True
                    if not oversized:
                        buf.extend(piece)
                    if idx == len(fragments)-1:
                        continue
                    if oversized:
                        _error(None, -32600, "Request too large")
                    elif buf.strip():
                        session.line(buf)
                    buf.clear()
                    oversized = False
            while session.calls:
                concurrent.futures.wait([job[0] for job in session.calls.values()],
                                        return_when=concurrent.futures.FIRST_COMPLETED)
                session.tick(closing=True)
            for rid in session.subscriptions:
                _result(rid, {}, MODERN)
        except (OSError, KeyboardInterrupt):
            for future, _, _ in session.calls.values():
                future.cancel()
