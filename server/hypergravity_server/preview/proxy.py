"""Project-only loopback HTTP and WebSocket proxy for Preview."""

from __future__ import annotations

import asyncio
import inspect
import os
import posixpath
import re
import time
import weakref
from collections.abc import AsyncIterator, Collection, Iterable
from contextlib import suppress
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, unquote, urlsplit

import httpx
import websockets.asyncio.client
import websockets.exceptions
from fastapi import Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response, StreamingResponse
from websockets.typing import Subprotocol

from ..platform.tls import trusted
from ..config import is_local_lm_studio_url

if TYPE_CHECKING:
    from ..work_projects import Program, WorkProjects

MAX_PROXY_BYTES = 8 * 1024 * 1024
PROXY_TIMEOUT_SECONDS = 30.0
PORT_CACHE_TTL_SECONDS = 1.5
WS_OPEN_TIMEOUT_SECONDS = 10.0
WS_CLOSE_TIMEOUT_SECONDS = 1.0

_PORT_CACHE: weakref.WeakKeyDictionary[Any, dict[tuple[str, str, int], float]] = weakref.WeakKeyDictionary()


def create_proxy_client(*, timeout: float = PROXY_TIMEOUT_SECONDS) -> httpx.AsyncClient:
    """Shared keep-alive client for loopback preview proxy requests."""
    return httpx.AsyncClient(
        verify=trusted(),
        follow_redirects=False,
        trust_env=False,
        timeout=timeout,
        limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
    )


def invalidate_port_cache(
    projects: Any,
    *,
    project: str | None = None,
    port: int | None = None,
) -> None:
    """Drops cached port authorizations when project processes change or upstream fails."""
    try:
        cache = _PORT_CACHE.get(projects)
    except TypeError:
        return
    if not cache:
        return
    if project is None and port is None:
        cache.clear()
        return
    resolved = os.path.realpath(project) if project is not None else None
    for key in list(cache):
        cached_project, _, cached_port = key
        if (resolved is None or cached_project == resolved) and (port is None or cached_port == port):
            cache.pop(key, None)

ALLOWED_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"})
_REDIRECT_STATUSES = frozenset({300, 301, 302, 303, 307, 308})
_NO_BODY_STATUSES = frozenset({*range(100, 200), 204, 304})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_HOP_BY_HOP = frozenset({
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
})
_PRIVATE_REQUEST_HEADERS = frozenset({"host", "x-hg-mac-app", "content-length"})
_MAX_DECODE_PASSES = 5
_MAX_REASON_BYTES = 123
_PATH_SAFE = "/:@!$&'()*+,;=-._~%"
_QUERY_SAFE = ":/?[]@!$&'()*+,;=-._~%"
_PROXY_ROUTE_RE = re.compile(rb"^(?:/api|/ws)/sessions/[^/]+/preview/proxy/(\d+)(.*)$")

PORT_REFUSED = "Only apps started by this project can open here."  # words: draft
PATH_REFUSED = "That preview address isn’t allowed."  # words: draft
REDIRECT_REFUSED = "The app tried to redirect outside its preview address."  # words: draft
TOO_LARGE = "The response is larger than 8 MB."  # words: draft
UNREACHABLE = "Couldn’t reach the app."  # words: draft
METHOD_REFUSED = "That request method isn’t allowed here."  # words: draft

_SUPPORTS_WS_PROXY_ARG = (
    "proxy" in inspect.signature(websockets.asyncio.client.connect.__init__).parameters
)


