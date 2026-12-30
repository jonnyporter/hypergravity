"""MCP client for stdio and Streamable HTTP (2025-06-18) servers with SSRF and cap guards."""

from __future__ import annotations

import asyncio
import hashlib
import http.cookiejar
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from .platform.tls import trusted
from . import __version__
from .files.env import is_risky
from .lifecycle import CommandRegistry
from .platform.names import here
from .starting import newest_path, own_group, startable, system_reason
from .tools import MAX_OUTPUT_CHARS, _terminate_process_group, truncate_output, without_secrets

MCP_PROTOCOL_VERSION = "2025-06-18"
INIT_LIST_TIMEOUT_SECONDS = 15.0
DEFAULT_CALL_TIMEOUT_SECONDS = 30.0
MIN_CALL_TIMEOUT_SECONDS = 5.0
MAX_CALL_TIMEOUT_SECONDS = 3600.0
MAX_HTTP_BODY_BYTES = 1 * 1024 * 1024
MAX_STDIO_LINE_BYTES = 4 * 1024 * 1024
MAX_TOOLS = 64
MAX_DESCRIPTION_CHARS = 120
MAX_REDIRECTS = 5
MAX_LIST_PAGES = 16
IDLE_STOP_SECONDS = 600.0
MAX_RESTARTS = 3
RESTART_WINDOW_SECONDS = 300.0
_STDERR_TAIL_BYTES = 4000
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_SENSITIVE_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie", "mcp-session-id"})
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_CONTROL_AND_BIDI_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]"
)
_XML_DELIMITERS_RE = re.compile(r"[<>]")

ServerState = Literal["stopped", "connecting", "ready", "failed", "sign_in_needed"]
Resolver = Callable[[str, int], Any]
Scrubber = Callable[[str], str]
AuthHeaderProvider = Callable[[], Awaitable[str | None]]
UnauthorizedHandler = Callable[[str | None], Awaitable[bool]]


class McpError(RuntimeError):
    """Plain error raised when an MCP operation fails."""


class McpSsrfError(McpError):
    """Raised when an outbound URL fails scheme, DNS, IP, or redirect checks."""


class McpTimeoutError(McpError):
    """Raised when an MCP request exceeds its time limit."""


