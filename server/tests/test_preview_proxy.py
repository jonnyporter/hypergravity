"""Tests for the project-only Preview HTTP/WS proxy and MacChannel protocol fixes."""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx
import pytest
import websockets.asyncio.server
from fastapi import FastAPI, Request, WebSocket

from hypergravity_server.channel import CHUNK, WINDOW
from hypergravity_server.preview.proxy import (
    MAX_PROXY_BYTES,
    PATH_REFUSED,
    PORT_REFUSED,
    REDIRECT_REFUSED,
    TOO_LARGE,
    ProxyRefused,
    blocked_ports,
    ensure_project_port,
    project_ports,
    proxy_http,
    proxy_websocket,
    rewrite_location,
    validate_proxy_path,
)
from hypergravity_server.work_projects import Program
from tests.test_channel import serving

PROJECT = "/tmp/example-project"
SESSION = "s1"


def _program(
    port: int,
    *,
    project: str = PROJECT,
    session: str | None = SESSION,
) -> Program:
    return Program(
        pid=1234,
        started_at="2026-12-26T00:00:00Z",
        seconds=10,
        name="vite",
        command="vite",
        folder=project,
        project=project,
        session=session,
        ports=[port],
        cpu=0.0,
        memory=1024,
        is_agent=False,
        is_left_over=False,
        runs_away=False,
    )


def test_ports_for_programs_skips_agents(tmp_path: Path) -> None:
    from hypergravity_server.preview.proxy import ports_for_programs

    project = str(tmp_path)
    agent = _program(55481, project=project, session="s1").model_copy(update={"name": "agy", "command": "agy acp", "is_agent": True})
    server = _program(5173, project=project, session="s1")
    assert ports_for_programs([agent, server], project, session_id="s1") == [5173]


class FakeProjects:
    def __init__(self, programs: list[Program] | None = None) -> None:
        self.programs = list(programs or [])
        self.calls: list[list[str] | None] = []

    async def running(self, projects: list[str] | None = None) -> list[Program]:
        self.calls.append(projects)
        return list(self.programs)


@dataclass
class RecordedRequest:
    method: str
    target: str
    headers: list[tuple[str, str]]
    body: bytes


@dataclass
class RawResponse:
    status: int
    reason: str = "OK"
    headers: list[tuple[str, str]] = field(default_factory=list)
    body: bytes = b""
    chunked: bool = False
    raw_bytes: bytes | None = None


@asynccontextmanager
async def raw_http_server(
    handler: Callable[[RecordedRequest], RawResponse],
) -> AsyncIterator[tuple[int, list[RecordedRequest]]]:
    seen: list[RecordedRequest] = []

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            first, *lines = head[:-4].decode("latin-1").split("\r\n")
            method, target, _ = first.split(" ", 2)
            headers: list[tuple[str, str]] = []
            content_length = 0
            for line in lines:
                name, _, value = line.partition(":")
                cleaned = value.strip()
                headers.append((name.strip(), cleaned))
                if name.strip().lower() == "content-length":
                    content_length = int(cleaned)
            body = await reader.readexactly(content_length) if content_length else b""
            seen.append(RecordedRequest(method=method, target=target, headers=headers, body=body))
            reply = handler(seen[-1])
            if reply.raw_bytes is not None:
                writer.write(reply.raw_bytes)
                await writer.drain()
                return
            out_headers = list(reply.headers)
            if reply.chunked:
                out_headers.append(("Transfer-Encoding", "chunked"))
            elif not any(name.lower() == "content-length" for name, _ in out_headers):
                out_headers.append(("Content-Length", str(len(reply.body))))
            out_headers.append(("Connection", "close"))
            start = f"HTTP/1.1 {reply.status} {reply.reason}\r\n".encode("latin-1")
            header_blob = "".join(f"{name}: {value}\r\n" for name, value in out_headers).encode("latin-1")
            writer.write(start + header_blob + b"\r\n")
            if method != "HEAD":
                if reply.chunked:
                    offset = 0
                    while offset < len(reply.body):
                        piece = reply.body[offset : offset + 65536]
                        writer.write(f"{len(piece):x}\r\n".encode("ascii") + piece + b"\r\n")
                        offset += len(piece)
                    writer.write(b"0\r\n\r\n")
                elif reply.body:
                    writer.write(reply.body)
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield port, seen
    finally:
        server.close()
        await server.wait_closed()


def _make_proxy_app(
    projects: FakeProjects,
    *,
    blocked: frozenset[int] = frozenset(),
    project: str = PROJECT,
) -> FastAPI:
    app = FastAPI()
    methods = ["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"]

    @app.api_route("/api/sessions/{session_id}/preview/proxy/{port}", methods=methods)
    async def root(session_id: str, port: int, request: Request) -> Any:
        return await proxy_http(
            request,
            port,
            "",
            projects=projects,  # type: ignore[arg-type]
            project=project,
            session_id=session_id,
            blocked=blocked,
        )

    @app.api_route("/api/sessions/{session_id}/preview/proxy/{port}/{path:path}", methods=methods)
    async def nested(session_id: str, port: int, path: str, request: Request) -> Any:
        return await proxy_http(
            request,
            port,
            path,
            projects=projects,  # type: ignore[arg-type]
            project=project,
            session_id=session_id,
            blocked=blocked,
        )

    @app.websocket("/ws/sessions/{session_id}/preview/proxy/{port}")
    async def ws_root(websocket: WebSocket, session_id: str, port: int) -> None:
        await proxy_websocket(
            websocket,
            port,
            "",
            projects=projects,  # type: ignore[arg-type]
            project=project,
            session_id=session_id,
            blocked=blocked,
        )

    @app.websocket("/ws/sessions/{session_id}/preview/proxy/{port}/{path:path}")
    async def ws_nested(websocket: WebSocket, session_id: str, port: int, path: str) -> None:
        await proxy_websocket(
            websocket,
            port,
            path,
            projects=projects,  # type: ignore[arg-type]
            project=project,
            session_id=session_id,
            blocked=blocked,
        )

    return app


