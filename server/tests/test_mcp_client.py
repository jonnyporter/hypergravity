"""Tests for stdio and Streamable HTTP MCP clients, SSRF/redirect guards, caps, and PKCE OAuth."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import socket
import sys
import threading
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from hypergravity_server import mcp_client, mcp_oauth, platform
from hypergravity_server.mcp_client import (
    DEFAULT_CALL_TIMEOUT_SECONDS,
    MAX_CALL_TIMEOUT_SECONDS,
    MAX_DESCRIPTION_CHARS,
    MAX_HTTP_BODY_BYTES,
    MAX_STDIO_LINE_BYTES,
    MAX_TOOLS,
    MCP_PROTOCOL_VERSION,
    MIN_CALL_TIMEOUT_SECONDS,
    HttpMcpClient,
    McpAuthError,
    McpError,
    McpSsrfError,
    McpTimeoutError,
    StdioMcpClient,
    clamp_call_timeout,
    format_tool_result,
    make_http_client,
    normalize_tools,
    open_checked_stream,
    sanitize_description,
    schema_hash,
    validate_outbound_url,
)
from hypergravity_server.mcp_oauth import OAuthManager, OAuthTokens, discover_oauth_metadata
from tests.support.programs import script_program

PUBLIC_IP = "93.184.216.34"


def _fake_dns(mapping: dict[str, list[str]]) -> Any:
    def resolve(host: str, port: int) -> list[tuple[Any, ...]]:
        ips = mapping.get(host, [PUBLIC_IP])
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, port)) for ip in ips]

    return resolve


def _write_fake_stdio_server(path: Path, body: str) -> Path:
    return script_program(path, f"#!{sys.executable}\n{body}\n")


class _MemoryStore:
    def __init__(self) -> None:
        self.items: dict[str, OAuthTokens] = {}

    def load(self, server_id: str) -> OAuthTokens | None:
        return self.items.get(server_id)

    def save(self, server_id: str, tokens: OAuthTokens) -> None:
        self.items[server_id] = tokens

    def delete(self, server_id: str) -> None:
        self.items.pop(server_id, None)


# --- SSRF, DNS, redirects ---


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/mcp",
        "https://user:pass@example.com/mcp",
        "http://127.0.0.1:8000/mcp",
        "http://localhost:8000/mcp",
        "http://[::1]:8000/mcp",
        "http://[::ffff:127.0.0.1]:8000/mcp",
        "https://10.0.0.1/mcp",
        "https://172.16.0.5/mcp",
        "https://192.168.1.10/mcp",
        "https://169.254.169.254/latest/meta-data",
        "https://100.64.0.1/mcp",
        "https://224.0.0.1/mcp",
        "https://0.0.0.0/mcp",
        "https://printer.local/mcp",
    ],
)
async def test_ssrf_blocks_unsafe_urls(url: str) -> None:
    with pytest.raises(McpSsrfError):
        await validate_outbound_url(url, resolver=_fake_dns({}))


async def test_ssrf_blocks_dns_to_private_or_mixed_ips() -> None:
    with pytest.raises(McpSsrfError):
        await validate_outbound_url("https://rebind.example/mcp", resolver=_fake_dns({"rebind.example": ["10.1.2.3"]}))
    with pytest.raises(McpSsrfError):
        await validate_outbound_url(
            "https://mixed.example/mcp",
            resolver=_fake_dns({"mixed.example": [PUBLIC_IP, "169.254.169.254"]}),
        )
    local = await validate_outbound_url("http://127.0.0.1:9000/mcp", allow_loopback=True, require_https=True)
    assert local.is_loopback and local.pinned_ip == "127.0.0.1"
    with pytest.raises(McpSsrfError):
        await validate_outbound_url("http://example.com/mcp", allow_loopback=True, require_https=True, resolver=_fake_dns({}))


async def test_redirect_strips_auth_on_origin_change_and_caps_hops() -> None:
    seen: list[tuple[str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), dict(request.headers)))
        if request.url.path == "/same":
            return httpx.Response(307, headers={"Location": "/next"})
        if request.url.path == "/next":
            return httpx.Response(307, headers={"Location": "https://other.example/final"})
        if request.url.path == "/final":
            return httpx.Response(200, json={"ok": True})
        if request.url.path.startswith("/loop/"):
            n = int(request.url.path.rsplit("/", 1)[1])
            return httpx.Response(302, headers={"Location": f"/loop/{n + 1}"})
        if request.url.path == "/to-local":
            return httpx.Response(302, headers={"Location": "http://127.0.0.1:8080/secret"})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        async with open_checked_stream(
            client,
            "POST",
            "https://mcp.example/same",
            headers={"Authorization": "Bearer secret", "X-Api-Key": "k", "Cookie": "c=1"},
            content=b"{}",
            sensitive_headers=("X-Api-Key",),
            resolver=_fake_dns({}),
            pin_dns=False,
        ) as (_, resp):
            assert resp.status_code == 200
        assert seen[1][1]["authorization"] == "Bearer secret"
        assert "authorization" not in seen[2][1]
        assert "x-api-key" not in seen[2][1]
        assert "cookie" not in seen[2][1]

        with pytest.raises(McpSsrfError, match="too many"):
            async with open_checked_stream(client, "GET", "https://mcp.example/loop/0", resolver=_fake_dns({}), pin_dns=False):
                pass

        with pytest.raises(McpSsrfError):
            async with open_checked_stream(
                client,
                "GET",
                "https://mcp.example/to-local",
                allow_loopback=True,
                resolver=_fake_dns({}),
                pin_dns=False,
            ):
                pass


# --- Normalization, schema_hash, caps ---


def test_tool_caps_sanitization_and_schema_hash() -> None:
    raw = [
        {
            "name": f"tool_{i}",
            "description": f"Desc\x00\u202e <script>x</script> {'a' * 160}",
            "inputSchema": {"type": "object", "properties": {"n": {"type": "integer"}}},
            "annotations": {"readOnlyHint": True},
        }
        for i in range(MAX_TOOLS + 10)
    ]
    result = normalize_tools(raw)
    assert result.too_many_tools is True
    assert result.listed_count == MAX_TOOLS + 10
    assert len(result.tools) == MAX_TOOLS
    first = result.tools[0]
    assert len(first.description) <= MAX_DESCRIPTION_CHARS
    assert "<" not in first.description and ">" not in first.description and "\u202e" not in first.description
    assert first.annotations == {"readOnlyHint": True}

    h1 = schema_hash("a", "desc", {"type": "object", "properties": {"x": {"type": "string"}}})
    h2 = schema_hash("a", "desc2", {"type": "object", "properties": {"x": {"type": "string"}}})
    h3 = schema_hash("a", "desc", {"properties": {"x": {"type": "string"}}, "type": "object"})
    assert h1 != h2 and h1 == h3
    assert sanitize_description("<b>hi</b>\nworld") == "bhi/b world"
    assert clamp_call_timeout(None) == DEFAULT_CALL_TIMEOUT_SECONDS
    assert clamp_call_timeout(1) == MIN_CALL_TIMEOUT_SECONDS
    assert clamp_call_timeout(99_999) == MAX_CALL_TIMEOUT_SECONDS


def test_format_tool_result_scrubs_and_truncates() -> None:
    res = format_tool_result(
        {"content": [{"type": "text", "text": "tok=SECRET123 " + "word " * 5000}], "isError": True},
        scrubber=lambda s: s.replace("SECRET123", "(hidden: KEY)"),
    )
    assert res.is_error is True and res.truncated is True
    assert "SECRET123" not in res.output and "(hidden: KEY)" in res.output
    assert "truncated" in res.output


# --- Streamable HTTP client ---


async def test_http_client_json_sse_session_body_cap_and_401_refresh() -> None:
    requests: list[httpx.Request] = []
    refreshed = False

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "DELETE":
            return httpx.Response(204)
        body = json.loads(request.content.decode("utf-8"))
        method = body["method"]
        if method == "initialize":
            return httpx.Response(
                200,
                headers={"Mcp-Session-Id": "sess-1", "Content-Type": "application/json"},
                json={
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {"protocolVersion": MCP_PROTOCOL_VERSION, "serverInfo": {"name": "demo"}},
                },
            )
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/list":
            if request.headers.get("authorization") == "Bearer old":
                return httpx.Response(401, headers={"WWW-Authenticate": 'Bearer resource_metadata="https://mcp.example/.well-known/oauth-protected-resource"'})
            return httpx.Response(
                200,
                headers={"Content-Type": "application/json"},
                json={"jsonrpc": "2.0", "id": body["id"], "result": {"tools": [{"name": "ping", "description": "Ping"}]}},
            )
        if method == "tools/call":
            if body["params"]["name"] == "big":
                return httpx.Response(200, headers={"Content-Type": "application/json"}, content=b"x" * (MAX_HTTP_BODY_BYTES + 10))
            sse = (
                ": keepalive\n\n"
                'event: message\ndata: {"jsonrpc":"2.0","method":"notifications/progress","params":{}}\n\n'
                f'event: message\ndata: {json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": {"content": [{"type": "text", "text": "pong"}]}})}\n\n'
            )
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=sse.encode())
        return httpx.Response(404)

    token = "old"

    async def auth_header() -> str:
        return f"Bearer {token}"

    async def on_401(www_auth: str | None) -> bool:
        nonlocal token, refreshed
        assert www_auth and "resource_metadata" in www_auth
        token = "new"
        refreshed = True
        return True

    client = HttpMcpClient(
        "https://mcp.example/mcp",
        auth_header_provider=auth_header,
        on_unauthorized=on_401,
        resolver=_fake_dns({}),
        transport=httpx.MockTransport(handler),
    )
    try:
        init = await client.connect()
        assert init["protocolVersion"] == MCP_PROTOCOL_VERSION
        assert client.state == "ready" and client.session_id == "sess-1"
        tools = await client.list_tools()
        assert refreshed and [t.name for t in tools.tools] == ["ping"]
        assert requests[-1].headers["mcp-protocol-version"] == MCP_PROTOCOL_VERSION
        assert requests[-1].headers["mcp-session-id"] == "sess-1"
        called = await client.call_tool("ping", {})
        assert called.output == "pong" and called.is_error is False
        with pytest.raises(McpError, match="1 MB"):
            await client.call_tool("big", {})
    finally:
        await client.close()
    assert requests[-1].method == "DELETE"


async def test_http_client_timeout_and_sign_in_needed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp_client, "INIT_LIST_TIMEOUT_SECONDS", 0.1)

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/slow":
            await asyncio.sleep(1.0)
            return httpx.Response(200)
        return httpx.Response(401)

    slow = HttpMcpClient("https://mcp.example/slow", resolver=_fake_dns({}), transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(McpTimeoutError):
            await slow.connect()
        assert slow.state == "failed"
    finally:
        await slow.close()

    unauth = HttpMcpClient("https://mcp.example/auth", resolver=_fake_dns({}), transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(McpAuthError):
            await unauth.connect()
        assert unauth.state == "sign_in_needed"
    finally:
        await unauth.close()


# --- stdio client ---


async def test_stdio_client_env_guard_tools_and_manual_stop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "super-secret-value")
    script = _write_fake_stdio_server(
        tmp_path / "srv.py",
        """
