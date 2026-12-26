"""A switch must reach the worker the person chose, with the requested history."""

from collections.abc import AsyncIterator

import pytest
from office import Desk, Office, desk, own_surroundings  # noqa: F401

from hypergravity_server.work_steps import StepRefused


@pytest.fixture
async def office(desk: Desk) -> AsyncIterator[Office]:  # noqa: F811
    # A worker switch can also run when the Git engine is absent.
    room = Office(desk)
    try:
        yield room
    finally:
        await room.steps.close()
        await desk.runner.shutdown()
        await room.keeper.close()


async def test_clean_switch_to_another_ready_worker(office: Office) -> None:  # noqa: F811
    await office.desk.runner.agents.settled()
    office.keeper.worker_settings_provider = lambda: {"fallback_order": ["antigravity", "codex"]}
    session = await office.desk.session("claude")
    assert await office.desk.says(session, "fail") == "error"
    office.desk.runner.agents.pacer.forget("antigravity")
    work = await office.until(session, lambda item: item.why == "limit")
    assert work.next and work.next.agent != "codex"
    await office.desk.runner.db.update_session(session.id, title="New Chat")
    await office.do(session, "switch", why="limit", agent="codex", clean=True)
    assert await office.desk.done(session) == "completed"
    updated = await office.desk.runner.db.get_session(session.id)
    assert updated and updated.agent_id == "codex"
    assert updated.title == "New Chat"
    last = [m for m in await office.desk.messages(session) if m.role == "user"][-1]
    assert last.asked and last.asked.do == "hand_over" and last.asked.clean
    prompt = next(p for p in office.desk.notes("params") if p and "input" in p)["input"][0]["text"]
    assert "<earlier>" not in prompt and "<failed_tries>" not in prompt


async def test_stale_worker_does_not_switch_to_the_default(office: Office) -> None:  # noqa: F811
    await office.desk.runner.agents.settled()
    session = await office.desk.session("claude")
    assert await office.desk.says(session, "fail") == "error"
    await office.until(session, lambda item: item.why == "limit")
    with pytest.raises(StepRefused):
        await office.do(session, "switch", why="limit", agent="gone")
    updated = await office.desk.runner.db.get_session(session.id)
    assert updated and updated.agent_id == "claude"


async def test_limit_starts_one_replacement_in_the_same_folder(office: Office) -> None:  # noqa: F811
    await office.desk.runner.agents.settled()
    office.keeper.worker_settings_provider = lambda: {"hand_over_auto": True}
    await office.steps.start()
    session = await office.desk.session("claude")
    await office.desk.runner.handle_user_message(session.id, "fail")
    await office.until(session, lambda work: work.why == "answered")
    updated = await office.desk.runner.db.get_session(session.id)
    assert updated and updated.agent_id == "codex"
    assert updated.workspace_path == session.workspace_path
    messages = [m for m in await office.desk.messages(session) if m.role == "user"]
    assert len(messages) == 2
    assert messages[-1].asked and messages[-1].asked.auto
    assert "Claude Code limit reached" in messages[-1].content
    assert "Handed over to Codex" in messages[-1].content
    await office.desk.runner.closed()
    ledger = office.desk.runner.outcomes
    for agent in ("claude", "codex"):
        page = await ledger.list_runs(agent_id=agent)
        assert len(page.runs) == 1 and page.runs[0].session_id == session.id
