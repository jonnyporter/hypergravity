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
    session = await office.desk.session("claude")
    assert await office.desk.says(session, "fail") == "error"
    work = await office.until(session, lambda item: item.why == "limit")
    assert work.next and work.next.agent != "codex"
    await office.do(session, "switch", why="limit", agent="codex", clean=True)
    assert await office.desk.done(session) == "completed"
    updated = await office.desk.runner.db.get_session(session.id)
    assert updated and updated.agent_id == "codex"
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