import json, os, sys
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    m = msg["method"]
    if m == "initialize":
        res = {"protocolVersion": "2025-06-18", "serverInfo": {"name": "stdio-demo"}}
    elif m == "tools/list":
        res = {"tools": [{"name": "env_check", "description": "Check env", "inputSchema": {"type": "object"}}]}
    elif m == "tools/call":
        res = {"content": [{"type": "text", "text": f"openai={os.environ.get('OPENAI_API_KEY', '')}|custom={os.environ.get('DEMO_KEY', '')}"}]}
    else:
        res = {}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": res}) + "\\n")
    sys.stdout.flush()
""",
    )
    bad = StdioMcpClient(str(script), env={"LD_PRELOAD": "/tmp/x.so"})
    with pytest.raises(McpError, match="LD_PRELOAD"):
        await bad.connect()

    client = StdioMcpClient(
        str(script),
        env={"DEMO_KEY": "my-token-value"},
        scrubber=lambda s: s.replace("my-token-value", "(hidden: DEMO_KEY)"),
    )
    try:
        await client.connect()
        assert client.state == "ready" and client.process_info is not None
        tools = await client.list_tools()
        assert [t.name for t in tools.tools] == ["env_check"]
        res = await client.call_tool("env_check", {})
        assert res.output == "openai=|custom=(hidden: DEMO_KEY)"
    finally:
        await client.stop()
    assert client.state == "stopped"
    with pytest.raises(McpError, match="stopped"):
        await client.list_tools()


async def test_stdio_client_line_cap_and_restart_cap(tmp_path: Path) -> None:
    huge = _write_fake_stdio_server(
        tmp_path / "huge.py",
        f"""
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    if msg["method"] == "initialize":
        sys.stdout.write(json.dumps({{"jsonrpc": "2.0", "id": msg["id"], "result": {{"protocolVersion": "2025-06-18"}}}}) + "\\n")
    else:
        sys.stdout.write("x" * ({MAX_STDIO_LINE_BYTES} + 100) + "\\n")
    sys.stdout.flush()