class McpAuthError(McpError):
    """Raised when an MCP server requires authentication (401/403)."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 401,
        www_authenticate: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.www_authenticate = www_authenticate


@dataclass(frozen=True)
class CheckedUrl:
    url: str
    origin: tuple[str, str, int]
    scheme: str
    host: str
    port: int
    pinned_ip: str
    is_loopback: bool


@dataclass(frozen=True)
class McpTool:
    name: str
    description: str
    input_schema: dict[str, Any]
    schema_hash: str
    annotations: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class McpToolList:
    tools: list[McpTool]
    too_many_tools: bool = False
    listed_count: int = 0


@dataclass(frozen=True)
class McpCallResult:
    output: str
    is_error: bool = False
    truncated: bool = False


@dataclass(frozen=True)
class McpProcessInfo:
    pid: int
    rss: int | None
    started_at: str


def clamp_call_timeout(timeout: float | None) -> float:
    if timeout is None:
        return DEFAULT_CALL_TIMEOUT_SECONDS
    return max(MIN_CALL_TIMEOUT_SECONDS, min(MAX_CALL_TIMEOUT_SECONDS, float(timeout)))


def sanitize_error(text: str, scrubber: Scrubber | None = None) -> str:
    cleaned = scrubber(text) if scrubber is not None else text
    cleaned = _ANSI_RE.sub("", cleaned)
    cleaned = "".join(ch if ch.isprintable() else " " for ch in cleaned)
    cleaned = " ".join(cleaned.split())
    return cleaned[:300]


def sanitize_description(text: str | None, limit: int = MAX_DESCRIPTION_CHARS) -> str:
    if not text:
        return ""
    cleaned = _CONTROL_AND_BIDI_RE.sub(" ", str(text))
    cleaned = _XML_DELIMITERS_RE.sub("", cleaned)
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > limit:
        return cleaned[: limit - 1].rstrip() + "…"
    return cleaned


def schema_hash(name: str, description: str | None, input_schema: Mapping[str, Any] | None) -> str:
    payload = {
        "name": name,
        "description": "" if description is None else str(description),
        "inputSchema": dict(input_schema) if isinstance(input_schema, Mapping) else {"type": "object"},
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def normalize_tools(raw_tools: Sequence[Any]) -> McpToolList:
    normalized: list[McpTool] = []
    for entry in raw_tools:
        if not isinstance(entry, Mapping):
            continue
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        name = name.strip()
        raw_desc = entry.get("description") if isinstance(entry.get("description"), str) else ""
        raw_schema = entry.get("inputSchema")
        input_schema = dict(raw_schema) if isinstance(raw_schema, Mapping) else {"type": "object", "properties": {}}
        raw_annotations = entry.get("annotations")
        annotations = dict(raw_annotations) if isinstance(raw_annotations, Mapping) else {}
        normalized.append(
            McpTool(
                name=name,
                description=sanitize_description(raw_desc),
                input_schema=input_schema,
                schema_hash=schema_hash(name, raw_desc, input_schema),
                annotations=annotations,
            )
        )
    listed = len(normalized)
    return McpToolList(tools=normalized[:MAX_TOOLS], too_many_tools=listed > MAX_TOOLS, listed_count=listed)


def format_tool_result(result: Any, *, scrubber: Scrubber | None = None) -> McpCallResult:
    if not isinstance(result, Mapping):
        raw_text = str(result)
        is_error = False
    else:
        is_error = bool(result.get("isError"))
        parts: list[str] = []
        content = result.get("content")
        if isinstance(content, list):
            for item in content:
                if not isinstance(item, Mapping):
                    continue
                kind = item.get("type")
                if kind == "text" and isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif kind == "resource" and isinstance(item.get("resource"), Mapping):
                    res_text = item["resource"].get("text")
                    if isinstance(res_text, str):
                        parts.append(res_text)
                elif kind == "image":
                    parts.append("[image content omitted]")
                elif kind == "audio":
                    parts.append("[audio content omitted]")
                elif kind == "resource_link" and isinstance(item.get("uri"), str):
                    parts.append(f"[resource: {item['uri']}]")
        if not parts and "structuredContent" in result:
            parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
        raw_text = "\n".join(parts)
    scrubbed = scrubber(raw_text) if scrubber is not None else raw_text
    truncated = len(scrubbed) > MAX_OUTPUT_CHARS
    return McpCallResult(output=truncate_output(scrubbed, MAX_OUTPUT_CHARS), is_error=is_error, truncated=truncated)


class _RejectAllCookies(http.cookiejar.DefaultCookiePolicy):
    def set_ok(self, cookie: http.cookiejar.Cookie, request: Any) -> bool:
        return False

    def return_ok(self, cookie: http.cookiejar.Cookie, request: Any) -> bool:
        return False


class _NoCookieTransport(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await self._inner.handle_async_request(request)
        if "set-cookie" in response.headers:
            # Strip before httpx extracts cookies into its jar (works across httpx versions).
            del response.headers["set-cookie"]
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


def make_http_client(
    *,
    timeout: float,
    transport: httpx.AsyncBaseTransport | None = None,
) -> httpx.AsyncClient:
    """Create an httpx client that rejects cookies and disables cross-request keep-alive pooling."""
    limits = httpx.Limits(max_keepalive_connections=0)
    inner = transport if transport is not None else httpx.AsyncHTTPTransport(verify=trusted(), trust_env=False, limits=limits)
    return httpx.AsyncClient(
        transport=_NoCookieTransport(inner),
        verify=trusted(),
        trust_env=False,
        follow_redirects=False,
        timeout=httpx.Timeout(timeout),
        limits=limits,
        cookies=httpx.Cookies(http.cookiejar.CookieJar(policy=_RejectAllCookies())),
    )


def url_origin(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower().rstrip(".")
    port = parts.port if parts.port is not None else (443 if scheme == "https" else 80)
    return (scheme, host, port)


def _check_ip(raw_ip: str, *, allow_loopback: bool) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    if "%" in raw_ip:
        raise McpSsrfError("That address isn’t allowed.")  # words: draft
    try:
        addr = ipaddress.ip_address(raw_ip)
    except ValueError as exc:
        raise McpSsrfError("That address isn’t valid.") from exc  # words: draft
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if addr.is_loopback:
        if allow_loopback:
            return addr
        raise McpSsrfError(here("Addresses on this Mac aren’t allowed here."))  # words: draft
    if (
        addr.is_private
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or not addr.is_global
    ):
        raise McpSsrfError("That address points to a private or local network.")  # words: draft
    return addr


async def _resolve_host(host: str, port: int, resolver: Resolver | None) -> list[str]:
    try:
        if resolver is not None:
            infos = resolver(host, port)
            if asyncio.iscoroutine(infos):
                infos = await infos
        else:
            infos = await asyncio.to_thread(socket.getaddrinfo, host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise McpSsrfError("Couldn’t look up that address.") from exc  # words: draft
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if isinstance(sockaddr, tuple) and sockaddr and isinstance(sockaddr[0], str):
            ips.append(sockaddr[0])
    if not ips:
        raise McpSsrfError("Couldn’t look up that address.")  # words: draft
    return ips


async def validate_outbound_url(
    url: str,
    *,
    allow_loopback: bool = False,
    require_https: bool = False,
    resolver: Resolver | None = None,
) -> CheckedUrl:
    if not isinstance(url, str) or not url.strip():
        raise McpSsrfError("Address can’t be empty.")  # words: draft
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise McpSsrfError("That address contains invalid characters.")  # words: draft
    try:
        parsed = urlsplit(url.strip())
        port = parsed.port
    except ValueError as exc:
        raise McpSsrfError("That address isn’t valid.") from exc  # words: draft
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise McpSsrfError("Only HTTP and HTTPS addresses are allowed.")  # words: draft
    if parsed.username is not None or parsed.password is not None:
        raise McpSsrfError("Addresses can’t include a username or password.")  # words: draft
    raw_host = parsed.hostname
    if not raw_host:
        raise McpSsrfError("Address needs a host name.")  # words: draft
    host = raw_host.lower().rstrip(".")
    if not host or "%" in host or any(ch.isspace() for ch in host):
        raise McpSsrfError("That address isn’t valid.")  # words: draft
    if host == "local" or host.endswith(".local"):
        raise McpSsrfError("Local network (.local) addresses aren’t allowed.")  # words: draft
    resolved_port = port if port is not None else (443 if scheme == "https" else 80)
    if not (1 <= resolved_port <= 65535):
        raise McpSsrfError("Port must be between 1 and 65535.")  # words: draft

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None

    if literal is not None:
        checked_ips = [_check_ip(host, allow_loopback=allow_loopback)]
    else:
        if host == "localhost" and not allow_loopback:
            raise McpSsrfError(here("Addresses on this Mac aren’t allowed here."))  # words: draft
        raw_ips = await _resolve_host(host, resolved_port, resolver)
        checked_ips = [_check_ip(raw_ip, allow_loopback=allow_loopback) for raw_ip in raw_ips]

    all_loopback = all(ip.is_loopback for ip in checked_ips)
    if any(ip.is_loopback for ip in checked_ips) and not all_loopback:
        raise McpSsrfError("That address mixes local and external destinations.")  # words: draft
    if require_https and scheme != "https" and not (allow_loopback and all_loopback):
        raise McpSsrfError("That address must use HTTPS.")  # words: draft
    # Prefer IPv4 when DNS returns both families so localhost reaches IPv4-only listeners.
    pinned = next((str(ip) for ip in checked_ips if ip.version == 4), str(checked_ips[0]))
    canonical_url = urlunsplit((scheme, parsed.netloc, parsed.path, parsed.query, ""))
    return CheckedUrl(
        url=canonical_url,
        origin=(scheme, host, resolved_port),
        scheme=scheme,
        host=host,
        port=resolved_port,
        pinned_ip=pinned,
        is_loopback=all_loopback,
    )


def _prepare_pinned_request(
    checked: CheckedUrl,
    headers: Mapping[str, str],
) -> tuple[str, dict[str, str], dict[str, Any]]:
    parts = urlsplit(checked.url)
    default_port = 443 if checked.scheme == "https" else 80
    host_label = f"[{checked.host}]" if ":" in checked.host else checked.host
    host_header = host_label if checked.port == default_port else f"{host_label}:{checked.port}"
    ip_label = f"[{checked.pinned_ip}]" if ":" in checked.pinned_ip else checked.pinned_ip
    netloc = ip_label if checked.port == default_port else f"{ip_label}:{checked.port}"
    send_url = urlunsplit((checked.scheme, netloc, parts.path, parts.query, ""))
    req_headers = {k: v for k, v in headers.items() if k.lower() != "host"}
    req_headers["Host"] = host_header
    try:
        ipaddress.ip_address(checked.host)
        is_ip = True
    except ValueError:
        is_ip = False
    extensions = {"sni_hostname": checked.host} if checked.scheme == "https" and not is_ip else {}
    return send_url, req_headers, extensions


@asynccontextmanager
async def open_checked_stream(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    content: bytes | None = None,
    allow_loopback: bool = False,
    require_https: bool = False,
    max_redirects: int = MAX_REDIRECTS,
    sensitive_headers: Iterable[str] = (),
    resolver: Resolver | None = None,
    pin_dns: bool = True,
) -> AsyncIterator[tuple[CheckedUrl, httpx.Response]]:
    strip_names = _SENSITIVE_HEADERS | {name.lower() for name in sensitive_headers}
    cur_method = method.upper()
    cur_url = url
    cur_headers = dict(headers or {})
    cur_body = content
    cur_allow_loopback = allow_loopback
    prev_origin: tuple[str, str, int] | None = None

    for hop in range(max_redirects + 1):
        checked = await validate_outbound_url(
            cur_url,
            allow_loopback=cur_allow_loopback,
            require_https=require_https,
            resolver=resolver,
        )
        # Once any hop leaves loopback, no later hop may redirect back onto this Mac.
        cur_allow_loopback = cur_allow_loopback and checked.is_loopback
        if prev_origin is not None and checked.origin != prev_origin:
            cur_headers = {k: v for k, v in cur_headers.items() if k.lower() not in strip_names}
        if pin_dns:
            send_url, req_headers, extensions = _prepare_pinned_request(checked, cur_headers)
        else:
            send_url, req_headers, extensions = checked.url, dict(cur_headers), {}
        async with client.stream(
            cur_method,
            send_url,
            headers=req_headers,
            content=cur_body,
            extensions=extensions,
            follow_redirects=False,
        ) as response:
            location = response.headers.get("location")
            if response.status_code in _REDIRECT_STATUSES and location:
                if hop >= max_redirects:
                    raise McpSsrfError("The MCP server redirected too many times.")  # words: draft
                prev_origin = checked.origin
                cur_url = urljoin(checked.url, location)
                if response.status_code == 303 or (
                    response.status_code in (301, 302) and cur_method not in ("GET", "HEAD")
                ):
                    cur_method = "GET"
                    cur_body = None
                    cur_headers = {
                        k: v
                        for k, v in cur_headers.items()
                        if k.lower() not in ("content-length", "content-type", "transfer-encoding")
                    }
                continue
            yield checked, response
            return


def _size_limit_error(max_bytes: int) -> McpError:
    label = f"{max_bytes // (1024 * 1024)} MB" if max_bytes % (1024 * 1024) == 0 else f"{max_bytes} bytes"
    return McpError(f"The MCP server response exceeded the {label} limit.")  # words: draft


async def read_limited_body(response: httpx.Response, max_bytes: int = MAX_HTTP_BODY_BYTES) -> bytes:
    raw_len = response.headers.get("content-length")
    if raw_len is not None:
        with suppress(ValueError):
            if int(raw_len) > max_bytes:
                raise _size_limit_error(max_bytes)
    buf = bytearray()
    async for chunk in response.aiter_bytes():
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise _size_limit_error(max_bytes)
    return bytes(buf)


async def fetch_checked_json(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    content: bytes | None = None,
    timeout: float = INIT_LIST_TIMEOUT_SECONDS,
    max_bytes: int = MAX_HTTP_BODY_BYTES,
    allow_loopback: bool = False,
    require_https: bool = False,
    sensitive_headers: Iterable[str] = (),
    resolver: Resolver | None = None,
    pin_dns: bool = True,
    scrubber: Scrubber | None = None,
) -> tuple[int, dict[str, Any], httpx.Headers]:
    try:
        async with asyncio.timeout(timeout):
            async with open_checked_stream(
                client,
                method,
                url,
                headers=headers,
                content=content,
                allow_loopback=allow_loopback,
                require_https=require_https,
                sensitive_headers=sensitive_headers,
                resolver=resolver,
                pin_dns=pin_dns,
            ) as (_, response):
                body = await read_limited_body(response, max_bytes)
                status = response.status_code
                resp_headers = response.headers
    except TimeoutError as exc:
        raise McpTimeoutError("The MCP server timed out.") from exc  # words: draft
    except httpx.HTTPError as exc:
        raise McpError(f"Couldn’t reach the MCP server: {sanitize_error(str(exc), scrubber)}.") from exc  # words: draft
    if not body:
        return status, {}, resp_headers
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        if status >= 400:
            return status, {}, resp_headers
        raise McpError("The MCP server returned invalid JSON.") from exc  # words: draft
    if not isinstance(parsed, dict):
        if status >= 400:
            return status, {}, resp_headers
        raise McpError("The MCP server returned an unexpected JSON reply.")  # words: draft
    return status, parsed, resp_headers


async def _read_sse_reply(
    response: httpx.Response,
    request_id: Any,
    max_bytes: int = MAX_HTTP_BODY_BYTES,
) -> dict[str, Any]:
    total = 0
    data_lines: list[str] = []
    buf = bytearray()

    def flush() -> dict[str, Any] | None:
        if not data_lines:
            return None
        raw = "\n".join(data_lines)
        data_lines.clear()
        try:
            parsed = json.loads(raw)
        except ValueError:
            return None
        if (
            isinstance(parsed, dict)
            and type(parsed.get("id")) is type(request_id)
            and parsed.get("id") == request_id
            and ("result" in parsed or "error" in parsed)
        ):
            return parsed
        return None

    def feed(raw_line: bytes) -> dict[str, Any] | None:
        line = raw_line.decode("utf-8", errors="replace").rstrip("\r")
        if line == "":
            return flush()
        if line.startswith(":"):
            return None
        if line.startswith("data:"):
            value = line[5:]
            data_lines.append(value[1:] if value.startswith(" ") else value)
        return None

    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise _size_limit_error(max_bytes)
        buf.extend(chunk)
        while (nl := buf.find(b"\n")) >= 0:
            line = bytes(buf[:nl])
            del buf[: nl + 1]
            if (found := feed(line)) is not None:
                return found
    if buf and (found := feed(bytes(buf))) is not None:
        return found
    if (found := flush()) is not None:
        return found
    raise McpError("The MCP server closed the stream without answering.")  # words: draft


def _rpc_error(message: dict[str, Any], scrubber: Scrubber | None) -> McpError:
    err = message.get("error")
    detail = err.get("message", "") if isinstance(err, Mapping) else str(err)
    cleaned = sanitize_error(str(detail), scrubber)
    return McpError(f"MCP server error: {cleaned}." if cleaned else "The MCP server returned an error.")  # words: draft


def _rss_on_windows(pid: int) -> int | None:
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD), *((f"size{n}", ctypes.c_size_t) for n in range(8))]

    system = ctypes.WinDLL("kernel32")
    system.OpenProcess.restype = wintypes.HANDLE
    system.K32GetProcessMemoryInfo.argtypes = (wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD)
    system.CloseHandle.argtypes = (wintypes.HANDLE,)
    if not (process := system.OpenProcess(0x1000, False, pid)):
        return None
    try:
        counters = Counters(cb=ctypes.sizeof(Counters))
        # The second size is what it has in memory now. The first is the most it ever had.
        return counters.size1 if system.K32GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb) else None
    finally:
        system.CloseHandle(process)


def _read_rss_bytes(pid: int) -> int | None:
    if sys.platform == "win32":
        return _rss_on_windows(pid)
    try:
        proc = subprocess.run(
            ["/bin/ps", "-o", "rss=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = proc.stdout.strip()
    if proc.returncode != 0 or not text.isdigit():
        return None
    return int(text) * 1024


class _LineTooLarge(McpError):
    pass


class StdioMcpClient:
    """MCP client over a child process speaking line-delimited JSON-RPC 2.0."""

    def __init__(
        self,
        command: str,
        args: Sequence[str] = (),
        *,
        env: Mapping[str, str] | None = None,
        base_env: Mapping[str, str] | None = None,
        cwd: str | None = None,
        timeout_seconds: float = DEFAULT_CALL_TIMEOUT_SECONDS,
        idle_timeout_seconds: float = IDLE_STOP_SECONDS,
        max_restarts: int = MAX_RESTARTS,
        restart_window_seconds: float = RESTART_WINDOW_SECONDS,
        scrubber: Scrubber | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.command = command
        self.args = tuple(args)
        self._extra_env = dict(env or {})
        self._base_env = base_env
        self._cwd = cwd
        self._timeout = clamp_call_timeout(timeout_seconds)
        self._idle_timeout = idle_timeout_seconds
        self._max_restarts = max_restarts
        self._restart_window = restart_window_seconds
        self._scrub = scrubber
        self._clock = clock

        self.state: ServerState = "stopped"
        self.last_error: str | None = None
        self.protocol_version: str | None = None
        self.server_info: dict[str, Any] = {}
        self.process_info: McpProcessInfo | None = None

        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._idle_task: asyncio.Task[None] | None = None
        self._write_lock = asyncio.Lock()
        self._lifecycle_lock = asyncio.Lock()
        self._waiting: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._reply_tasks: set[asyncio.Task[None]] = set()
        self._next_id = 0
        self._stderr_tail = bytearray()
        self._inflight = 0
        self._ever_connected = False
        self._idle_stopped = False
        self._manually_stopped = False
        self._restart_times: deque[float] = deque()

    def _build_env(self) -> dict[str, str]:
        for key in self._extra_env:
            if is_risky(key):
                raise McpError(f"Environment key {key} isn’t allowed.")  # words: draft
        source = {**os.environ, "PATH": newest_path()} if self._base_env is None else self._base_env
        return {**without_secrets(source), **self._extra_env}

    async def connect(self) -> dict[str, Any]:
        async with self._lifecycle_lock:
            self._manually_stopped = False
            self._restart_times.clear()
            return await self._start_locked()

    async def retry(self) -> dict[str, Any]:
        return await self.connect()

    async def restart(self) -> dict[str, Any]:
        async with self._lifecycle_lock:
            return await self._restart_locked()

    async def _restart_locked(self) -> dict[str, Any]:
        if self._manually_stopped:
            raise McpError("The MCP server is stopped.")  # words: draft
        now = self._clock()
        while self._restart_times and now - self._restart_times[0] > self._restart_window:
            self._restart_times.popleft()
        if len(self._restart_times) >= self._max_restarts:
            self.state = "failed"
            self.last_error = "The MCP server restarted too many times. Check its command and retry."  # words: draft
            raise McpError(self.last_error)
        self._restart_times.append(now)
        return await self._start_locked()

    async def _ensure_ready(self) -> None:
        async with self._lifecycle_lock:
            if self._manually_stopped:
                raise McpError("The MCP server is stopped.")  # words: draft
            if self._proc is not None and self._proc.returncode is None and self.state == "ready":
                return
            if self._idle_stopped:
                await self._start_locked()
                return
            if self._ever_connected:
                await self._restart_locked()
                return
            await self._start_locked()

    async def _start_locked(self) -> dict[str, Any]:
        await self._shutdown_locked(mark_stopped=False)
        if not self.command.strip():
            self.state = "failed"
            self.last_error = "The MCP server command can’t be empty."  # words: draft
            raise McpError(self.last_error)
        env = self._build_env()
        self.state = "connecting"
        self.last_error = None
        self._stderr_tail.clear()
        self._idle_stopped = False
        try:
            proc = await asyncio.create_subprocess_exec(
                *startable([self.command, *self.args], env.get("PATH", "")),
                cwd=self._cwd,
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=MAX_STDIO_LINE_BYTES,
                **own_group(),
            )
        except OSError as exc:
            self.state = "failed"
            detail = sanitize_error(system_reason(exc), self._scrub)
            self.last_error = f"Couldn’t start the MCP server: {detail}."  # words: draft
            raise McpError(self.last_error) from exc
        self._proc = proc
        try:
            started_at = datetime.now(timezone.utc).isoformat()
            await asyncio.to_thread(CommandRegistry.shared().started, proc.pid)
            rss = await asyncio.to_thread(_read_rss_bytes, proc.pid)
            self.process_info = McpProcessInfo(pid=proc.pid, rss=rss, started_at=started_at)
            self._stderr_task = asyncio.create_task(self._read_stderr(proc))
            self._reader_task = asyncio.create_task(self._read_stdout(proc))
            result = await self._request(
                "initialize",
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "hypergravity", "version": __version__},
                },
                timeout=INIT_LIST_TIMEOUT_SECONDS,
            )
            self.protocol_version = str(result.get("protocolVersion") or MCP_PROTOCOL_VERSION)
            info = result.get("serverInfo")
            self.server_info = dict(info) if isinstance(info, Mapping) else {}
            async with asyncio.timeout(INIT_LIST_TIMEOUT_SECONDS):
                await self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except BaseException as exc:
            await self._shutdown_locked(mark_stopped=isinstance(exc, asyncio.CancelledError))
            if not isinstance(exc, asyncio.CancelledError):
                self.state = "failed"
                if self.last_error is None:
                    self.last_error = sanitize_error(str(exc), self._scrub) or "Couldn’t start the MCP server."
            raise
        self.state = "ready"
        self._ever_connected = True
        self._reset_idle_timer()
        return result

    async def list_tools(self) -> McpToolList:
        await self._ensure_ready()
        raw_tools: list[Any] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        try:
            async with asyncio.timeout(INIT_LIST_TIMEOUT_SECONDS):
                for _ in range(MAX_LIST_PAGES):
                    params: dict[str, Any] = {"cursor": cursor} if cursor else {}
                    result = await self._request("tools/list", params, timeout=INIT_LIST_TIMEOUT_SECONDS)
                    page = result.get("tools")
                    if isinstance(page, list):
                        raw_tools.extend(page)
                    next_cursor = result.get("nextCursor")
                    if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
                        break
                    seen_cursors.add(next_cursor)
                    cursor = next_cursor
        except TimeoutError as exc:
            raise McpTimeoutError("The MCP server timed out.") from exc  # words: draft
        return normalize_tools(raw_tools)

    async def call_tool(
        self,
        name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> McpCallResult:
        await self._ensure_ready()
        limit = self._timeout if timeout is None else clamp_call_timeout(timeout)
        result = await self._request(
            "tools/call",
            {"name": name, "arguments": dict(arguments or {})},
            timeout=limit,
        )
        return format_tool_result(result, scrubber=self._scrub)

    async def refresh_process_info(self) -> McpProcessInfo | None:
        if self._proc is None or self.process_info is None:
            return None
        rss = await asyncio.to_thread(_read_rss_bytes, self._proc.pid)
        self.process_info = McpProcessInfo(
            pid=self.process_info.pid,
            rss=rss,
            started_at=self.process_info.started_at,
        )
        return self.process_info

    async def stop(self) -> None:
        await self.close()

    async def close(self) -> None:
        async with self._lifecycle_lock:
            self._manually_stopped = True
            await self._shutdown_locked(mark_stopped=True)

    async def _shutdown_locked(self, *, mark_stopped: bool) -> None:
        if self._idle_task is not None:
            if self._idle_task is not asyncio.current_task():
                self._idle_task.cancel()
            self._idle_task = None
        proc, self._proc = self._proc, None
        reader, self._reader_task = self._reader_task, None
        stderr_task, self._stderr_task = self._stderr_task, None
        if proc is not None:
            if proc.stdin is not None and not proc.stdin.is_closing():
                proc.stdin.close()
            await _terminate_process_group(proc.pid, proc)
            await asyncio.to_thread(CommandRegistry.shared().finished, proc.pid)
        reply_tasks = list(self._reply_tasks)
        self._reply_tasks.clear()
        for task in (*reply_tasks, reader, stderr_task):
            if task is not None and task is not asyncio.current_task():
                task.cancel()
        await asyncio.gather(
            *(t for t in (*reply_tasks, reader, stderr_task) if t is not None and t is not asyncio.current_task()),
            return_exceptions=True,
        )
        self.process_info = None
        self._fail_all(McpError("Server stopped."))
        if mark_stopped:
            self.state = "stopped"

    def _reset_idle_timer(self) -> None:
        if self._idle_task is not None:
            self._idle_task.cancel()
            self._idle_task = None
        if self._idle_timeout <= 0 or self._proc is None:
            return
        self._idle_task = asyncio.create_task(self._idle_watch())

    async def _idle_watch(self) -> None:
        try:
            await asyncio.sleep(self._idle_timeout)
        except asyncio.CancelledError:
            return
        async with self._lifecycle_lock:
            if self._inflight > 0 or self._proc is None:
                return
            self._idle_stopped = True
            await self._shutdown_locked(mark_stopped=True)

    async def _send(self, message: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.stdin.is_closing():
            raise McpError(self._ended_message())
        async with self._write_lock:
            try:
                proc.stdin.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                raise McpError(self._ended_message()) from exc

    async def _request(self, method: str, params: dict[str, Any], *, timeout: float) -> dict[str, Any]:
        self._next_id += 1
        req_id = self._next_id
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._waiting[req_id] = future
        self._inflight += 1
        try:
            try:
                async with asyncio.timeout(timeout):
                    await self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
                    reply = await future
            except TimeoutError as exc:
                raise McpTimeoutError("The MCP server timed out.") from exc  # words: draft
            if "error" in reply:
                raise _rpc_error(reply, self._scrub)
            result = reply.get("result")
            return dict(result) if isinstance(result, Mapping) else {}
        finally:
            self._waiting.pop(req_id, None)
            self._inflight -= 1
            if self._inflight == 0:
                self._reset_idle_timer()

    async def _read_stderr(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stderr is not None
        try:
            while chunk := await proc.stderr.read(4096):
                self._stderr_tail.extend(chunk)
                if len(self._stderr_tail) > _STDERR_TAIL_BYTES:
                    del self._stderr_tail[:-_STDERR_TAIL_BYTES]
        except asyncio.CancelledError:
            raise

    def _stderr_line(self) -> str:
        lines = self._stderr_tail.decode("utf-8", errors="replace").strip().splitlines()
        return sanitize_error(lines[-1], self._scrub) if lines else ""

    def _ended_message(self) -> str:
        detail = self._stderr_line()
        if detail:
            return f"The MCP server stopped: {detail}."  # words: draft
        return "The MCP server stopped unexpectedly."  # words: draft

    def _fail_all(self, exc: McpError) -> None:
        for future in self._waiting.values():
            if not future.done():
                future.set_exception(exc)

    async def _reply_method_not_found(self, req_id: Any) -> None:
        with suppress(McpError):
            await self._send(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": "Method not found"},
                }
            )

    async def _read_stdout(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        failure: McpError | None = None
        try:
            while True:
                try:
                    line = await proc.stdout.readline()
                except (ValueError, asyncio.LimitOverrunError) as exc:
                    raise _LineTooLarge("The MCP server sent a message larger than 4 MB.") from exc  # words: draft
                if not line:
                    break
                if len(line) > MAX_STDIO_LINE_BYTES:
                    raise _LineTooLarge("The MCP server sent a message larger than 4 MB.")  # words: draft
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(message, dict):
                    continue
                if "method" in message and "id" in message:
                    task = asyncio.create_task(self._reply_method_not_found(message["id"]))
                    self._reply_tasks.add(task)
                    task.add_done_callback(self._reply_tasks.discard)
                    continue
                req_id = message.get("id")
                if isinstance(req_id, int) and not isinstance(req_id, bool):
                    future = self._waiting.get(req_id)
                    if future is not None and not future.done():
                        future.set_result(message)
        except asyncio.CancelledError:
            raise
        except _LineTooLarge as exc:
            failure = exc
            self.last_error = str(exc)
            self.state = "failed"
        finally:
            if self._proc is proc:
                if not self._manually_stopped and not self._idle_stopped and self._stderr_task is not None:
                    if not self._stderr_task.done():
                        await asyncio.wait({self._stderr_task}, timeout=0.15)
                with suppress(OSError):
                    await _terminate_process_group(proc.pid, proc)
                if self._proc is proc:
                    await asyncio.to_thread(CommandRegistry.shared().finished, proc.pid)
                    self._proc = None
                    self.process_info = None
                    if not self._manually_stopped and not self._idle_stopped:
                        self.state = "failed"
                        if failure is None:
                            self.last_error = self._ended_message()
                    self._fail_all(failure or McpError(self.last_error or self._ended_message()))


class HttpMcpClient:
    """MCP client using Streamable HTTP (2025-06-18) with SSRF and redirect auth-strip."""

    def __init__(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        sensitive_header_names: Iterable[str] = (),
        auth_header_provider: AuthHeaderProvider | None = None,
        on_unauthorized: UnauthorizedHandler | None = None,
        timeout_seconds: float = DEFAULT_CALL_TIMEOUT_SECONDS,
        allow_loopback: bool = False,
        resolver: Resolver | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        scrubber: Scrubber | None = None,
    ) -> None:
        self.url = url
        self._base_headers = dict(headers or {})
        self._sensitive_headers = {
            k.lower()
            for k in (*self._base_headers.keys(), *sensitive_header_names)
            if k.lower() not in ("accept", "content-type", "user-agent")
        }
        self._auth_provider = auth_header_provider
        self._on_unauthorized = on_unauthorized
        self._timeout = clamp_call_timeout(timeout_seconds)
        self._allow_loopback = allow_loopback
        self._resolver = resolver
        self._pin_dns = transport is None
        self._scrub = scrubber
        self._client = make_http_client(timeout=MAX_CALL_TIMEOUT_SECONDS, transport=transport)

        self.state: ServerState = "stopped"
        self.last_error: str | None = None
        self.protocol_version: str | None = None
        self.session_id: str | None = None
        self.server_info: dict[str, Any] = {}
        self.process_info: McpProcessInfo | None = None
        self._next_id = 0
        self._lifecycle_lock = asyncio.Lock()

    async def _build_headers(self, *, include_content_type: bool = True) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/event-stream",
            "User-Agent": "Hypergravity/2.0",
            **self._base_headers,
        }
        if include_content_type:
            headers["Content-Type"] = "application/json"
        if self.protocol_version:
            headers["MCP-Protocol-Version"] = self.protocol_version
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        if self._auth_provider is not None:
            auth_val = await self._auth_provider()
            if auth_val:
                headers["Authorization"] = auth_val
        return headers

    async def _post_rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float,
        is_notification: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        req_id: int | None = None
        if not is_notification:
            self._next_id += 1
            req_id = self._next_id
            payload["id"] = req_id
        if params is not None:
            payload["params"] = params
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        for attempt in range(2):
            headers = await self._build_headers(include_content_type=True)
            try:
                async with asyncio.timeout(timeout):
                    async with open_checked_stream(
                        self._client,
                        "POST",
                        self.url,
                        headers=headers,
                        content=body,
                        allow_loopback=self._allow_loopback,
                        require_https=True,
                        sensitive_headers=self._sensitive_headers,
                        resolver=self._resolver,
                        pin_dns=self._pin_dns,
                    ) as (_, response):
                        status = response.status_code
                        if status == 401:
                            www_auth = response.headers.get("www-authenticate")
                            if attempt == 0 and self._on_unauthorized is not None:
                                if await self._on_unauthorized(www_auth):
                                    continue
                            self.state = "sign_in_needed"
                            self.last_error = "Sign-in needed."  # words: draft
                            raise McpAuthError(self.last_error, status_code=401, www_authenticate=www_auth)
                        if status == 403:
                            self.last_error = "The MCP server refused access."  # words: draft
                            raise McpAuthError(self.last_error, status_code=403)
                        if status == 404 and self.session_id is not None:
                            self.session_id = None
                            self.state = "failed"
                            self.last_error = "Connection to the MCP server expired. Retry to reconnect."  # words: draft
                            raise McpError(self.last_error)
                        if status >= 400:
                            self.last_error = f"The MCP server returned HTTP {status}."  # words: draft
                            raise McpError(self.last_error)
                        if method == "initialize":
                            sid = response.headers.get("mcp-session-id")
                            if sid:
                                self.session_id = sid
                        if is_notification:
                            return {}
                        ctype = response.headers.get("content-type", "").lower()
                        if "text/event-stream" in ctype:
                            message = await _read_sse_reply(response, req_id, MAX_HTTP_BODY_BYTES)
                        else:
                            raw = await read_limited_body(response, MAX_HTTP_BODY_BYTES)
                            if not raw:
                                raise McpError("The MCP server sent an empty reply.")  # words: draft
                            try:
                                message = json.loads(raw.decode("utf-8"))
                            except (UnicodeDecodeError, ValueError) as exc:
                                raise McpError("The MCP server returned invalid JSON.") from exc  # words: draft
                            if not isinstance(message, dict):
                                raise McpError("The MCP server returned an unexpected JSON reply.")  # words: draft
            except TimeoutError as exc:
                self.last_error = "The MCP server timed out."  # words: draft
                raise McpTimeoutError(self.last_error) from exc
            except httpx.HTTPError as exc:
                self.last_error = f"Couldn’t reach the MCP server: {sanitize_error(str(exc), self._scrub)}."  # words: draft
                raise McpError(self.last_error) from exc
            if "error" in message:
                raise _rpc_error(message, self._scrub)
            result = message.get("result")
            return dict(result) if isinstance(result, Mapping) else {}
        raise McpAuthError("Sign-in needed.")  # words: draft

    async def connect(self) -> dict[str, Any]:
        async with self._lifecycle_lock:
            self.state = "connecting"
            self.last_error = None
            self.session_id = None
            self.protocol_version = None
            try:
                result = await self._post_rpc(
                    "initialize",
                    {
                        "protocolVersion": MCP_PROTOCOL_VERSION,
                        "capabilities": {},
                        "clientInfo": {"name": "hypergravity", "version": __version__},
                    },
                    timeout=INIT_LIST_TIMEOUT_SECONDS,
                )
                self.protocol_version = str(result.get("protocolVersion") or MCP_PROTOCOL_VERSION)
                info = result.get("serverInfo")
                self.server_info = dict(info) if isinstance(info, Mapping) else {}
                await self._post_rpc(
                    "notifications/initialized",
                    timeout=INIT_LIST_TIMEOUT_SECONDS,
                    is_notification=True,
                )
            except McpAuthError:
                self.state = "sign_in_needed"
                raise
            except McpError:
                self.state = "failed"
                raise
            self.state = "ready"
            return result

    async def retry(self) -> dict[str, Any]:
        return await self.connect()

    async def list_tools(self) -> McpToolList:
        if self.state != "ready":
            await self.connect()
        raw_tools: list[Any] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        async with asyncio.timeout(INIT_LIST_TIMEOUT_SECONDS):
            for _ in range(MAX_LIST_PAGES):
                params: dict[str, Any] = {"cursor": cursor} if cursor else {}
                result = await self._post_rpc("tools/list", params, timeout=INIT_LIST_TIMEOUT_SECONDS)
                page = result.get("tools")
                if isinstance(page, list):
                    raw_tools.extend(page)
                next_cursor = result.get("nextCursor")
                if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
                    break
                seen_cursors.add(next_cursor)
                cursor = next_cursor
        return normalize_tools(raw_tools)

    async def call_tool(
        self,
        name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> McpCallResult:
        if self.state != "ready":
            await self.connect()
        limit = self._timeout if timeout is None else clamp_call_timeout(timeout)
        result = await self._post_rpc(
            "tools/call",
            {"name": name, "arguments": dict(arguments or {})},
            timeout=limit,
        )
        return format_tool_result(result, scrubber=self._scrub)

    async def stop(self) -> None:
        await self.close()

    async def close(self) -> None:
        async with self._lifecycle_lock:
            sid, self.session_id = self.session_id, None
            if sid:
                with suppress(Exception):
                    headers = await self._build_headers(include_content_type=False)
                    headers["Mcp-Session-Id"] = sid
                    async with asyncio.timeout(3.0):
                        async with open_checked_stream(
                            self._client,
                            "DELETE",
                            self.url,
                            headers=headers,
                            allow_loopback=self._allow_loopback,
                            require_https=True,
                            sensitive_headers=self._sensitive_headers,
                            resolver=self._resolver,
                            pin_dns=self._pin_dns,
                        ):
                            pass
            self.state = "stopped"
            await self._client.aclose()
