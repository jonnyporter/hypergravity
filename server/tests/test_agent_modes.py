"""Mode changes at provider boundaries, using only the local stand-ins."""

import asyncio
import json
from pathlib import Path

import pytest
from test_agents import Desk, desk, put_stand_in
from test_updates import reset_paths

from hypergravity_server.agents.claude_code import ClaudeCode
from hypergravity_server.agents.codex import Codex
from hypergravity_server.agents.programs import surroundings
from hypergravity_server.agents.turn import AgentTurn
from hypergravity_server.config import get_config_path


def permission(args: list[str]) -> str:
    return args[args.index("--permission-mode") + 1]


@pytest.mark.parametrize("bypass", [False, True])
async def test_claude_leaves_a_native_question_to_the_person(desk: Desk, bypass: bool) -> None:
    session = await desk.session("claude", agent_mode="auto", bypass=bypass, sandbox_policy="unrestricted")
    await desk.runner.handle_user_message(session.id, "check rm -rf .." if bypass else "check pwd")
    asked = (await desk.until(lambda: desk.event("approval_required")))["approval"]
    assert asked["summary"] == "Claude needs a decision."
    assert (await desk.runner.resolve_approval(asked["id"], "reject")).ok
    assert await desk.done(session) == "completed"
    assert desk.notes("answer")[-1]["behavior"] == "deny"
    args, = desk.notes("args")
    assert permission(args) == ("bypassPermissions" if bypass else "auto")
    assert ("--allow-dangerously-skip-permissions" in args) is bypass
    settings = json.loads(args[args.index("--settings") + 1])
    assert "sandbox" not in settings
    assert settings["permissions"]["deny"] and settings["permissions"]["allow"]


@pytest.mark.parametrize("older", [False, True])
async def test_claude_without_native_auto_gets_our_review(desk: Desk, older: bool) -> None:
    home = desk.notes_file.parent
    if older:
        (home / "gone").write_text("auto")
    else:
        (home / "claude-mode").write_text("default")
    session = await desk.session("claude", agent_mode="auto")
    assert await desk.says(session, "check npm ci") == "completed"
    assert desk.notes("answer")[-1]["behavior"] == "allow"
    assert not desk.event("approval_required")
    assert [permission(args) for args in desk.notes("args")] == (["auto", "default"] if older else ["auto"])
    await desk.runner.handle_user_message(session.id, "check git push --force origin topic")
    asked = (await desk.until(lambda: desk.event("approval_required")))["approval"]
    assert "push" in asked["summary"]
    await desk.runner.resolve_approval(asked["id"], "reject")
    assert await desk.done(session) == "completed"
    assert desk.notes("answer")[-1]["behavior"] == "deny"


async def test_claude_disabled_bypass_switches_back_and_says_so_once(desk: Desk) -> None:
    (desk.notes_file.parent / "gone").write_text("bypassPermissions")
    session = await desk.session("claude", agent_mode="auto", bypass=True)
    assert await desk.says(session, "hello") == "completed"
    assert await desk.says(session, "again") == "completed"
    assert [permission(args) for args in desk.notes("args")] == ["bypassPermissions", "auto", "auto"]
    assert sum(m.content.count("Using Auto") for m in await desk.messages(session)) == 1
    assert not (await desk.runner.db.get_session(session.id)).bypass


@pytest.mark.parametrize("mode,expected", [("ask", "default"), ("plan", "plan"), ("agent", "default"), ("auto", "auto")])
async def test_claude_resumes_without_bypass(desk: Desk, mode: str, expected: str) -> None:
    home = desk.notes_file.parent
    session = await desk.session("claude", agent_mode="auto", bypass=True)
    turn = AgentTurn(desk.runner, session, "one")
    driver = ClaudeCode(str(home / "claude"), surroundings(str(home)), turn, None)
    await driver.open()
    try:
        work = asyncio.create_task(driver.prompt("working", []))
        await desk.until(lambda: desk.notes("command_started"))
        before = driver._process
        await desk.runner.db.update_session(session.id, agent_mode=mode)
        assert not work.done() and driver._process is before
        (home / "finish").touch()
        assert (await work).outcome == "completed" and desk.notes("command_finished") == [True]
        assert (await driver.prompt("again", [])).outcome == "completed"
        assert driver._process is not before
        first, last = desk.notes("args")
        assert permission(first) == "bypassPermissions" and permission(last) == expected
        assert "--allow-dangerously-skip-permissions" not in last
        assert last[last.index("--resume") + 1] == "claude-1"
        if mode == "ask":
            assert "Bash" in last[last.index("--disallowedTools") + 1]
    finally:
        await driver.close()