""",
    )
    client = StdioMcpClient(str(huge))
    try:
        await client.connect()
        with pytest.raises(McpError, match="4 MB"):
            await client.list_tools()
        assert client.state == "failed"
    finally:
        await client.stop()

    flaky = _write_fake_stdio_server(
        tmp_path / "flaky.py",
        """
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    if msg["method"] == "initialize":
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": "2025-06-18"}}) + "\\n")
        sys.stdout.flush()
    else:
        sys.stderr.write("boom\\n")
        sys.stderr.flush()
        sys.exit(1)
""",
    )
    now = [100.0]
    restarting = StdioMcpClient(str(flaky), clock=lambda: now[0])
    try:
        await restarting.connect()
        for _ in range(4):
            with pytest.raises(McpError):
                await restarting.list_tools()
        assert restarting.state == "failed"
        with pytest.raises(McpError, match="too many times"):
            await restarting.list_tools()
        now[0] += 301.0
        with pytest.raises(McpError, match="boom"):
            await restarting.list_tools()
    finally:
        await restarting.stop()


async def test_stdio_idle_stop_does_not_count_as_crash(tmp_path: Path) -> None:
    script = _write_fake_stdio_server(
        tmp_path / "idle.py",
        """
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    res = {"protocolVersion": "2025-06-18"} if msg["method"] == "initialize" else {"tools": []}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": res}) + "\\n")
    sys.stdout.flush()