def _unused_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def _raw_asgi_http(
    app: FastAPI,
    *,
    method: str,
    raw_path: bytes,
    query_string: bytes = b"",
    headers: list[tuple[bytes, bytes]] | None = None,
    body: bytes = b"",
    chunks: list[bytes] | None = None,
    is_phone: bool = False,
) -> tuple[int, list[tuple[bytes, bytes]], bytes]:
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "scheme": "http",
        "method": method,
        "path": unquote(raw_path.decode("utf-8", errors="replace")),
        "raw_path": raw_path,
        "query_string": query_string,
        "headers": list(headers or []),
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8765),
        "root_path": "",
    }
    if is_phone:
        scope["phone"] = "phone-1"
    body_chunks = list(chunks) if chunks is not None else [body]
    idx = 0
    status = 0
    out_headers: list[tuple[bytes, bytes]] = []
    out_body = bytearray()

    async def receive() -> dict[str, Any]:
        nonlocal idx
        if idx < len(body_chunks):
            part = body_chunks[idx]
            idx += 1
            return {"type": "http.request", "body": part, "more_body": idx < len(body_chunks)}
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status, out_headers
        if message["type"] == "http.response.start":
            status = message["status"]
            out_headers = list(message.get("headers", []))
        elif message["type"] == "http.response.body":
            out_body.extend(message.get("body", b""))

    await app(scope, receive, send)
    return status, out_headers, bytes(out_body)


async def _raw_asgi_ws(
    app: FastAPI,
    *,
    raw_path: bytes,
    query_string: bytes = b"",
    headers: list[tuple[bytes, bytes]] | None = None,
    subprotocols: list[str] | None = None,
    client_messages: list[dict[str, Any]] | None = None,
    is_phone: bool = False,
) -> tuple[bool, list[dict[str, Any]]]:
    scope: dict[str, Any] = {
        "type": "websocket",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "scheme": "ws",
        "path": unquote(raw_path.decode("utf-8", errors="replace")),
        "raw_path": raw_path,
        "query_string": query_string,
        "headers": list(headers or []),
        "subprotocols": list(subprotocols or []),
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8765),
        "root_path": "",
    }
    if is_phone:
        scope["phone"] = "phone-1"
    connected = False
    accepted = False
    sent_events: list[dict[str, Any]] = []
    pending_messages = list(client_messages or [])

    async def receive() -> dict[str, Any]:
        nonlocal connected
        if not connected:
            connected = True
            return {"type": "websocket.connect"}
        if pending_messages:
            return pending_messages.pop(0)
        await asyncio.Future()
        return {"type": "websocket.disconnect", "code": 1000}

    async def send(message: dict[str, Any]) -> None:
        nonlocal accepted
        if message["type"] == "websocket.accept":
            accepted = True
        sent_events.append(message)

    await asyncio.wait_for(app(scope, receive, send), timeout=5.0)
    return accepted, sent_events


# ---------------------------------------------------------------------------
# HTTP proxying, headers, and multi-value Set-Cookie
# ---------------------------------------------------------------------------


async def test_http_proxy_forwards_methods_headers_and_multi_set_cookie() -> None:
    def handle(req: RecordedRequest) -> RawResponse:
        if req.method == "OPTIONS":
            return RawResponse(status=204, reason="No Content", headers=[("Allow", "GET, POST, OPTIONS")])
        return RawResponse(
            status=200,
            headers=[
                ("Content-Type", "application/json"),
                ("Set-Cookie", "a=1; Path=/; HttpOnly"),
                ("Set-Cookie", "b=2; Path=/; Expires=Wed, 21 Oct 2026 07:28:00 GMT"),
                ("Connection", "x-hop-custom, keep-alive"),
                ("Keep-Alive", "timeout=5"),
                ("X-Hop-Custom", "drop-me"),
                ("X-Upstream", "ok"),
            ],
            body=json.dumps({
                "method": req.method,
                "target": req.target,
                "body": req.body.decode("utf-8"),
                "headers": req.headers,
            }).encode("utf-8"),
        )

    async with raw_http_server(handle) as (port, seen):
        projects = FakeProjects([_program(port, session=SESSION)])
        app = _make_proxy_app(projects)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://mac"
        ) as client:
            for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                resp = await client.request(
                    method,
                    f"/api/sessions/{SESSION}/preview/proxy/{port}/caf%C3%A9?x=1&y=two",
                    headers=[
                        ("Authorization", "Bearer helper-secret"),
                        ("X-HG-Mac-App", "ephemeral-secret"),
                        ("Connection", "x-client-hop"),
                        ("X-Client-Hop", "drop"),
                        ("Cookie", "c1=v1"),
                        ("Cookie", "c2=v2"),
                        ("X-Trace", "yes"),
                    ],
                    content=b"hello" if method in ("POST", "PUT", "PATCH", "DELETE") else None,
                )
                assert resp.status_code == 200
                assert resp.headers.get_list("set-cookie") == [
                    "a=1; Path=/; HttpOnly",
                    "b=2; Path=/; Expires=Wed, 21 Oct 2026 07:28:00 GMT",
                ]
                assert "x-hop-custom" not in resp.headers
                assert "keep-alive" not in resp.headers
                assert resp.headers["x-upstream"] == "ok"
                data = resp.json()
                assert data["method"] == method
                assert data["target"] == "/caf%C3%A9?x=1&y=two"
                lower_names = {name.lower() for name, _ in data["headers"]}
                assert "authorization" not in lower_names
                assert "x-hg-mac-app" not in lower_names
                assert "x-client-hop" not in lower_names
                assert ("X-Trace", "yes") in [(k.title(), v) for k, v in data["headers"]]
                cookies = [v for k, v in data["headers"] if k.lower() == "cookie"]
                assert any("c1=v1" in v for v in cookies) and any("c2=v2" in v for v in cookies)
                if method in ("POST", "PUT", "PATCH", "DELETE"):
                    assert data["body"] == "hello"

            opt = await client.options(f"/api/sessions/{SESSION}/preview/proxy/{port}/")
            assert opt.status_code == 204
            assert opt.headers["allow"] == "GET, POST, OPTIONS"
            assert projects.calls and all(call == [PROJECT] for call in projects.calls)
            assert seen


