"""A single explicitly chosen model should work as a team without silent substitutions."""
import asyncio
import json
import sys

import pytest
from test_agents import Desk, desk  # noqa: F401
from test_helping import help_steps, helpers_of

from hypergravity_server.agents import delegation, helping
from hypergravity_server.agents.checks import AgentInfo, AgentModel

ASTRA = "gpt-6.3-astra"


@pytest.mark.parametrize(("words", "size"), [
    ("Swarm with Astra 6.3 Max to audit the project", 2),
    ("Use a swarm of 3 GPT-6.3-Astra Max agents to audit the project", 3),
    ("@gpt-6.3-astra:codex Swarm of 3 at Max\naudit the project", 3),
    ("Can you audit the project and swarm it? Using astra 6.3 max", 2),
    ("Swarm this with two Astra 6.3 agents at Max to audit the project", 2),
])
def test_named_swarm(words: str, size: int) -> None:
    request = delegation.request(words)
    assert request and request.replicated and request.effort == "max"
    assert len(request.names) == size and request.task == "audit the project"
    info = AgentInfo(id="codex", name="Codex", state="ready", models=[
        AgentModel(id=ASTRA, name="GPT-6.3-Astra", efforts=["medium", "max"]),
        AgentModel(id="gpt-6.2-astra", name="GPT-6.2-Astra"),
    ])
    assert all(delegation.resolve(target, [info]) == (info, info.models[0]) for target in request.names)


@pytest.mark.parametrize("words", [
    "What if I swarm with Astra 6.3 Max to repair it?",
    "Show me how to swarm with Astra 6.3 Max to repair it",
    "Don't swarm with Astra 6.3 Max to fix the project",
    "Check these notes\nSwarm with Astra 6.3 Max to repair it",
    "Use a swarm of 4 Astra 6.3 Max agents to fix a file",
    "@gpt-6.3-astra:codex Swarm of 4 at Max\nreview the app",
    "@gpt-6.3-astra:codex Swarm of 2 at Max\n",
    "@gpt-6.3-astra:codex Swarm of 2 at Max\nWork in copies: ",
    "@gpt-6.3-astra:codex Swarm of 3 at Max\nReview together: ",
    "@gpt-6.3-astra:codex Swarm of 2 at Max\nWork in copies: \n2 after 1: Add and run tests against the implementation.",
    "@codex @codex Swarm of 3 at Max\nreview the app",
    "What does “swarm it? Using Astra 6.3 Max” mean?",
    "How do I improve the app and swarm it? Using Astra 6.3 Max",
])
def test_no_accidental_expansion(words: str) -> None:
    assert delegation.request(words) is None


