"""Mode changes at provider boundaries, using only the local stand-ins."""

import json
from pathlib import Path

import pytest
from test_agents import Desk, desk
from test_updates import reset_paths

from hypergravity_server.agents.claude_code import ClaudeCode
from hypergravity_server.agents.programs import surroundings
from hypergravity_server.agents.turn import AgentTurn
from hypergravity_server.config import get_config_path


def permission(args: list[str]) -> str:
    return args[args.index("--permission-mode") + 1]


@pytest.mark.parametrize("bypass", [False, True])
async def test_claude_leaves_a_native_question_to_the_person(desk: Desk, bypass: bool) -> None:
    session = await desk.session("claude", agent_mode="auto", bypass=bypass, sandbox_policy="unrestricted")
    await desk.runner.handle_user_message(session.id, "check pwd")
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
        assert (await driver.prompt("hello", [])).outcome == "completed"
        before = driver._process
        await desk.runner.db.update_session(session.id, agent_mode=mode)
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
