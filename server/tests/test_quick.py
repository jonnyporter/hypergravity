"""Work counts for common reads on a large helper."""

import sqlite3
from pathlib import Path
from unittest.mock import Mock

import pytest

from hypergravity_server.db import Database, _SESSIONS
from hypergravity_server.models import Asked, ChatMessage
from hypergravity_server.work import WorkRecord
from hypergravity_server.work_checks import WorkChecker


async def test_guard_reads_the_task_without_decoding_the_conversation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = Database(tmp_path / "work.db")
    await db.init()
    session = await db.create_session(title="Task", workspace_path=str(tmp_path), model_id="model")
    for i, text in enumerate(["  \t", "  Continue ", "  First request ", "Later"]):
        await db.add_message(ChatMessage(
            id=str(i), session_id=session.id, role="user", content=text,
            asked=Asked(do="go_on") if i == 1 else None, created_at=session.created_at,
        ))
    decode = Mock(wraps=db._row_to_message)
    monkeypatch.setattr(db, "_row_to_message", decode)
    checker = WorkChecker(Mock(db=db), Mock(), Mock(), Mock(), agreed=Mock())
    assert await checker._guard_task(session.id, WorkRecord()) == "Continue"
    decode.assert_not_called()
    assert await db.first_user_text(session.id, typed_only=True) == "First request"


@pytest.mark.parametrize("archive, order", [
    ("archived_at IS NULL", "updated_at DESC"),
    ("archived_at IS NOT NULL", "archived_at DESC, updated_at DESC"),
])
async def test_session_page_does_not_sort_every_session(tmp_path: Path, archive: str, order: str) -> None:
    db = Database(tmp_path / "work.db")
    await db.init()
    sql = f"{_SESSIONS} WHERE deleted_at IS NULL AND {archive} ORDER BY {order}, rowid DESC LIMIT 30"
    with sqlite3.connect(db.db_path) as conn:
        plan = [row[-1] for row in conn.execute("EXPLAIN QUERY PLAN " + sql)]
    assert not any("TEMP B-TREE" in step for step in plan), plan


@pytest.mark.parametrize("ignore_space", [False, True])
async def test_changes_batch_plain_paths_without_mixing_patches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ignore_space: bool
) -> None:
    from hypergravity_server import tools

    async def git(*args: str) -> str:
        code, out, err = await tools._run_git(tmp_path, list(args))
        assert code == 0, err
        return out

    await git("init", "-q")
    await git("-c", "user.name=Sam", "-c", "user.email=sam@example.com", "commit", "--allow-empty", "-qm", "start")
    for i in range(65):
        (tmp_path / f"item{i}.py").write_text(f"value = {i}\ndiff --git a/other b/other\n")
    (tmp_path / ".env").write_text("FAKE=masked-value\n")
    await git("add", ".")
    flags = ["-w"] if ignore_space else []
    expected = await git("diff", *flags, "HEAD", "--", "item64.py")
    calls = []
    run = tools._run_git_bytes

    async def count(root: Path, args: list[str], timeout: float = 15) -> tuple[int, bytes, bytes]:
        if "diff" in args:
            calls.append(args)
        return await run(root, args, timeout)

    monkeypatch.setattr(tools, "_run_git_bytes", count)
    changes = await tools.get_workspace_git_changes(tmp_path, ignore_space=ignore_space)
    patches = {file["path"]: file["diff"] for file in changes["files"]}
    assert len(patches) == 66
    assert patches["item64.py"] == expected
    assert "masked-value" not in str(patches)
    assert len(calls) < 10