async def test_claude_honours_both_opt_outs_before_launch(desk: Desk) -> None:
    folder = Path.home() / ".claude"
    folder.mkdir(exist_ok=True)
    settings = {"permissions": {"disableBypassPermissionsMode": "disable", "disableAutoMode": "disable"}}
    (folder / "settings.json").write_text(json.dumps(settings))
    session = await desk.session("claude", agent_mode="auto", bypass=True)
    assert await desk.says(session, "check npm ci") == "completed"
    assert [permission(args) for args in desk.notes("args")] == ["default"]
    assert desk.notes("answer")[-1]["behavior"] == "allow"
    assert not (await desk.runner.db.get_session(session.id)).bypass


@pytest.mark.parametrize("bypass", [False, True])
async def test_private_files_are_never_a_question(desk: Desk, bypass: bool) -> None:
    session = await desk.session("claude", agent_mode="auto", bypass=bypass)
    (desk.folder / "link").symlink_to(get_config_path())
    for name in ["link", str(get_config_path().with_name("mcp-token")), "~/.hypergravity/updates/slot"]:
        assert await desk.says(session, f"check cat {name}") == "completed"
        assert desk.notes("answer")[-1]["behavior"] == "deny"
        assert not desk.event("approval_required")


@pytest.mark.parametrize("result", ["approved", "denied", "denied late", "aborted"])
async def test_codex_review_is_quiet_unless_it_stopped_a_step(desk: Desk, result: str) -> None:
    session = await desk.session("codex", agent_mode="auto", sandbox_policy="unrestricted")
    assert await desk.says(session, f"review {result}") == "completed"
    assert not desk.event("approval_required")
    tools = [t for m in await desk.messages(session) for t in m.tool_calls]
    tool, = tools
    assert tool.name == "run_command" and json.loads(tool.arguments_json)["command"] == "npm ci"
    shown = json.dumps(desk.seen.events)
    assert "Internal warning" not in shown
    if result == "approved":
        assert tool.status == "completed"
        assert "Would remove" not in shown
    else:
        assert tool.status == "rejected"
        assert tool.output == "Codex’s automatic review stopped this step. Would remove a shared folder."
    limits = [p for p in desk.notes("params") if p and "approvalPolicy" in p]
    assert len(limits) == 2
    assert all(p["approvalPolicy"] == "on-request" and p["approvalsReviewer"] == "auto_review" for p in limits)
    assert limits[0]["sandbox"] == "workspace-write"
    assert limits[1]["sandboxPolicy"]["type"] == "workspaceWrite"


@pytest.mark.parametrize("mode", ["ask", "plan", "agent", "auto"])
async def test_codex_resumes_without_bypass(desk: Desk, mode: str) -> None:
    home = str(desk.notes_file.parent)
    session = await desk.session("codex", agent_mode="auto", bypass=True, sandbox_policy="unrestricted")
    driver = Codex(f"{home}/codex", surroundings(home), AgentTurn(desk.runner, session, "one"), None)
    await driver.open()
    try:
        work = asyncio.create_task(driver.prompt("working", []))
        await desk.until(lambda: desk.notes("command_started"))
        first = driver._peer
        await desk.runner.db.update_session(session.id, agent_mode=mode)
        assert not work.done() and driver._peer is first
        (Path(home) / "finish").touch()
        assert (await work).outcome == "completed" and desk.notes("command_finished") == [True]
        assert (await driver.prompt("again", [])).outcome == "completed"
        assert driver._peer is not first
        start, before, resume, after = [p for p in desk.notes("params") if p and "approvalPolicy" in p]
        assert start["sandbox"] == "danger-full-access"
        assert before["sandboxPolicy"] == {"type": "dangerFullAccess"}
        for p in (start, before):
            assert p["approvalsReviewer"] == "user"
            assert p["approvalPolicy"] == {"granular": {
                "mcp_elicitations": True, "request_permissions": False, "rules": False,
                "sandbox_approval": False, "skill_approval": False,
            }}
        assert resume["threadId"] == before["threadId"] == after["threadId"]
        read = mode in ("ask", "plan")
        assert resume["sandbox"] == ("read-only" if read else "workspace-write")
        assert after["sandboxPolicy"]["type"] == ("readOnly" if read else "workspaceWrite")
        for p in (resume, after):
            assert p["approvalsReviewer"] == ("auto_review" if mode == "auto" else "user")
            assert p["approvalPolicy"] == ("on-request" if mode == "auto" else "never" if read else "untrusted")
    finally:
        await driver.close()