async def test_unowned_project_port_allowed_and_other_session_or_blocked_ports_refused() -> None:
    def handle(req: RecordedRequest) -> RawResponse:
        return RawResponse(status=200, body=b"ok")

    async with (
        raw_http_server(handle) as (own_port, _),
        raw_http_server(handle) as (shared_port, _),
        raw_http_server(handle) as (other_session_port, _),
        raw_http_server(handle) as (unrelated_port, _),
        raw_http_server(handle) as (helper_port, _),
        raw_http_server(handle) as (lm_port, _),
        raw_http_server(handle) as (bridge_port, _),
    ):
        denied = blocked_ports(
            helper_port=helper_port,
            lm_studio_url=f"http://127.0.0.1:{lm_port}",
            extra_blocked=[bridge_port],
        )
        projects = FakeProjects([
            _program(own_port, session=SESSION),
            _program(shared_port, session=None),
            _program(other_session_port, session="other-session"),
            _program(helper_port, session=None),
            _program(lm_port, session=None),
            _program(bridge_port, session=SESSION),
            _program(unrelated_port, project="/tmp/other-project", session=None),
        ])
        app = _make_proxy_app(projects, blocked=denied)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://mac"
        ) as client:
            for ok_port in (own_port, shared_port):
                r = await client.get(f"/api/sessions/{SESSION}/preview/proxy/{ok_port}/")
                assert r.status_code == 200 and r.content == b"ok"

            for bad_port in (other_session_port, unrelated_port, helper_port, lm_port, bridge_port, 0, 65536):
                r = await client.get(f"/api/sessions/{SESSION}/preview/proxy/{bad_port}/")
                assert r.status_code == 403, bad_port
                assert r.json() == {"detail": PORT_REFUSED}

        with pytest.raises(ProxyRefused) as exc_ports:
            await project_ports(projects, PROJECT)  # type: ignore[arg-type]
        assert exc_ports.value.status_code == 403
        with pytest.raises(ProxyRefused) as exc_ensure:
            await ensure_project_port(other_session_port, projects=projects, project=PROJECT, session_id="")  # type: ignore[arg-type]
        assert exc_ensure.value.status_code == 403
        assert other_session_port in await project_ports(
            projects, PROJECT, include_all_sessions=True  # type: ignore[arg-type]
        )


# ---------------------------------------------------------------------------
# Traversal rejection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_path", [
    "../secret",
    "foo/../bar",
    "foo/..",
    "..",
    "%2e%2e/secret",
    "%2E%2E/secret",
    ".%2e/secret",
    "%2e./secret",
    "%252e%252e/secret",
    "..;/secret",
    "foo\\bar",
    "..\\bar",
    "foo%5cbar",
    "%255c",
    "//evil.com/path",
    "/%2fevil.com",
    "%2f%2fevil.com",
    "%252f%252fevil.com",
    "foo%00bar",
    "foo%0d%0abar",
    "%2525252525252e%2525252525252e/",
])
def test_validate_proxy_path_rejects_traversal(bad_path: str) -> None:
    with pytest.raises(ProxyRefused) as exc_info:
        validate_proxy_path(bad_path)
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == PATH_REFUSED


@pytest.mark.parametrize("good_path, expected", [
    ("", "/"),
    ("index.html", "/index.html"),
    ("/@vite/client", "/@vite/client"),
    ("foo..bar/baz.js", "/foo..bar/baz.js"),
    ("discount/50%25.html", "/discount/50%25.html"),
    ("café/page", "/caf%C3%A9/page"),
])
def test_validate_proxy_path_allows_safe_paths(good_path: str, expected: str) -> None:
    assert validate_proxy_path(good_path) == expected


