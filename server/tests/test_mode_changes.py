"""Permission changes that cross a database write, worker change or helper restart."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from office import own_surroundings
from test_agent_modes import permission
from test_agents import Desk, desk, put_stand_in
from test_modes import BYPASS
from test_sure import see, yes
from test_taint_enforcement import _assistant_message, _tool_call
from test_work_taint import Rig, rig

from hypergravity_server import agent
from hypergravity_server.agents import catalog
from hypergravity_server.agents.turn import AgentTurn
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.main import create_app
from hypergravity_server.models import ApprovalRequest, TurnWorker


@pytest.mark.parametrize("provider", ["local", "claude"])
@pytest.mark.parametrize("bypass", [False, True])
async def test_switch_while_saving_the_question(
    desk: Desk, provider: str, bypass: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = await desk.session(provider, agent_mode="agent")
    runner = desk.runner
    insert = runner.db.create_approval
    command = "git push --force origin topic" if bypass else "npm test"

    async def switch(approval: ApprovalRequest) -> None:
        fresh = await runner.db.update_session(session.id, agent_mode="auto", bypass=bypass)
        await runner.mode_changed(fresh)
        await insert(approval)

    async def record(*args: Any, **kwargs: Any) -> Any:
        assert kwargs["bypass"] == bypass
        return agent.ToolExecutionResult(output="ok")

    monkeypatch.setattr(runner.db, "create_approval", switch)
    monkeypatch.setattr(agent, "execute_tool_detailed", record)
    async with asyncio.timeout(8):
        if provider == "local":
            call = _tool_call("run_command", {"command": command})
            message = await _assistant_message(runner, session, call)
            await runner._execute_single_tool_call(session_id=session.id, run_id="r", assistant_msg=message, tc=call)
            assert call.status == "completed"
        else:
            turn = AgentTurn(runner, session, "r")
            await turn.step("step", "run_command", {"command": command})
            assert await turn.may("step", command=command)
    assert not desk.event("approval_required")
    assert not await runner.db.list_pending_approvals(session.id)


async def test_pending_command_keeps_its_real_folder_on_auto(desk: Desk) -> None:
    session = await desk.session("claude")
    turn = AgentTurn(desk.runner, session, "run")
    command = "rm notes"
    await turn.step("delete", "run_command", {"command": command})
    task = asyncio.create_task(turn.may("delete", command=command, folder=str(desk.folder.parent)))
    asked = (await desk.until(lambda: desk.event("approval_required")))["approval"]
    fresh = await desk.runner.db.update_session(session.id, agent_mode="auto")
    await desk.runner.mode_changed(fresh)
    assert not task.done()
    assert (await desk.runner.resolve_approval(asked["id"], "reject")).ok
    assert not await task


async def test_a_different_worker_has_no_bypass(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    session = await desk.session("claude", agent_mode="auto", bypass=True)
    worker = TurnWorker(agent_id="local", model_id="default", name="Local", model_name="One")
    runner = desk.runner
    runner._rt(session.id).worker = worker
    assert not (await AgentTurn(runner, session.for_turn(worker), "r").session_now()).bypass

    rt = runner._rt(session.id)
    calls = []
    rt.guard = SimpleNamespace(settings=runner.guard_settings())
    rt.guard_run_id = "r"
    try:
        monkeypatch.setattr(agent, "check_post_step_baseline", lambda *a, **kw: calls.append(a))
        await runner.check_post_step_files(session.id, "r")
        assert len(calls) == 1
    finally:
        rt.guard = None

    async def no_execution(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("Bypass went to another worker")

    monkeypatch.setattr(agent, "execute_tool_detailed", no_execution)
    call = _tool_call("run_command", {"command": "git push --force origin topic"})
    message = await _assistant_message(runner, session, call)
    task = asyncio.create_task(runner._execute_single_tool_call(
        session_id=session.id, run_id="r", assistant_msg=message, tc=call,
    ))
    asked = (await desk.until(lambda: desk.event("approval_required")))["approval"]
    assert (await runner.resolve_approval(asked["id"], "reject")).ok
    await task
    assert call.status == "rejected"


async def test_return_to_plan_while_the_review_is_running(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    session = await desk.session("claude", agent_mode="auto")
    turn = AgentTurn(desk.runner, session, "run")

    async def review(*args: Any) -> None:
        await desk.runner.db.update_session(session.id, agent_mode="plan")

    monkeypatch.setattr(desk.runner, "auto_question", review)
    await turn.step("run", "run_command", {"command": "npm test"})
    assert not await turn.may("run", command="npm test")
    assert not desk.event("approval_required")


@pytest.mark.parametrize("agent_id", ["claude", "codex", "antigravity"])
def test_restart_then_return_to_each_stop(
    tmp_path: Path, agent_id: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    programs = tmp_path / "programs"
    put_stand_in(programs / ("agy" if agent_id == "antigravity" else agent_id))
    (programs / "acp-modes").write_text("plan default auto yolo")
    root = tmp_path / "project"
    root.mkdir()

    async def path() -> str:
        return str(programs)

    monkeypatch.setattr(catalog, "search_path", path)
    # Whoever runs the tests may have turned Bypass off in Claude Code.
    monkeypatch.setenv("HOME", str(tmp_path))
    key = "key-of-some-length"

    def helper() -> TestClient:
        app = create_app(
            config=ServerConfig(token=key, default_workspace=str(root)),
            db=Database(tmp_path / "home" / "test.db"),
            lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
            enable_mdns=False, enable_wormhole=False,
        )
        return TestClient(app, client=("127.0.0.1", 50000), headers={"Authorization": f"Bearer {key}"})

    def run(client: TestClient, sid: str) -> Desk:
        assert client.portal
        desk = Desk(client.app.state.agent, root, programs / "notes.jsonl")
        current = client.portal.call(desk.runner.db.get_session, sid)
        assert client.portal.call(desk.says, current, "hello") == "completed"
        return desk

    sessions = {}
    with helper() as first:
        for mode in ("ask", "plan", "agent", "auto"):
            create = "/api/sessions"
            body = {**BYPASS, "agent_id": agent_id, "workspace_path": str(root)}
            response = first.post(create, json=body, headers=yes(see(first, "POST", create, body)))
            sid = sessions[mode] = response.json()["id"]
            run(first, sid)
    with helper() as second:
        assert not second.post("/api/sessions", json={"agent_id": agent_id}).json()["bypass"]
        for mode, sid in sessions.items():
            url = f"/api/sessions/{sid}"
            assert second.get(url).json()["session"]["bypass"]
            assert not second.patch(url, json={"agent_mode": mode}).json()["bypass"]
            desk = run(second, sid)
            if agent_id == "claude":
                args = desk.notes("args")[-1]
                assert "--resume" in args and "--allow-dangerously-skip-permissions" not in args
                assert permission(args) == (mode if mode in ("plan", "auto") else "default")
            elif agent_id == "codex":
                assert "thread/resume" in desk.notes("method")
                turn = [p for p in desk.notes("params") if p and "sandboxPolicy" in p][-1]
                assert turn["sandboxPolicy"]["type"] == ("readOnly" if mode in ("ask", "plan") else "workspaceWrite")
                assert turn["approvalsReviewer"] == ("auto_review" if mode == "auto" else "user")
            else:
                assert "session/resume" in desk.notes("method")
                assert desk.notes("mode")[-1] == {"agent": "default", "ask": "plan"}.get(mode, mode)


@pytest.mark.parametrize("switch_to_plan", [False, True])
async def test_outside_text_does_not_cancel_a_native_review_question(rig: Rig, switch_to_plan: bool) -> None:
    session = await rig.session(agent_id="codex", agent_mode="auto")
    runner = rig.desk.runner
    turn = AgentTurn(runner, session, "run")
    await turn.step("one", "run_command", {"command": "npm test"})
    task = asyncio.create_task(turn.may("one", command="npm test", why="Run the tests?", review="person"))
    asked = (await rig.desk.until(lambda: rig.desk.event("approval_required")))["approval"]
    assert asked["summary"] == "Run the tests?"
    await rig.keeper.taint(session.id, "example.org")
    assert not rig.desk.event("approval_cancelled")
    if switch_to_plan:
        await runner.db.update_session(session.id, agent_mode="plan")
        await runner.notify_session_updated(session.id, mode_changed_to_readonly=True)
        assert rig.desk.event("approval_cancelled")["approval_id"] == asked["id"]
        assert not await task
    else:
        assert (await runner.resolve_approval(asked["id"], "approve")).ok
        assert await task
    assert not runner._rt(session.id).native_questions


async def test_return_to_auto_preserves_a_provider_question(desk: Desk) -> None:
    session = await desk.session("claude", agent_mode="auto")
    turn = AgentTurn(desk.runner, session, "run")
    await turn.step("one", "run_command", {"command": "npm test"})
    task = asyncio.create_task(turn.may("one", command="npm test", review="person"))
    asked = (await desk.until(lambda: desk.event("approval_required")))["approval"]
    for mode in ("agent", "auto"):
        updated = await desk.runner.db.update_session(session.id, agent_mode=mode)
        await desk.runner.mode_changed(updated)
    assert (await desk.runner.resolve_approval(asked["id"], "reject")).ok
    assert not await task
