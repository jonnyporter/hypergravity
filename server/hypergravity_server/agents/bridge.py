"""Local MCP server for external agents.

Claude Code uses it to ask whether a step is allowed, and all three agents can call `ask_for_key`
through it. It listens on this Mac only, on a port of its own, with a key of its own, and only
while a session works.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import secrets
from collections.abc import Awaitable, Callable
from typing import Any

SERVER_NAME = "hypergravity"
TOOL_NAME = "ask_person"
KEY_TOOL_NAME = "ask_for_key"
_LARGEST_BODY = 64 * 1024 * 1024
_READ_TIMEOUT = 15.0
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
_REQUEST_TOKEN_VERSION: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "mcp_token_version", default=None
)


def request_token_version() -> int | None:
    return _REQUEST_TOKEN_VERSION.get()

Answerer = Callable[[str, dict[str, Any], str], Awaitable[dict[str, Any]]]
KeyAsker = Callable[[str, str], Awaitable[str]]
CallerCheck = Callable[[str, int], Awaitable[str | None]]


class PermissionBridge:
    def __init__(
        self,
        answer: Answerer | None = None,
        *,
        ask_for_key: KeyAsker | None = None,
        authorization: str | None = None,
        check_caller: CallerCheck | None = None,
        server_name: str = SERVER_NAME,
        error_message: str = "Could not ask the person.",
        read_timeout: float | None = None,
    ) -> None:
        self._answer = answer
        self._ask_for_key = ask_for_key
        self._check_caller = check_caller
        self._server_name = server_name
        self._error_message = error_message
        self._read_timeout = read_timeout
        self._fixed_authorization = authorization is not None
        self._authorization = (
            f"Bearer {authorization}"
            if authorization is not None
            else f"Bearer {secrets.token_urlsafe(32)}"
        )
        self._token_version = 0
        self._server: asyncio.Server | None = None
        self._open: set[asyncio.Task[None]] = set()
        self._authenticated: set[asyncio.Task[None]] = set()
        self._task_versions: dict[asyncio.Task[None], int] = {}

    @property
    def token_version(self) -> int:
        return self._token_version

    def set_token(self, token: str) -> None:
        self._authorization = f"Bearer {token}"
        self._fixed_authorization = True
        self._token_version += 1

    def set_caller_check(self, check_caller: CallerCheck | None) -> None:
        self._check_caller = check_caller

    async def cancel_stale(self) -> None:
        """Cancel active handlers authenticated under a revoked token without closing the socket."""
        current = self._token_version
        stale = [
            task
            for task in list(self._open)
            if (ver := self._task_versions.get(task)) is not None and ver != current
        ]
        for task in stale:
            task.cancel()
        if stale:
            await asyncio.gather(*stale, return_exceptions=True)

    async def start(self) -> None:
        if not self._fixed_authorization:
            self._authorization = f"Bearer {secrets.token_urlsafe(32)}"
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", 0)

    @property
    def is_running(self) -> bool:
        return self._server is not None

    @property
    def port(self) -> int | None:
        if self._server is None or not self._server.sockets:
            return None
        return int(self._server.sockets[0].getsockname()[1])

    @property
    def connected_clients(self) -> int:
        return len(self._authenticated)

    @property
    def url(self) -> str:
        assert self._server is not None
        port = self._server.sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{port}/mcp"

    @property
    def headers(self) -> dict[str, str]:
        """The key, which every request has to bring along. Unlike an address it does not end up in a log."""
        return {"Authorization": self._authorization}

    @property
    def config(self) -> dict[str, Any]:
        return {"mcpServers": {SERVER_NAME: {"type": "http", "url": self.url, "headers": self.headers}}}

    async def close(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.close()
        while self._open:
            tasks = list(self._open)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        if server is not None:
            await server.wait_closed()

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task is not None
        self._open.add(task)
        try:
            await self._serve(reader, writer)
        except TimeoutError:
            writer.transport.abort()
        except (asyncio.IncompleteReadError, ConnectionError, ValueError):
            pass
        except asyncio.CancelledError:
            writer.transport.abort()
            raise
        finally:
            self._open.discard(task)
            self._authenticated.discard(task)
            self._task_versions.pop(task, None)
            writer.close()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        timeout = _READ_TIMEOUT if self._read_timeout is None else self._read_timeout
        async with asyncio.timeout(timeout):
            head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
        first, *lines = head.split("\r\n")
        method, path, _ = first.split(" ", 2)
        headers = {
            name.strip().lower(): value.strip()
            for name, _, value in (line.partition(":") for line in lines if line)
        }

        async def finish(status: str, detail: str | None = None) -> None:
            if detail is None:
                writer.write(f"HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
            else:
                payload = json.dumps({"detail": detail}).encode("utf-8")
                writer.write(
                    f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
                    f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode()
                    + payload
                )
            await writer.drain()

        if path != "/mcp":
            return await finish("404 Not Found")
        if "origin" in headers:
            return await finish("403 Forbidden")
        if (host := headers.get("host")) and _host_name(host) not in _LOCAL_HOSTS:
            return await finish("403 Forbidden")
        if method != "POST":
            return await finish("405 Method Not Allowed")
        if not secrets.compare_digest(headers.get("authorization", "").encode(), self._authorization.encode()):
            return await finish("401 Unauthorized")
        token_version = self._token_version
        current_task = asyncio.current_task()
        if current_task is not None:
            self._task_versions[current_task] = token_version
        if self._check_caller is not None:
            peer = writer.get_extra_info("peername")
            peer_host, peer_port = (
                (str(peer[0]), int(peer[1])) if isinstance(peer, tuple) and len(peer) >= 2 else ("", 0)
            )
            if problem := await self._check_caller(peer_host, peer_port):
                return await finish("403 Forbidden", problem)
        if self._token_version != token_version:
            return await finish("401 Unauthorized")
        async with asyncio.timeout(timeout):
            body = await _read_body(reader, headers)
        if body is None:
            return await finish("413 Content Too Large")
        if self._token_version != token_version:
            return await finish("401 Unauthorized")
        message = json.loads(body)
        if current_task is not None:
            self._authenticated.add(current_task)
        if not isinstance(message, dict) or "id" not in message:
            return await finish("202 Accepted")

        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
            b"Cache-Control: no-cache\r\nConnection: close\r\n\r\n"
        )
        await writer.drain()
        ctx_token = _REQUEST_TOKEN_VERSION.set(token_version)
        try:
            work = asyncio.create_task(self._reply(message))
        finally:
            _REQUEST_TOKEN_VERSION.reset(ctx_token)
        try:
            # A person may need an hour. A sign of life keeps the connection from being given up.
            while not (await asyncio.wait({work}, timeout=10))[0]:
                if self._token_version != token_version:
                    return
                writer.write(b": waiting\n\n")
                await writer.drain()
            if self._token_version != token_version:
                return
            if work.exception():
                result: dict[str, Any] = {"error": {"code": -32603, "message": self._error_message}}
            else:
                result = work.result()
            data = json.dumps({"jsonrpc": "2.0", "id": message["id"], **result})
            writer.write(f"event: message\ndata: {data}\n\n".encode())
            await writer.drain()
        finally:
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)

    def _tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        if self._answer is not None:
            tools.append(
                {
                    "name": TOOL_NAME,
                    "description": "Asks the person whether a step is allowed. Not for direct use.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "tool_name": {"type": "string"},
                            "input": {"type": "object"},
                            "tool_use_id": {"type": "string"},
                        },
                        "required": ["tool_name", "input"],
                    },
                }
            )
        if self._ask_for_key is not None:
            tools.append(
                {
                    "name": KEY_TOOL_NAME,
                    "description": (
                        "Ask the person for a secret or API key. "
                        "The value is saved directly to .env and never shown to you."
                    ),
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "name": {
                                "type": "string",
                                "description": "Environment variable name, such as STRIPE_KEY.",
                            },
                            "why": {
                                "type": "string",
                                "description": "Short reason why this key is needed.",
                            },
                        },
                        "required": ["name", "why"],
                    },
                    "annotations": {
                        "readOnlyHint": True,
                        "destructiveHint": False,
                        "openWorldHint": False,
                    },
                }
            )
        return tools

    async def _reply(self, message: dict[str, Any]) -> dict[str, Any]:
        method = message.get("method")
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if method == "initialize":
            return {
                "result": {
                    "protocolVersion": params.get("protocolVersion") or "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": self._server_name, "version": "1"},
                }
            }
        if method == "ping":
            return {"result": {}}
        if method == "tools/list":
            return {"result": {"tools": self._tools()}}
        if method == "tools/call":
            return await self._call_tool(params)
        return {"error": {"code": -32601, "message": "Method not found"}}

    async def _call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        asked = params.get("arguments") or {}
        if not isinstance(asked, dict):
            return {"error": {"code": -32602, "message": "Invalid arguments"}}
        if name == TOOL_NAME and self._answer is not None:
            if not isinstance(asked.get("input") or {}, dict):
                return {"error": {"code": -32602, "message": "Invalid input"}}
            try:
                answer = await self._answer(
                    str(asked.get("tool_name") or ""),
                    asked.get("input") or {},
                    str(asked.get("tool_use_id") or ""),
                )
            except asyncio.CancelledError:
                # The approval was taken back because of a stop or a new message.
                answer = {"behavior": "deny", "message": "The person stopped this step."}
            return {"result": {"content": [{"type": "text", "text": json.dumps(answer)}]}}
        if name == KEY_TOOL_NAME and self._ask_for_key is not None:
            key_name = asked.get("name")
            why = asked.get("why", "")
            if not isinstance(key_name, str) or not isinstance(why, str):
                return {"error": {"code": -32602, "message": "Invalid arguments"}}
            try:
                text = await self._ask_for_key(key_name.strip(), why.strip())
            except asyncio.CancelledError:
                if (task := asyncio.current_task()) is not None and task.cancelling():
                    raise
                text = "Stopped before the person answered."
            return {"result": {"content": [{"type": "text", "text": text}]}}
        return {"error": {"code": -32601, "message": "Method not found"}}


def _host_name(header: str) -> str:
    host = header.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        return host[: end + 1] if end >= 0 else host
    return host.split(":", 1)[0]


async def _read_body(reader: asyncio.StreamReader, headers: dict[str, str]) -> bytes | None:
    if "chunked" in headers.get("transfer-encoding", "").lower():
        body = bytearray()
        while True:
            line = await reader.readuntil(b"\r\n")
            size = int(line.split(b";", 1)[0].strip(), 16)
            if size < 0 or len(body) + size > _LARGEST_BODY:
                return None
            if size == 0:
                while await reader.readuntil(b"\r\n") != b"\r\n":
                    pass
                return bytes(body)
            body += await reader.readexactly(size)
            if await reader.readexactly(2) != b"\r\n":
                raise ValueError("Invalid chunk ending")
    size = int(headers.get("content-length") or 0)
    if size < 0 or size > _LARGEST_BODY:
        return None
    return await reader.readexactly(size)