async def test_http_proxy_rejects_raw_double_slash_and_encoded_traversal() -> None:
    def handle(req: RecordedRequest) -> RawResponse:
        return RawResponse(status=200, body=b"should-not-reach")

    async with raw_http_server(handle) as (port, seen):
        app = _make_proxy_app(FakeProjects([_program(port)]))
        for raw_path in (
            f"/api/sessions/{SESSION}/preview/proxy/{port}//evil.com".encode(),
            f"/api/sessions/{SESSION}/preview/proxy/{port}/%2fevil.com".encode(),
            f"/api/sessions/{SESSION}/preview/proxy/{port}/%2e%2e/secret".encode(),
            f"/api/sessions/{SESSION}/preview/proxy/{port}/%252e%252e/secret".encode(),
            f"/api/sessions/{SESSION}/preview/proxy/{port}/a%5cb".encode(),
            f"/api/sessions/{SESSION}/preview/proxy/{port}/a/../b".encode(),
        ):
            status, _, body = await _raw_asgi_http(app, method="GET", raw_path=raw_path)
            assert status == 403, raw_path
            assert json.loads(body) == {"detail": PATH_REFUSED}
        assert seen == []


# ---------------------------------------------------------------------------
# Redirect Location rewriting and blocking
# ---------------------------------------------------------------------------


def test_rewrite_location_cases() -> None:
    prefix = f"/api/sessions/{SESSION}/preview/proxy/5173"
    assert rewrite_location("http://127.0.0.1:5173/login?next=/home", port=5173, proxy_prefix=prefix) == f"{prefix}/login?next=/home"
    assert rewrite_location("http://localhost:5173/new", port=5173, proxy_prefix=prefix) == f"{prefix}/new"
    assert rewrite_location("http://[::1]:5173", port=5173, proxy_prefix=prefix) == f"{prefix}/"
    assert rewrite_location("/app?a=1#top", port=5173, proxy_prefix=prefix) == f"{prefix}/app?a=1#top"
    assert rewrite_location("next.html", port=5173, proxy_prefix=prefix, current_path="/docs/start.html") == f"{prefix}/docs/next.html"
    assert rewrite_location("http://127.0.0.1:5173/café", port=5173, proxy_prefix=prefix) == f"{prefix}/caf%C3%A9"
    assert rewrite_location(" http://127.0.0.1:5173/done", port=5173, proxy_prefix=prefix) == f"{prefix}/done"

    for bad in (
        "http://127.0.0.1:8765/api/settings",
        "http://127.0.0.1:1234/v1/models",
        "http://127.0.0.1:9999/other",
        "https://127.0.0.1:5173/login",
        "https://evil.example/phish",
        " http://evil.example/phish",
        "http://evil.example:5173/phish",
        "//evil.example/a",
        " //evil.example/a",
        "//127.0.0.1:5173/a",
        "http://user:pass@127.0.0.1:5173/login",
        "http://127.0.0.1:5173/../secret",
        "http://127.0.0.1:5173/a\\b",
        "javascript:alert(1)",
        "",
        "   ",
        "http://127.0.0.1:5173/a\r\nX-Inject: 1",
    ):
        assert rewrite_location(bad, port=5173, proxy_prefix=prefix) is None, bad


async def test_http_proxy_rewrites_same_port_redirect_and_blocks_others() -> None:
    def handle(req: RecordedRequest) -> RawResponse:
        if req.target == "/same":
            return RawResponse(status=302, reason="Found", headers=[("Location", f"http://127.0.0.1:{port}/done?ok=1")])
        if req.target == "/rel":
            return RawResponse(status=303, reason="See Other", headers=[("Location", "/after")])
        if req.target == "/other-port":
            return RawResponse(status=302, reason="Found", headers=[("Location", "http://127.0.0.1:1234/v1/models")])
        if req.target == "/multi":
            return RawResponse(
                status=302,
                reason="Found",
                headers=[("Location", "/one"), ("Location", "/two")],
            )
        if req.target == "/not-modified":
            return RawResponse(status=304, reason="Not Modified")
        return RawResponse(status=200, body=b"done")

    async with raw_http_server(handle) as (port, _):
        app = _make_proxy_app(FakeProjects([_program(port)]))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://mac"
        ) as client:
            same = await client.get(f"/api/sessions/{SESSION}/preview/proxy/{port}/same", follow_redirects=False)
            assert same.status_code == 302
            assert same.headers["location"] == f"/api/sessions/{SESSION}/preview/proxy/{port}/done?ok=1"

            rel = await client.get(f"/api/sessions/{SESSION}/preview/proxy/{port}/rel", follow_redirects=False)
            assert rel.status_code == 303
            assert rel.headers["location"] == f"/api/sessions/{SESSION}/preview/proxy/{port}/after"

            blocked_redir = await client.get(f"/api/sessions/{SESSION}/preview/proxy/{port}/other-port", follow_redirects=False)
            assert blocked_redir.status_code == 403
            assert blocked_redir.json() == {"detail": REDIRECT_REFUSED}

            multi = await client.get(f"/api/sessions/{SESSION}/preview/proxy/{port}/multi", follow_redirects=False)
            assert multi.status_code == 403
            assert multi.json() == {"detail": REDIRECT_REFUSED}

            not_mod = await client.get(f"/api/sessions/{SESSION}/preview/proxy/{port}/not-modified")
            assert not_mod.status_code == 304


# ---------------------------------------------------------------------------
# 8 MB reply cap, HEAD, and unreachable upstream
# ---------------------------------------------------------------------------


