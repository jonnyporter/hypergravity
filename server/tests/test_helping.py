"""One agent asks another one for help: only when the person named it, in the same folder, and with one answer."""

from __future__ import annotations

import json
import sys
from typing import Any

import pytest
from test_agents import Desk, desk  # noqa: F401

from hypergravity_server.agents import helping
from hypergravity_server.agents.checks import AgentInfo, AgentModel
from hypergravity_server.agents.helping import named_in
from hypergravity_server.models import SessionSummary, ToolCallItem

INFOS = [
    AgentInfo(id="claude", name="Claude Code", state="ready", default_model="opus", models=[
        AgentModel(id="opus", name="Opus 5.6"), AgentModel(id="haiku", name="Haiku 5.5"),
    ]),
    AgentInfo(id="codex", name="Codex", state="ready", default_model="gpt-6.3-astra", models=[
        AgentModel(id="gpt-6.3-astra", name="GPT-6.3 Astra"), AgentModel(id="gpt-6-luna", name="GPT-6 Luna"),
    ]),
    AgentInfo(id="antigravity", name="Antigravity", state="ready", default_model="gemini-4-neon-high", models=[
        AgentModel(id="gemini-4-neon-high", name="Gemini 4 Neon (High)"),
    ]),
]


async def helpers_of(desk: Desk, session: SessionSummary) -> list[SessionSummary]:  # noqa: F811
    return [one for one in await desk.runner.db.list_sessions() if one.helper_of == session.id]


async def help_steps(desk: Desk, session: SessionSummary) -> list[ToolCallItem]:  # noqa: F811
    return [tool for m in await desk.messages(session) for tool in m.tool_calls or [] if tool.name == "helper"]


@pytest.mark.parametrize(("own", "said", "named"), [
    ("claude", "Let Codex write the tests", {"codex"}),
    ("claude", "ask ChatGPT what it thinks", {"codex"}),
    ("claude", "have Gemini Neon review this", {"antigravity"}),
    ("codex", "let opus look at it", {"claude"}),
    ("claude", "haiku can write the notes", {"claude"}),
    ("claude", "ask another agent to check it", {"codex", "antigravity"}),
    ("claude", "a local model can write the docs", {"local"}),
    ("claude", "fix the bug in CLAUDE.md and in codex.ts", set()),
    ("claude", "look at ~/.codex/config.toml", set()),
    ("claude", "make the high contrast mode faster", set()),
    ("codex", "add a small preview", set()),
])
def test_who_is_named(own: str, said: str, named: set[str]) -> None:
    session = SessionSummary.model_construct(id="s", agent_id=own, model_id="default", helper_of=None)
    assert set(named_in([said], INFOS, session)) == named


@pytest.mark.parametrize(("leader", "helper", "name"), [
    ("claude", "codex", "Codex"), ("codex", "claude", "Claude Code"), ("antigravity", "codex", "Codex"),
])
async def test_lets_another_agent_do_a_part(desk: Desk, leader: str, helper: str, name: str) -> None:  # noqa: F811
    session = await desk.session(leader, agent_mode="auto")
    assert await desk.says(session, f"let {helper} write") == "completed"
    assert (desk.folder / "hello.txt").exists()
    [text] = desk.notes("helped")
    assert text.startswith(f"{name} has finished.")

    [step] = await help_steps(desk, session)
    given = json.loads(step.arguments_json)
    [child] = await helpers_of(desk, session)
    assert (step.status, given["agent"], given["task"], given["session"]) == ("completed", name, "write", child.id)
    assert (child.agent_id, child.agent_mode, child.workspace_path) == (helper, "auto", session.workspace_path)
    # It has a page of its own, but is in nobody's way.
    assert child.archived_at is not None
    assert [one.id for one in await desk.runner.db.list_sessions(include_archived=False)] == [session.id]
    assert await desk.runner.db.list_sessions(archived_only=True) == []
    assert await desk.runner.db.count_archived_sessions() == 0
    [asked] = [m.asked for m in await desk.messages(child) if m.role == "user"]
    assert asked is not None and asked.do == "help" and asked.by

    await desk.runner.db.delete_session(session.id)
    assert await desk.runner.db.get_session(child.id) is None


