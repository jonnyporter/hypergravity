"""The steps that the work of a session offers, pressed one after the other."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from office import Desk, Office, client, default_model, desk, git, make_repo, needs_engine, office, own_surroundings, put  # noqa: F401

from hypergravity_server import words, work_steps
from hypergravity_server.agents.checks import AgentModel
from hypergravity_server.engine import Engine
from hypergravity_server.models import SessionSummary, Work
from hypergravity_server.projects import Projects
from hypergravity_server.work_keeper import WorkKeeper
from hypergravity_server.work_steps import StepRefused, WorkSteps


async def asks(office: Office, session: SessionSummary) -> Work:  # noqa: F811
    return await office.until(session, lambda work: work.asks is not None)


async def can_commit(office: Office, session: SessionSummary, files: int) -> None:  # noqa: F811
    def true(work: Work) -> bool:
        return work.next is not None and work.next.do == "commit" and work.changes is not None and work.changes.files == files

    await office.until(session, true)


def is_running(office: Office, session: SessionSummary) -> bool:  # noqa: F811
    return office.desk.runner.is_running(session.id)


async def test_only_what_is_offered_is_done(office: Office) -> None:  # noqa: F811
    session = await office.desk.session("claude")
    for step in ("allow", "land", "clean_up", "go_on", "nonsense"):
        with pytest.raises(StepRefused):
            await office.do(session, step)
    await office.desk.runner.handle_user_message(session.id, "write")
    work = await asks(office, session)
    assert work.asks is not None
    # A yes is for one question, and for no other.
    for more in ({}, {"asks": "another"}, {"asks": work.asks.id, "why": "question"}):
        with pytest.raises(StepRefused):
            await office.do(session, "allow", **more)
    assert (await office.work(session)).asks == work.asks
    await office.do(session, "allow", asks=work.asks.id, why="approval")
    assert await office.desk.done(session) == "completed"
    assert (office.repo / "hello.txt").exists()


async def test_no_means_no(office: Office) -> None:  # noqa: F811
    session = await office.desk.session("claude")
    await office.desk.runner.handle_user_message(session.id, "write")
    work = await asks(office, session)
    assert work.asks is not None
    await office.do(session, "refuse", asks=work.asks.id)
    assert await office.desk.done(session) == "completed"
    assert not (office.repo / "hello.txt").exists()


async def test_always_here_is_for_one_command_in_one_project(office: Office) -> None:  # noqa: F811
    here, copy = await office.desk.session("claude"), await office.copy()
    other_repo = make_repo(office.repo.parent / "other")
    elsewhere = await office.desk.runner.db.create_session(
        title="Elsewhere", workspace_path=str(other_repo), agent_id="claude", agent_mode="agent", model_id="default"
    )
    command = "/usr/bin/touch made.txt"  # Git Bash has it there as well.
    for session in (here, copy, elsewhere):
        await office.desk.runner.handle_user_message(session.id, f"run {command}")
    works = [await asks(office, session) for session in (here, copy, elsewhere)]
    assert [other.do for other in works[0].also] == ["refuse", "always_allow"]
    assert works[0].asks is not None
    await office.do(here, "always_allow", asks=works[0].asks.id)

    # The copy belongs to the same project and asked the same, so it has its answer too.
    for session in (here, copy):
        assert await office.desk.done(session) == "completed"
        assert (Path(session.workspace_path) / "made.txt").exists()
    assert is_running(office, elsewhere) and not (other_repo / "made.txt").exists()
    assert office.projects.of(str(office.repo)).always_allowed == [command]

    # It is not asked again, also after a restart. Something nearly the same is.
    again = Projects(office.desk.runner.db)
    await again.start()
    assert again.of(str(office.repo)).always_allowed == [command]
    assert await office.desk.says(here, f"run {command}") == "completed"
    await office.desk.runner.handle_user_message(here.id, f"run {command} two.txt")
    assert (await asks(office, here)).why == "approval"
    await office.desk.runner.stop(here.id)

    # Whoever may only look may not do this either.
    await office.desk.runner.db.update_session(copy.id, agent_mode="ask")
    (Path(copy.workspace_path) / "made.txt").unlink()
    await office.desk.says(copy, f"run {command}")
    assert not (Path(copy.workspace_path) / "made.txt").exists()


async def test_stops_and_goes_on(office: Office) -> None:  # noqa: F811
    session = await office.desk.session("claude")
    await office.desk.runner.handle_user_message(session.id, "long")
    await office.until(session, lambda work: work.state == "working")
    await office.do(session, "stop")
    assert not is_running(office, session)
    work = await office.settled(session)
    assert (work.state, work.why, work.next and work.next.do) == ("done", "stopped", "go_on")
    await office.do(session, "go_on")
    assert await office.desk.done(session) == "completed"
    said = [message.content for message in await office.desk.messages(session) if message.role == "user"]
    assert said == ["long", words.GO_ON_MESSAGE]


async def test_another_agent_takes_over(office: Office) -> None:  # noqa: F811
    await office.desk.runner.agents.settled()
    session = await office.desk.session("claude")
    assert await office.desk.says(session, "fail") == "error"
    work = await office.until(session, lambda work: work.why == "limit")
    assert work.next is not None and work.next.agent == "codex"
    await office.do(session, "switch")
    assert await office.desk.done(session) == "completed"
    now = await office.desk.runner.db.get_session(session.id)
    assert now is not None and (now.agent_id, now.model_id) == ("codex", "default")
    assert (await office.settled(session)).why == "answered"


async def test_switch_keeps_the_chosen_model(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    catalog = office.desk.runner.agents
    await catalog.settled()
    session = await office.desk.session("claude")
    assert await office.desk.says(session, "fail") == "error"
    await office.until(session, lambda work: work.why == "limit")
    infos = catalog.infos()
    next(info for info in infos if info.id == "codex").models = [AgentModel(id="fast", name="Fast")]
    monkeypatch.setattr(catalog, "infos", lambda: infos)
    with pytest.raises(StepRefused):
        await office.do(session, "switch", agent="codex", model="gone")
    await office.do(session, "switch", agent="codex", model="fast")
    assert await office.desk.done(session) == "completed"
    now = await office.desk.runner.db.get_session(session.id)
    assert now is not None and (now.agent_id, now.model_id) == ("codex", "fast")


def in_a_while(**time: float) -> str:
    return f"You've hit your usage limit|{int((datetime.now(UTC) + timedelta(**time)).timestamp())}"


async def test_goes_on_when_the_limit_starts_over(
    office: Office, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setattr(work_steps, "_LATER", 0.0)
    monkeypatch.setattr(work_steps, "_LOOK_EVERY", 0.1)
    limit = office.desk.notes_file.with_name("limit.txt")
    session = await office.desk.session("claude")

    limit.write_text(in_a_while(hours=2))
    assert await office.desk.says(session, "hello") == "error"
    work = await office.until(session, lambda work: work.why == "limit")
    assert work.limit is not None and work.limit.until is not None
    step = next(step for step in [work.next, *work.also] if step is not None and step.do == "wait")
    assert step.title.startswith(words.go_on_at("").rstrip())
    await office.do(session, "wait")
    work = await office.work(session)
    assert (work.state, work.why, work.next and work.next.do) == ("working", "waiting", "stop")
    assert work.limit is not None and work.limit.goes_on
    await office.do(session, "stop")
    assert (await office.work(session)).why == "limit"

    # Two hours go by while the helper is not there. The limit is still used up then, once more.
    await office.do(session, "wait")
    await office.keeper.close()
    record = office.keeper._records[session.id]
    assert record.limit is not None
    record.limit.until = "2026-01-01T10:00:00Z"
    await office.desk.runner.db.save_work(session.id, record.model_dump_json())
    office.keeper = WorkKeeper(office.desk.runner, Engine(), office.projects)
    await office.keeper.start()
    office.steps = WorkSteps(office.desk.runner, office.keeper, default_model)
    await office.steps.start()
    work = await office.until(session, lambda work: work.why == "waiting" and work.limit and work.limit.until != "2026-01-01T10:00:00Z")
    assert work.state == "working" and work.line.startswith("Still")
    said = [message.content for message in await office.desk.messages(session) if message.role == "user"]
    assert said == ["hello", words.GO_ON_MESSAGE]

    # The third time it is for a person to say.
    record = office.keeper._records[session.id]
    assert record.limit is not None
    record.limit.until = "2026-01-01T10:00:00Z"
    work = await office.until(session, lambda work: work.why == "limit" and work.next and work.next.do != "go_on")
    assert work.state == "needs_you" and work.limit is not None and not work.limit.goes_on

    limit.unlink()
    await office.do(session, "wait")
    record = office.keeper._records[session.id]
    assert record.limit is not None
    record.limit.until = "2026-01-01T10:00:00Z"
    work = await office.until(session, lambda work: work.why == "answered")
    assert work.state == "ready"


async def test_commits_only_what_is_its_own(office: Office) -> None:  # noqa: F811
    session = await office.desk.session("claude")
    put(office.repo, 1, "by hand")
    (office.repo / "notes.txt").write_text("mine\n")
    git(office.repo, "add", "notes.txt")
    await office.writes(session)
    await office.step(session, "run_command", '{"command": "x"}', lambda: (office.repo / "b.txt").unlink())
    await can_commit(office, session, files=2)
    await office.do(session, "commit", message="Say hello")
    assert git(office.repo, "show", "--name-status", "--format=%s", "HEAD").split() == [
        "Say", "hello", "D", "b.txt", "A", "hello.txt",
    ]  # fmt: skip
    # What the person did is as it was, also what they had marked for their next commit.
    assert git(office.repo, "status", "--porcelain").split() == ["M", "a.txt", "A", "notes.txt"]
    work = await office.work(session)
    assert (work.state, work.why) == ("done", "in_main")


async def test_pushes_main(office: Office, tmp_path: Path) -> None:  # noqa: F811
    server = tmp_path / "server.git"
    git(tmp_path, "init", "-q", "--bare", str(server))
    git(office.repo, "remote", "add", "origin", str(server))
    git(office.repo, "push", "-q", "-u", "origin", "main")
    session = await office.desk.session("claude")
    await office.writes(session)
    await office.settled(session)
    await office.do(session, "commit")
    work = await office.settled(session)
    assert (work.state, work.why, work.line) == ("ready", "committed", words.only_on_this_mac(1))
    await office.do(session, "push")
    work = await office.settled(session)
    assert (work.state, work.why) == ("done", "in_main")
    # Without a message of its own the commit is called like the session.
    assert git(server, "log", "-1", "--format=%s", "main") == "write"


async def test_a_file_with_secrets_is_not_committed(office: Office) -> None:  # noqa: F811
    session = await office.desk.session("claude")
    await office.writes(session)
    await office.step(session, "run_command", '{"command": "x"}', lambda: (office.repo / ".env").write_text("KEY=1\n"))
    await can_commit(office, session, files=2)
    with pytest.raises(StepRefused, match=".env"):
        await office.do(session, "commit")
    assert git(office.repo, "log", "--format=%s") == "First"


def test_the_route_answers_with_the_state_as_it_is(client: TestClient, tmp_path: Path) -> None:  # noqa: F811
    made = client.post("/api/sessions", json={"workspace_path": str(tmp_path)}).json()
    refused = client.post(f"/api/sessions/{made['id']}/do", json={"do": "land"})
    assert refused.status_code == 409
    assert (refused.json()["detail"], refused.json()["work"]["why"]) == (words.NOT_OFFERED, "new")
    assert client.post(f"/api/sessions/{made['id']}/do", json={}).status_code == 422
    assert client.post("/api/sessions/nobody/do", json={"do": "land"}).status_code == 404