async def test_http_proxy_reply_size_cap_and_head_and_unreachable() -> None:
    def handle(req: RecordedRequest) -> RawResponse:
        if req.method == "HEAD":
            return RawResponse(status=200, headers=[("Content-Length", str(MAX_PROXY_BYTES + 100))])
        if req.target == "/exact":
            return RawResponse(status=200, body=b"a" * MAX_PROXY_BYTES)
        if req.target == "/too-big":
            return RawResponse(status=200, body=b"a" * (MAX_PROXY_BYTES + 1))
        if req.target == "/too-big-chunked":
            return RawResponse(status=200, body=b"b" * (MAX_PROXY_BYTES + 1), chunked=True)
        return RawResponse(status=404, body=b"missing")

    async with raw_http_server(handle) as (port, seen):
        app = _make_proxy_app(FakeProjects([_program(port)]))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://mac"
        ) as client:
            exact = await client.get(f"/api/sessions/{SESSION}/preview/proxy/{port}/exact")
            assert exact.status_code == 200 and len(exact.content) == MAX_PROXY_BYTES

            too_big = await client.get(f"/api/sessions/{SESSION}/preview/proxy/{port}/too-big")
            assert too_big.status_code == 413

            chunked_big = await client.get(f"/api/sessions/{SESSION}/preview/proxy/{port}/too-big-chunked")
            assert chunked_big.status_code == 413

            head = await client.head(f"/api/sessions/{SESSION}/preview/proxy/{port}/exact")
            assert head.status_code == 200
            assert head.headers["content-length"] == str(MAX_PROXY_BYTES + 100)

        before = len(seen)
        declared_big_status, _, declared_big_body = await _raw_asgi_http(
            app,
            method="POST",
            raw_path=f"/api/sessions/{SESSION}/preview/proxy/{port}/upload".encode(),
            headers=[(b"content-length", str(MAX_PROXY_BYTES + 1).encode())],
            body=b"small",
        )
        assert declared_big_status == 413
        assert json.loads(declared_big_body) == {"detail": TOO_LARGE}

        streamed_big_status, _, streamed_big_body = await _raw_asgi_http(
            app,
            method="POST",
            raw_path=f"/api/sessions/{SESSION}/preview/proxy/{port}/upload".encode(),
            chunks=[b"a" * MAX_PROXY_BYTES, b"b"],
        )
        assert streamed_big_status == 413
        assert json.loads(streamed_big_body) == {"detail": TOO_LARGE}
        assert len(seen) == before

    dead_port = _unused_port()
    dead_app = _make_proxy_app(FakeProjects([_program(dead_port)]))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=dead_app), base_url="http://mac"
    ) as client:
        down = await client.get(f"/api/sessions/{SESSION}/preview/proxy/{dead_port}/")
        assert down.status_code == 502


# ---------------------------------------------------------------------------
# WebSocket proxy and MacChannel fixes
# ---------------------------------------------------------------------------


async def test_ws_proxy_preserves_query_utf8_headers_subprotocols_and_binary() -> None:
    seen: dict[str, Any] = {}

    async def upstream_handler(ws: Any) -> None:
        seen["path"] = ws.request.path
        seen["cookies"] = ws.request.headers.get_all("cookie")
        seen["custom"] = ws.request.headers.get("x-custom")
        seen["auth"] = ws.request.headers.get("authorization")
        seen["mac_app"] = ws.request.headers.get("x-hg-mac-app")
        seen["subprotocol"] = ws.subprotocol
        async for message in ws:
            await ws.send(message)

    async with websockets.asyncio.server.serve(
        upstream_handler,
        "127.0.0.1",
        0,
        subprotocols=["vite-hmr", "other"],  # type: ignore[arg-type]
    ) as server:
        ws_port = server.sockets[0].getsockname()[1]
        app = _make_proxy_app(FakeProjects([_program(ws_port)]))

        async with serving(app) as mac:
            phone = await mac.phone()
            open_payload = json.dumps({
                "path": f"/ws/sessions/{SESSION}/preview/proxy/{ws_port}/café/hmr?token=abc&mode=fast",
                "headers": [
                    ["Cookie", "a=1"],
                    ["Cookie", "b=2"],
                    ["X-Custom", "yes"],
                    ["X-HG-Mac-App", "should-strip"],
                ],
                "subprotocols": ["vite-hmr", "other"],
            }).encode("utf-8")
            stream = phone.open(b"W", open_payload)
            kind, accepted = await stream.next()
            assert kind == b"W"
            assert json.loads(accepted) == {"subprotocol": "vite-hmr"}

            await stream.send_json({"hello": "world"})
            assert await stream.receive_json() == {"hello": "world"}

            binary_payload = b"\x00\x01\xfe\xff" + bytes(range(256))
            await stream.write(binary_payload, b"B", b"F")
            got = bytearray()
            while True:
                fk, fd = await stream.next()
                assert fk in b"BF"
                got += fd
                if fk == b"F":
                    break
            assert bytes(got) == binary_payload

            # Empty binary frame stays binary.
            await stream.write(b"", b"B", b"F")
            assert await stream.next() == (b"F", b"")

            stream.close()
            await asyncio.sleep(0.05)

    assert seen["path"] == "/caf%C3%A9/hmr?token=abc&mode=fast"
    assert seen["cookies"] == ["a=1", "b=2"]
    assert seen["custom"] == "yes"
    assert seen["auth"] is None
    assert seen["mac_app"] is None
    assert seen["subprotocol"] == "vite-hmr"