async def test_nobody_named_it(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("claude", agent_mode="auto")
    await desk.says(session, "let cod3x write")
    assert desk.notes("helped") == [helping._NOBODY_NAMED]
    assert await helpers_of(desk, session) == [] == await help_steps(desk, session)
    assert not (desk.folder / "hello.txt").exists()
    # What the app has written for a person doesn't name anybody either.
    from hypergravity_server.models import Asked

    await desk.runner.handle_user_message(session.id, "codex\nlet cod3x write", asked=Asked(do="go_on"))
    await desk.done(session)
    assert desk.notes("helped") == [helping._NOBODY_NAMED] * 2


async def test_only_reads_where_the_other_only_reads(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("claude", agent_mode="auto")
    await desk.says(session, "let codex only write")
    [child] = await helpers_of(desk, session)
    assert child.agent_mode == "ask" and not (desk.folder / "hello.txt").exists()

    plans = await desk.session("claude", agent_mode="plan")
    await desk.says(plans, "let codex write")
    assert [one.agent_mode for one in await helpers_of(desk, plans)] == ["ask"]
    assert not (desk.folder / "hello.txt").exists()


async def test_a_helper_asks_nobody_else(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("claude", agent_mode="auto")
    await desk.says(session, "let codex let claude write")
    [child] = await helpers_of(desk, session)
    assert await helpers_of(desk, child) == []
    assert not (desk.folder / "hello.txt").exists()
    assert desk.notes("help_tools")[0] == ["ask_agent", "wait_for_agent"]


async def test_stops_with_the_one_that_asked(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("claude", agent_mode="auto")
    await desk.runner.handle_user_message(session.id, "let codex long")
    children: list[SessionSummary] = []
    for _ in range(600):
        if (children := await helpers_of(desk, session)) and desk.runner.is_running(children[0].id):
            break
        await helping.asyncio.sleep(0.01)
    [child] = children
    # While one changes files here, a second one has to wait. Somebody who only reads doesn't.
    with pytest.raises(helping._No, match="still changing files"):
        await desk.runner.helping._start(session, {"agent": "codex", "task": "write"})

    await desk.runner.stop(session.id)
    assert await desk.done(session) == "stopped"
    ended = await desk.runner.db.get_session(child.id)
    assert ended is not None and ended.last_run is not None and ended.last_run.outcome == "stopped"
    assert ended.archived_at is not None and not desk.runner.is_running(child.id)
    assert [step.status for step in await help_steps(desk, session)] != ["running"]


async def test_waits_on_for_one_that_takes_long(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(helping, "PATIENCE", 0.0)
    session = await desk.session("claude", agent_mode="auto")
    await desk.says(session, "let codex write")
    [text] = desk.notes("helped")
    [child] = await helpers_of(desk, session)
    assert "still working" in text and child.id in text
    await desk.until(lambda: not desk.runner.is_running(child.id), "the helper")

    monkeypatch.setattr(helping, "PATIENCE", 30.0)

    class Turn:
        async def session_now(self) -> SessionSummary:
            return session

        async def end_step(self, *_: Any, **__: Any) -> None:
            pass

    answer = await desk.runner.helping.call(Turn(), "wait_for_agent", {"id": child.id})  # type: ignore[arg-type]
    assert answer[0].startswith("Codex has finished.") and answer[1] is False
    again = await desk.runner.helping.call(Turn(), "wait_for_agent", {"id": child.id})  # type: ignore[arg-type]
    assert again == (helping._NOT_RUNNING, True)


async def test_cross_turn_wait_for_agent_emits_and_completes_visible_step(
    desk: Desk, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    from hypergravity_server.agents.turn import AgentTurn

    monkeypatch.setattr(helping, "PATIENCE", 0.0)
    session = await desk.session("claude", agent_mode="auto")
    await desk.says(session, "let codex write")
    [child] = await helpers_of(desk, session)
    await desk.until(lambda: not desk.runner.is_running(child.id), "the helper")

    monkeypatch.setattr(helping, "PATIENCE", 30.0)
    later_turn = AgentTurn(desk.runner, session, "later-turn")
    answer = await desk.runner.helping.call(later_turn, "wait_for_agent", {"id": child.id})
    await later_turn.end_message()
    assert answer[0].startswith("Codex has finished.") and answer[1] is False
    steps = await help_steps(desk, session)
    assert len(steps) == 2
    assert steps[-1].status == "completed"
    assert steps[-1].output and steps[-1].output.startswith("Codex has finished.")
    assert json.loads(steps[-1].arguments_json)["session"] == child.id


async def test_helping_close_stops_running_children_and_cancels_tasks(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("claude", agent_mode="auto")
    await desk.runner.handle_user_message(session.id, "let codex long")
    children: list[SessionSummary] = []
    for _ in range(600):
        if (children := await helpers_of(desk, session)) and desk.runner.is_running(children[0].id):
            break
        await helping.asyncio.sleep(0.01)
    [child] = children
    help_obj = desk.runner.helping._helps[child.id]
    assert help_obj.answer is not None and not help_obj.answer.done()

    await desk.runner.helping.close()
    assert not desk.runner.helping._helps
    assert help_obj.answer.done()
    assert not desk.runner.is_running(child.id)
    await desk.runner.stop(session.id)
    await desk.done(session)


async def test_helping_start_resolves_adapter_aliases_and_display_names_before_knows(
    desk: Desk, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    session = await desk.session("claude", agent_mode="auto")
    seen_knows: list[str] = []
    orig_knows = desk.runner.agents.knows

    async def spy_knows(agent_id: str) -> bool:
        seen_knows.append(agent_id)
        return await orig_knows(agent_id)

    monkeypatch.setattr(desk.runner.agents, "knows", spy_knows)
    for called, expected in [
        ("GitHub Copilot", "copilot"),
        ("Grok Build", "grok"),
        ("kiro-cli", "kiro"),
        ("Gemini", "antigravity"),
        ("ChatGPT", "codex"),
    ]:
        with pytest.raises(helping._No):
            await desk.runner.helping._start(session, {"agent": called, "task": "check"})
        assert seen_knows[-1] == expected


async def test_see_through_waits_for_run_without_sleep_polling(
    desk: Desk, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    session = await desk.session("claude", agent_mode="auto")
    waited_ids: list[str] = []
    real_wait = desk.runner.wait_run_finished

    async def spy_wait(session_id: str) -> None:
        waited_ids.append(session_id)
        await real_wait(session_id)

    sleeps: list[float] = []
    real_sleep = helping.asyncio.sleep

    async def spy_sleep(delay: float, *args: Any, **kwargs: Any) -> Any:
        sleeps.append(delay)
        return await real_sleep(delay, *args, **kwargs)

    monkeypatch.setattr(desk.runner, "wait_run_finished", spy_wait)
    monkeypatch.setattr(helping.asyncio, "sleep", spy_sleep)
    assert await desk.says(session, "let codex write") == "completed"
    [child] = await helpers_of(desk, session)
    assert waited_ids == [child.id]
    assert helping._EVERY not in sleeps

async def test_gemini_gets_the_requested_sonnet_in_a_no_project_session(
    desk: Desk, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    await desk.runner.db.add_own_folder(str(desk.folder))
    session = await desk.session("antigravity", agent_mode="auto")
    assert session.without_project
    infos = await desk.runner.agents.settled()
    claude = next(info for info in infos if info.id == "claude")
    claude.models.insert(0, AgentModel(id="claude-sonnet-4-6", name="Sonnet 4.6", is_older=True))
    next(m for m in claude.models if m.id == "sonnet").name = "Sonnet 5.6"
    monkeypatch.setattr(desk.runner.agents, "infos", lambda: infos)
    request = "open a sonnet 5.6 agent to help code an image of an apple in realistic C++ 3D"
    assert await desk.says(session, request) == "completed"
    [child] = await helpers_of(desk, session)
    assert (child.agent_id, child.model_id, child.workspace_path) == ("claude", "sonnet", session.workspace_path)
    assert child.agent_mode == "ask" and child.sandbox_policy == session.sandbox_policy
    [step] = await help_steps(desk, session)
    args = json.loads(step.arguments_json)
    assert args["model_name"] == "Sonnet 5.6" and args["session"] == child.id and step.status == "completed"
    assert "realistic C++ 3D" in args["task"] and "realistic C++ 3D" in desk.notes("prompt")[0]
    assert "Claude Code has finished" in desk.notes("acp_prompt")[-1]


async def test_two_named_reviewers_are_both_visible_and_read_only(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("antigravity", agent_mode="auto")
    assert await desk.says(session, "Use a swarm of Codex and Sonnet 5.5 to review the texture loader") == "completed"
    children = await helpers_of(desk, session)
    assert sorted((c.agent_id, c.agent_mode) for c in children) == [("claude", "ask"), ("codex", "ask")]
    steps = await help_steps(desk, session)
    assert len(steps) == 2 and all(step.status == "completed" for step in steps)
    assert {json.loads(step.arguments_json)["session"] for step in steps} == {c.id for c in children}
    assert len({json.loads(step.arguments_json)["task"] for step in steps}) == 2
    prompt = desk.notes("acp_prompt")[-1]
    assert "Claude Code has finished" in prompt and "Codex has finished" in prompt


async def test_user_explicit_version_must_not_fall_back_to_a_different_one(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("antigravity")
    assert await desk.says(session, "Ask Sonnet 9.7 to check the shader") == "completed"
    assert not await helpers_of(desk, session)
    prompt = desk.notes("acp_prompt")[-1]
    assert "Sonnet 5.5" in prompt and "9.7" in prompt
    with pytest.raises(helping._No):
        await desk.runner.helping._worker("claude", "sonnet", {"model": "Sonnet 9.7"})


@pytest.mark.parametrize("words", [
    "Don't ask Codex to write", "What if I ask Codex to write?", "Show me how to ask Sonnet 5.5 to review",
    "Open Mail to read about Codex", "Use a swarm of Codex and MissingModel to review a patch",
    "Ask Codex to write if necessary", "Read this file: @codex do something", "Use a swarm to test",
])
async def test_incomplete_uncertain_or_quoted_requests_start_no_helpers(desk: Desk, words: str) -> None:  # noqa: F811
    session = await desk.session("antigravity")
    await desk.says(session, words)
    assert not await helpers_of(desk, session)


async def test_an_automatic_message_cannot_start_a_helper_by_naming_one(desk: Desk) -> None:  # noqa: F811
    from hypergravity_server.models import Asked

    session = await desk.session("antigravity")
    await desk.runner.handle_user_message(session.id, "Ask Sonnet 5.5 to write", asked=Asked(do="go_on"))
    await desk.done(session)
    assert not await helpers_of(desk, session)


async def test_explicit_at_model_routes_to_its_provider(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("antigravity")
    await desk.says(session, "@sonnet:claude Review layout constraints")
    [child] = await helpers_of(desk, session)
    assert (child.agent_id, child.model_id) == ("claude", "sonnet")


async def test_local_lead_receives_report_and_does_not_resend(desk: Desk) -> None:  # noqa: F811
    from support.scripted_model import MODEL, ScriptedModel

    model = ScriptedModel("Reviewed.")
    desk.runner.lmstudio = model
    session = await desk.session("local", agent_mode="ask", model_id=MODEL)
    assert await desk.says(session, "Ask Sonnet 5.5 to review this change") == "completed"
    [child] = await helpers_of(desk, session)
    assert child.agent_id == "claude" and child.agent_mode == "ask"
    assert "Claude Code has finished" in str(model.requests[0]["messages"])
    assert len(await help_steps(desk, session)) == 1


async def test_denial_does_not_authorize_a_tool_call(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("antigravity")
    await desk.says(session, "Do not ask Codex to write")
    with pytest.raises(helping._No):
        await desk.runner.helping._start(session, {"agent": "codex", "task": "write"})


async def test_named_swarm_really_overlaps_and_stops_with_parent(desk: Desk) -> None:  # noqa: F811
    import asyncio

    session = await desk.session("antigravity", agent_mode="auto")
    await desk.runner.handle_user_message(session.id, "Use a swarm of Claude and Codex to long")
    async with asyncio.timeout(30 if sys.platform == "win32" else 5):
        # The board lists waiting assignments before either session has launched.
        while len(await help_steps(desk, session)) != 2 or len(await helpers_of(desk, session)) != 2:
            await asyncio.sleep(0.01)
    children = await helpers_of(desk, session)
    assert len(children) == 2
    await desk.until(lambda: all(desk.runner.is_running(child.id) for child in children))
    await desk.runner.stop(session.id)
    assert await desk.done(session) == "stopped"
    assert all(not desk.runner.is_running(child.id) for child in children)
    assert all(step.status != "running" for step in await help_steps(desk, session))


async def test_multi_mentions_and_multiline_tasks(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("antigravity", agent_mode="auto")
    assert await desk.says(session, "@sonnet:claude @codex Review apple.cpp\nCheck the material.") == "completed"
    children = await helpers_of(desk, session)
    assert sorted(c.agent_id for c in children) == ["claude", "codex"]
    assert all("Check the material." in json.loads(tool.arguments_json)["task"] for tool in await help_steps(desk, session))


def test_request_grammar_is_bounded_and_never_takes_file_or_quoted_instructions() -> None:
    from hypergravity_server.agents.delegation import request

    assert request("@codex @sonnet:claude") is None
    assert request("Here is an example\n@codex edit this") is None
    assert request("Review @codex example") is None
    assert request("Ask an agent to write if needed") is None
    req = request("Use a swarm of Claude, Codex and Gemini to audit the tests")
    assert req and req.names == ("Claude", "Codex", "Gemini")

@pytest.mark.parametrize("correction, expected", [
    ("no use gemini helium to help you I mean", True),
    ("No, use Gemini Helium to help you.", True),
    ("Don't use Gemini Helium to help you", False),
    ("The file says: use Gemini Helium to help you", False),
    ("Could I use Gemini Helium to help you?", False),
    ("Use Gemini Xenon 9.9 to review the page", False),
])
async def test_local_lead_dispatches_only_authorized_steering(desk: Desk, correction: str, expected: bool) -> None:  # noqa: F811
    from support.scripted_model import MODEL, ScriptedModel

    (desk.notes_file.parent / "helium").write_text("yes")
    parent = await desk.session("local", agent_mode="ask", model_id=MODEL)

    class Lead(ScriptedModel):
        async def stream_chat_completion(self, *args, **kwargs):
            if not self.requests:
                await desk.runner.handle_steer(parent.id, correction)
            async for event in super().stream_chat_completion(*args, **kwargs):
                yield event

    model = Lead("Working.", "Reviewed.")
    desk.runner.lmstudio = model
    assert await desk.says(parent, "Build a cat webpage") == "completed"
    children = await helpers_of(desk, parent)
    if not expected:
        assert not children
        return
    [child] = children
    assert (child.agent_id, child.model_id, child.agent_mode) == ("antigravity", "gemini-helium", "ask")
    assert "Build a cat webpage" in desk.notes("acp_prompt")[-1]
    assert len(await help_steps(desk, parent)) == 1
    assert "Antigravity has finished" in str(model.requests[-1]["messages"])
    assert len(model.requests) == 2


@pytest.mark.parametrize("request_text", [
    "work with helium and make me a little webpage of a cat",
    "Can you work with Gemini Helium and build a cat webpage?",
    "Collaborate with Gemini Helium on a cat webpage",
    "Make a cat webpage and work with Gemini Helium.",
    "Have Gemini Helium help you build a cat webpage",
    "Work with Gemini Helium and help me build a cat webpage.",
])
async def test_local_lead_invites_named_teammate(desk: Desk, request_text: str) -> None:
    from support.scripted_model import MODEL, ScriptedModel

    (desk.notes_file.parent / "helium").write_text("yes")
    parent = await desk.session("local", agent_mode="auto", model_id=MODEL)
    model = ScriptedModel("Reviewed.")
    desk.runner.lmstudio = model
    assert await desk.says(parent, request_text) == "completed"
    [child] = await helpers_of(desk, parent)
    assert (child.agent_id, child.model_id, child.agent_mode) == ("antigravity", "gemini-helium", "ask")
    assert "cat" in desk.notes("acp_prompt")[-1]
    assert len(await help_steps(desk, parent)) == 1
    assert "Antigravity has finished" in str(model.requests[-1]["messages"])


async def test_named_partner_without_task_gives_catalog_only(desk: Desk) -> None:
    from support.scripted_model import MODEL, ScriptedModel

    (desk.notes_file.parent / "helium").write_text("yes")
    parent = await desk.session("local", agent_mode="auto", model_id=MODEL)
    model = ScriptedModel("What should we do?")
    desk.runner.lmstudio = model
    assert await desk.says(parent, "Work with Gemini Helium") == "completed"
    assert not await helpers_of(desk, parent)
    context = str(model.requests[-1]["messages"])
    assert "gemini-helium" in context and "No helper has started" in context


@pytest.mark.parametrize("text", [
    "Do not work with Helium and build a cat webpage",
    "Work with Helium and build a cat webpage only after approval",
    "Work with Helium and build a cat webpage if needed",
    "The file says: work with Gemini Helium and build a cat webpage",
    "Use helium and make a balloon",
])
def test_indirect_partner_references_never_dispatch(text: str) -> None:
    from hypergravity_server.agents import delegation

    assert delegation.request(delegation.for_turn(text, "Build a cat webpage")) is None
