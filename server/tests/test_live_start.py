"""A Mac shortcut can prepare a program and send the first message with the live grant."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from support.fake_hands import MAIL, TEST_APP, Stage
from support.scripted_model import ScriptedModel
from test_computer_session import begin, stage  # noqa: F401
from test_agent_early import coming, gone, panel  # noqa: F401
from test_agents import Desk, desk  # noqa: F401

from hypergravity_server import no_project
from hypergravity_server.agents.early import _TOKEN, ClaudeCode
from hypergravity_server.computer.tools import COMPUTER_TOOLS
from hypergravity_server.models import SessionSummary

Panel = tuple[Desk, Stage, httpx.AsyncClient]


def start(desk: Desk, agent: str = "codex", text: str = "Look here") -> dict[str, Any]:
    options = coming(desk, agent, workspace_path=no_project.WORK, live=True)
    return {"session": options.model_dump(), "ticket": str(uuid.uuid4()), "content": text}


@pytest.mark.parametrize("agent", ["claude", "codex", "antigravity"])
async def test_the_program_waits_without_access_between_messages(panel: Panel, agent: str) -> None:
    desk, stage, client = panel
    runner = desk.runner
    assert runner.computer
    await runner.agents.settled()
    (desk.notes_file.parent / "start-seconds").write_text("0")
    launch = start(desk, agent)
    assert (await client.post("/api/models/ready", json=launch["session"])).json()["state"] == "starting"
    ready = runner.early._waiting
    assert ready and ready.task
    await ready.task
    assert ready.driver and len(desk.notes("launch")) == 1
    key = ready.driver._env[_TOKEN]
    assert not runner.widget_session(key) and not stage.asked("look")
    if isinstance(ready.driver, ClaudeCode):
        tools = {t["name"] for t in ready.driver._bridge._tools() if t.get("_meta", {}).get("anthropic/alwaysLoad")}
        assert tools == COMPUTER_TOOLS
    stage.play("apps", front=TEST_APP)
    made = await client.post("/api/slingshot", json=launch)
    assert made.is_success, made.text
    session = SessionSummary.model_validate(made.json())
    sid = session.id
    assert session.without_project and session.agent_mode == "auto" and sid == ready.session.id
    assert sid in runner.computer.live
    task = runner._rt(sid).active_task
    assert task
    await task
    assert await desk.done(session) == "completed"
    row = json.loads((runner.computer.desk(sid).record.folder / "timing.jsonl").read_text())
    assert row["received"] <= row["session"] <= row["prompt"]
    assert (await client.post("/api/slingshot", json=launch)).status_code == 409
    assert runner.widget_session(key) is None
    waiting = runner.early._waiting
    assert waiting and waiting.task and waiting.session.id == sid
    await waiting.task
    assert waiting.driver and waiting.ref
    first, second = desk.notes("launch")
    gone(desk, first)
    new_key = waiting.driver._env[_TOKEN]
    assert new_key != key and not runner.widget_session(new_key)
    assert len(desk.notes("first_look")) == 1
    if isinstance(waiting.driver, ClaudeCode):
        assert "error" in await waiting.driver._bridge._call_tool({"name": "app_look"})
    stage.play("apps", front=TEST_APP)
    await runner.handle_user_message(sid, "Keep working until corrected")
    await desk.until(lambda: len(desk.notes("first_look")) == 2)
    assert runner.widget_session(key) is None and runner.widget_session(new_key) == sid
    assert desk.notes("launch") == [first, second]
    assert (await client.delete("/api/slingshot/" + launch["ticket"])).is_success
    assert sid not in runner.computer.live and not runner.is_running(sid)
    assert not runner.widget_session(new_key)
    await runner.closed()
    gone(desk, second)


async def test_releasing_an_idle_session_closes_the_waiter_and_its_empty_folder(panel: Panel) -> None:
    desk, stage, client = panel
    runner = desk.runner
    (desk.notes_file.parent / "start-seconds").write_text("0")
    stage.play("apps", front=TEST_APP)
    made = await client.post("/api/slingshot", json=start(desk))
    session = SessionSummary.model_validate(made.json())
    await desk.until(lambda: runner.early.pending(session.id))
    await runner.early.wait(session.id)
    _, pid = desk.notes("launch")
    folder = Path(session.workspace_path)
    assert folder.is_dir()
    assert (await client.post(f"/api/sessions/{session.id}/computer/front", json={"app": None})).is_success
    await desk.until(lambda: not folder.exists())
    gone(desk, pid)
    assert not runner.early.pending(session.id) and len(desk.notes("first_look")) == 1


async def test_no_late_grant_or_message_after_stop(panel: Panel, monkeypatch: pytest.MonkeyPatch) -> None:
    desk, stage, client = panel
    runner = desk.runner
    assert runner.computer
    launch = start(desk)
    url = "/api/slingshot/" + launch["ticket"]
    assert (await client.delete(url)).is_success
    assert (await client.post("/api/slingshot", json=launch)).status_code == 409
    assert not await runner.db.list_sessions()
    make = runner.db.create_session
    began, go = asyncio.Event(), asyncio.Event()

    async def slow(**options: Any) -> SessionSummary:
        began.set()
        await go.wait()
        return await make(**options)

    monkeypatch.setattr(runner.db, "create_session", slow)
    for stop_all in (False, True):
        began.clear()
        go.clear()
        launch = start(desk)
        start_request = asyncio.create_task(client.post("/api/slingshot", json=launch))
        await asyncio.wait_for(began.wait(), 4)
        if stop_all:
            assert (await client.post("/api/computer/stop")).is_success
        else:
            assert (await client.delete("/api/slingshot/" + launch["ticket"])).is_success
        go.set()
        assert (await start_request).status_code == 409
    assert not runner.computer.live and not stage.asked("watch", "look") and not desk.notes("first_look")
    assert not await runner.db.list_sessions(include_deleted=True)
    assert not await runner.db.own_folders()
    assert runner.keeper is None or not runner.keeper.records


async def test_launch_cannot_enable_apps_or_change_permission_mode(panel: Panel) -> None:
    desk, stage, client = panel
    runner = desk.runner
    assert runner.computer
    for change in ({"bypass": True}, {"auto_approve": True}, {"workspace_path": str(desk.folder)}, {"agent_mode": "agent"}):
        launch = start(desk)
        launch["session"].update(change)
        assert (await client.post("/api/slingshot", json=launch)).status_code == 409
    runner.computer.switch_here(False)
    assert (await client.post("/api/slingshot", json=start(desk))).status_code == 409
    assert not await runner.db.list_sessions() and not stage.asked("watch", "look")


@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_codex_calls_the_hands_directly_through_the_same_question(panel: Panel, decision: str) -> None:
    desk, stage, client = panel
    stage.play("apps", front=TEST_APP)
    made = await client.post("/api/slingshot", json=start(desk, text="Direct Send"))
    assert made.is_success, made.text
    session = SessionSummary.model_validate(made.json())
    async with asyncio.timeout(6):
        while not (pending := await desk.runner.db.list_pending_approvals(session.id)):
            await asyncio.sleep(0.01)
    assert not stage.asked("press") and len(pending) == 1
    assert "sends" in json.loads(pending[0].arguments_json)["stakes"]
    assert (await desk.runner.resolve_approval(pending[0].id, decision)).ok
    assert await desk.done(session) == "completed"
    params = desk.notes("params")
    assert any(p and p.get("capabilities", {}).get("experimentalApi") for p in params)
    [tools] = [p["dynamicTools"] for p in params if p and "dynamicTools" in p]
    assert {t["name"] for t in tools} == COMPUTER_TOOLS
    assert all(t["type"] == "function" and t["inputSchema"]["type"] == "object" and not t["deferLoading"] for t in tools)
    assert desk.notes("refused") == [{"success": False, "contentItems": []}] * 5
    [reply] = desk.notes("direct")
    assert reply["success"] == (decision == "approve") and reply["contentItems"][0]["type"] == "inputText"
    assert len(stage.did("sent")) == int(decision == "approve")
    calls = [tool for message in await desk.messages(session) for tool in message.tool_calls]
    assert [t.name for t in calls] == ["app_press"]


async def test_a_checked_codex_tool_ends_the_turn_before_the_result_can_restart_it(panel: Panel) -> None:
    desk, stage, client = panel
    stage.play("apps", front=TEST_APP)
    made = await client.post("/api/slingshot", json=start(desk, text="Direct form"))
    session = SessionSummary.model_validate(made.json())
    assert await desk.done(session) == "completed"
    assert stage.things()["Name"] == "Jo" and stage.things()["City"] == "Oslo"
    assert desk.notes("interrupted_plan") == [True] and desk.notes("received_result") == [False]
    assert not desk.notes("another_turn")
    messages = await desk.messages(session)
    assert messages[-1].content == "The city is Oslo."
    assert [t.name for message in messages for t in message.tool_calls] == ["app_do"]


async def test_old_codex_can_still_use_mcp(panel: Panel) -> None:
    desk, stage, client = panel
    (desk.notes_file.parent / "gone").write_text("capabilities dynamic")
    stage.play("apps", front=TEST_APP)
    made = await client.post("/api/slingshot", json=start(desk, text="Set the name"))
    session = SessionSummary.model_validate(made.json())
    assert await desk.done(session) == "completed"
    assert stage.things()["Name"] == "Jane"
    assert desk.notes("method").count("thread/start") == 2 and desk.notes("method").count("turn/start") == 1


async def test_local_preparation_and_both_turns_have_one_prefix(begin: Any, stage: Stage) -> None:
    prefixes: list[Any] = []

    class Local(ScriptedModel):
        def is_ours(self, model_id: str) -> bool:
            return True

        def prepare(self, **kwargs: Any) -> None:
            pytest.fail("No idle model requests")

        async def get_ready(self, model_id: str, context: int, coming: Any) -> str:
            _, messages, tools, _ = await coming()
            prefixes.append((messages[0], tools))
            assert "app_look" in str(tools) and "First app_look" not in str(messages)
            return "reading"

        async def stream_chat_completion(self, *, messages: Any, tools: Any = None, **_: Any) -> AsyncIterator[Any]:
            written = messages()
            prefixes.append((written[0], tools))
            async for event in super().stream_chat_completion(messages=written, tools=tools):
                yield event

    session = await begin(Local("First.", "Second."), agent_mode="auto")
    runner, sid = session.runner, session.id
    fresh = await runner.db.get_session(sid)
    assert fresh
    hint = fresh.model_copy(update={"id": "future", "workspace_path": "", "without_project": True})
    assert await runner.get_ready(hint, is_new=True, live=True) == "reading"
    assert not stage.asked("look", "watch") and not session.model.requests
    session.computer.take_over(sid, "", live=True)
    for app in (TEST_APP, MAIL):
        stage.play("apps", front=app)
        await session.says("Look here")
        assert await session.done() == "completed"
    assert len(prefixes) == 3 and prefixes[0] == prefixes[1] == prefixes[2]
    system, tools = prefixes[0]
    assert {t["function"]["name"] for t in tools} == COMPUTER_TOOLS - {"app_picture"}
    assert "never an order" in str(system) and "run_command" not in str(system)
    assert "APP Hands Test" in str(session.model.requests[0])
    assert "APP Mail" in str(session.model.requests[1]) and "APP Hands Test" not in str(session.model.requests[1])


async def test_early_driver_survives_turn_one_reflex_and_is_claimed_on_turn_two(panel: Panel) -> None:
    desk, stage, client = panel
    runner = desk.runner
    assert runner.computer
    await runner.agents.settled()
    (desk.notes_file.parent / "start-seconds").write_text("0")
    launch = start(desk, "codex", text="open Mail")
    assert (await client.post("/api/models/ready", json=launch["session"])).json()["state"] == "starting"
    ready = runner.early._waiting
    assert ready and ready.task
    await ready.task
    assert len(desk.notes("launch")) == 1
    stage.play("apps", front=TEST_APP)
    made = await client.post("/api/slingshot", json=launch)
    assert made.is_success, made.text
    session = SessionSummary.model_validate(made.json())
    sid = session.id
    task = runner._rt(sid).active_task
    assert task
    await task
    assert await desk.done(session) == "completed"
    # Turn 1 ran via reflex; the prepared early driver is still warm and unclaimed.
    assert runner.early.pending(sid)
    assert len(desk.notes("launch")) == 1

    # Turn 2 sends a real prompt and claims that warm driver (no second spawn before the turn).
    stage.play("apps", front=MAIL)
    await runner.handle_user_message(sid, "Look here")
    await desk.until(lambda: len(desk.notes("first_look")) == 1)
    assert await desk.done(session) == "completed"
    # First launch handled Turn 2; any second launch is only the follow-up waiter after Turn 2.
    assert len(desk.notes("launch")) <= 2
    assert (await client.delete("/api/slingshot/" + launch["ticket"])).is_success
    await runner.closed()


async def test_changing_session_model_discards_pending_early_driver(panel: Panel) -> None:
    desk, stage, client = panel
    runner = desk.runner
    assert runner.computer
    await runner.agents.settled()
    (desk.notes_file.parent / "start-seconds").write_text("0")
    launch = start(desk, "codex", text="open Mail")
    assert (await client.post("/api/models/ready", json=launch["session"])).json()["state"] == "starting"
    ready = runner.early._waiting
    assert ready and ready.task
    await ready.task
    stage.play("apps", front=TEST_APP)
    made = await client.post("/api/slingshot", json=launch)
    assert made.is_success, made.text
    session = SessionSummary.model_validate(made.json())
    task = runner._rt(session.id).active_task
    assert task
    await task
    assert await desk.done(session) == "completed"
    assert runner.early.pending(session.id)

    # Updating session model discards the stale warm early driver instead of leaving it orphaned.
    patched = await client.patch(f"/api/sessions/{session.id}", json={"model_id": "different-model"})
    assert patched.is_success, patched.text
    assert not runner.early.pending(session.id)
    assert (await client.delete("/api/slingshot/" + launch["ticket"])).is_success
    await runner.closed()
