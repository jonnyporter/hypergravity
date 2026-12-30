"""What the tests of the work share: a folder with Git, a desk with stand-in agents, and the real
engine, all in a place of their own."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from test_agents import Desk, desk

from hypergravity_server import git_work, work_keeper
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.engine import Engine, find_engine
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.main import create_app
from hypergravity_server.models import SessionSummary, Work
from hypergravity_server.projects import Projects
from hypergravity_server.work_keeper import WorkKeeper
from hypergravity_server.work_steps import StepRequest, WorkSteps

__all__ = ["Desk", "Office", "client", "desk", "git", "make_repo", "needs_engine", "office", "own_surroundings", "put"]

BUILT = find_engine()
needs_engine = pytest.mark.skipif(BUILT is None, reason="The engine is not built: swift build --package-path engine")


def git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture(autouse=True)
def own_surroundings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = tmp_path / "gitconfig"
    settings.write_text("[user]\nname = Test\nemail = test@localhost\n[init]\ndefaultBranch = main\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path / "home" / "test.db"))
    if BUILT is not None:
        monkeypatch.setenv("HYPERGRAVITY_ENGINE", str(BUILT))


def make_repo(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, "init", "-q")
    (folder / "a.txt").write_text("".join(f"line {number}\n" for number in range(1, 21)))
    (folder / "b.txt").write_text("b\n")
    (folder / ".gitignore").write_text("build/\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "First")
    return folder.resolve()


def put(folder: Path, number: int, text: str) -> None:
    """Changes one line of a.txt."""
    lines = (folder / "a.txt").read_text().splitlines()
    lines[number - 1] = text
    (folder / "a.txt").write_text("\n".join(lines) + "\n")


async def default_model(agent: str) -> str:
    return "default"


class Asks:
    """What the keeper of the work needs of every agent: where questions are put, and where they are answered."""

    def __new__(cls, *_: Any, **__: Any) -> Any:
        made = super().__new__(cls)
        made.approvals = SimpleNamespace(register=Mock())
        made.resolve_approval = AsyncMock()
        made.resolve_question = AsyncMock()
        made._runtimes = {}
        return made


class Office:
    """A desk in a folder with Git, and someone who keeps the state of the work."""

    def __init__(self, desk: Desk) -> None:
        self.desk, self.repo = desk, make_repo(desk.folder)
        self.projects = Projects(desk.runner.db)
        self.keeper = WorkKeeper(desk.runner, Engine(), self.projects)
        self.steps = WorkSteps(desk.runner, self.keeper, default_model)

    async def work(self, session: SessionSummary) -> Work:
        now = await self.desk.runner.db.get_session(session.id)
        assert now is not None
        work = self.keeper.with_work(self.desk.runner.with_status(now)).work
        assert work is not None
        return work

    async def until(self, session: SessionSummary, true: Callable[[Work], Any], seconds: float = 60) -> Work:
        # Windows starts a program several times slower, and one step of the work can start dozens of Git.
        end = time.monotonic() + (max(seconds, 60) if sys.platform == "win32" else seconds)
        while time.monotonic() < end:
            if true(work := await self.work(session)):
                return work
            await asyncio.sleep(0.02)
        raise AssertionError(f"It stayed {await self.work(session)}")

    async def do(self, session: SessionSummary, step: str, **more: Any) -> None:
        """What a person presses."""
        now = await self.desk.runner.db.get_session(session.id)
        assert now is not None
        await self.steps.do(now, StepRequest(do=step, **more), rights="mac_only")

    async def heard(self, why: str) -> None:
        """The apps that have the session open are told, without asking."""
        events = self.desk.seen.events
        await self.desk.until(lambda: any(e["type"] == "work_updated" and e["work"]["why"] == why for e in events), why)

    async def settled(self, session: SessionSummary) -> Work:
        """Once nothing in it is looked at any more."""
        return await self.until(session, lambda work: "looking" not in work.model_dump_json())

    async def writes(self, session: SessionSummary) -> None:
        """The stand-in writes hello.txt, after a yes."""
        self.desk.seen.events.clear()
        await self.desk.runner.handle_user_message(session.id, "write")
        asked = await self.desk.until(lambda: self.desk.event("approval_required"), "a question")
        await self.desk.runner.resolve_approval(asked["approval"]["id"], "approve")
        assert await self.desk.done(session) == "completed"

    async def step(self, session: SessionSummary, name: str, arguments: str, does: Callable[[], Any]) -> None:
        """A step of a tool, as the agents tell about it."""
        tool = {"id": f"t{time.monotonic_ns()}", "name": name, "arguments_json": arguments}
        tell = self.desk.runner.broadcaster.broadcast
        await tell(session.id, {"type": "tool_call_started", "tool_call": {**tool, "status": "running"}})
        does()
        await tell(session.id, {"type": "tool_call_updated", "tool_call": {**tool, "status": "completed"}})
        await asyncio.gather(*self.keeper.live(session.id).commands)

    async def copy(self) -> SessionSummary:
        id = uuid.uuid4().hex
        folder = await git_work.make_copy(str(self.repo), id)
        made = await self.desk.runner.db.create_session(
            session_id=id, title="New session", workspace_path=folder, copy_of=str(self.repo), agent_id="claude",
            agent_mode="agent", model_id="default",
        )  # fmt: skip
        self.desk.runner.broadcaster.connect(id, self.desk.seen)  # type: ignore[arg-type]
        await self.keeper.created(made)
        return made


@pytest.fixture
async def office(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Office]:  # noqa: F811
    if BUILT is None:
        pytest.skip("The engine is not built: swift build --package-path engine")
    # Also on a Mac that has a lot of other work, every look comes to its end.
    monkeypatch.setattr(work_keeper, "_MOST_WAIT", 60.0)
    office = Office(desk)
    yield office
    await office.steps.close()
    await desk.runner.shutdown()
    await office.keeper.close()


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(
        config=ServerConfig(token="key-of-some-length", default_workspace=str(tmp_path)),
        db=Database(tmp_path / "home" / "test.db"),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
    )
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = "Bearer key-of-some-length"
        yield client
