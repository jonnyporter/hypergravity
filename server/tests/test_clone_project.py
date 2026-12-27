"""Only local Git stands in for a host. No network or personal credentials."""

import asyncio
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from office import client, make_repo, own_surroundings  # noqa: F401

from hypergravity_server import clone_project as clone


def test_clone_preview_and_fetch(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = make_repo(tmp_path / "source")
    parent = tmp_path / "work"
    parent.mkdir()
    route = "/api/project/clone"
    request = {"address": "sam/calendar", "id": str(uuid4()), "parent": str(parent)}
    original = clone.git_run.run

    async def local(argv: list[str], folder: str, **kwargs: Any) -> tuple[int, str, str]:
        if argv[0] == "gh":
            return 0, "700", ""
        if "clone" not in argv:
            return await original(argv, folder, **kwargs)
        assert "core.hooksPath=/dev/null" in argv and "--no-recurse-submodules" in argv
        assert argv[-2] == "https://github.com/sam/calendar.git"
        assert kwargs["env"]["GIT_ALLOW_PROTOCOL"] == "https:ssh"
        return await original([*argv[:-2], str(source), argv[-1]], folder)

    monkeypatch.setattr(clone.git_run, "run", local)
    for address in ("", "file:///tmp/test", "../test", "https://name:password@example.org/foo", "-bad"):
        result = client.post(route, json={**request, "operation": "preview", "address": address})
        assert result.status_code == 400 and "password" not in result.text
    proposed = client.post(route, json={**request, "operation": "preview"})
    assert proposed.json() == {"path": str(parent / "calendar"), "address": "https://github.com/sam/calendar.git", "size": 716800}
    assert not list(parent.iterdir())
    done = client.post(route, json={**request, "operation": "fetch"})
    assert done.is_success, done.text
    assert (parent / "calendar/a.txt").read_bytes() == (source / "a.txt").read_bytes()
    assert client.post(route, json={**request, "operation": "fetch"}).status_code == 409


async def test_stop_clone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = clone.Clones()
    tmp_path = tmp_path / "destination"
    tmp_path.mkdir()
    body = clone.CloneRequest(id=uuid4(), operation="fetch", address="sam/calendar", parent=str(tmp_path))
    started = asyncio.Event()

    async def wait(argv: list[str], temp: str, **kwargs: Any) -> tuple[int, str, str]:
        (Path(temp) / "partial").write_text("partial")
        started.set()
        await asyncio.sleep(10)
        return 1, "", ""

    monkeypatch.setattr(clone.git_run, "run", wait)
    task = asyncio.create_task(service.handle(body))
    await asyncio.wait_for(started.wait(), 2)
    await service.handle(clone.CloneRequest(id=body.id, operation="stop"))
    with pytest.raises(HTTPException):
        await task
    assert not service.running and not list(tmp_path.iterdir())
    started.clear()
    with pytest.raises(HTTPException) as cancelled:
        await service.handle(body)
    assert cancelled.value.detail == clone.words.CLONE_STOPPED
    assert not started.is_set()


@pytest.mark.parametrize("yes", [False, True])
async def test_hyg_new(tmp_path: Path, yes: bool) -> None:
    import io
    import httpx
    from hypergravity_server.hyg.__main__ import read
    from hypergravity_server.hyg.commands import Desk
    from hypergravity_server.hyg.confirm import NotConfirmed
    from hypergravity_server.hyg.mac import Mac
    from hypergravity_server.hyg.screen import Screen

    operations = []

    def reply(request: httpx.Request) -> httpx.Response:
        import json
        body = json.loads(request.content)
        assert body["parent"] == str(tmp_path) and body["address"] == "sam/app"
        operations.append(body["operation"])
        return httpx.Response(200, json={"address": "https://github.com/sam/app.git", "path": str(tmp_path / "app")})

    _, args, command = read(["new", "sam/app", "-C", str(tmp_path)] + (["--yes"] if yes else []))
    async with httpx.AsyncClient(transport=httpx.MockTransport(reply), base_url="http://test") as http:
        desk = Desk(Mac("http://test", "local", client=http), Screen(io.StringIO(), io.StringIO()), None, args)
        if yes:
            assert await command(desk) == 0
            assert operations == ["preview", "fetch"]
        else:
            with pytest.raises(NotConfirmed):
                await command(desk)
            assert operations == ["preview"]


def test_short_name_with_suffix_and_existing_folder(tmp_path: Path) -> None:
    expected = clone.plan("sam/calendar", str(tmp_path))
    assert clone.plan("sam/calendar.git", str(tmp_path)) == expected
    Path(expected.path).mkdir()
    with pytest.raises(HTTPException) as error:
        clone.plan("sam/calendar.git", str(tmp_path))
    assert error.value.status_code == 409


@pytest.mark.parametrize("address", ["https://example.org:99999/my/project", "ssh://git@example.org:0/team/project"])
def test_bad_port_is_refused_at_preview(tmp_path: Path, address: str) -> None:
    with pytest.raises(HTTPException) as error:
        clone.plan(address, str(tmp_path))
    assert error.value.status_code == 400