async def test_codex_turn_permissions_expire_and_never_grant_private_files(desk: Desk) -> None:
    session = await desk.session("codex", agent_mode="auto", bypass=True)
    driver = Codex("codex", {}, AgentTurn(desk.runner, session, "one"), "t")
    name = "item/permissions/requestApproval"
    permissions = {"network": {"enabled": True}}
    assert await driver._answer(name, {"permissions": permissions}) == {"permissions": permissions, "scope": "turn"}
    denied = {"permissions": {}, "scope": "turn"}
    for path in (get_config_path(), Path.home() / ".hypergravity/updates/state"):
        files = {"fileSystem": {"write": [str(path)]}}
        assert await driver._answer(name, {"permissions": files}) == denied
    await desk.runner.db.update_session(session.id, bypass=False, sandbox_policy="read_only")
    assert await driver._answer(name, {"permissions": permissions}) == denied
    assert not desk.event("approval_required")


@pytest.mark.parametrize("offered,expected", [
    ("full auto yolo full-access always-proceed", "yolo"),
    ("full auto full-access always-proceed", "full-access"),
    ("full auto always-proceed", "always-proceed"),
    ("full auto", "full"),
    ("auto", "auto"),
    ("accept-edits", "accept-edits"),
    ("", "default"),
])
async def test_acp_selects_an_offered_mode_and_answers_yes_in_bypass(
    desk: Desk, offered: str, expected: str
) -> None:
    home = desk.notes_file.parent
    (home / "acp-modes").write_text(f"default plan {offered}")
    (home / "command").write_text("git push --force origin topic")
    (home / "trigger").write_text("escalated")
    session = await desk.session("antigravity", agent_mode="auto", bypass=True)
    assert await desk.says(session, "leave") == "completed"
    assert desk.notes("mode") == [expected]
    assert desk.notes("command_allowed") == [True]
    assert not desk.event("approval_required")


@pytest.mark.parametrize("mode,expected", [("ask", "plan"), ("plan", "plan"), ("agent", "default"), ("auto", "auto")])
async def test_acp_leaves_yolo_mid_prompt(desk: Desk, monkeypatch: pytest.MonkeyPatch, mode: str, expected: str) -> None:
    monkeypatch.setattr("hypergravity_server.agents.acp.FOLLOW_EVERY", 0.02)
    (desk.notes_file.parent / "acp-modes").write_text("default plan yolo auto")
    session = await desk.session("antigravity", agent_mode="auto", bypass=True)
    await desk.runner.handle_user_message(session.id, "long")
    await desk.until(desk.words("Working on it"))
    await desk.runner.db.update_session(session.id, agent_mode=mode)
    await desk.until(lambda: desk.notes("mode") == ["yolo", expected])
    await desk.runner.stop(session.id)
    assert await desk.done(session) == "stopped"


