"""Terminal actions use the same requests as the apps. No installed helper is contacted."""

from __future__ import annotations

import io
import json
from pathlib import Path

import httpx
import pytest

from hypergravity_server.hyg.__main__ import HELP, main, read
from hypergravity_server.hyg.commands import Desk
from hypergravity_server.hyg.mac import HygProblem, Mac
from hypergravity_server.hyg.more import _ROUTES, help_for
from hypergravity_server.hyg.screen import Screen


async def request(*args: str) -> httpx.Request:
    seen = []

    def reply(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/sessions" and req.method == "GET":
            return httpx.Response(200, json={"sessions": [
                {"id": "abc123", "updated_at": "today", "workspace_path": str(Path.cwd()), "title": "Example"},
            ]})
        seen.append(req)
        return httpx.Response(200, json={"ok": True})

    _, options, command = read([*args, "--json"])
    out = io.StringIO()
    client = httpx.AsyncClient(transport=httpx.MockTransport(reply), base_url="http://test")
    async with Mac("http://test", "test", client=client) as mac:
        assert await command(Desk(mac, Screen(out, io.StringIO()), None, options)) == 0
    assert json.loads(out.getvalue()) == {"ok": True}
    assert len(seen) == 1
    return seen[0]


async def test_reads(tmp_path: Path) -> None:
    req = await request("files", "words", "--query", "two words", "-C", str(tmp_path), "--whole", "true")
    assert dict(req.url.params) == {"project": str(tmp_path.resolve()), "query": "two words", "whole": "true"}
    req = await request("session", "file", "--session", "abc1", "--path", "a b")
    assert req.url.path == "/api/sessions/abc123/file" and req.url.params["path"] == "a b"
    assert (await request("workers", "runs", "--days", "4")).url.params["days"] == "4"
    assert (await request("models", "loading")).url.path == "/api/models/loading"


def test_read_usage(capsys: pytest.CaptureFixture[str]) -> None:
    assert max(map(len, HELP.splitlines())) <= 78
    for route in _ROUTES:
        usage = help_for(route.name.split()) or ""
        assert route.name in usage and max(map(len, usage.splitlines())) <= 78
    assert main(["help", "files"]) == 0
    assert "--query" in capsys.readouterr().out
    for line in ("session file", "files words --whole maybe", "servers show ..", "servers show a/b"):
        with pytest.raises(HygProblem, match="hyg help"):
            read(line.split())


async def test_terminal_log() -> None:
    def reply(req: httpx.Request) -> httpx.Response:
        assert req.url.params["tail_bytes"] == "50"
        return httpx.Response(200, content=b"abc\x1b[31m")

    _, options, command = read(["terminals", "log", "foo", "--tail-bytes", "50"])
    out = io.StringIO()
    client = httpx.AsyncClient(transport=httpx.MockTransport(reply), base_url="http://test")
    async with Mac("http://test", "test", client=client) as mac:
        assert await command(Desk(mac, Screen(out, io.StringIO()), None, options)) == 0
    assert "abc" in out.getvalue() and "\x1b" not in out.getvalue()


async def test_raw_file_is_binary() -> None:
    def reply(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/api/files/raw"
        assert req.url.params["path"] == "file.bin"
        return httpx.Response(200, content=b"\x00\xff")

    _, args, command = read(["files", "raw", "--path", "file.bin"])
    client = httpx.AsyncClient(transport=httpx.MockTransport(reply), base_url="http://test")
    out = io.TextIOWrapper(io.BytesIO())
    async with Mac("http://test", "test", client=client) as mac:
        assert await command(Desk(mac, Screen(out, io.StringIO()), None, args)) == 0
        assert out.buffer.getvalue() == b"\x00\xff"
        with pytest.raises(HygProblem, match="Redirect"):
            await command(Desk(mac, Screen(io.StringIO(), io.StringIO()), None, args))