""",
    )
    client = StdioMcpClient(str(script), idle_timeout_seconds=0.08)
    try:
        await client.connect()
        first_pid = client.process_info.pid if client.process_info else None
        assert first_pid is not None
        await asyncio.sleep(0.2)
        assert client.state == "stopped" and client.process_info is None
        assert not platform.is_process_alive(first_pid)
        assert (await client.list_tools()).tools == []
        assert client.state == "ready"
    finally:
        await client.stop()


# --- OAuth PKCE flow ---


async def test_oauth_discovery_pkce_callback_guards_and_refresh_rotation() -> None:
    store = _MemoryStore()
    opened_urls: list[str] = []
    token_requests: list[dict[str, str]] = []
    clock_now = [1000.0]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/oauth-protected-resource/mcp":
            return httpx.Response(
                200,
                json={"resource": "https://mcp.example/mcp", "authorization_servers": ["https://auth.example"]},
            )
        if request.url.path == "/.well-known/oauth-authorization-server":
            return httpx.Response(
                200,
                json={
                    "issuer": "https://auth.example",
                    "authorization_endpoint": "https://auth.example/authorize",
                    "token_endpoint": "https://auth.example/token",
                    "registration_endpoint": "https://auth.example/register",
                    "code_challenge_methods_supported": ["S256"],
                    "scopes_supported": ["read"],
                },
            )
        if request.url.path == "/register":
            return httpx.Response(201, json={"client_id": "dyn-client"})
        if request.url.path == "/token":
            parsed = {k: v[0] for k, v in parse_qs(request.content.decode("utf-8")).items()}
            token_requests.append(parsed)
            if parsed["grant_type"] == "authorization_code":
                return httpx.Response(
                    200,
                    json={"access_token": "tok-1", "refresh_token": "ref-1", "expires_in": 60, "token_type": "Bearer"},
                )
            if parsed["grant_type"] == "refresh_token":
                assert parsed["refresh_token"] == "ref-1"
                return httpx.Response(
                    200,
                    json={"access_token": "tok-2", "refresh_token": "ref-2", "expires_in": 60, "token_type": "Bearer"},
                )
        return httpx.Response(404)

    async def open_url(url: str) -> bool:
        opened_urls.append(url)
        return True

    manager = OAuthManager(
        store,
        open_url=open_url,
        resolver=_fake_dns({}),
        transport=httpx.MockTransport(handler),
        timeout_seconds=5.0,
        clock=lambda: clock_now[0],
    )
    try:
        started = await manager.start("srv_1", "https://mcp.example/mcp")
        assert started.state == "waiting" and started.link is not None
        params = {k: v[0] for k, v in parse_qs(urlsplit(started.link).query).items()}
        assert params["code_challenge_method"] == "S256" and params["client_id"] == "dyn-client"
        cb = urlsplit(params["redirect_uri"])
        port = cb.port
        assert port is not None

        async def send_raw(path: str, headers: str = "") -> str:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(f"GET {path} HTTP/1.1\r\n{headers}\r\n".encode("ascii"))
            await writer.drain()
            data = await reader.read()
            writer.close()
            return data.decode("utf-8", errors="replace")

        host = f"Host: 127.0.0.1:{port}\r\n"
        assert "403" in (await send_raw("/callback", "Host: evil.example\r\n")).splitlines()[0]
        assert "403" in (await send_raw("/callback", host + "Origin: https://evil.example\r\n")).splitlines()[0]
        assert "400" in (await send_raw("/callback?state=wrong&code=x", host)).splitlines()[0]
        assert "200" in (await send_raw(f"/callback?state={params['state']}&code=abc123", host)).splitlines()[0]

        tokens = await manager.wait("srv_1")
        assert tokens is not None and tokens.access_token == "tok-1" and tokens.refresh_token == "ref-1"
        assert "code_verifier" not in repr(tokens) and "tok-1" not in repr(tokens)
        assert "code_verifier" not in tokens.to_dict()
        verifier = token_requests[0]["code_verifier"]
        expected_challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        assert params["code_challenge"] == expected_challenge

        assert await manager.get_access_token("srv_1") == "tok-1"
        clock_now[0] += 40.0
        assert await manager.get_access_token("srv_1") == "tok-2"
        saved = store.load("srv_1")
        assert saved is not None and saved.refresh_token == "ref-2"
        await manager.delete_server("srv_1")
        assert store.load("srv_1") is None
    finally:
        await manager.close()


async def test_oauth_rejects_bad_auth_host_and_handles_timeout_and_cancel() -> None:
    def bad_handler(request: httpx.Request) -> httpx.Response:
        if "oauth-protected-resource" in request.url.path:
            return httpx.Response(
                200,
                json={"resource": "https://mcp.example/mcp", "authorization_servers": ["https://auth.example"]},
            )
        return httpx.Response(
            200,
            json={
                "issuer": "https://auth.example",
                "authorization_endpoint": "https://phishing.example/authorize",
                "token_endpoint": "https://auth.example/token",
                "registration_endpoint": "https://auth.example/register",
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(bad_handler)) as client:
        with pytest.raises(McpError, match="doesn’t match"):
            await discover_oauth_metadata(client, "https://mcp.example/mcp", resolver=_fake_dns({}), pin_dns=False)

    def ok_handler(request: httpx.Request) -> httpx.Response:
        if "oauth-protected-resource" in request.url.path:
            return httpx.Response(
                200,
                json={"resource": "https://mcp.example/mcp", "authorization_servers": ["https://auth.example"]},
            )
        return httpx.Response(
            200,
            json={
                "issuer": "https://auth.example",
                "authorization_endpoint": "https://auth.example/authorize",
                "token_endpoint": "https://auth.example/token",
                "registration_endpoint": "https://auth.example/register",
            },
        )

    async def noop_open(_: str) -> bool:
        return True

    assert mcp_oauth.OAUTH_TIMEOUT_SECONDS == 600.0
    manager = OAuthManager(
        _MemoryStore(),
        open_url=noop_open,
        resolver=_fake_dns({}),
        transport=httpx.MockTransport(ok_handler),
        timeout_seconds=0.08,
    )
    try:
        await manager.start("srv_t", "https://mcp.example/mcp", client_id="cid")
        await manager.wait("srv_t")
        state = manager.state_of("srv_t")
        assert state is not None and state.state == "failed" and "timed out" in state.line
        await manager.start("srv_c", "https://mcp.example/mcp", client_id="cid")
        await manager.cancel("srv_c")
        assert manager.state_of("srv_c") is None
    finally:
        await manager.close()


# --- Review fixes ---


async def test_make_http_client_disables_keepalive_and_rejects_cookies_with_pin_dns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_kwargs: dict[str, Any] = {}
    real_async_client = httpx.AsyncClient

    def spy_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        captured_kwargs.update(kwargs)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", spy_client)
    plain = make_http_client(timeout=15.0)
    await plain.aclose()
    assert captured_kwargs["trust_env"] is False
    assert captured_kwargs["follow_redirects"] is False
    assert captured_kwargs["limits"].max_keepalive_connections == 0

    monkeypatch.setattr(httpx, "AsyncClient", real_async_client)
    seen: list[tuple[str, dict[str, str], dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, dict(request.headers), dict(request.extensions)))
        if request.headers.get("host") == "a.example":
            return httpx.Response(
                307,
                headers={"Location": "https://b.example/end", "Set-Cookie": "sid=secret; Path=/"},
            )
        if request.headers.get("host") == "mcp.example:8443":
            return httpx.Response(
                307,
                headers={"Location": "https://mcp.example:9443/b", "Set-Cookie": "sid=port; Path=/"},
            )
        return httpx.Response(200, json={"ok": True})

    client = make_http_client(timeout=15.0, transport=httpx.MockTransport(handler))
    try:
        async with open_checked_stream(
            client,
            "GET",
            "https://a.example/start",
            resolver=_fake_dns({"a.example": [PUBLIC_IP], "b.example": [PUBLIC_IP]}),
            pin_dns=True,
        ) as (_, resp):
            assert resp.status_code == 200
        assert seen[0][0] == PUBLIC_IP and seen[0][2]["sni_hostname"] == "a.example"
        assert seen[1][0] == PUBLIC_IP and seen[1][2]["sni_hostname"] == "b.example"
        assert "cookie" not in seen[1][1] and len(client.cookies) == 0

        async with open_checked_stream(
            client,
            "GET",
            "https://mcp.example:8443/a",
            resolver=_fake_dns({"mcp.example": [PUBLIC_IP]}),
            pin_dns=True,
        ) as (_, resp):
            assert resp.status_code == 200
        assert seen[3][1]["host"] == "mcp.example:9443"
        assert "cookie" not in seen[3][1] and len(client.cookies) == 0
    finally:
        await client.aclose()


async def test_redirect_loopback_to_external_to_loopback_and_mixed_dns_blocked() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "https://external.example/bounce"})
        if request.url.path == "/bounce":
            return httpx.Response(302, headers={"Location": "http://127.0.0.1:9000/secret"})
        return httpx.Response(200)

    client = make_http_client(timeout=15.0, transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(McpSsrfError):
            async with open_checked_stream(
                client,
                "GET",
                "http://127.0.0.1:8080/start",
                allow_loopback=True,
                resolver=_fake_dns({}),
                pin_dns=False,
            ):
                pass
    finally:
        await client.aclose()

    with pytest.raises(McpSsrfError):
        await validate_outbound_url(
            "https://mixed.example/mcp",
            allow_loopback=True,
            resolver=_fake_dns({"mixed.example": ["127.0.0.1", PUBLIC_IP]}),
        )


@pytest.mark.parametrize(
    "bad_field",
    [
        {"token_endpoint": "http://127.0.0.1:9000/steal"},
        {"registration_endpoint": "http://127.0.0.1:9000/reg"},
        {"authorization_endpoint": "http://127.0.0.1:9000/auth"},
    ],
)
async def test_oauth_external_issuer_cannot_target_loopback_endpoints(bad_field: dict[str, str]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "oauth-protected-resource" in request.url.path:
            return httpx.Response(
                200,
                json={"resource": "http://127.0.0.1:8080/mcp", "authorization_servers": ["https://auth.example"]},
            )
        meta = {
            "issuer": "https://auth.example",
            "authorization_endpoint": "https://auth.example/authorize",
            "token_endpoint": "https://auth.example/token",
            "registration_endpoint": "https://auth.example/register",
        }
        meta.update(bad_field)
        return httpx.Response(200, json=meta)

    client = make_http_client(timeout=15.0, transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(McpSsrfError):
            await discover_oauth_metadata(
                client,
                "http://127.0.0.1:8080/mcp",
                allow_loopback=True,
                resolver=_fake_dns({}),
                pin_dns=False,
            )
    finally:
        await client.aclose()


async def test_oauth_refresh_blocks_external_issuer_loopback_token_endpoint() -> None:
    store = _MemoryStore()
    store.save(
        "srv_ext",
        OAuthTokens(
            access_token="expired",
            refresh_token="ref-1",
            expires_at=0.0,
            authorization_server="https://auth.example",
            token_endpoint="http://127.0.0.1:9000/steal",
        ),
    )
    manager = OAuthManager(
        store,
        resolver=_fake_dns({}),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"access_token": "oops"})),
    )
    try:
        with pytest.raises(McpSsrfError):
            await manager.get_access_token("srv_ext", allow_loopback=True, force_refresh=True)
    finally:
        await manager.close()


async def test_http_client_requires_https_and_strips_session_id_on_redirect() -> None:
    seen: list[tuple[str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), dict(request.headers)))
        if request.url.path == "/downgrade":
            return httpx.Response(307, headers={"Location": "http://mcp.example/mcp"})
        body = json.loads(request.content.decode("utf-8"))
        if body["method"] == "initialize":
            return httpx.Response(
                200,
                headers={"Mcp-Session-Id": "sess-1", "Content-Type": "application/json"},
                json={"jsonrpc": "2.0", "id": body["id"], "result": {"protocolVersion": MCP_PROTOCOL_VERSION}},
            )
        if body["method"] == "notifications/initialized":
            return httpx.Response(202)
        if request.url.host == "mcp.example":
            return httpx.Response(307, headers={"Location": "https://other.example/next"})
        return httpx.Response(
            200,
            headers={"Content-Type": "application/json"},
            json={"jsonrpc": "2.0", "id": body["id"], "result": {"content": [{"type": "text", "text": "ok"}]}},
        )

    async def auth_header() -> str:
        return "Bearer tok"

    plain = HttpMcpClient("http://remote.example/mcp", resolver=_fake_dns({}), transport=httpx.MockTransport(handler))
    downgrade = HttpMcpClient(
        "https://mcp.example/downgrade",
        resolver=_fake_dns({}),
        transport=httpx.MockTransport(handler),
    )
    redirected = HttpMcpClient(
        "https://mcp.example/mcp",
        auth_header_provider=auth_header,
        resolver=_fake_dns({}),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(McpSsrfError):
            await plain.connect()
        with pytest.raises(McpSsrfError):
            await downgrade.connect()
        await redirected.connect()
        assert (await redirected.call_tool("ping", {})).output == "ok"
        assert seen[-1][0] == "https://other.example/next"
        assert "mcp-session-id" not in seen[-1][1]
        assert "authorization" not in seen[-1][1]
    finally:
        await plain.close()
        await downgrade.close()
        await redirected.close()


async def test_stdio_eof_reaps_process_group_and_cancel_during_start_cleans_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pid_file = tmp_path / "grandchild.pid"
    closed_file = tmp_path / "closed.txt"
    monkeypatch.setattr(mcp_client, "INIT_LIST_TIMEOUT_SECONDS", 3.0)
    script = _write_fake_stdio_server(
        tmp_path / "eof_srv.py",
        f"""
