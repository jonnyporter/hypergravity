"""A Stop never loses what somebody wrote and did not send yet."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from test_agents import Desk, desk  # noqa: F401
from test_turn_worker import CODEX

from hypergravity_server.agent import AgentRunner

PICTURE = "data:image/png;base64,iVBORw0KGgo="


def queued(runner: AgentRunner, session_id: str) -> list[tuple[str, bool]]:
    return [(s.content, s.paused) for s in runner.get_queued_steers(session_id)]


async def test_stop_keeps_waiting_messages_paused_and_only_a_person_sends_them(desk: Desk) -> None:  # noqa: F811
    runner = desk.runner
    await runner.agents.settled()
    session = await desk.session("claude")
    sid = session.id
    await runner.handle_user_message(sid, "long")
    await desk.until(desk.words("Working on it"), "the first words")
    await runner.handle_steer(sid, "with a picture", images=[PICTURE], worker=CODEX)
    await runner.handle_steer(sid, "second", worker=CODEX)
    await runner.handle_steer(sid, "third", worker=CODEX)
    await runner.stop(sid)
    assert await desk.done(session) == "stopped"
    paused = [("with a picture", True), ("second", True), ("third", True)]
    assert queued(runner, sid) == paused
    assert runner.get_queued_steers(sid)[0].image_data_urls

    # A restart of the helper keeps them.
    other = AgentRunner(db=runner.db, lmstudio=runner.lmstudio, broadcaster=runner.broadcaster,
                        approvals=runner.approvals, questions=runner.questions)
    await other.reconcile_startup()
    assert queued(other, sid) == paused and other.get_queued_steers(sid)[0].image_data_urls

    # The next message goes first, and the paused ones do not follow it.
    assert await desk.says(session, "again") == "completed"
    assert queued(runner, sid) == paused
    said = [m.content for m in await desk.messages(session)]
    assert "second" not in said and "with a picture" not in said

    first, second, third = runner.get_queued_steers(sid)
    assert await runner.change_steer(sid, second.id, "second", "second, better", False)
    assert await runner.cancel_steer(sid, third.id)
    assert queued(runner, sid) == [("with a picture", True), ("second, better", True)]

    # Sending one sends that one alone, with its picture.
    assert await runner.change_steer(sid, first.id, "with a picture", None, True)
    assert await desk.done(session) == "completed"
    sent = [m for m in await desk.messages(session) if m.content == "with a picture"]
    assert len(sent) == 1 and sent[0].image_data_urls
    assert queued(runner, sid) == [("second, better", True)]
    await other.reconcile_startup()
    assert queued(other, sid) == [("second, better", True)]


async def test_a_paused_message_sent_during_other_work_goes_next(
    desk: Desk, monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = desk.runner
    await runner.agents.settled()
    session = await desk.session("claude")
    sid = session.id
    await runner.handle_user_message(sid, "long")
    await desk.until(desk.words("Working on it"), "the first words")
    await runner.handle_steer(sid, "waiting")
    await runner.stop(sid)
    await desk.done(session)
    assert queued(runner, sid) == [("waiting", True)]
    await runner.handle_user_message(sid, "long")
    await desk.until(lambda: runner.is_running(sid), "the second run")
    item = runner.get_queued_steers(sid)[0]
    writing, release = asyncio.Event(), asyncio.Event()
    original = runner.db.add_message

    async def slow_save(message: Any, **kwargs: Any) -> Any:
        if message.content == "waiting":
            writing.set()
            await release.wait()
        saved = await original(message, **kwargs)
        if message.content == "waiting":
            assert not (await runner.db.all_held()).get(sid)
        return saved

    monkeypatch.setattr(runner.db, "add_message", slow_save)
    assert await runner.change_steer(sid, item.id, "waiting", None, True)
    try:
        await asyncio.wait_for(writing.wait(), 10)
        assert not runner.get_queued_steers(sid)
        assert [m["id"] for m in (await runner.db.all_held()).get(sid, [])] == [item.id]
    finally:
        release.set()
        await runner.stop(sid)
    assert [m.content for m in await desk.messages(session)].count("waiting") == 1
    assert not (await runner.db.all_held()).get(sid)


async def test_move_keeps_worker_and_paused_order_after_restart(desk: Desk) -> None:  # noqa: F811
    runner = desk.runner
    await runner.agents.settled()
    session = await desk.session("claude")
    sid = session.id
    await runner.handle_user_message(sid, "long")
    await desk.until(desk.words("Working on it"))
    await runner.handle_steer(sid, "current")
    await runner.handle_steer(sid, "next", worker=CODEX)
    await runner.handle_steer(sid, "last", images=[PICTURE], worker=CODEX)
    current, one, two = runner.get_queued_steers(sid)
    assert not await runner.move_steer(sid, one.id, "turn", [current.id, one.id], current.id)
    assert await runner.move_steer(sid, two.id, "following", [one.id, two.id], one.id)
    await runner.stop(sid)
    await desk.done(session)
    assert queued(runner, sid) == [("current", True), ("last", True), ("next", True)]
    assert await runner.move_steer(sid, two.id, "paused", [current.id, two.id, one.id], current.id)
    other = AgentRunner(db=runner.db, lmstudio=runner.lmstudio, broadcaster=runner.broadcaster,
                        approvals=runner.approvals, questions=runner.questions)
    await other.reconcile_startup()
    assert queued(other, sid) == [("last", True), ("current", True), ("next", True)]
    first = other.get_queued_steers(sid)[0]
    assert first.worker == two.worker and first.image_data_urls == [PICTURE]


async def test_stop_waits_for_a_message_already_leaving_the_queue(
    desk: Desk, monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = desk.runner
    await runner.agents.settled()
    session = await desk.session("claude")
    sid = session.id
    await runner.handle_user_message(sid, "long")
    await desk.until(desk.words("Working on it"))
    writing, release = asyncio.Event(), asyncio.Event()
    original = runner.db.add_message

    async def slow_save(message: Any, **kwargs: Any) -> Any:
        if message.role == "steer":
            writing.set()
            await release.wait()
        return await original(message, **kwargs)

    monkeypatch.setattr(runner.db, "add_message", slow_save)
    await runner.handle_steer(sid, "keep me", mode="interrupt")
    await asyncio.wait_for(writing.wait(), timeout=5)
    drafts = (await runner.db.all_held())[sid]
    assert [(m["content"], m["paused"]) for m in drafts] == [("keep me", True)]
    stopping = asyncio.create_task(runner.stop(sid))
    await asyncio.sleep(0)
    release.set()
    await asyncio.wait_for(stopping, timeout=5)
    assert [m.content for m in await desk.messages(session)].count("keep me") == 1