async def test_ws_proxy_blocks_bad_ports_traversal_redirects_and_oversized_frames() -> None:
    def redirect_handler(req: RecordedRequest) -> RawResponse:
        return RawResponse(status=302, reason="Found", headers=[("Location", "http://127.0.0.1:1234/v1/models")])

    async def big_handler(ws: Any) -> None:
        await ws.send(b"x" * (MAX_PROXY_BYTES + 1))

    async with (
        raw_http_server(redirect_handler) as (redir_port, redir_seen),
        websockets.asyncio.server.serve(big_handler, "127.0.0.1", 0, max_size=MAX_PROXY_BYTES + 1024) as big_srv,
    ):
        big_port = big_srv.sockets[0].getsockname()[1]
        blocked_port = _unused_port()
        app = _make_proxy_app(
            FakeProjects([_program(redir_port), _program(big_port)]),
            blocked=frozenset({blocked_port}),
        )

        accepted, events = await _raw_asgi_ws(
            app,
            raw_path=f"/ws/sessions/{SESSION}/preview/proxy/{blocked_port}/".encode(),
        )
        assert not accepted
        assert events[-1]["type"] == "websocket.close" and events[-1]["code"] == 4403

        accepted, events = await _raw_asgi_ws(
            app,
            raw_path=f"/ws/sessions/{SESSION}/preview/proxy/{redir_port}/%2e%2e/secret".encode(),
        )
        assert not accepted
        assert events[-1]["type"] == "websocket.close" and events[-1]["code"] == 4403

        accepted, events = await _raw_asgi_ws(
            app,
            raw_path=f"/ws/sessions/{SESSION}/preview/proxy/{redir_port}/".encode(),
        )
        assert not accepted
        assert events[-1]["type"] == "websocket.close" and events[-1]["code"] == 4502
        assert len(redir_seen) == 1

        accepted, events = await _raw_asgi_ws(
            app,
            raw_path=f"/ws/sessions/{SESSION}/preview/proxy/{big_port}/".encode(),
        )
        assert accepted
        assert events[-1]["type"] == "websocket.close" and events[-1]["code"] == 1009


async def test_ws_proxy_strips_mac_authorization_and_forwards_phone_authorization() -> None:
    seen: list[dict[str, Any]] = []

    async def ws_handler(ws: Any) -> None:
        seen.append({
            "auth": ws.request.headers.get("authorization"),
            "mac_app": ws.request.headers.get("x-hg-mac-app"),
        })
        await ws.send("ok")

    def http_handler(req: RecordedRequest) -> RawResponse:
        seen.append({
            "auth": next((v for k, v in req.headers if k.lower() == "authorization"), None),
            "mac_app": next((v for k, v in req.headers if k.lower() == "x-hg-mac-app"), None),
        })
        return RawResponse(status=200, body=b"ok")

    async with (
        websockets.asyncio.server.serve(ws_handler, "127.0.0.1", 0) as server,
        raw_http_server(http_handler) as (http_port, _),
    ):
        ws_port = server.sockets[0].getsockname()[1]
        app = _make_proxy_app(FakeProjects([_program(ws_port), _program(http_port)]))
        accepted, events = await _raw_asgi_ws(
            app,
            raw_path=f"/ws/sessions/{SESSION}/preview/proxy/{ws_port}/".encode(),
            headers=[(b"authorization", b"Bearer helper-secret")],
        )
        assert accepted
        assert any(event.get("type") == "websocket.send" and event.get("text") == "ok" for event in events)
        assert events[-1]["type"] == "websocket.close" and events[-1]["code"] == 1000
        assert seen.pop() == {"auth": None, "mac_app": None}

        accepted, events = await _raw_asgi_ws(
            app,
            raw_path=f"/ws/sessions/{SESSION}/preview/proxy/{ws_port}/".encode(),
            headers=[
                (b"authorization", b"Bearer app-token"),
                (b"x-hg-mac-app", b"ephemeral-secret"),
            ],
            is_phone=True,
        )
        assert accepted
        assert seen.pop() == {"auth": "Bearer app-token", "mac_app": None}

        status, _, body = await _raw_asgi_http(
            app,
            method="GET",
            raw_path=f"/api/sessions/{SESSION}/preview/proxy/{http_port}/".encode(),
            headers=[
                (b"authorization", b"Bearer app-token"),
                (b"x-hg-mac-app", b"ephemeral-secret"),
            ],
            is_phone=True,
        )
        assert status == 200 and body == b"ok"
        assert seen.pop() == {"auth": "Bearer app-token", "mac_app": None}


async def test_ws_proxy_forwards_reason_and_handles_oversized_client_frame_and_disconnect() -> None:
    upstream_closed: asyncio.Event = asyncio.Event()

    async def reason_handler(ws: Any) -> None:
        await ws.close(code=1001, reason="restarting")

    async def client_big_handler(ws: Any) -> None:
        await ws.close(code=1000, reason="server-ok")

    async def disconnect_handler(ws: Any) -> None:
        try:
            async for _ in ws:
                pass
        finally:
            upstream_closed.set()

    async with (
        websockets.asyncio.server.serve(reason_handler, "127.0.0.1", 0) as reason_srv,
        websockets.asyncio.server.serve(client_big_handler, "127.0.0.1", 0) as big_srv,
        websockets.asyncio.server.serve(disconnect_handler, "127.0.0.1", 0) as disc_srv,
    ):
        reason_port = reason_srv.sockets[0].getsockname()[1]
        big_port = big_srv.sockets[0].getsockname()[1]
        disc_port = disc_srv.sockets[0].getsockname()[1]
        app = _make_proxy_app(FakeProjects([_program(reason_port), _program(big_port), _program(disc_port)]))

        accepted, events = await _raw_asgi_ws(
            app,
            raw_path=f"/ws/sessions/{SESSION}/preview/proxy/{reason_port}/".encode(),
        )
        assert accepted
        assert events[-1] == {"type": "websocket.close", "code": 1001, "reason": "restarting"}

        accepted, events = await _raw_asgi_ws(
            app,
            raw_path=f"/ws/sessions/{SESSION}/preview/proxy/{big_port}/".encode(),
            client_messages=[{"type": "websocket.receive", "bytes": b"z" * (MAX_PROXY_BYTES + 1)}],
        )
        assert accepted
        assert events[-1] == {"type": "websocket.close", "code": 1009, "reason": TOO_LARGE}

        accepted, events = await _raw_asgi_ws(
            app,
            raw_path=f"/ws/sessions/{SESSION}/preview/proxy/{disc_port}/".encode(),
            client_messages=[{"type": "websocket.disconnect", "code": 1001}],
        )
        assert accepted
        await asyncio.wait_for(upstream_closed.wait(), timeout=2.0)