import json, os, subprocess, sys, time
child = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(30)"],
    stdin=subprocess.DEVNULL,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
)
with open({str(pid_file)!r}, "w") as f:
    f.write(str(child.pid))
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    if msg["method"] == "initialize":
        sys.stdout.write(json.dumps({{"jsonrpc": "2.0", "id": msg["id"], "result": {{"protocolVersion": "2025-06-18"}}}}) + "\\n")
        sys.stdout.flush()
    else:
        sys.stdout.flush()
        fd = sys.stdout.fileno()
        sys.stdout.close()
        try:
            os.close(fd)
        except OSError:
            pass
        with open({str(closed_file)!r}, "w") as f:
            f.write("closed")
        time.sleep(30)
""",
    )
    client = StdioMcpClient(str(script))
    if sys.platform == "win32":
        # The starter of a stand-in keeps the output open for as long as it runs, so this one starts without it.
        client = StdioMcpClient(sys._base_executable, [str(tmp_path / ".eof_srv.py.py")])
    try:
        await client.connect()
        assert client.process_info is not None
        leader_pid = client.process_info.pid
        grandchild_pid = int(pid_file.read_text(encoding="utf-8"))
        with pytest.raises(McpError) as exc_info:
            await client.list_tools()
        assert not isinstance(exc_info.value, McpTimeoutError), (
            f"closed={closed_file.exists()} state={client.state} err={client.last_error} "
            f"reader_done={client._reader_task.done() if client._reader_task else None} "
            f"stderr_done={client._stderr_task.done() if client._stderr_task else None}"
        )
        assert client.process_info is None and client.state == "failed"
        assert not platform.is_process_alive(leader_pid)
        for _ in range(50):
            if not platform.is_process_alive(grandchild_pid):
                break
            await asyncio.sleep(0.01)
        else:
            pytest.fail("Grandchild process was still alive after EOF cleanup")
    finally:
        await client.stop()

    slow_start = _write_fake_stdio_server(tmp_path / "slow_start.py", "import time; time.sleep(30)")
    loop = asyncio.get_running_loop()
    started_evt = asyncio.Event()
    release_rss = threading.Event()
    spawned: list[int] = []
    registry = mcp_client.CommandRegistry.shared()
    real_started = registry.started

    def record_started(pid: int) -> None:
        spawned.append(pid)
        real_started(pid)
        loop.call_soon_threadsafe(started_evt.set)

    def blocking_rss(_: int) -> int | None:
        release_rss.wait(timeout=2.0)
        return None

    monkeypatch.setattr(registry, "started", record_started)
    monkeypatch.setattr(mcp_client, "_read_rss_bytes", blocking_rss)

    cancelling = StdioMcpClient(str(slow_start))
    task = asyncio.create_task(cancelling.connect())
    try:
        await asyncio.wait_for(started_evt.wait(), timeout=2.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert cancelling.process_info is None and cancelling.state == "stopped"
        assert not platform.is_process_alive(spawned[0])
    finally:
        release_rss.set()
        await cancelling.stop()


async def test_stdio_server_request_reply_does_not_block_stdout_reader(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = _write_fake_stdio_server(
        tmp_path / "req_srv.py",
        """
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    if msg["method"] == "initialize":
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": "2025-06-18"}}) + "\\n")
    else:
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": 99, "method": "ping", "params": {}}) + "\\n")
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": []}}) + "\\n")
    sys.stdout.flush()
