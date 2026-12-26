"""The place where Claude Code asks whether it may do something.

Claude Code hands such questions to a tool of an MCP server. This is that server, with that one
tool. It listens on this Mac only, with a key of its own, and only while a session works.
"""

from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import Awaitable, Callable
from typing import Any

SERVER_NAME = "hypergravity"
TOOL_NAME = "ask_person"
_LARGEST_BODY = 64 * 1024 * 1024

Answerer = Callable[[str, dict[str, Any], str], Awaitable[dict[str, Any]]]


class PermissionBridge:
    def __init__(self, answer: Answerer) -> None:
        self._answer = answer
        self._authorization = f"Bearer {secrets.token_urlsafe(32)}"
        self._server: asyncio.Server | None = None
        self._open: set[asyncio.Task[None]] = set()

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", 0)

    @property
    def config(self) -> dict[str, Any]:
        assert self._server is not None
        port = self._server.sockets[0].getsockname()[1]
        url = f"http://127.0.0.1:{port}/mcp"
        headers = {"Authorization": self._authorization}
        return {"mcpServers": {SERVER_NAME: {"type": "http", "url": url, "headers": headers}}}

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
        for task in self._open:
            task.cancel()
        await asyncio.gather(*self._open, return_exceptions=True)
        if self._server is not None:
            await self._server.wait_closed()

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task is not None
        self._open.add(task)
        try:
            await self._serve(reader, writer)
        except (asyncio.IncompleteReadError, ConnectionError, ValueError):
            pass
        finally:
            self._open.discard(task)
            writer.close()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
        first, *lines = head.split("\r\n")
        method, path, _ = first.split(" ", 2)
        headers = {
            name.strip().lower(): value.strip()
            for name, _, value in (line.partition(":") for line in lines if line)
        }

        async def finish(status: str) -> None:
            writer.write(f"HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
            await writer.drain()

        if path != "/mcp":
            return await finish("404 Not Found")
        if "origin" in headers:
            return await finish("403 Forbidden")
        if method != "POST":
            return await finish("405 Method Not Allowed")
        if not secrets.compare_digest(headers.get("authorization", "").encode(), self._authorization.encode()):
            return await finish("401 Unauthorized")
        size = int(headers.get("content-length") or 0)
        if size > _LARGEST_BODY:
            return await finish("413 Content Too Large")
        message = json.loads(await reader.readexactly(size))
        if not isinstance(message, dict) or "id" not in message:
            return await finish("202 Accepted")

        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
            b"Cache-Control: no-cache\r\nConnection: close\r\n\r\n"
        )
        await writer.drain()
        work = asyncio.create_task(self._reply(message))
        try:
            # A person may need an hour. A sign of life keeps the connection from being given up.
            while not (await asyncio.wait({work}, timeout=10))[0]:
                writer.write(b": waiting\n\n")
                await writer.drain()
            if work.exception():
                result: dict[str, Any] = {"error": {"code": -32603, "message": "Could not ask for permission."}}
            else:
                result = work.result()
            data = json.dumps({"jsonrpc": "2.0", "id": message["id"], **result})
            writer.write(f"event: message\ndata: {data}\n\n".encode())
            await writer.drain()
        finally:
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)

    async def _reply(self, message: dict[str, Any]) -> dict[str, Any]:
        method, params = message.get("method"), message.get("params") or {}
        if method == "initialize":
            return {
                "result": {
                    "protocolVersion": params.get("protocolVersion") or "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": SERVER_NAME, "version": "1"},
                }
            }
        if method == "ping":
            return {"result": {}}
        if method == "tools/list":
            tool = {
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
            return {"result": {"tools": [tool]}}
        if method == "tools/call" and params.get("name") == TOOL_NAME:
            asked = params.get("arguments") or {}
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
        return {"error": {"code": -32601, "message": "Method not found"}}