async def test_ws_proxy_handles_upstream_reset_and_client_drop_without_unretrieved_errors() -> None:
    async def reset_handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        key = ""
        for line in head.decode("latin-1").split("\r\n"):
            if line.lower().startswith("sec-websocket-key:"):
                key = line.split(":", 1)[1].strip()
        import base64
        import hashlib
        accept = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
        ).decode()
        writer.write(
            (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
            ).encode()
        )
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(reset_handler, "127.0.0.1", 0)
    reset_port = server.sockets[0].getsockname()[1]
    try:
        app = _make_proxy_app(FakeProjects([_program(reset_port)]))
        accepted, events = await _raw_asgi_ws(
            app,
            raw_path=f"/ws/sessions/{SESSION}/preview/proxy/{reset_port}/".encode(),
            client_messages=[{"type": "websocket.receive", "text": "hello"}],
        )
        assert accepted
        assert events[-1]["type"] == "websocket.close"
        assert events[-1]["code"] != 1011
    finally:
        server.close()
        await server.wait_closed()


async def test_channel_omits_raw_headers_without_duplicates_and_guards_oversized_headers() -> None:
    large_value = "a" * 40_000

    async def app(scope: Any, receive: Any, send: Any) -> None:
        if scope["path"] == "/single":
            headers = [(b"x-large", large_value.encode("latin-1"))]
        else:
            headers = [(b"set-cookie", (f"c={i}; " + "x" * 25_000).encode("latin-1")) for i in range(2)]
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        await send({"type": "http.response.body", "body": b"ok", "more_body": False})

    async with serving(app) as mac:
        phone = await mac.phone()
        single = await phone.start("GET", "/single")
        kind, raw_head = await single.next()
        assert kind == b"H"
        parsed = json.loads(raw_head)
        assert parsed["status"] == 200
        assert "raw_headers" not in parsed
        assert parsed["headers"]["x-large"] == large_value
        assert [part async for part in single.body()] == [b"ok"]

        oversized = await phone.start("GET", "/oversized")
        status, _ = await oversized.head()
        assert status == 502
        body = b"".join([part async for part in oversized.body()])
        assert b"Response headers are too large." in body