async def test_acp_cancels_work_if_yolo_cannot_be_revoked(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("hypergravity_server.agents.acp.FOLLOW_EVERY", 0.02)
    home = desk.notes_file.parent
    (home / "acp-modes").write_text("default plan yolo auto")
    (home / "reject-mode").write_text("default")
    session = await desk.session("antigravity", agent_mode="auto", bypass=True)
    await desk.runner.handle_user_message(session.id, "long")
    await desk.until(desk.words("Working on it"))
    await desk.runner.db.update_session(session.id, agent_mode="agent")
    assert await desk.done(session) != "completed"
    assert desk.notes("mode") == ["yolo", "default"]
    assert "session/cancel" in desk.notes("method")


@pytest.mark.parametrize("gone", ["", "auto", "refused"])
async def test_antigravity_handoff_or_our_review(desk: Desk, gone: str) -> None:
    home = desk.notes_file.parent
    (home / "trigger").write_text("escalated")
    (home / "command").write_text("npm ci")
    (home / ("reject-mode" if gone == "refused" else "gone")).write_text("auto" if gone else "")
    session = await desk.session("antigravity", agent_mode="auto")
    await desk.runner.handle_user_message(session.id, "leave")
    if not gone:
        asked = (await desk.until(lambda: desk.event("approval_required")))["approval"]
        assert asked["summary"] == "Review needs a decision."
        await desk.runner.resolve_approval(asked["id"], "reject")
    assert await desk.done(session) == "completed"
    assert desk.notes("mode")[-1] == ("accept-edits" if gone else "auto")
    assert desk.notes("command_allowed") == [bool(gone)]
    assert bool(desk.event("approval_required")) == (not gone)


@pytest.mark.parametrize("mode", ["auto", "agent"])
async def test_antigravity_calls_a_connected_tool(desk: Desk, mode: str) -> None:
    """It wraps each into a call of its own that looks like a command. In Auto nobody is asked for a harmless one."""
    session = await desk.session("antigravity", agent_mode=mode)
    await desk.runner.handle_user_message(session.id, "issues")
    if mode == "agent":
        asked = (await desk.until(lambda: desk.event("approval_required")))["approval"]
        assert asked["command"] is None and "list_issues on linear" in asked["summary"]
        await desk.runner.resolve_approval(asked["id"], "approve")
    assert await desk.done(session) == "completed"
    assert desk.notes("connected") == [True]
    assert bool(desk.event("approval_required")) == (mode == "agent")
    (step,) = [tool for m in await desk.messages(session) for tool in m.tool_calls or [] if tool.name == "other_tool"]
    assert json.loads(step.arguments_json) == {"team": "Core", "tool": "list_issues on linear"}
    assert step.status == "completed"


@pytest.mark.parametrize("version,bypass,expected", [
    ("0.0.13", False, "auto"), ("0.0.13", True, "ask"), ("0.0.14", True, "full-access"),
])
async def test_fx_version(desk: Desk, version: str, bypass: bool, expected: str) -> None:
    home = desk.notes_file.parent
    put_stand_in(home / "fx")
    (home / "version-fx").write_text(version)
    session = await desk.session("fx", agent_mode="auto", bypass=bypass)
    assert await desk.says(session, "hello") == "completed"
    assert desk.notes("mode")[-1] == expected


@pytest.mark.parametrize("bypass,unavailable", [(True, False), (False, False), (False, True)])
async def test_muse_permissions_for_one_step(desk: Desk, bypass: bool, unavailable: bool) -> None:
    home = desk.notes_file.parent
    put_stand_in(home / "muse")
    (home / "command").write_text("npm ci")
    if unavailable:
        (home / "gone").write_text("profile")
    session = await desk.session("muse", agent_mode="auto", bypass=bypass)
    await desk.runner.handle_user_message(session.id, "hello")
    if not bypass and not unavailable:
        asked = (await desk.until(lambda: desk.event("approval_required")))["approval"]
        assert asked["summary"] == "Muse needs a decision."
        await desk.runner.resolve_approval(asked["id"], "reject")
    assert await desk.done(session) == "completed"
    starts = desk.notes("muse_start")
    assert starts[0]["approvalMode"] == ("allowAll" if bypass else "promptUnmatched")
    assert starts[0].get("permissionProfile") == (None if bypass else ":auto-review")
    if unavailable:
        assert starts[-1]["permissionProfile"] == ":ask-me"
    assert desk.notes("muse_decision") == ["once" if bypass or unavailable else "no"]
    assert desk.notes("muse_args")[0] == ["serve", "--no-session-log"]
    (home / "command").write_text("")
    await desk.runner.db.update_session(session.id, agent_mode="ask")
    assert await desk.says(session, "hello") == "completed"
    assert desk.notes("muse_start")[-1]["permissionProfile"] == ":ask-me"
    assert "--disable-shell" in desk.notes("muse_args")[-1]
