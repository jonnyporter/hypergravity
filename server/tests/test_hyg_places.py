import io
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from hyg_review import run_review, with_preview

from hypergravity_server.hyg.confirm import NotConfirmed
from hypergravity_server.hyg.__main__ import read
from hypergravity_server.hyg.commands import Desk
from hypergravity_server.hyg.mac import HygProblem, Mac
from hypergravity_server.hyg.screen import Screen


class Keyboard:
    def __init__(self, answer: str) -> None:
        self.answer = answer

    async def key(self, keys: str) -> str:
        assert keys == "yn\r\n"
        return self.answer


async def run(args: str, calls: list[tuple[str, Any]], answer: str = "") -> tuple[int, str, str]:
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/places":
            return httpx.Response(200, json={"places": [
                {"kind": "ssh", "id": "a", "name": "Studio", "state": "ready"},
                {"kind": "mac", "id": "b", "name": "Tower", "state": "ready", "os": "windows"},
            ]})
        if path == "/api/sessions":
            return httpx.Response(200, json={"sessions": [
                {"id": "task", "title": "Notes", "workspace_path": str(Path.cwd()), "updated_at": "2026-12-26"},
            ]})
        calls.append((path, json.loads(request.content)))
        if path == "/api/guests":
            return httpx.Response(200, json={"link": "https://relay.invalid/guest#once"})
        return httpx.Response(200, json={"session_id": "task"})

    _, options, action = read(args.split())
    out, err = io.StringIO(), io.StringIO()
    client = httpx.AsyncClient(base_url="http://mac", transport=httpx.MockTransport(with_preview(handle)))
    async with Mac("http://mac", "token", client=client) as mac:
        desk = Desk(mac, Screen(out, err), Keyboard(answer) if answer else None, options)  # type: ignore[arg-type]
        status = await run_review(action(desk), err)  # type: ignore[arg-type]
    return status, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("command, path, body", [
    ("move -C . Studio", "/api/sessions/task/move", {"place_id": "a"}),
    ("-P a move -C .", "/api/sessions/task/move", {"place_id": "a"}),
    ("move -C . --fork", "/api/sessions/task/move/reclaim", {}),
    ("places --install Studio", "/api/places/a/install", {"confirmed": True}),
])
async def test_confirm(command: str, path: str, body: dict[str, Any]) -> None:
    calls = []
    with pytest.raises(NotConfirmed, match="terminal"):
        await run(command, calls)
    assert (await run(command, calls, "n"))[0] != 0
    assert calls == []
    status, out, err = await run(command + " --json", calls, "y")
    assert status == 0 and json.loads(out) == {"session_id": "task"}
    assert "yes" in err
    assert calls == [(path, body)]


async def test_places_and_share() -> None:
    calls = []
    assert "Studio" in (await run("places", calls))[1]
    assert json.loads((await run("places --json", calls))[1])["places"][0]["id"] == "a"
    status, out, err = await run("share --yes --ttl week -C .", calls)
    assert status == 0 and out.strip() == "https://relay.invalid/guest#once"
    assert "once" not in err
    assert calls == [("/api/guests", {"session_id": "task", "ttl": "week", "label": ""})]


async def test_pc_is_named_without_offering_install_or_move() -> None:
    from hypergravity_server.hyg.more import help_for, read_action

    calls = []
    assert "Tower  b  Windows" in (await run("places", calls))[1]
    for action in ("places --install Tower", "move -C . Tower"):
        with pytest.raises(HygProblem, match="Windows"):
            await run(action, calls)
    assert not calls
    assert "places pair" in (help_for(["places"]) or "")
    assert read_action(["places", "mac"]) == read_action(["places", "pair"])


async def test_hyg_names_the_lender_for_an_existing_session() -> None:
    from hypergravity_server.hyg.commands import check_effort, worker_name

    name = "far:" + "w" * 43 + ":" + "m" * 43

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/places"
        model = {"id": name, "display_name": "Coder", "efforts": ["high"]}
        return httpx.Response(200, json={"places": [{"name": "Tower", "models": [{"borrowed": model}]}]})

    client = httpx.AsyncClient(base_url="http://mac", transport=httpx.MockTransport(handle))
    async with Mac("http://mac", "token", client=client) as mac:
        assert await worker_name(mac, {"agent_id": "local", "model_id": name}) == "Coder, Tower"
        await check_effort(mac, "local", name, "high")
        with pytest.raises(HygProblem):
            await check_effort(mac, "local", name, "low")
