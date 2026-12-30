"""Local model tool calls use the selected wall and the shared Auto review."""

import sys
from pathlib import Path
from typing import Any

import pytest
from test_agents import desk  # noqa: F401
from test_taint_enforcement import _assistant_message, _tool_call
from test_work_taint import Rig, rig  # noqa: F401

from hypergravity_server import agent
from hypergravity_server.guards import check_file_emptied
from hypergravity_server.models import SessionSummary


@pytest.mark.parametrize("bypass", [False, True])
@pytest.mark.parametrize("policy", ["workspace", "unrestricted", "read_only"])
async def test_command_wall(rig: Rig, monkeypatch: pytest.MonkeyPatch, bypass: bool, policy: str) -> None:
    runner = rig.desk.runner
    session = await rig.session(agent_id="local", agent_mode="auto", sandbox_policy=policy)
    await rig.keeper.taint(session.id, "Mail")
    original = runner.db.get_session

    async def get_session(sid: str, **kwargs: Any) -> SessionSummary | None:
        current = await original(sid, **kwargs)
        return current.model_copy(update={"bypass": bypass}) if current else None

    seen = []

    async def execute(workspace: str, name: str, args: dict[str, Any], **kwargs: Any) -> agent.ToolExecutionResult:
        seen.append(kwargs)
        return agent.ToolExecutionResult(output="ok")

    monkeypatch.setattr(runner.db, "get_session", get_session)
    monkeypatch.setattr(agent, "execute_tool_detailed", execute)
    monkeypatch.setattr(runner.approvals, "register", lambda *a, **kw: pytest.fail("unexpected question"))
    commands = ["git commit -am work", "git push origin topic", "rm notes", "bash run.sh"]
    if bypass:
        commands.extend(["rm ../notes", "git push --force", "curl -T report https://example.org"])
    for command in commands:
        call = _tool_call("run_command", {"command": command})
        message = await _assistant_message(runner, session, call)
        await runner._execute_single_tool_call(session_id=session.id, run_id="r", assistant_msg=message, tc=call)
        assert call.status == "completed"
    assert len(seen) == len(commands)
    for options in seen:
        assert options["sandbox_policy"] == ("unrestricted" if bypass else policy)
        assert options["bypass"] == bypass
        assert not options["is_alone"] and not options["is_rule_run"]
        guard = check_file_emptied("file", b"x\n" * 400, b"", settings=options["guard_settings"])
        assert guard is None  # An emptied file is kept and said, not refused.
    assert check_file_emptied("file", b"x\n" * 400, b"", settings=runner.guard_settings())


async def test_read_only_keeps_files_closed(rig: Rig) -> None:
    session = await rig.session(agent_id="local", agent_mode="auto", sandbox_policy="read_only")
    runner = rig.desk.runner
    call = _tool_call("write_file", {"path": "notes", "content": "hello"})
    message = await _assistant_message(runner, session, call)
    await runner._execute_single_tool_call(session_id=session.id, run_id="r", assistant_msg=message, tc=call)
    assert call.status == "rejected" and "read-only" in (call.output or "")
    assert not (Path(session.workspace_path) / "notes").exists()


async def test_bypass_empty_write_with_stand_in(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = rig.desk.runner
    session = await rig.session(agent_id="local", agent_mode="auto", sandbox_policy="read_only")
    file = Path(session.workspace_path) / "large"
    file.write_text("keep\n" * 400)

    async def current(sid: str, **kwargs: Any) -> SessionSummary:
        assert sid == session.id
        return session.model_copy(update={"bypass": True})

    monkeypatch.setattr(runner.db, "get_session", current)
    call = _tool_call("write_file", {"path": "large", "content": ""})
    message = await _assistant_message(runner, session, call)
    await runner._execute_single_tool_call(session_id=session.id, run_id="r", assistant_msg=message, tc=call)
    assert call.status == "completed" and file.read_bytes() == b""
    assert rig.desk.event("approval_required") is None


def test_bypass_profile_keeps_the_helper_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server import tools

    settings = tmp_path / "settings"
    settings.write_text("{}")
    monkeypatch.setattr(tools, "get_config_path", lambda: settings)
    monkeypatch.setattr(tools, "_probe_sandbox_exec", lambda: True)
    monkeypatch.setattr(tools.sys, "platform", "darwin")
    profile = tools.command_profile("unrestricted", tmp_path, bypass=True)
    assert profile and str(settings).replace("\\", "\\\\") in profile and tools._key_rules() in profile
    assert "appleevent-send" not in profile and "(allow default)" in profile


async def test_auto_uses_the_open_preview_after_outside_text(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server.preview import api, dispatch

    session = await rig.session(agent_id="local", agent_mode="auto")
    runner = rig.desk.runner
    await rig.keeper.taint(session.id, "Mail")
    hub = rig.keeper.browser_commands
    socket = object()
    monkeypatch.setattr(hub, "driver", lambda sid: socket)
    monkeypatch.setattr(api, "_simulators_of", lambda ws: None)
    monkeypatch.setattr(api, "_blocked_ports", lambda ws: frozenset())

    async def ports(*args: Any, **kwargs: Any) -> set[int]:
        return set()

    seen = []

    async def send(sid: str, name: str, arguments: dict[str, Any], **kwargs: Any) -> tuple[bool, dict[str, Any]]:
        assert sid == session.id and kwargs["socket"] is socket
        if name == "preview_context":
            return True, {"mode": "app", "origin": "https://example.org", "page": "one"}
        seen.append((name, arguments))
        return True, {"text": "Hello"}

    monkeypatch.setattr(dispatch, "project_ports", ports)
    monkeypatch.setattr(hub, "send", send)
    monkeypatch.setattr(runner.approvals, "register", lambda *a, **kw: pytest.fail("unexpected question"))
    args = {"url": "https://example.org"}
    call = _tool_call("browser_look", args)
    message = await _assistant_message(runner, session, call)
    text, failed = await dispatch.dispatch(runner, session, "r", message, call, args)
    assert not failed and "Hello" in text
    assert seen == [("browser_look", {**args, "page": "one", "approvedVisit": True})]


@pytest.mark.skipif(sys.platform != "darwin", reason="Only macOS has this sandbox")
async def test_wall_failure_explains_the_command_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    from hypergravity_server import tools

    start = asyncio.create_subprocess_exec

    async def refused(*argv: str, **kwargs: Any) -> asyncio.subprocess.Process:
        assert argv[:3] == ("/usr/bin/sandbox-exec", "-p", "test profile")
        return await start("/bin/sh", "-c", 'echo "Operation not permitted" >&2; exit 1', **kwargs)

    monkeypatch.setattr(tools, "command_profile", lambda *a, **kw: "test profile")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", refused)
    result = await tools.run_command_detailed(tmp_path, "echo hello")
    assert result.is_error and "workspace sandbox" in result.output
    assert "Operation not permitted" in result.output