async def test_trio_is_independent_and_exact(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("codex", agent_mode="ask", model_id=ASTRA)
    prompt = "@gpt-6.3-astra:codex Swarm of 3 at Max\nReview together: audit the UI"
    assert await desk.says(session, prompt) == "completed"
    helpers = await helpers_of(desk, session)
    assert len({h.id for h in helpers}) == 3
    assert {(h.agent_id, h.model_id, h.reasoning_effort, h.agent_mode) for h in helpers} == {("codex", ASTRA, "max", "ask")}
    board = [json.loads(t.arguments_json) for t in await help_steps(desk, session)]
    assert len({x["role"] for x in board}) == 3
    assert all(x["team_size"] == 3 and x["effort"] == "max" and x["phase"] == "Reviewed" for x in board)
    assert not desk.runner.helping.rooms


async def test_identical_models_still_have_distinct_seats(desk: Desk) -> None:  # noqa: F811
    lead = await desk.session("antigravity", agent_mode="auto")
    await desk.runner.handle_user_message(lead.id, "Swarm with Astra 6.3 Max to long")
    try:
        async with asyncio.timeout(6 if sys.platform != "win32" else 40):
            while True:
                children = [json.loads(t.arguments_json) for t in await help_steps(desk, lead)]
                if len(children) == 2 and all(s.get("session") for s in children):
                    break
                await asyncio.sleep(.01)
        a, b = [s["session"] for s in children]
        room = desk.runner.helping.rooms[a]
        for who, number in [(a, "2"), (b, "1"), (a, "2")]:
            assert (await room.tool(who, "team_message", {"to": number, "message": "Confirmed"}))[1] is False
        rows = [json.loads(t.arguments_json) for t in await help_steps(desk, lead)]
        for row in rows:
            assert [(m["seq"], m["from"], m["to"], m["text"]) for m in row["messages"]] == [
                (1, 1, 2, "Confirmed"), (2, 2, 1, "Confirmed"), (3, 1, 2, "Confirmed")]
        assert "1" in (await room.tool(b, "team_inbox", {}))[0]
        with pytest.raises(helping._No):
            await desk.runner.helping._start(lead, {"agent": "codex", "task": "again"})
    finally:
        await desk.runner.stop(lead.id)
    assert not desk.runner.helping.rooms


@pytest.mark.parametrize("request_text", [
    "Swarm with Astra 6.4 Max to audit it",
    "Swarm with GPT-Plain Max to audit it",
    "@gpt-6.3-astra:codex @gpt-6.3-astra:codex review the project",
])
async def test_no_fallback_or_accidental_double_charge(desk: Desk, request_text: str) -> None:  # noqa: F811
    session = await desk.session("antigravity", agent_mode="ask")
    await desk.says(session, request_text)
    assert not await helpers_of(desk, session)



async def test_same_file_two_authors_and_dependent_third(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from test_teams import project
    from pathlib import Path
    from hypergravity_server import git_run

    await project(desk.folder)
    name = "dashboard.txt"
    start = "Header\nbody\nFooter\n"
    (desk.folder / name).write_text(start)
    await git_run.do(desk.folder, "add", name)
    await git_run.do(desk.folder, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "text")
    lead = await desk.session("codex", agent_mode="auto", model_id=ASTRA)
    manager = desk.runner.helping
    final = "Title\nbody\nEnd\n"

    async def edit(child, message, parent):
        if child.reads_only:
            return "AGREE", True
        f = Path(child.folder, name)
        if child.task.endswith("title"):
            f.write_text(start.replace("Header", "Title"))
        elif child.task.endswith("end"):
            f.write_text(start.replace("Footer", "End"))
        else:
            assert f.read_text() == final
            Path(child.folder, "checked.txt").write_text("Both edits verified.\n")
        return "Changed.", True

    monkeypatch.setattr(manager, "_see_through", edit)
    text = (f"@{ASTRA}:codex Swarm of 3 at Max\nWork in copies: Update dashboard\n"
            "1: [Header] title\n2: [Footer] end\n3 after 1,2: [Check] verify")
    await desk.says(lead, text)
    rows = [json.loads(t.arguments_json) for t in await help_steps(desk, lead)]
    assert len(rows) == 3 and all(r["combined"] and not r["overlap"] for r in rows)
    assert [r["files"] for r in rows] == [[name], [name], ["checked.txt"]]
    assert [r["role"] for r in rows] == ["Header", "Footer", "Check"]
    combined = await desk.runner.db.get_session(rows[0]["combined"])
    assert combined and Path(combined.workspace_path, name).read_text() == final
    assert Path(combined.workspace_path, "checked.txt").exists()
    assert (desk.folder / name).read_text() == start
    assert not await git_run.do(desk.folder, "status", "--porcelain")


@pytest.mark.parametrize("line", ["4: incorrect", "0: invalid", "1 after 0: wrong", "2 after 2: self",
                                   "3 after 1, 3: cycle", "2 after 1,: malformed", "2:"])
def test_bad_dependency_never_becomes_a_shared_instruction(line: str) -> None:
    from hypergravity_server.agents.teams import assignments
    with pytest.raises(ValueError):
        assignments("Fix fares\n" + line, 3)


def test_parallel_prerequisites_allow_spaces() -> None:
    from hypergravity_server.agents.teams import assignments
    assert assignments("Review\n3 after 1, 2: verify", 3) == ("Review", {3: ("verify", [1, 2])})


async def test_malformed_swarm_cannot_be_retried_via_a_different_tool(desk: Desk) -> None:  # noqa: F811
    lead = await desk.session("antigravity", agent_mode="ask")
    await desk.says(lead, "@gpt-6.3-astra:codex Swarm of 4 at Max\nreview")
    with pytest.raises(helping._No):
        await desk.runner.helping._start(lead, {"agent": "codex", "model": ASTRA, "task": "again"})
    assert not await helpers_of(desk, lead)


async def test_role_names_are_distinct_before_a_team_starts(desk: Desk) -> None:  # noqa: F811
    lead = await desk.session("codex", agent_mode="ask", model_id=ASTRA)
    await desk.says(lead, f"@{ASTRA}:codex Swarm of 2 at Max\nReview the app\n1: [UI] test\n2: [ui] review")
    assert not await helpers_of(desk, lead)
