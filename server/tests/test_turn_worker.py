"""A worker belongs to the message even if another turn is waiting."""

from __future__ import annotations

import json

import pytest
from test_agents import Desk, desk  # noqa: F401

from hypergravity_server.agent import AgentRunner, ApprovalManager, QuestionManager, SessionBroadcaster
from hypergravity_server.agents.checks import AgentUsage
from hypergravity_server.db import Database
from hypergravity_server.models import WorkerChoice
from test_server import MockLMStudioClient

CODEX = WorkerChoice(agent_id="codex", model_id="gpt-6-luna")
CLAUDE = WorkerChoice(agent_id="claude", model_id="haiku")


async def test_temporary_worker_is_busy_and_never_inherits_fast(desk: Desk) -> None:
    runner = desk.runner
    await runner.agents.settled()
    session = await desk.session("codex", model_id="gpt-6.3-astra", fast=True)
    await runner.handle_user_message(session.id, "long", worker=CLAUDE)
    await desk.until(desk.words("Working on it"), "the first words")
    assert runner.using_agent(session, {"claude"})
    assert not runner.using_agent(session, {"pi"})
    await runner.stop(session.id)
    await desk.done(session)
    assert not runner.using_agent(session, {"claude"})
    worker = await runner.turn_worker(session.id, CODEX)
    assert worker and not session.for_turn(worker).fast
    assert (await runner.db.get_session(session.id)).fast


async def test_one_turn_survives_restart_with_history_and_cost(desk: Desk) -> None:
    runner = desk.runner
    await runner.agents.settled()
    session = await desk.session("claude", agent_mode="ask", sandbox_policy="read_only")
    sid = session.id
    assert await desk.says(session, "@Codex hello") == "completed"
    assert desk.notes("prompt")[-1].endswith("@Codex hello")
    await runner.handle_user_message(sid, "review", worker=CODEX)
    assert await desk.done(session) == "completed"
    sent = next(p for p in desk.notes("params") if p and "input" in p)
    assert "Person: @Codex hello" in sent["input"][0]["text"]
    assert "gpt-6-luna" in json.dumps(desk.notes("params"))
    messages = await desk.messages(session)
    assert [m.worker.agent_id if m.worker else None for m in messages] == [None, None, "codex", "codex"]
    # The stand-in echoes the last line, including the ask-mode restriction.
    assert "review" in sent["input"][0]["text"]
    assert "change nothing" in messages[-1].content
    current = await runner.db.get_session(sid)
    assert current and (current.agent_id, current.model_id, current.agent_mode, current.sandbox_policy) == (
        "claude", "default", "ask", "read_only"
    )
    await runner.finish_before_switch(sid)
    async with runner.db._connect() as conn:
        rows = await conn.execute_fetchall(
            "SELECT agent_id, model_id FROM session_outcomes WHERE session_id=? ORDER BY rowid", (sid,)
        )
    assert [tuple(row) for row in rows] == [("claude", "default"), ("codex", "gpt-6-luna")]
    await runner.shutdown()
    db = Database(runner.db.db_path)
    await db.init()
    new = AgentRunner(db=db, lmstudio=runner.lmstudio, broadcaster=SessionBroadcaster(),
                      approvals=ApprovalManager(), questions=QuestionManager())
    try:
        another = Desk(new, desk.folder, desk.notes_file)
        assert await another.says(session, "back") == "completed"
        prompt = desk.notes("prompt")[-1]
        assert "Person: review" in prompt and f"Assistant (codex): {messages[-1].content}" in prompt
        assert "Person: @Codex hello" not in prompt
    finally:
        await new.shutdown()


async def test_unloaded_local_model_is_blocked_before_submission(desk: Desk) -> None:
    runner = desk.runner
    session = await desk.session("codex")
    runner.lmstudio = lm = MockLMStudioClient()
    lm.base_url = "http://127.0.0.1:9"
    choice = (await runner.turn_workers(session.id, "local"))[0]
    assert choice.blocked
    await runner.handle_user_message(session.id, "hello", worker=choice)
    assert not await desk.messages(session) and not lm.load_calls
    lm.loaded_models.append(choice.model_id)
    assert not (await runner.turn_workers(session.id, "local"))[0].blocked
    await runner.handle_user_message(session.id, "reply", worker=choice)
    assert await desk.done(session) == "completed"
    reply = (await desk.messages(session))[-1]
    assert reply.role == "assistant" and reply.worker and reply.worker.agent_id == "local"
    assert not lm.load_calls


async def test_different_agents_wait_in_order(desk: Desk) -> None:
    runner = desk.runner
    await runner.agents.settled()
    session = await desk.session("claude")
    sid = session.id
    await runner.handle_user_message(sid, "write")
    approval = (await desk.until(lambda: desk.event("approval_required")))["approval"]
    for worker, text in ((CODEX, "first"), (CLAUDE, "second"), (None, "last")):
        await runner.handle_steer(sid, text, worker=worker)
    waiting = runner.get_queued_steers(sid)
    assert [s.worker.agent_id if s.worker else None for s in waiting] == ["codex", "claude", None]
    assert await runner.change_steer(sid, waiting[1].id, "second", "revised", False)
    await runner.resolve_approval(approval["id"], "reject")
    await desk.until(lambda: len([e for e in desk.seen.events if e["type"] == "steer_applied"]) == 3)
    assert await desk.done(session) == "completed"
    replies = [m for m in await desk.messages(session) if m.role == "assistant"][-3:]
    assert [m.content for m in replies] == ["Done with first.", "Done with revised.", "Done with last."]
    assert [m.worker.agent_id if m.worker else None for m in replies] == ["codex", "claude", None]