async def test_channel_preserves_multi_headers_utf8_ws_and_large_binary_frames() -> None:
    seen: dict[str, Any] = {}

    async def app(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            seen["http_headers"] = scope["headers"]
            await send({
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"set-cookie", b"a=1"),
                    (b"set-cookie", b"b=2"),
                    (b"x-one", b"val"),
                ],
            })
            await send({"type": "http.response.body", "body": b"ok", "more_body": False})
            return
        seen["ws_scope"] = dict(scope)
        await receive()
        await send({"type": "websocket.accept"})
        while (msg := await receive())["type"] == "websocket.receive":
            if "bytes" in msg:
                await send({"type": "websocket.send", "bytes": msg["bytes"]})
            else:
                await send({"type": "websocket.send", "text": msg["text"]})

    async with serving(app) as mac:
        phone = await mac.phone()
        req = phone.open(
            b"H",
            json.dumps({
                "method": "GET",
                "path": "/cookies",
                "raw_headers": [["Cookie", "c1=1"], ["Cookie", "c2=2"]],
                "body": False,
            }).encode("utf-8"),
        )
        hk, hd = await req.next()
        assert hk == b"H"
        head = json.loads(hd)
        assert head["status"] == 200
        assert head["headers"]["x-one"] == "val"
        assert head["raw_headers"] == [
            ["set-cookie", "a=1"],
            ["set-cookie", "b=2"],
            ["x-one", "val"],
        ]
        assert seen["http_headers"] == [(b"cookie", b"c1=1"), (b"cookie", b"c2=2")]
        assert [part async for part in req.body()] == [b"ok"]

        ws = phone.open(b"W", "/café/ws?x=1&y=%C3%A4".encode("utf-8"))
        assert await ws.next() == (b"W", b"")
        assert seen["ws_scope"]["path"] == "/café/ws"
        assert seen["ws_scope"]["raw_path"] == "/café/ws".encode("utf-8")
        assert seen["ws_scope"]["query_string"] == b"x=1&y=%C3%A4"

        big = bytes(range(256)) * ((WINDOW + CHUNK) // 256 + 1)
        writer = asyncio.create_task(ws.write(big, b"B", b"F"))
        received = bytearray()
        while True:
            fk, fd = await ws.next()
            assert fk in b"BF"
            received += fd
            if fk == b"F":
                break
        await writer
        assert bytes(received) == big
        ws.close()


@pytest.mark.parametrize("bad_frame", [
    (b"W", 1, b"/\xff"),
    (b"W", 1, b"no-slash"),
    (b"W", 1, b"{"),
    (b"W", 1, b'{"path": "/ok", "subprotocols": "not-a-list"}'),
    (b"W", 1, b'{"path": "/ok", "headers": [1]}'),
    (b"H", 1, json.dumps({"method": "GET", "path": "/", "raw_headers": [["a", 1]]}).encode()),
])
async def test_channel_rejects_invalid_open_and_header_frames(bad_frame: tuple[bytes, int, bytes]) -> None:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        await asyncio.sleep(3600)

    async with serving(app) as mac:
        phone = await mac.phone()
        phone.put(*bad_frame)
        await asyncio.wait_for(phone.ended.wait(), 1)


async def test_channel_rejects_mixed_text_and_binary_parts() -> None:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        await receive()
        await send({"type": "websocket.accept"})
        await asyncio.sleep(3600)

    async with serving(app) as mac:
        phone = await mac.phone()
        ws = await phone.websocket("/")
        phone.put(b"B", ws.number, b"\x00\x01")
        phone.put(b"T", ws.number, b"oops")
        await asyncio.wait_for(phone.ended.wait(), 1)


async def test_http_proxy_caches_port_reuses_shared_client_and_invalidates_on_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hypergravity_server.preview.proxy import (
        create_proxy_client,
        invalidate_port_cache,
    )

    def handle(req: RecordedRequest) -> RawResponse:
        return RawResponse(status=200, body=req.target.encode("utf-8"))

    async with raw_http_server(handle) as (port, _):
        projects = FakeProjects([_program(port, session=SESSION)])
        app = _make_proxy_app(projects)
        shared = create_proxy_client()
        app.state.preview_proxy_client = shared
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://mac"
            ) as client:
                r1 = await client.get(f"/api/sessions/{SESSION}/preview/proxy/{port}/a.js")
                r2 = await client.get(f"/api/sessions/{SESSION}/preview/proxy/{port}/b.css")
                assert r1.status_code == 200 and r1.content == b"/a.js"
                assert r2.status_code == 200 and r2.content == b"/b.css"
                # Port authorization was cached across both asset requests.
                assert len(projects.calls) == 1
                assert not shared.is_closed

                invalidate_port_cache(projects, project=PROJECT, port=port)
                r3 = await client.get(f"/api/sessions/{SESSION}/preview/proxy/{port}/c.js")
                assert r3.status_code == 200
                assert len(projects.calls) == 2
        finally:
            await shared.aclose()

    # Upstream connect failure invalidates cached port so the next call re-verifies.
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    dead_port = sock.getsockname()[1]
    sock.close()
    dead_projects = FakeProjects([_program(dead_port, session=SESSION)])
    dead_app = _make_proxy_app(dead_projects)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=dead_app), base_url="http://mac"
    ) as client:
        first = await client.get(f"/api/sessions/{SESSION}/preview/proxy/{dead_port}/")
        assert first.status_code == 502
        dead_projects.programs.clear()
        second = await client.get(f"/api/sessions/{SESSION}/preview/proxy/{dead_port}/")
        assert second.status_code == 403
        assert len(dead_projects.calls) == 2


async def test_http_proxy_streams_sse_incrementally() -> None:
    send_second = asyncio.Event()

    async def serve_sse(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await reader.readuntil(b"\r\n\r\n")
            writer.write(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/event-stream; charset=utf-8\r\n"
                b"Cache-Control: no-cache\r\n"
                b"Transfer-Encoding: chunked\r\n"
                b"Connection: close\r\n\r\n"
            )
            first = b"data: hello\n\n"
            writer.write(f"{len(first):x}\r\n".encode("ascii") + first + b"\r\n")
            await writer.drain()
            await asyncio.wait_for(send_second.wait(), timeout=5.0)
            second = b"data: update\n\n"
            writer.write(f"{len(second):x}\r\n".encode("ascii") + second + b"\r\n0\r\n\r\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(serve_sse, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        app = _make_proxy_app(FakeProjects([_program(port, session=SESSION)]))
        sent: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        request_sent = False
        disconnected = asyncio.Event()

        async def receive() -> dict[str, Any]:
            nonlocal request_sent
            if not request_sent:
                request_sent = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            await sent.put(message)

        path = f"/api/sessions/{SESSION}/preview/proxy/{port}/events"
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("utf-8"),
            "query_string": b"",
            "headers": [(b"accept", b"text/event-stream")],
            "client": ("127.0.0.1", 12345),
            "server": ("127.0.0.1", 80),
        }
        task = asyncio.create_task(app(scope, receive, send))
        try:
            start_msg = await asyncio.wait_for(sent.get(), timeout=3.0)
            assert start_msg["type"] == "http.response.start"
            assert start_msg["status"] == 200
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in start_msg["headers"]}
            assert headers["content-type"].startswith("text/event-stream")

            first_msg = await asyncio.wait_for(sent.get(), timeout=3.0)
            assert first_msg["type"] == "http.response.body"
            assert b"data: hello\n\n" in first_msg["body"]
            assert first_msg.get("more_body", False) is True

            # First SSE event arrived incrementally while upstream was still blocked on send_second.
            send_second.set()
            collected = bytearray()
            while True:
                msg = await asyncio.wait_for(sent.get(), timeout=3.0)
                if msg["type"] == "http.response.body":
                    collected.extend(msg.get("body", b""))
                    if not msg.get("more_body", False):
                        break
            assert b"data: update\n\n" in collected
            await asyncio.wait_for(task, timeout=3.0)
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    finally:
        send_second.set()
        server.close()
        await server.wait_closed()