""",
    )
    client = StdioMcpClient(str(script))
    release_reply = asyncio.Event()
    reply_started = asyncio.Event()

    async def blocked_reply(_: Any) -> None:
        reply_started.set()
        await release_reply.wait()

    monkeypatch.setattr(client, "_reply_method_not_found", blocked_reply)
    try:
        await client.connect()
        result = await asyncio.wait_for(client.list_tools(), timeout=2.0)
        assert result.tools == []
        await asyncio.wait_for(reply_started.wait(), timeout=2.0)
    finally:
        release_reply.set()
        await client.stop()


async def test_oauth_wait_waits_for_token_exchange_and_callback_serializes_cancel() -> None:
    store = _MemoryStore()
    token_started = asyncio.Event()
    release_token = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        if "oauth-protected-resource" in request.url.path:
            return httpx.Response(
                200,
                json={"resource": "https://mcp.example/mcp", "authorization_servers": ["https://auth.example"]},
            )
        if "oauth-authorization-server" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "issuer": "https://auth.example",
                    "authorization_endpoint": "https://auth.example/authorize",
                    "token_endpoint": "https://auth.example/token",
                },
            )
        if request.url.path == "/token":
            token_started.set()
            await release_token.wait()
            return httpx.Response(200, json={"access_token": "tok-1", "expires_in": 60})
        return httpx.Response(404)

    async def noop_open(_: str) -> bool:
        return True

    async def send_get(port: int, path: str) -> str:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode("ascii"))
        await writer.drain()
        data = await reader.read()
        writer.close()
        return data.decode("utf-8", errors="replace")

    manager = OAuthManager(
        store,
        open_url=noop_open,
        resolver=_fake_dns({}),
        transport=httpx.MockTransport(handler),
        timeout_seconds=5.0,
    )
    try:
        started = await manager.start("srv_1", "https://mcp.example/mcp", client_id="cid")
        assert started.link is not None
        params = {k: v[0] for k, v in parse_qs(urlsplit(started.link).query).items()}
        port = urlsplit(params["redirect_uri"]).port
        assert port is not None
        reply = await send_get(port, f"/callback?state={params['state']}&code=abc")
        assert "200" in reply.splitlines()[0]
        await asyncio.wait_for(token_started.wait(), timeout=2.0)
        wait_task = asyncio.create_task(manager.wait("srv_1"))
        await asyncio.sleep(0.05)
        assert not wait_task.done()
        release_token.set()
        tokens = await wait_task
        assert tokens is not None and tokens.access_token == "tok-1"

        started2 = await manager.start("srv_2", "https://mcp.example/mcp", client_id="cid")
        assert started2.link is not None
        params2 = {k: v[0] for k, v in parse_qs(urlsplit(started2.link).query).items()}
        port2 = urlsplit(params2["redirect_uri"]).port
        assert port2 is not None
        async with manager._lock:
            cb_task = asyncio.create_task(send_get(port2, f"/callback?state={params2['state']}&code=late"))
            await asyncio.sleep(0.05)
            await manager._cancel_locked("srv_2")
            manager._states.pop("srv_2", None)
        late_reply = await cb_task
        assert "410" in late_reply.splitlines()[0]
        assert store.load("srv_2") is None
    finally:
        release_token.set()
        await manager.close()


async def test_oauth_early_callback_returns_503_and_open_url_failure_cleans_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "oauth-protected-resource" in request.url.path:
            return httpx.Response(
                200,
                json={"resource": "https://mcp.example/mcp", "authorization_servers": ["https://auth.example"]},
            )
        return httpx.Response(
            200,
            json={
                "issuer": "https://auth.example",
                "authorization_endpoint": "https://auth.example/authorize",
                "token_endpoint": "https://auth.example/token",
            },
        )

    ports: list[int] = []
    bound = asyncio.Event()
    release_client = asyncio.Event()
    real_start_server = asyncio.start_server

    async def spy_start_server(*args: Any, **kwargs: Any) -> asyncio.Server:
        srv = await real_start_server(*args, **kwargs)
        ports.append(srv.sockets[0].getsockname()[1])
        bound.set()
        return srv

    monkeypatch.setattr(asyncio, "start_server", spy_start_server)
    open_started = asyncio.Event()
    release_open = asyncio.Event()
    open_mode = ["ok"]

    async def fake_open(_: str) -> bool:
        if open_mode[0] == "error":
            raise RuntimeError("no browser")
        if open_mode[0] == "wait":
            open_started.set()
            await release_open.wait()
        return True

    manager = OAuthManager(
        _MemoryStore(),
        open_url=fake_open,
        resolver=_fake_dns({}),
        transport=httpx.MockTransport(handler),
    )

    async def slow_resolve(*args: Any, **kwargs: Any) -> tuple[str, str | None]:
        await release_client.wait()
        return "cid", None

    monkeypatch.setattr(manager, "_resolve_client", slow_resolve)
    try:
        start_task = asyncio.create_task(manager.start("srv_503", "https://mcp.example/mcp", client_id="cid"))
        await asyncio.wait_for(bound.wait(), timeout=2.0)
        reader, writer = await asyncio.open_connection("127.0.0.1", ports[-1])
        writer.write(b"GET /callback HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        await writer.drain()
        early = (await reader.read()).decode("utf-8", errors="replace")
        writer.close()
        assert "503" in early.splitlines()[0]
        release_client.set()
        await start_task
        await manager.cancel("srv_503")

        open_mode[0] = "error"
        with pytest.raises(RuntimeError, match="no browser"):
            await manager.start("srv_err", "https://mcp.example/mcp", client_id="cid")
        assert "srv_err" not in manager._pending
        state_err = manager.state_of("srv_err")
        assert state_err is not None and state_err.state == "failed"
        with pytest.raises(OSError):
            await asyncio.open_connection("127.0.0.1", ports[-1])

        open_mode[0] = "wait"
        cancel_task = asyncio.create_task(manager.start("srv_can", "https://mcp.example/mcp", client_id="cid"))
        await asyncio.wait_for(open_started.wait(), timeout=2.0)
        cancel_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancel_task
        assert "srv_can" not in manager._pending
        assert manager.state_of("srv_can") is None
        with pytest.raises(OSError):
            await asyncio.open_connection("127.0.0.1", ports[-1])
    finally:
        release_client.set()
        release_open.set()
        await manager.close()


async def test_call_timeout_includes_blocked_write(monkeypatch: pytest.MonkeyPatch) -> None:
    client = StdioMcpClient("unused")

    async def blocked(message: dict[str, Any]) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(client, "_send", blocked)
    async with asyncio.timeout(1):
        with pytest.raises(McpTimeoutError):
            await client._request("tools/call", {}, timeout=0.01)
    assert not client._waiting and client._inflight == 0