class ProxyRefused(RuntimeError):
    """Raised when a preview proxy request is blocked before reaching upstream."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class _WithoutRedirects(websockets.asyncio.client.connect):
    def process_redirect(self, exc: Exception) -> Exception | str:
        return exc


def _is_valid_port(port: object) -> bool:
    return isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535


def blocked_ports(
    *,
    helper_port: int | None = None,
    lm_studio_url: str | None = None,
    extra_blocked: Collection[int] = (),
) -> frozenset[int]:
    """Ports the proxy must never reach, even if a project scan reports them."""
    denied: set[int] = set()
    if _is_valid_port(helper_port):
        assert helper_port is not None
        denied.add(helper_port)
    if lm_studio_url and is_local_lm_studio_url(lm_studio_url):
        try:
            parsed = urlsplit(lm_studio_url)
            port = parsed.port
            if port is None:
                port = 443 if parsed.scheme.lower() == "https" else 80
            if _is_valid_port(port):
                denied.add(port)
        except ValueError:
            pass
    for raw_port in extra_blocked:
        if _is_valid_port(raw_port):
            denied.add(raw_port)
    return frozenset(denied)


async def project_ports(
    projects: WorkProjects,
    project: str,
    *,
    session_id: str | None = None,
    include_all_sessions: bool = False,
    blocked: Collection[int] = (),
) -> list[int]:
    """Running ports owned by `session_id` or its unowned `project`, excluding `blocked`."""
    if not session_id and not include_all_sessions:
        raise ProxyRefused(403, PORT_REFUSED)
    return ports_for_programs(
        await projects.running([project]), project, session_id=session_id,
        include_all_sessions=include_all_sessions, blocked=blocked,
    )


def ports_for_programs(
    programs: Iterable[Program],
    project: str,
    *,
    session_id: str | None,
    include_all_sessions: bool = False,
    blocked: Collection[int] = (),
) -> list[int]:
    if not session_id and not include_all_sessions:
        raise ProxyRefused(403, PORT_REFUSED)
    denied = {p for p in blocked if _is_valid_port(p)}
    resolved = os.path.realpath(project)
    found: set[int] = set()
    for program in programs:
        if program.is_agent or os.path.realpath(program.project) != resolved:
            continue
        if not include_all_sessions and program.session not in (None, session_id):
            continue
        for raw_port in program.ports:
            if _is_valid_port(raw_port) and raw_port not in denied:
                found.add(raw_port)
    return sorted(found)


async def ensure_project_port(
    port: int,
    *,
    projects: WorkProjects,
    project: str,
    session_id: str,
    blocked: Collection[int] = (),
) -> None:
    if not session_id or not _is_valid_port(port):
        raise ProxyRefused(403, PORT_REFUSED)
    denied = {p for p in blocked if _is_valid_port(p)}
    if port in denied:
        raise ProxyRefused(403, PORT_REFUSED)
    resolved = os.path.realpath(project)
    now = time.monotonic()
    cache: dict[tuple[str, str, int], float] | None = None
    try:
        cache = _PORT_CACHE.get(projects)
        if cache is None:
            cache = {}
            _PORT_CACHE[projects] = cache
    except TypeError:
        cache = None
    key = (resolved, session_id, port)
    if cache is not None and cache.get(key, 0.0) > now:
        return
    allowed = await project_ports(projects, project, session_id=session_id, blocked=denied)
    if port not in allowed:
        if cache is not None:
            cache.pop(key, None)
        raise ProxyRefused(403, PORT_REFUSED)
    if cache is not None:
        expires = time.monotonic() + PORT_CACHE_TTL_SECONDS
        for allowed_port in allowed:
            cache[(resolved, session_id, allowed_port)] = expires
        if len(cache) > 256:
            cutoff = time.monotonic()
            for stale_key in [k for k, exp in cache.items() if exp <= cutoff]:
                cache.pop(stale_key, None)


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def _check_traversal(raw: str) -> None:
    candidate = raw
    for _ in range(_MAX_DECODE_PASSES):
        if "\\" in candidate or _has_control_chars(candidate) or candidate.startswith("//"):
            raise ProxyRefused(403, PATH_REFUSED)
        for segment in candidate.split("/"):
            if segment.split(";", 1)[0] == "..":
                raise ProxyRefused(403, PATH_REFUSED)
        try:
            decoded = unquote(candidate, errors="strict")
        except UnicodeDecodeError as exc:
            raise ProxyRefused(403, PATH_REFUSED) from exc
        if decoded == candidate:
            return
        candidate = decoded
    raise ProxyRefused(403, PATH_REFUSED)


def _encode_path(path: str) -> str:
    if not path:
        return "/"
    if not path.startswith("/"):
        path = "/" + path
    return quote(path, safe=_PATH_SAFE)


def _validate_query(query: str | bytes) -> str:
    if isinstance(query, bytes):
        try:
            text = query.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ProxyRefused(403, PATH_REFUSED) from exc
    else:
        text = query
    if _has_control_chars(text):
        raise ProxyRefused(403, PATH_REFUSED)
    return quote(text, safe=_QUERY_SAFE)


def _extract_raw_tail(raw_path: bytes, port: int) -> str | None:
    match = _PROXY_ROUTE_RE.match(raw_path)
    if match is None:
        return None
    if int(match.group(1)) != port:
        raise ProxyRefused(403, PATH_REFUSED)
    try:
        return match.group(2).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProxyRefused(403, PATH_REFUSED) from exc


def validate_proxy_path(
    path: str,
    *,
    port: int | None = None,
    raw_path: str | bytes | None = None,
) -> str:
    """Reject traversal, backslashes, leading double slashes, and control characters."""
    source = path
    if raw_path is not None:
        raw_bytes = raw_path.encode("utf-8") if isinstance(raw_path, str) else raw_path
        tail = _extract_raw_tail(raw_bytes, port) if port is not None else None
        if tail is not None:
            raw_only = tail.partition("?")[0]
            _check_traversal(raw_only)
            _check_traversal(path)
            source = raw_only
        else:
            try:
                raw_text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ProxyRefused(403, PATH_REFUSED) from exc
            _check_traversal(raw_text.partition("?")[0])
            _check_traversal(path)
    else:
        _check_traversal(path)
    return _encode_path(source)


def _build_target_url(scheme: str, port: int, path: str, query: str) -> str:
    target = f"{scheme}://127.0.0.1:{port}{path}"
    if query:
        target = f"{target}?{query}"
    parsed = urlsplit(target)
    if (
        parsed.scheme != scheme
        or parsed.hostname != "127.0.0.1"
        or parsed.port != port
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment != ""
    ):
        raise ProxyRefused(403, PATH_REFUSED)
    return target


def _connection_tokens(headers: Iterable[tuple[str, str]]) -> set[str]:
    tokens: set[str] = set()
    for name, value in headers:
        if name.lower() == "connection":
            for part in value.split(","):
                token = part.strip().lower()
                if token:
                    tokens.add(token)
    return tokens


def _filter_request_headers(
    headers: Iterable[tuple[str, str]],
    *,
    is_phone: bool,
    websocket: bool = False,
) -> list[tuple[str, str]]:
    drop = _HOP_BY_HOP | _PRIVATE_REQUEST_HEADERS | _connection_tokens(headers)
    filtered: list[tuple[str, str]] = []
    for name, value in headers:
        low = name.lower()
        if low in drop:
            continue
        # Never leak Hypergravity's loopback bearer token to a project server.
        if low == "authorization" and not is_phone:
            continue
        if websocket and low.startswith("sec-websocket-"):
            continue
        filtered.append((name, value))
    return filtered


def _filter_response_headers(
    headers: Iterable[tuple[str, str]],
    *,
    keep_content_length: bool,
) -> list[tuple[str, str]]:
    drop = _HOP_BY_HOP | _connection_tokens(headers)
    filtered: list[tuple[str, str]] = []
    for name, value in headers:
        low = name.lower()
        if low in drop or low == "location":
            continue
        if low == "content-length" and not keep_content_length:
            continue
        filtered.append((name, value))
    return filtered


def _encode_fragment(fragment: str) -> str:
    if _has_control_chars(fragment):
        raise ProxyRefused(403, REDIRECT_REFUSED)
    return quote(fragment, safe=_QUERY_SAFE)


def rewrite_location(
    location: str,
    *,
    port: int,
    proxy_prefix: str,
    current_path: str = "/",
) -> str | None:
    """Rewrite a same-port loopback or relative `Location` under `proxy_prefix`, or return None."""
    if not location or _has_control_chars(location):
        return None
    location = location.strip()
    if not location or location.startswith("//"):
        return None
    prefix = proxy_prefix.rstrip("/")
    try:
        parsed = urlsplit(location)
    except ValueError:
        return None
    if parsed.scheme or parsed.netloc:
        if parsed.scheme.lower() != "http":
            return None
        if parsed.username is not None or parsed.password is not None:
            return None
        host = (parsed.hostname or "").lower()
        if host not in _LOOPBACK_HOSTS:
            return None
        try:
            target_port = parsed.port if parsed.port is not None else 80
        except ValueError:
            return None
        if target_port != port:
            return None
        loc_path = parsed.path or "/"
        try:
            _check_traversal(loc_path)
            safe_path = _encode_path(loc_path)
            safe_query = _validate_query(parsed.query) if parsed.query else ""
            safe_fragment = _encode_fragment(parsed.fragment) if parsed.fragment else ""
        except ProxyRefused:
            return None
    else:
        loc_path = parsed.path
        try:
            if loc_path:
                _check_traversal(loc_path)
                if loc_path.startswith("/"):
                    resolved = loc_path
                else:
                    base_dir = posixpath.dirname(current_path or "/")
                    joined = posixpath.join(base_dir, loc_path)
                    norm = posixpath.normpath(joined)
                    trailing = "/" if loc_path.endswith("/") and norm != "/" else ""
                    resolved = norm + trailing
                _check_traversal(resolved)
            else:
                resolved = current_path or "/"
            safe_path = _encode_path(resolved)
            safe_query = _validate_query(parsed.query) if parsed.query else ""
            safe_fragment = _encode_fragment(parsed.fragment) if parsed.fragment else ""
        except ProxyRefused:
            return None
    rewritten = f"{prefix}{safe_path}"
    if safe_query:
        rewritten = f"{rewritten}?{safe_query}"
    if safe_fragment:
        rewritten = f"{rewritten}#{safe_fragment}"
    return rewritten


def _default_prefix(session_id: str | None, port: int) -> str:
    if not session_id:
        raise ProxyRefused(403, PORT_REFUSED)
    return f"/api/sessions/{quote(session_id, safe='-._~')}/preview/proxy/{port}"


def _json_error(status_code: int, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": detail})


def _raw_path_from_scope(scope: dict[str, Any]) -> bytes | None:
    raw_path = scope.get("raw_path")
    if isinstance(raw_path, bytes) and raw_path:
        return raw_path
    scope_path = scope.get("path")
    if isinstance(scope_path, str) and scope_path:
        return scope_path.encode("utf-8")
    return None


def _parse_content_length(value: str | None) -> int | None:
    if value is None:
        return None
    stripped = value.strip()
    if not stripped.isdigit():
        return None
    return int(stripped)


def _sendable_close_code(code: int | None) -> int:
    if code is None:
        return 1000
    if code in {1000, 1001, 1002, 1003, 1007, 1008, 1009, 1010, 1011, 1012, 1013, 1014}:
        return code
    if 3000 <= code <= 4999:
        return code
    return 1000


def _short_reason(reason: str) -> str:
    return reason.encode("utf-8")[:_MAX_REASON_BYTES].decode("utf-8", errors="ignore")


async def proxy_http(
    request: Request,
    port: int,
    path: str,
    *,
    projects: WorkProjects,
    project: str,
    session_id: str,
    blocked: Collection[int] = (),
    proxy_prefix: str | None = None,
    timeout: float = PROXY_TIMEOUT_SECONDS,
    client: httpx.AsyncClient | None = None,
) -> Response:
    """Proxy an HTTP request strictly to `127.0.0.1:<port>` for a running project port."""
    method = request.method.upper()
    if method not in ALLOWED_METHODS:
        return _json_error(405, METHOD_REFUSED)
    try:
        await ensure_project_port(port, projects=projects, project=project, session_id=session_id, blocked=blocked)
        prefix = proxy_prefix.rstrip("/") if proxy_prefix else _default_prefix(session_id, port)
        safe_path = validate_proxy_path(path, port=port, raw_path=_raw_path_from_scope(dict(request.scope)))
        safe_query = _validate_query(request.scope.get("query_string", b""))
        target = _build_target_url("http", port, safe_path, safe_query)
    except ProxyRefused as exc:
        return _json_error(exc.status_code, exc.detail)

    raw_req_headers = [
        (k.decode("latin-1"), v.decode("latin-1"))
        for k, v in request.scope.get("headers", [])
    ]
    req_headers = _filter_request_headers(
        raw_req_headers,
        is_phone="phone" in request.scope,
    )
    body: bytes | None = None
    if method in {"POST", "PUT", "PATCH", "DELETE"}:
        req_declared = _parse_content_length(request.headers.get("content-length"))
        if req_declared is not None and req_declared > MAX_PROXY_BYTES:
            return _json_error(413, TOO_LARGE)
        req_chunks: list[bytes] = []
        req_total = 0
        async for chunk in request.stream():
            if not chunk:
                continue
            req_total += len(chunk)
            if req_total > MAX_PROXY_BYTES:
                return _json_error(413, TOO_LARGE)
            req_chunks.append(chunk)
        body = b"".join(req_chunks) if req_chunks else None

    owned_client: httpx.AsyncClient | None = None
    active_client = client
    if active_client is None:
        app = request.scope.get("app")
        shared = getattr(getattr(app, "state", None), "preview_proxy_client", None)
        if isinstance(shared, httpx.AsyncClient) and not shared.is_closed:
            active_client = shared
    if active_client is None:
        owned_client = httpx.AsyncClient(
            verify=trusted(), follow_redirects=False, trust_env=False, timeout=timeout
        )
        active_client = owned_client

    accept_header = request.headers.get("accept", "").lower()
    req_timeout: float | httpx.Timeout = (
        httpx.Timeout(connect=timeout, read=None, write=timeout, pool=timeout)
        if "text/event-stream" in accept_header
        else timeout
    )

    upstream: httpx.Response | None = None
    hand_off = False
    try:
        upstream_req = active_client.build_request(
            method,
            target,
            headers=req_headers,
            content=body if body else None,
            timeout=req_timeout,
        )
        upstream = await active_client.send(upstream_req, stream=True)
        status = upstream.status_code
        raw_items = list(upstream.headers.multi_items())
        locations = [value for name, value in raw_items if name.lower() == "location"]
        rewritten_location: str | None = None
        if status in _REDIRECT_STATUSES and locations:
            if len(locations) > 1:
                return _json_error(403, REDIRECT_REFUSED)
            rewritten_location = rewrite_location(
                locations[0],
                port=port,
                proxy_prefix=prefix,
                current_path=safe_path,
            )
            if rewritten_location is None:
                return _json_error(403, REDIRECT_REFUSED)
        elif locations:
            rewritten_location = rewrite_location(
                locations[0],
                port=port,
                proxy_prefix=prefix,
                current_path=safe_path,
            )

        is_head = method == "HEAD"
        no_body = is_head or status in _NO_BODY_STATUSES
        content_type = upstream.headers.get("content-type", "")
        media_type = content_type.split(";", 1)[0].strip().lower()
        if not no_body and media_type == "text/event-stream":
            sse_headers = _filter_response_headers(raw_items, keep_content_length=False)
            if rewritten_location is not None:
                sse_headers.append(("location", rewritten_location))
            stream_upstream = upstream
            stream_owned_client = owned_client
            hand_off = True

            async def _stream_sse() -> AsyncIterator[bytes]:
                try:
                    async for chunk in stream_upstream.aiter_raw():
                        if chunk:
                            yield chunk
                except (httpx.HTTPError, OSError, TimeoutError, asyncio.CancelledError):
                    return
                finally:
                    with suppress(Exception):
                        await stream_upstream.aclose()
                    if stream_owned_client is not None:
                        with suppress(Exception):
                            await stream_owned_client.aclose()

            response = StreamingResponse(_stream_sse(), status_code=status)
            for name, value in sse_headers:
                response.headers.append(name, value)
            return response

        if not no_body:
            declared = _parse_content_length(upstream.headers.get("content-length"))
            if declared is not None and declared > MAX_PROXY_BYTES:
                return _json_error(413, TOO_LARGE)
            chunks: list[bytes] = []
            total = 0
            async for chunk in upstream.aiter_raw():
                total += len(chunk)
                if total > MAX_PROXY_BYTES:
                    return _json_error(413, TOO_LARGE)
                chunks.append(chunk)
            payload = b"".join(chunks)
        else:
            payload = b""
    except (httpx.HTTPError, OSError, TimeoutError):
        invalidate_port_cache(projects, project=project, port=port)
        return _json_error(502, UNREACHABLE)
    finally:
        if not hand_off:
            if upstream is not None:
                with suppress(Exception):
                    await upstream.aclose()
            if owned_client is not None:
                with suppress(Exception):
                    await owned_client.aclose()

    keep_length = is_head and _parse_content_length(upstream.headers.get("content-length")) is not None
    out_headers = _filter_response_headers(raw_items, keep_content_length=keep_length)
    if rewritten_location is not None:
        out_headers.append(("location", rewritten_location))

    if no_body:
        response = Response(status_code=status)
        response.raw_headers = [
            (name.lower().encode("latin-1"), value.encode("latin-1"))
            for name, value in out_headers
        ]
        return response

    response = Response(content=payload, status_code=status)
    for name, value in out_headers:
        response.headers.append(name, value)
    return response


def _close_info(exc: websockets.exceptions.ConnectionClosed) -> tuple[int, str]:
    if exc.sent is not None and exc.sent.code == 1009:
        return 1009, TOO_LARGE
    if exc.rcvd is not None:
        return exc.rcvd.code, exc.rcvd.reason
    if exc.sent is not None:
        return exc.sent.code, exc.sent.reason
    return 1006, ""


async def _close_upstream(upstream: Any, code: int | None) -> None:
    try:
        await asyncio.wait_for(
            upstream.close(code=_sendable_close_code(code)),
            timeout=WS_CLOSE_TIMEOUT_SECONDS,
        )
    except Exception:
        pass


async def _close_downstream(websocket: WebSocket, code: int, reason: str = "") -> None:
    try:
        await websocket.close(code=_sendable_close_code(code), reason=_short_reason(reason))
    except Exception:
        pass


async def proxy_websocket(
    websocket: WebSocket,
    port: int,
    path: str,
    *,
    projects: WorkProjects,
    project: str,
    session_id: str,
    blocked: Collection[int] = (),
    open_timeout: float = WS_OPEN_TIMEOUT_SECONDS,
) -> None:
    """Proxy a WebSocket strictly to `ws://127.0.0.1:<port>` for a running project port."""
    try:
        await ensure_project_port(port, projects=projects, project=project, session_id=session_id, blocked=blocked)
        safe_path = validate_proxy_path(path, port=port, raw_path=_raw_path_from_scope(dict(websocket.scope)))
        safe_query = _validate_query(websocket.scope.get("query_string", b""))
        target = _build_target_url("ws", port, safe_path, safe_query)
    except ProxyRefused as exc:
        await _close_downstream(websocket, 4000 + exc.status_code, exc.detail)
        return

    raw_headers = [
        (k.decode("latin-1"), v.decode("latin-1"))
        for k, v in websocket.scope.get("headers", [])
    ]
    upstream_headers = _filter_request_headers(
        raw_headers,
        is_phone="phone" in websocket.scope,
        websocket=True,
    )
    subprotocols = [
        Subprotocol(proto)
        for proto in websocket.scope.get("subprotocols", [])
        if isinstance(proto, str) and proto
    ]

    connect_kwargs: dict[str, Any] = {
        "additional_headers": upstream_headers,
        "subprotocols": subprotocols or None,
        "compression": None,
        "max_size": MAX_PROXY_BYTES,
        "open_timeout": open_timeout,
        "close_timeout": WS_CLOSE_TIMEOUT_SECONDS,
    }
    if _SUPPORTS_WS_PROXY_ARG:
        connect_kwargs["proxy"] = None

    try:
        async with _WithoutRedirects(target, **connect_kwargs) as upstream:
            await websocket.accept(subprotocol=upstream.subprotocol)
            upstream_close_code = 1000

            async def client_to_upstream() -> None:
                nonlocal upstream_close_code
                while True:
                    try:
                        message = await websocket.receive()
                    except WebSocketDisconnect:
                        return
                    if message["type"] == "websocket.disconnect":
                        upstream_close_code = _sendable_close_code(message.get("code"))
                        return
                    if message.get("text") is not None:
                        text = message["text"]
                        if len(text.encode("utf-8")) > MAX_PROXY_BYTES:
                            upstream_close_code = 1009
                            await _close_downstream(websocket, 1009, TOO_LARGE)
                            return
                        try:
                            await upstream.send(text)
                        except websockets.exceptions.ConnectionClosed as exc:
                            close_code, close_reason = _close_info(exc)
                            await _close_downstream(websocket, close_code, close_reason)
                            return
                    elif message.get("bytes") is not None:
                        data = message["bytes"]
                        if len(data) > MAX_PROXY_BYTES:
                            upstream_close_code = 1009
                            await _close_downstream(websocket, 1009, TOO_LARGE)
                            return
                        try:
                            await upstream.send(data)
                        except websockets.exceptions.ConnectionClosed as exc:
                            close_code, close_reason = _close_info(exc)
                            await _close_downstream(websocket, close_code, close_reason)
                            return

            async def upstream_to_client() -> None:
                nonlocal upstream_close_code
                close_code = 1000
                close_reason = ""
                try:
                    async for message in upstream:
                        if isinstance(message, bytes):
                            if len(message) > MAX_PROXY_BYTES:
                                upstream_close_code = 1009
                                await _close_downstream(websocket, 1009, TOO_LARGE)
                                return
                            await websocket.send_bytes(message)
                        else:
                            if len(message.encode("utf-8")) > MAX_PROXY_BYTES:
                                upstream_close_code = 1009
                                await _close_downstream(websocket, 1009, TOO_LARGE)
                                return
                            await websocket.send_text(message)
                except (WebSocketDisconnect, ConnectionError):
                    return
                except websockets.exceptions.PayloadTooBig:
                    upstream_close_code = 1009
                    close_code, close_reason = 1009, TOO_LARGE
                except websockets.exceptions.ConnectionClosed as exc:
                    close_code, close_reason = _close_info(exc)
                else:
                    close_code = upstream.close_code or 1000
                    close_reason = upstream.close_reason or ""
                await _close_downstream(websocket, close_code, close_reason)

            tasks = {
                asyncio.create_task(client_to_upstream()),
                asyncio.create_task(upstream_to_client()),
            }
            try:
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
                for task in done:
                    if not task.cancelled() and (exc := task.exception()) is not None:
                        if not isinstance(
                            exc,
                            (WebSocketDisconnect, ConnectionError, websockets.exceptions.ConnectionClosed),
                        ):
                            raise exc
            finally:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await _close_upstream(upstream, upstream_close_code)
    except (WebSocketDisconnect, websockets.exceptions.ConnectionClosed):
        pass
    except (OSError, TimeoutError, websockets.exceptions.WebSocketException):
        invalidate_port_cache(projects, project=project, port=port)
        await _close_downstream(websocket, 4502, UNREACHABLE)
