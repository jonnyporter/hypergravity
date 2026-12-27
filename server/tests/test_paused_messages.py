"""A Stop never loses what somebody wrote and did not send yet."""

from __future__ import annotations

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


async def test_a_paused_message_sent_during_other_work_goes_next(desk: Desk) -> None:  # noqa: F811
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
    assert await runner.change_steer(sid, item.id, "waiting", None, True)
    await desk.until(lambda: not runner.get_queued_steers(sid), "it is sent")
    await runner.stop(sid)
    assert "waiting" in [m.content for m in await desk.messages(session)]
