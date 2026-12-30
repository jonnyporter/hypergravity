"""A slow agent can wait for a first message without having a session yet."""

from __future__ import annotations

import asyncio
import sys
import time
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from support.programs import private
from support.scripted_model import ScriptedModel
from support.fake_hands import TEST_APP, Stage, give_hands_time
from test_agents import EVERYONE, Desk, desk  # noqa: F401
from test_computer_agents import stage  # noqa: F401

from hypergravity_server import no_project, platform
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.main import create_app
from hypergravity_server.agents import early
from hypergravity_server.models import CreateSessionRequest, ModelReadyRequest, SessionSummary


def coming(desk: Desk, agent: str = "claude", **options: object) -> ModelReadyRequest:
    settings = dict(agent_id=agent, agent_mode="auto", reasoning_effort="low", model_id="default",
                    ready_id="window", workspace_path=str(desk.folder))
    return ModelReadyRequest.model_validate({**settings, **options})


async def make(desk: Desk, request: ModelReadyRequest, **changes: object) -> SessionSummary:
    body = CreateSessionRequest.model_validate({**request.model_dump(), **changes})
    session = await desk.runner.early.claim(body)
    options = body.model_dump(include=early._OPTIONS)
    folder = session.workspace_path if session else body.workspace_path
    assert folder
    return await desk.runner.db.create_session(title="Test", workspace_path=folder,
                                               session_id=session.id if session else None, **options)


def gone(desk: Desk, pid: int) -> None:
    if sys.platform == "win32" and (born := platform.process_start_time(pid)):
        # Within seconds Windows gives the number to another program, which then began after ours had said that it runs.
        launched_at = dict(zip(desk.notes("launch"), desk.notes("launched_at"), strict=True))[pid]
        if int(born, 16) / 10_000_000 - 11_644_473_600 > launched_at:
            return
    assert not platform.is_process_alive(pid)


@pytest.fixture(autouse=True)
async def checked(desk: Desk) -> AsyncIterator[None]:
    await desk.runner.agents.settled()
    desk.runner.widget_port = 9876
    (desk.notes_file.parent / "start-seconds").write_text("0")
    yield
    for pid in desk.notes("launch"):
        gone(desk, pid)


