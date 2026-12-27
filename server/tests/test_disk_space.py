"""A full database volume should pause the conversation without dropping its last message."""

import asyncio
import errno
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from office import Office, client, desk, office, own_surroundings  # noqa: F401

from hypergravity_server import disk_space, words
from hypergravity_server.models import ChatMessage


def test_disk_io_needs_low_space_on_the_database_volume(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    db = client.app.state.db
    seen: list[Path] = []

    def free(path: Path) -> int:
        seen.append(path)
        return 123_000_000

    error = sqlite3.OperationalError("disk I/O error")
    with monkeypatch.context() as patch:
        patch.setattr(disk_space, "free_bytes", free)
        patch.setattr(db, "list_sessions", AsyncMock(side_effect=error))
        result = client.get("/api/sessions")
        assert result.status_code == 507
        assert result.json() == {"detail": words.disk_full(123_000_000)}
        assert "123 MB" in result.text and set(seen) == {db.db_path}
        assert client.get("/health").status_code == 200
        assert client.get("/api/sessions").status_code == 507
        patch.setattr(disk_space, "free_bytes", lambda path: 200_000_000)
        assert not disk_space.is_disk_full_error(error, db.db_path)
    assert client.get("/api/sessions").status_code == 200
    for cause in (OSError(errno.ENOSPC, "hidden"), OSError(errno.EDQUOT, "quota"),
                  sqlite3.OperationalError("database or disk is full")):
        assert disk_space.is_disk_full_error(cause, db.db_path)


async def test_pending_answer_is_saved_once_after_space_returns(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    session = await office.desk.session("claude")
    db = office.desk.runner.db
    msg = ChatMessage(id="one", session_id=session.id, role="assistant", content="partial", created_at=session.created_at)
    await db.add_message(msg)
    msg.content = "the last part"
    with monkeypatch.context() as patch:
        patch.setattr(db, "_update_message", AsyncMock(side_effect=OSError(errno.EDQUOT, "full")))
        with pytest.raises(OSError):
            await db.update_message(msg)
        with pytest.raises(OSError):
            await db.flush_messages()
    await asyncio.gather(db.flush_messages(), db.flush_messages())
    assert [m.content for m in await db.list_messages(session.id)] == ["the last part"]
    assert session.id in db.disk_paused


async def test_deleting_a_session_releases_only_its_pending_writes(
    office: Office, monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = office.desk.runner.db
    first, second = await office.desk.session("claude"), await office.desk.session("claude")
    with monkeypatch.context() as patch:
        patch.setattr(db, "_add_message", AsyncMock(side_effect=OSError(errno.ENOSPC, "full")))
        for session in (first, second):
            msg = ChatMessage(id=session.id, session_id=session.id, role="user",
                              content="remember this", created_at=session.created_at)
            with pytest.raises(OSError):
                await db.add_message(msg)
    assert await db.delete_session(first.id)
    assert list(db._unsaved) == [second.id]
    await db.flush_messages()
    assert [m.content for m in await db.list_messages(second.id)] == ["remember this"]
    assert first.id not in db.disk_paused


async def test_unsaved_turn_waits_for_go_on(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = office.desk.runner
    session = await office.desk.session("claude")
    db = runner.db
    monkeypatch.setattr(disk_space, "free_bytes", lambda path: 9_000_000)
    with monkeypatch.context() as patch:
        patch.setattr(db, "_add_message", AsyncMock(side_effect=sqlite3.OperationalError("disk I/O error")))
        await runner.handle_user_message(session.id, "remember this")
    assert not runner.is_running(session.id)
    work = await office.work(session)
    assert work.line == words.DISK_PAUSED and work.next and work.next.do == "go_on"
    with pytest.raises(OSError):
        await office.do(session, "go_on", why="stopped")
    monkeypatch.setattr(disk_space, "free_bytes", lambda path: 20_000_000_000)
    await db.flush_messages()
    assert not runner.is_running(session.id)
    await office.do(session, "go_on", why="stopped")
    assert await office.desk.done(session) == "completed"
    assert [m.content for m in await db.list_messages(session.id)].count("remember this") == 1
    assert session.id not in db.disk_paused


async def test_interrupted_answer_stays_in_memory_until_saved(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = office.desk.runner
    session = await office.desk.session("claude")
    db = runner.db
    with monkeypatch.context() as patch:
        patch.setattr(db, "_update_message", AsyncMock(side_effect=OSError(errno.ENOSPC, "full")))
        await runner.handle_user_message(session.id, "hello")
        await office.desk.until(lambda: not runner.is_running(session.id), "pause after write failure")
        assert session.id in db.disk_paused
        assert any(e.get("status_code") == 507 for e in office.desk.seen.events)
    await db.flush_messages()
    history = await db.list_messages(session.id)
    assert [m.role for m in history] == ["user", "assistant"]
    assert history[-1].content
    assert not runner.is_running(session.id)


async def test_turn_paused_before_first_write_can_resume(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = office.desk.runner
    session = await office.desk.session("claude")
    monkeypatch.setattr(disk_space, "free_bytes", lambda path: 20_000_000_000)
    with monkeypatch.context() as patch:
        patch.setattr(runner.db, "begin_run", AsyncMock(side_effect=OSError(errno.ENOSPC, "full")))
        await runner.handle_user_message(session.id, "first words")
    assert not runner.is_running(session.id)
    await office.do(session, "go_on", why="stopped")
    assert await office.desk.done(session) == "completed"
    assert [m.content for m in await office.desk.messages(session) if m.role == "user"] == ["first words"]


def test_terminal_reports_storage_failure_during_a_run_once() -> None:
    from io import StringIO
    from unittest.mock import Mock

    from hypergravity_server.hyg.follow import Follower
    from hypergravity_server.hyg.screen import Screen

    stream = StringIO()
    follower = Follower(Mock(), Screen(stream, stream), None, "s")
    follower._take({"type": "status", "state": "running"})
    line = words.disk_full(12_000_000)
    assert follower._take({"type": "error", "status_code": 507, "message": line}) is False
    assert stream.getvalue().count(line) == 1


async def test_model_change_reports_a_failed_save_and_can_retry(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = office.desk.runner
    session = await office.desk.session("local")
    monkeypatch.setattr(runner.lmstudio, "load_model_streaming", AsyncMock())
    with monkeypatch.context() as patch:
        patch.setattr(runner.db, "update_session", AsyncMock(side_effect=OSError(errno.ENOSPC, "full")))
        await runner.handle_load_model(session.id, "other-model")
        await asyncio.wait_for(runner._load_tasks[session.id], 3)
    assert any(e.get("status_code") == 507 for e in office.desk.seen.events)
    assert runner.get_runtime_status(session.id) == (False, "idle")
    await runner.handle_load_model(session.id, "other-model")
    await asyncio.wait_for(runner._load_tasks[session.id], 3)
    saved = await runner.db.get_session(session.id)
    assert saved and saved.model_id == "other-model"
