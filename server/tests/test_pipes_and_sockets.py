"""What ends early on the other side is no fault of the helper: a program that doesn't read, an app that has gone."""

import asyncio
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import WebSocket
from fastapi.testclient import TestClient

from hypergravity_server import git_run
from hypergravity_server.callers import Callers
from hypergravity_server.config import ServerConfig
from hypergravity_server.files import api as files_api
from hypergravity_server.main import create_app

if sys.platform == "win32":  # The loop that the helper has there.
    new_event_loop = asyncio.ProactorEventLoop
    CAT = [sys.executable, "-c", "import shutil, sys; shutil.copyfileobj(sys.stdin.buffer, sys.stdout.buffer)"]
else:
    from uvloop import new_event_loop

    CAT = ["/bin/cat"]


def test_a_program_that_ends_before_it_reads_is_no_fault(tmp_path: Path) -> None:
    """In a folder without Git, `git check-ignore` is gone before it has read the names. The list of files came back empty then."""

    async def ask_often() -> set[int]:
        codes = set()
        for _ in range(40):
            # The program has ended and its pipe is closed before anything is written.
            process = await git_run.start(["git", "check-ignore", "-z", "--stdin"], tmp_path, takes_input=True)
            await process.wait()
            out, err = await git_run.talk(process, b"./a\0" * 20_000)
            assert out == b"" and b"not a git repository" in err.lower()
            codes.add(process.returncode or 0)
        return codes

    with asyncio.Runner(loop_factory=new_event_loop) as runner:
        assert runner.run(ask_often()) == {128}


def test_everything_that_is_given_is_read(tmp_path: Path) -> None:
    text = "one line\n" * 50_000
    with asyncio.Runner(loop_factory=new_event_loop) as runner:
        code, out, err = runner.run(git_run.run(CAT, tmp_path, given=text))
    assert (code, out, err) == (0, text, "")


def test_an_app_that_has_gone_ends_its_line_quietly(monkeypatch: pytest.MonkeyPatch) -> None:
    heard: list[Any] = []

    async def hear(websocket: WebSocket, page: str, payload: Any) -> None:
        heard.append(payload)
        await websocket.close()

    monkeypatch.setattr(files_api, "hear", hear)
    callers = AsyncMock(spec=Callers)
    callers.problem.return_value = None
    config = ServerConfig(token="a" * 32)
    app = create_app(config=config, callers=callers, enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {config.token}"}
    with TestClient(app, headers=headers, client=("127.0.0.1", 50000)) as client, client.websocket_connect("/ws/files") as line:
        line.send_json({"type": "look"})
        assert line.receive()["type"] == "websocket.close"
    assert heard == [{"type": "look"}]
    assert not app.state.live_sockets