@pytest.fixture
async def panel(desk: Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[tuple[Desk, Stage, httpx.AsyncClient]]:
    stage = Stage(tmp_path / "hands")
    monkeypatch.setenv("HYPERGRAVITY_HANDS", str(stage.program))
    give_hands_time(monkeypatch)
    config = ServerConfig(token="test-secret-token-0123456789abcdef", default_workspace=str(tmp_path), port=9876)
    app = create_app(config=config, db=Database(tmp_path / "helper.db"), lmstudio=ScriptedModel(),
                     enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1",
                                     headers={"Authorization": f"Bearer {config.token}"}) as client:
            yield Desk(app.state.agent, desk.folder, desk.notes_file), stage, client


@pytest.mark.parametrize("agent", EVERYONE)
async def test_eight_seconds_of_typing(panel: tuple[Desk, Stage, httpx.AsyncClient], agent: str) -> None:
    desk, stage, client = panel
    runner = desk.runner
    assert runner.computer
    (desk.notes_file.parent / "start-seconds").write_text("3")
    request = coming(desk, agent, workspace_path=no_project.WORK)
    ready = await client.post("/api/models/ready", json=request.model_dump())
    assert ready.json() == {"state": "starting"}
    waiting = runner.early._waiting
    assert waiting and waiting.task
    await waiting.task
    assert waiting.driver and runner.early._waiting is waiting
    pid, = desk.notes("launch")
    handshake = {
        "claude": ["control_request"], "codex": ["initialize", "initialized"], "antigravity": ["initialize"],
    }[agent]
    # Codex sends its last notification without waiting for a reply.
    await desk.until(lambda: len(desk.notes("received")) >= len(handshake), "the startup handshake")
    assert [m[0] for m in desk.notes("received")] == handshake
    assert not stage.asked("look") and not await runner.db.list_sessions() and not runner._runtimes
    key = waiting.driver._env[early._TOKEN]
    assert runner.widget_session(key) is None
    sent = time.monotonic()
    made = await client.post("/api/sessions", json={**request.model_dump(), "first_words": "Look here"})
    assert made.status_code == 200, made.text
    session = SessionSummary.model_validate(made.json())
    assert session.id == waiting.session.id
    front = await client.post(f"/api/sessions/{session.id}/computer/front", json={"app": TEST_APP})
    assert front.status_code == 200, front.text
    await runner.handle_user_message(session.id, "Look here")
    task = runner._rt(session.id).active_task
    assert task
    await task
    assert await desk.done(session) == "completed"
    method = {"claude": "user", "codex": "turn/start", "antigravity": "session/prompt"}[agent]
    (_, used, arrived), = [m for m in desk.notes("received") if m[0] == method]
    print(f"{agent} sent to prompt {arrived - sent:.3f} s")
    assert used == pid and desk.notes("folder") == [session.workspace_path]
    assert 'e6 field "Name"' in desk.notes("first_look")[0]
    # Session writes and the first look also take time. No part of startup may repeat after Send.
    assert arrived > sent and desk.notes("launch") == [pid]
    assert [name for name, _, _ in desk.notes("received") if name in handshake] == handshake
    assert runner.widget_session(key) is None
    gone(desk, pid)


async def started(desk: Desk, request: ModelReadyRequest) -> int:
    assert await desk.runner.early.start(request) == "starting"
    slot = desk.runner.early._waiting
    assert slot and slot.task
    await asyncio.wait_for(asyncio.shield(slot.task), 6 if sys.platform != "win32" else 40)
    assert slot.driver
    return desk.notes("launch")[-1]


async def finish(desk: Desk, session: SessionSummary, text: str = "Hello") -> None:
    await desk.runner.handle_user_message(session.id, text)
    task = desk.runner._rt(session.id).active_task
    assert task
    await asyncio.wait_for(task, 7 if sys.platform != "win32" else 45)
    assert await desk.done(session) == "completed"


@pytest.mark.parametrize("before,after", [
    (False, {"bypass": True}), (True, {"bypass": False}), (False, {"model_id": "haiku"}),
    (False, {"reasoning_effort": "high"}), (False, {"agent_mode": "ask"}),
    (False, {"sandbox_policy": "read_only"}), (False, {"agent_id": "codex"}),
])
async def test_a_different_choice_starts_again(desk: Desk, before: bool, after: dict[str, object]) -> None:
    request = coming(desk, bypass=before)
    first = await started(desk, request)
    session = await make(desk, request, **after)
    gone(desk, first)
    await finish(desk, session)
    assert len(desk.notes("launch")) == 2
    if "bypass" in after:
        assert [("--allow-dangerously-skip-permissions" in args) for args in desk.notes("args")] == [before, after["bypass"]]


stays = pytest.mark.skipif(sys.platform == "win32", reason="Windows keeps a folder where it is while a program works in it")


@pytest.mark.parametrize("change", [
    "tools", "widget_port", "environment", pytest.param("folder", marks=stays), "bypass", "denied_file",
])
async def test_checks_again_at_the_message(desk: Desk, stage: Stage, change: str, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = desk.runner
    assert runner.computer
    request = coming(desk)
    pid = await started(desk, request)
    if change == "folder":
        desk.folder.rename(desk.folder.with_name("before"))
        desk.folder.mkdir()
    session = await make(desk, request)
    if change == "tools":
        runner.computer.switch(session.id, False)
    if change == "widget_port":
        runner.widget_port += 1
    if change == "environment":
        original = runner.agents._env_for
        monkeypatch.setattr(runner.agents, "_env_for", lambda known, path: {**original(known, path), "LANG": "new"})
    if change == "bypass":
        await runner.db.update_session(session.id, bypass=True)
    if change == "denied_file":
        (desk.folder / ".env.new-secret").write_text("SECRET=change-the-key\n")
    await finish(desk, session)
    first, second = desk.notes("launch")
    assert pid == first and second != first
    assert [who for what, who, _ in desk.notes("received") if what == "user"] == [second]


async def test_two_windows_close_only_their_own_program(panel: tuple[Desk, Stage, httpx.AsyncClient]) -> None:
    desk, stage, client = panel
    old = coming(desk, "codex", ready_id="first", workspace_path=no_project.WORK)
    new = coming(desk, "claude", ready_id="second")
    first = await started(desk, old)
    folder = Path(desk.notes("folder")[0])
    assert folder.is_dir()
    second = await started(desk, new)
    gone(desk, first)
    assert not folder.exists()
    assert await started(desk, new) == second
    assert (await client.post("/api/models/ready", json={"ready_id": "first", "cancel": True})).is_success
    assert platform.is_process_alive(second)
    assert (await client.post("/api/models/ready", json={"ready_id": "second", "cancel": True})).is_success
    gone(desk, second)
    assert not stage.asked("look") and not desk.notes("prompt")


async def test_timeout_and_shutdown_even_during_start(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    assert early._IDLE == 120
    # The start counts too, and a program can need several seconds for it on Windows.
    monkeypatch.setattr(early, "_IDLE", 1 if sys.platform != "win32" else 12)
    pid = await started(desk, coming(desk))
    await desk.until(lambda: desk.runner.early._waiting is None)
    await desk.runner.early.cancel("window")
    gone(desk, pid)
    (desk.notes_file.parent / "start-seconds").write_text("3")
    await desk.runner.early.start(coming(desk, "antigravity"))
    await desk.until(lambda: len(desk.notes("launch")) == 2)
    await desk.runner.shutdown()
    assert not desk.notes("prompt")
    gone(desk, desk.notes("launch")[-1])


async def test_only_the_run_can_use_the_bridge_and_widget(desk: Desk, stage: Stage) -> None:
    runner = desk.runner
    assert runner.computer
    request = coming(desk)
    pid = await started(desk, request)
    waiting = runner.early._waiting
    assert waiting and isinstance(waiting.driver, early.ClaudeCode) and waiting.driver._config
    config = Path(waiting.driver._config)
    assert private(config, 0o600)
    bridge = waiting.driver._bridge
    token = waiting.driver._env[early._TOKEN]
    assert runner.widget_session(token) is None
    async with httpx.AsyncClient(trust_env=False) as http:
        refused = await http.post(bridge.url, headers=bridge.headers, json={
            "id": 1, "method": "tools/call", "params": {"name": "app_look", "arguments": {"app": TEST_APP}},
        })
        assert refused.status_code == 403 and not stage.asked("look")
    session = await make(desk, request)
    await runner.early.cancel(request.ready_id)
    assert runner.widget_session(token) is None
    runner.computer.take_over(session.id, TEST_APP)
    await runner.handle_user_message(session.id, "long")
    await desk.until(lambda: desk.notes("prompt"))
    assert runner.widget_session(token) == session.id and bridge._computer.session.id == session.id
    assert not bridge.waiting and desk.notes("launch") == [pid]
    await runner.stop(session.id)
    await runner.closed()
    assert runner.widget_session(token) is None and not bridge.is_running and not config.exists()


@pytest.mark.parametrize("agent", EVERYONE)
async def test_the_first_look_overlaps_start_and_uses_the_new_mark(desk: Desk, stage: Stage, agent: str) -> None:
    runner = desk.runner
    assert runner.computer
    # The agent has to be the slower one. On Windows the hands alone can take three seconds to start.
    (desk.notes_file.parent / "start-seconds").write_text("1" if sys.platform != "win32" else "8")
    session = await desk.session(agent)
    runner.computer.take_over(session.id, TEST_APP)
    stage.play("look", change={"Name": "Before startup"})
    stage.play("look", change={"Name": "After startup"})
    work = asyncio.create_task(finish(desk, session, "Look here"))
    await desk.until(lambda: stage.asked("look"))
    assert not desk.notes("received")
    await work
    prompt, = desk.notes("first_look")
    assert "After startup" in prompt and "Before startup" not in prompt
    assert len(stage.asked("look")) == 2
    assert len(runner.computer.desk(session.id).record.steps()) == 1


@pytest.mark.parametrize("agent", EVERYONE)
async def test_only_the_real_turn_can_use_the_app_tools(desk: Desk, stage: Stage, agent: str) -> None:
    request = coming(desk, agent)
    pid = await started(desk, request)
    session = await make(desk, request)
    assert desk.runner.computer
    desk.runner.computer.take_over(session.id, TEST_APP)
    await finish(desk, session, "Set the name")
    assert stage.things()["Name"] == "Jane"
    assert (await desk.messages(session))[-1].content == "The name is Jane."
    assert desk.notes("launch") == [pid]
    assert not desk.notes("another_turn")


async def test_stop_before_initialization_finishes(desk: Desk, stage: Stage) -> None:
    runner = desk.runner
    request = coming(desk, "codex")
    # It is stopped long before. On Windows the hands alone can take three seconds to start.
    (desk.notes_file.parent / "start-seconds").write_text("3" if sys.platform != "win32" else "20")
    await runner.early.start(request)
    pid, = await desk.until(lambda: desk.notes("launch"))
    session = await make(desk, request)
    assert runner.computer
    runner.computer.take_over(session.id, TEST_APP)
    await runner.handle_user_message(session.id, "Look here")
    await desk.until(lambda: stage.asked("look"))
    assert not desk.notes("received")
    await runner.stop(session.id)
    assert not runner.early.pending(session.id)
    gone(desk, pid)
    assert not desk.notes("prompt")


@stays
async def test_never_clean_up_a_replaced_directory(desk: Desk) -> None:
    pid = await started(desk, coming(desk, workspace_path=no_project.WORK))
    folder = Path(desk.notes("folder")[0])
    folder.rename(folder.with_name("moved"))
    folder.mkdir()
    await desk.runner.early.cancel("window")
    gone(desk, pid)
    assert folder.is_dir()