async def test_stopping_one_message_cannot_switch_session(desk: Desk) -> None:
    runner = desk.runner
    await runner.agents.settled()
    session = await desk.session("claude")
    await runner.handle_user_message(session.id, "long", worker=CODEX)
    await desk.until(desk.words("Working on it"))
    await runner.handle_steer(session.id, "never", worker=CLAUDE)
    await runner.stop(session.id)
    assert await desk.done(session) == "stopped"
    assert [(s.content, s.paused) for s in runner.get_queued_steers(session.id)] == [("never", True)]
    assert await desk.says(session, "again") == "completed"
    assert desk.notes("prompt")[-1].endswith("again")
    assert "never" not in [m.content for m in await desk.messages(session)]


async def test_limits_and_unavailable_agents_refuse_before_saving(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = desk.runner
    infos = await runner.agents.settled()
    session = await desk.session("claude")
    sid = session.id
    full = AgentUsage(name="Week", used=1)
    codex = next(info for info in infos if info.id == "codex")
    monkeypatch.setattr(runner.agents, "infos", lambda: [codex])
    for state in ("limit", "missing", "invalid"):
        codex.usage = [full] if state == "limit" else []
        codex.state = "missing" if state == "missing" else "ready"
        target = CODEX if state != "invalid" else WorkerChoice(agent_id="codex", model_id="invented")
        desk.seen.events.clear()
        await runner.handle_user_message(sid, "hello", worker=target)
        assert desk.event("error")
        assert not await desk.messages(session)


@pytest.mark.parametrize("retry", [True, False])
async def test_worker_signs_out_while_waiting(desk: Desk, monkeypatch: pytest.MonkeyPatch, retry: bool) -> None:
    runner = desk.runner
    infos = await runner.agents.settled()
    codex = next(info for info in infos if info.id == "codex")
    monkeypatch.setattr(runner.agents, "infos", lambda: infos)
    session = await desk.session("claude")
    sid = session.id
    await runner.handle_user_message(sid, "write")
    approval = (await desk.until(lambda: desk.event("approval_required")))["approval"]
    await runner.handle_steer(sid, "review", worker=CODEX)
    await runner.handle_steer(sid, "last")
    codex.state = "missing"
    await runner.resolve_approval(approval["id"], "reject")
    await desk.until(lambda: desk.event("error"))
    first, last = runner.get_queued_steers(sid)
    assert first.worker and first.worker.blocked and not last.worker
    assert not any(m.content == "review" for m in await desk.messages(session))
    if retry:
        codex.state = "ready"
        assert await runner.change_steer(sid, first.id, first.content, None, True)
    else:
        assert await runner.cancel_steer(sid, first.id)
    await desk.until(lambda: (desk.event("steer_applied") or {}).get("steer_id") == last.id)
    assert await desk.done(session) == "completed"
    history = await desk.messages(session)
    assert [m.worker.agent_id for m in history if m.worker] == (["codex"] * 2 if retry else [])
    assert history[-1].content == "Done with last."


async def test_guest_cannot_address_a_worker(desk: Desk) -> None:
    from hypergravity_server.main import dispatch_ws_client_event

    session = await desk.session("claude")
    for kind in ("send_message", "steer"):
        desk.seen.events.clear()
        await dispatch_ws_client_event(
            session_id=session.id, payload={"type": kind, "worker": CODEX.model_dump(), "content": "hello"},
            agent=desk.runner, send_json=desk.seen.send_json, rights="guest",
        )
        assert desk.event("error")
    assert not desk.runner.get_queued_steers(session.id)
    assert not await desk.messages(session)


async def test_interrupt_from_a_different_worker(desk: Desk) -> None:
    runner = desk.runner
    await runner.agents.settled()
    session = await desk.session("claude")
    await runner.handle_user_message(session.id, "long", worker=CODEX)
    await desk.until(desk.words("Working on it"))
    await runner.handle_steer(session.id, "instead", worker=CLAUDE, mode="interrupt")
    await desk.until(lambda: desk.event("steer_applied"))
    assert await desk.done(session) == "completed"
    reply = (await desk.messages(session))[-1]
    assert reply.worker and reply.worker.agent_id == "claude"
    assert reply.content == "Done with instead."


async def test_refuse_private_text_before_routing(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import AsyncMock

    runner = desk.runner
    await runner.agents.settled()
    session = await desk.session("claude")
    (desk.folder / ".env").write_text("API_KEY=private_value_123456789\n")
    await runner.handle_user_message(session.id, "use private_value_123456789", worker=CODEX)
    assert not await desk.messages(session)
    monkeypatch.setattr(runner, "_learn_keys", AsyncMock(return_value=False))
    await runner.handle_steer(session.id, "wait", worker=CODEX)
    await runner.handle_user_message(session.id, "review", worker=CODEX)
    assert not runner.get_queued_steers(session.id)
    assert not await desk.messages(session)


async def test_effort_belongs_to_this_model_for_one_message(desk: Desk) -> None:
    runner = desk.runner
    await runner.agents.settled()
    session = await desk.session("claude", reasoning_effort="medium")
    choice = WorkerChoice(agent_id=CODEX.agent_id, model_id=CODEX.model_id, effort="high")
    picked = await runner.turn_worker(session.id, choice)
    assert picked and picked.effort == "high" and "high" in picked.efforts
    assert await runner.turn_worker(session.id, choice.model_copy(update={"effort": "ultra"})) is None
    await runner.handle_user_message(session.id, "hello", worker=choice)
    assert await desk.done(session) == "completed"
    assert next(p for p in desk.notes("params") if p and "input" in p)["effort"] == "high"
    original = await runner.db.get_session(session.id)
    assert original and original.agent_id == "claude" and original.reasoning_effort == "medium"
    assert (await desk.messages(session))[-1].worker.effort == "high"
