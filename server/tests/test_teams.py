"""Cross-provider workflows on temporary projects, without live account access."""
import asyncio
import json
import sys
from pathlib import Path

import pytest
from test_agents import Desk, desk  # noqa: F401
from test_helping import helpers_of, help_steps

from hypergravity_server import git_run
from hypergravity_server.agents import bridge
from hypergravity_server.agents.acp import _quota_notice


def test_provider_limit_is_not_a_successful_review() -> None:
    notice = "⚠ Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 30m46s."
    assert _quota_notice("\n" + notice)
    assert not _quota_notice("The test fixture contained " + notice)
    assert not _quota_notice(notice + " We finished the review.")


async def project(folder: Path) -> None:
    await git_run.do(folder, "init", "-b", "work")
    (folder / "original.txt").write_text("base\n")
    await git_run.do(folder, "add", "original.txt")
    await git_run.do(folder, "-c", "user.name=Trial", "-c", "user.email=testing@example.invalid", "commit", "-m", "base")


async def test_peer_exchange_and_evidence(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("antigravity", agent_mode="auto")
    assert await desk.says(session, "@sonnet:claude @codex Review the renderer together.") == "completed"
    steps = await help_steps(desk, session)
    assert len(steps) == 2
    one, two = [json.loads(t.arguments_json) for t in steps]
    assert one["team_id"] == two["team_id"] and one["owner"] != two["owner"]
    assert all(s["phase"] == "Reviewed" and s["review"] and s["contribution"] for s in (one, two))
    assert not desk.runner.helping.rooms
    assert not bridge._valid_proxy_args("team_message", {"to":"2", "message": " "})
    assert not bridge._valid_proxy_args("team_message", {"to":"1", "message":"hi", "from":"2"})
    assert bridge._valid_proxy_args("team_message", {"to":"2", "message":"Test negative input."})


async def test_separate_writers_and_combined_review(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    await project(desk.folder)
    session = await desk.session("antigravity", agent_mode="auto")
    manager = desk.runner.helping
    original = manager._see_through

    async def perform(child, message, parent):
        if "Only read." not in message:
            if child.agent_id == "codex":
                assert Path(child.folder, "claude.txt").is_file()
            Path(child.folder, child.agent_id + ".txt").write_text(child.who)
        elif child.agent_id == "claude":
            assert "diff --git a/codex.txt" in message
        return await original(child, message, parent)

    monkeypatch.setattr(manager, "_see_through", perform)
    prompt = "@sonnet:claude @codex Work in copies: Add a feature\n1: add source\n2 after 1: add tests"
    assert await desk.says(session, prompt) == "completed"
    children = await helpers_of(desk, session)
    assert len({c.workspace_path for c in children}) == 2
    assert all(c.copy_of == str(desk.folder) for c in children)
    assert await git_run.do(desk.folder,"status","--porcelain") == ""
    first, second = [json.loads(t.arguments_json) for t in await help_steps(desk, session)]
    assert first["files"] == ["claude.txt"] and second["files"] == ["codex.txt"]
    assert second["after"] == [1] and second["combined"] == first["combined"]
    combined = await desk.runner.db.get_session(second["combined"])
    assert combined and combined.copy_of == str(desk.folder)
    assert Path(combined.workspace_path,"codex.txt").exists() and Path(combined.workspace_path,"claude.txt").exists()
    assert Path(children[0].workspace_path).is_dir()


async def test_ask_mode_never_makes_writable_copies(desk: Desk) -> None:  # noqa: F811
    await project(desk.folder)
    session = await desk.session("antigravity",agent_mode="ask")
    await desk.says(session,"@sonnet:claude @codex Work in copies: build the app")
    assert all(c.agent_mode == "ask" and c.workspace_path == str(desk.folder) for c in await helpers_of(desk,session))
    assert await git_run.do(desk.folder, "branch", "--list") == "* work"


async def test_peer_is_bound_to_own_team(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("antigravity",agent_mode="auto")
    await desk.runner.handle_user_message(session.id, "@sonnet:claude @codex long")
    try:
        async with asyncio.timeout(30 if sys.platform == "win32" else 5):
            while True:
                steps = [json.loads(t.arguments_json) for t in await help_steps(desk, session)]
                if len(steps) == 2 and all(s.get("session") for s in steps):
                    break
                await asyncio.sleep(.01)
        children = [await desk.runner.db.get_session(s["session"]) for s in steps]
        a,b = children
        service = desk.runner.helping
        assert {x["name"] for x in service.definitions(a)} == {"team_message","team_inbox","team_board"}
        room = service.rooms[a.id]
        assert (await room.tool(a.id,"team_message",{"to":"2","message":"Cover overflow."}))[1] is False
        assert "Cover overflow." in (await room.tool(b.id,"team_inbox",{}))[0]
        assert "Cover overflow." not in (await room.tool(b.id,"team_inbox",{}))[0]
        assert (await room.tool(session.id,"team_board",{}))[1]
        assert (await room.tool(a.id,"team_message",{"to":"3","message":"no"}))[1]
    finally:
        await desk.runner.stop(session.id)
    assert not desk.runner.helping.rooms



async def test_clash_retains_both_copies(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    await project(desk.folder)
    session = await desk.session("antigravity", agent_mode="auto")
    manager = desk.runner.helping
    original = manager._see_through

    async def edit(child, message, parent):
        if not child.reads_only:
            Path(child.folder, "original.txt").write_text(child.agent_id)
        return await original(child, message, parent)

    monkeypatch.setattr(manager, "_see_through", edit)
    await desk.says(session, "@sonnet:claude @codex Work in copies: edit the same file")
    steps = [json.loads(t.arguments_json) for t in await help_steps(desk, session)]
    assert len(steps) == 2
    assert all(s["overlap"] == ["original.txt"] and not s["combined"] for s in steps)
    assert (desk.folder / "original.txt").read_text() == "base\n"
    assert {Path(c.workspace_path, "original.txt").read_text() for c in await helpers_of(desk, session)} == {"codex", "claude"}


async def test_dirty_and_forward_dependency_never_start_writers(desk: Desk) -> None:  # noqa: F811
    await project(desk.folder)
    session = await desk.session("antigravity", agent_mode="auto")
    await desk.says(session, "@sonnet:claude @codex Work in copies: fix it\n1 after 2: change the file")
    assert not await helpers_of(desk, session)
    (desk.folder / "original.txt").write_text("person's work")
    await desk.says(session, "@sonnet:claude @codex Work in copies: fix it")
    assert not await helpers_of(desk, session)
    assert (desk.folder / "original.txt").read_text() == "person's work"


async def test_failed_prerequisite_blocks_only_dependents(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    await project(desk.folder)
    session = await desk.session("antigravity", agent_mode="auto")
    async def fail(child, message, parent):
        return "The first check failed.", False
    monkeypatch.setattr(desk.runner.helping, "_see_through", fail)
    await desk.says(session, "@sonnet:claude @codex Work in copies: fix it\n2 after 1: verify")
    steps = [json.loads(t.arguments_json) for t in await help_steps(desk, session)]
    assert [s["phase"] for s in steps] == ["Failed", "Blocked"]
    assert len(await helpers_of(desk, session)) == 1
    assert all(s["problem"] and not s["combined"] for s in steps)


async def test_peer_challenge_receives_one_read_only_response(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    session = await desk.session("antigravity", agent_mode="ask")
    replies = []
    async def disagree(child, message, parent):
        assert child.reads_only
        if "A teammate questioned" in message:
            replies.append(child.agent_id)
            assert "negative numbers" in message
            return "The spec leaves negatives undefined.", True
        if "final peer review" in message:
            return ("**CHALLENGE** missing negative numbers" if child.agent_id == "codex" else "AGREE"), True
        return "I checked positive numbers.", True
    monkeypatch.setattr(desk.runner.helping, "_see_through", disagree)
    await desk.says(session, "@sonnet:claude @codex Review the checks together.")
    steps = [json.loads(t.arguments_json) for t in await help_steps(desk, session)]
    assert replies == ["claude"]
    assert "undefined" in steps[0]["reply"]
    assert all("disagree" in s["decision"] and not s["combined"] for s in steps)
