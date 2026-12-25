"""A small huggingface.co that behaves badly when it is told to."""

from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import suppress
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

REVISION = "a" * 40


class Site:
    def __init__(self) -> None:
        self.repos: dict[str, dict[str, Any]] = {}
        # One for each request for a file, in this order. When they are used up it behaves well.
        self.faults: list[str] = []
        self.asked: list[tuple[str, str]] = []
        self.go_on = asyncio.Event()
        self.go_on.set()

    def add(self, repo: str, files: dict[str, bytes], **info: Any) -> None:
        self.repos[repo] = {"files": files, "info": info}

    async def __aenter__(self) -> Site:
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.address = "http://127.0.0.1:%d" % self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_: object) -> None:
        self.go_on.set()
        self.server.close()

    @property
    def ranges(self) -> list[str]:
        """What was asked for of each large file."""
        return [seen for path, seen in self.asked if path.startswith("/content/")]

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with suppress(ConnectionError, asyncio.IncompleteReadError):
            head = (await reader.readuntil(b"\r\n\r\n")).decode()
            first, *lines = head.split("\r\n")
            headers = dict(line.lower().split(": ", 1) for line in lines if ": " in line)
            address = urlsplit(first.split(" ")[1])
            self.asked.append((address.path, headers.get("range", "")))
            await self._answer(writer, unquote(address.path), parse_qs(address.query), headers)
            await writer.drain()
        writer.close()

    async def _answer(self, writer: Any, path: str, query: dict[str, list[str]], headers: dict[str, str]) -> None:
        parts = path.strip("/").split("/")
        if path == "/api/models":
            kind, words = query["filter"][0], query.get("search", [""])[0].lower()
            listed = [self._info(r) for r in self.repos if words in r.lower()]
            return _send(writer, 200, [i for i in listed if ("gguf" in i) == (kind == "gguf")])
        if parts[0] == "content":
            return await self._content(writer, "/".join(parts[1:3]), "/".join(parts[3:]), headers)
        repo = "/".join(parts[2:4] if parts[0] == "api" else parts[:2])
        if repo not in self.repos:
            return _send(writer, 401, {"error": "Invalid username or password."})
        if parts[0] == "api":
            tree = len(parts) > 4 and parts[4] == "tree"
            return _send(writer, 200, self._tree(repo) if tree else self._info(repo))
        file = "/".join(parts[4:])
        if self.repos[repo]["info"].get("gated"):
            return _send(writer, 401, {})
        if file not in self.repos[repo]["files"]:
            return _send(writer, 404, {})
        return _send(writer, 302, {}, f"Location: /content/{repo}/{file}")

    def _info(self, repo: str) -> dict[str, Any]:
        info = {"id": repo, "sha": REVISION, "gated": False, "downloads": 10, "cardData": {"license": "mit"}}
        if any(name.endswith(".gguf") for name in self.repos[repo]["files"]):
            info["gguf"] = {"architecture": "qwen3"}
        return info | self.repos[repo]["info"]

    def _tree(self, repo: str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for path, data in self.repos[repo]["files"].items():
            row = {"type": "file", "path": path, "size": len(data)}
            row["oid"] = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
            if path.endswith((".gguf", ".safetensors")):
                row["lfs"] = {"oid": hashlib.sha256(data).hexdigest(), "size": len(data)}
            rows.append(row)
        return rows

    async def _content(self, writer: Any, repo: str, file: str, headers: dict[str, str]) -> None:
        data = self.repos[repo]["files"][file]
        is_whole = file.endswith((".gguf", ".safetensors"))
        fault = self.faults.pop(0) if self.faults and is_whole and headers.get("range") != "bytes=0-131071" else ""
        if fault.isdigit():
            return _send(writer, int(fault), {})
        begin, end = 0, len(data)
        if wanted := headers.get("range", "").removeprefix("bytes="):
            first, last = wanted.split("-")
            begin, end = int(first), min(end, int(last) + 1 if last else end)
        if fault == "whole":
            begin, end, wanted = 0, len(data), ""
        if begin >= len(data):
            return _send(writer, 416, {})
        part = data[begin:end]
        if fault == "damaged":
            part = part[:-1] + bytes([part[-1] ^ 1])
        status = f"206 Partial Content\r\nContent-Range: bytes {begin}-{end - 1}/{len(data)}" if wanted else "200 OK"
        writer.write(f"HTTP/1.1 {status}\r\nContent-Length: {len(part)}\r\nConnection: close\r\n\r\n".encode())
        if fault in ("break", "wait"):
            writer.write(part[: len(part) // 2])
            await writer.drain()
            if fault == "wait":
                self.go_on.clear()
                await self.go_on.wait()
            return None
        writer.write(part)
        return None


def _send(writer: Any, status: int, body: Any, header: str = "") -> None:
    data = json.dumps(body).encode()
    more = f"\r\n{header}" if header else ""
    writer.write(
        f"HTTP/1.1 {status} X\r\nContent-Length: {len(data)}\r\nConnection: close{more}\r\n\r\n".encode() + data
    )
