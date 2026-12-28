"""Phone requests must finish even when storage disappears during a request."""

from __future__ import annotations

import asyncio
import errno
import re
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import HTTPException
from fastapi.dependencies.utils import get_dependant
from fastapi.routing import APIRoute, APIWebSocketRoute
from starlette.types import Message, Receive, Scope, Send

from hypergravity_server.config import ServerConfig, decode_key, load_or_create_config
from hypergravity_server.main import create_app
from hypergravity_server.rights import ROUTE_SCOPE_ATTR, route_scopes
from hypergravity_server.docs import api
from office import git, make_repo, own_surroundings  # noqa: F401
from tests.phone import DoorPhone, Keys, Left
from tests.test_channel import free_socket
from tests.test_server import MockLMStudioClient


async def test_phone_storage_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    """Inject at the rights boundary, before a route can perform a real write."""
    app = create_app(config=ServerConfig(token="a" * 32), enable_mdns=False, enable_wormhole=False)
    monkeypatch.setattr(app.state.devices, "rights_of", lambda _: right)
    seen: set[str] = set()
    checked = sockets = 0

    async def phone(scope: Scope, receive: Receive, send: Send) -> None:
        scope["guest" if right == "guest" else "phone"] = "example"
        await app(scope, receive, send)

    async def missing() -> None:
        error = OSError(number, "private", "/hidden/.env")
        if number == errno.ENXIO:
            raise HTTPException(500, str(error)) from error
        raise error

    async def connect() -> Message:
        return {"type": "websocket.connect"}

    async def record(message: Message) -> None:
        sent.append(message)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=phone), base_url="http://example", trust_env=False) as client:
        for route in app.routes:
            if not isinstance(route, (APIRoute, APIWebSocketRoute)):
                continue
            right = route_scopes(route)[0]
            if right not in {"look", "answer", "all", "guest"}:
                continue
            seen.add(right)
            deps = route.dependant.dependencies
            guard = next(i for i, dep in enumerate(deps) if getattr(dep.call, ROUTE_SCOPE_ATTR, None))
            deps.insert(guard + 1, get_dependant(path=route.path, call=missing))
            path = re.sub(r"{[^}]+}", "1", route.path)
            for number, status in ((errno.ENOENT, 404), (errno.ENOTDIR, 404), (errno.ENODEV, 503),
                                   (errno.EIO, 503), (errno.ESTALE, 503), (errno.ENXIO, 503), (errno.EACCES, 403)):
                if isinstance(route, APIWebSocketRoute):
                    sent: list[Message] = []
                    await phone({"type": "websocket", "path": path, "query_string": b"", "headers": []}, connect, record)
                    assert len(sent) == 1 and sent[0]["type"] == "websocket.close", route.path
                    assert sent[0]["code"] == 4000 + status and sent[0]["reason"].endswith(".")
                    sockets += 1
                    continue
                for method in route.methods:
                    reply = await client.request(method, path)
                    assert reply.status_code == status, (route.path, method, reply.text)
                    if method != "HEAD":
                        assert reply.json()["detail"].endswith(".")
                        assert "hidden" not in reply.text and "private" not in reply.text
                    checked += 1
    print(f"{checked} phone requests, {sockets} socket opens")
    assert seen == {"look", "answer", "all", "guest"}


async def test_lost_files_on_one_phone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HYPERGRAVITY_AGENTS_IN", str(tmp_path / "no-agents"))
    repo = make_repo(tmp_path / "project")
    copy = tmp_path / "copy"
    git(repo, "worktree", "add", "--detach", str(copy))
    listener = free_socket()
    port = listener.getsockname()[1]
    models = MockLMStudioClient()
    models.base_url = "http://127.0.0.1:9"
    config = load_or_create_config()
    config.default_workspace = str(tmp_path)
    app = create_app(config=config, lmstudio=models,
                     network=listener, enable_mdns=False, enable_wormhole=False)
    async with asyncio.timeout(30), app.router.lifespan_context(app):
        for name, path in (("project", repo), ("copy", copy)):
            await app.state.db.create_session(session_id=name, title=name, workspace_path=str(path),
                                              agent_id="example", model_id="default")
        book = app.state.devices
        phone = await DoorPhone.connect(Keys(decode_key(book.public_key), decode_key(book.invite())), port)

        async def check(url: str, status: int, *, post: bool = False) -> None:
            reply = await phone.request("POST", url, json={}) if post else await phone.get(url)
            assert reply.status == status, (url, reply.status, reply.body)
            if status >= 400:
                assert reply.json()["detail"] and str(tmp_path) not in reply.json()["detail"]

        try:
            await check("/api/files/folder?session=project", 200)
            (repo / "a.txt").unlink()
            for route in ("open", "raw"):
                await check(f"/api/files/{route}?session=project&path=a.txt", 404)
            key_file = repo / ".env"
            key_file.write_text("EXAMPLE=synthetic\n")
            await app.state.losses.before("project", "run", str(repo))
            key_file.unlink()
            await app.state.losses.after("project", "run", "Example")
            [saved] = (await phone.get("/api/env/kept?session=project")).json()
            row = await app.state.db.get_kept_key(saved["id"])
            (app.state.losses._keeping._folder / row.kept_id).unlink()
            await check(f"/api/env/kept/{row.id}/back?session=project", 404, post=True)
            assert not key_file.exists()
            with monkeypatch.context() as patch:
                catalog = app.state.agent.agents
                patch.setattr(catalog, "knows", AsyncMock(return_value=True))
                patch.setattr(catalog, "sign_in", AsyncMock(side_effect=FileNotFoundError("private")))
                moved = await phone.request("POST", "/api/agents/codex/sign-in", json={"on": "phone"})
                assert moved.status == 503 and "private" not in moved.json()["detail"]
                patch.setattr(app.state.voices, "sample", lambda _: tmp_path / "gone.m4a")
                await check("/api/voices/example/sample", 404)
                patch.setattr(api._OpenedRawFile, "read", lost_drive)
                await check("/api/files/raw?session=project&path=b.txt", 503)
                patch.setattr(api._OpenedRawFile, "read", Mock(side_effect=[b"b", OSError(errno.EIO, "private")]))
                stream = await phone.start("GET", "/api/files/raw?session=project&path=b.txt")
                assert (await stream.head())[0] == 200
                with pytest.raises(Left, match="4503"):
                    _ = [part async for part in stream.body()]
                _, reason = await stream.frames.get()
                assert reason[2:].endswith(b".") and b"private" not in reason
            git(repo, "worktree", "remove", str(copy))
            repo.rename(tmp_path / "moved")
            for name in ("project", "copy"):
                for route in ("names", "words", "table", "archive", "archive/entry", "dropped", "open", "raw"):
                    await check(f"/api/files/{route}?session={name}&query=test&path=b.txt&member=x", 404)
                await check(f"/api/files/folder?session={name}", 404)
                for route in ("file?path=b.txt", "changes", "git"):
                    await check(f"/api/sessions/{name}/{route}", 404)
            assert not repo.exists() and not copy.exists()
            await check("/api/sessions", 200)
        finally:
            await phone.leave()


def lost_drive(_file: object, _size: int) -> bytes:
    raise OSError(errno.EIO, "private")
