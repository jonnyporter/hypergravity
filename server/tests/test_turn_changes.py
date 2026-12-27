"""A command can finish before its agent reports any tool steps."""

from __future__ import annotations

import pytest
from office import Office, desk, office, own_surroundings  # noqa: F401

from hypergravity_server import words
from hypergravity_server.db import utc_now


@pytest.mark.parametrize("agent", ["local", "codex", "antigravity"])
async def test_turn_finds_edits_without_file_events(office: Office, agent: str) -> None:
    session = await office.desk.session(agent, agent_mode="auto")
    runner = office.desk.runner
    (office.repo / "mine.txt").write_text("already here")
    if agent == "local":
        await runner.db.begin_run(session.id, utc_now())
        office.keeper.hear(session.id, {"type": "message_created", "message": {"role": "user", "id": "first"}})
        await runner._note_files(session, "first", begins_run=True)
        other = await office.desk.session("codex")
        await office.keeper.before_message(other, begins_run=True)
        await office.step(other, "write_file", '{"path":"theirs.txt"}',
                          lambda: (office.repo / "theirs.txt").write_text("elsewhere"))
        (office.repo / "hello.txt").write_text("new\n")
        await runner.finish_run(session.id, "test", "completed", None)
    else:
        assert await office.desk.says(session, "silent edit") == "completed"
    assert (office.repo / "hello.txt").is_file()
    work = await office.until(session, lambda item: item.next and item.next.do == "commit")
    assert (work.why, work.line) == ("no_checks", words.changed_without_checks(1))
    assert work.next and work.next.do == "commit"
    assert office.keeper.is_own(session, "mine.txt") is False
    assert office.keeper.is_own(session, "theirs.txt") is False
