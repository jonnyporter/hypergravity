"""A restart sees either the old text or all of the packed record."""

import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from hypergravity_server import packing
from hypergravity_server.db import Database, utc_now
from hypergravity_server.models import ChatMessage, ToolCallItem


async def example(path: Path) -> Database:
    db = Database(path)
    await db.init()
    for sid in ("old", "busy", "new"):
        await db.create_session(session_id=sid, title=sid, workspace_path=str(path.parent), model_id="local")
        await db.add_message(ChatMessage(
            id=sid, session_id=sid, role="assistant", created_at=utc_now(),
            tool_calls=[ToolCallItem(id="call", name="run", arguments_json="{}", status="completed",
                                    output="café 世界\n" * 4000)],
        ))
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("UPDATE sessions SET updated_at='2020-01-01' WHERE id!='new'")
        conn.execute("UPDATE sessions SET run_outcome='running' WHERE id='busy'")
    return db


@pytest.mark.parametrize("legacy", [False, True])
async def test_open_after_packing(tmp_path: Path, legacy: bool) -> None:
    path = tmp_path / "example.db"
    if legacy:
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("PRAGMA auto_vacuum=NONE")
            conn.execute("CREATE TABLE older(id TEXT)")
    db = await example(path)
    messages = await db.list_messages("old")
    assert packing.batch(path, 0) == 3
    assert packing.batch(path, 3) is None
    db = Database(path)
    await db.init()
    assert await db.list_messages("old") == messages
    assert await db.find_message_for_step("old", "call") == "old"
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert conn.execute("PRAGMA auto_vacuum").fetchone() == ((0 if legacy else 2),)
        assert conn.execute("SELECT id FROM messages WHERE typeof(tool_calls_json)='blob'").fetchall() == [("old",)]
        raw = conn.execute("SELECT tool_calls_json FROM messages WHERE id='old'").fetchone()[0]
        with pytest.raises(ValueError):
            packing.unpack(raw[:-1])


async def test_busy_and_interrupted(tmp_path: Path) -> None:
    path = tmp_path / "example.db"
    db = await example(path)
    before = await db.list_messages("old")
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            packing.batch(path, 0)
        conn.rollback()
        conn.execute("""CREATE TRIGGER interrupt AFTER UPDATE ON messages BEGIN
                        SELECT RAISE(ABORT,'stop'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="stop"):
            packing.batch(path, 0)
        conn.execute("DROP TRIGGER interrupt")
    assert await Database(path).list_messages("old") == before
    packing.batch(path, 0)
    assert await Database(path).list_messages("old") == before


async def test_kill_in_the_write(tmp_path: Path) -> None:
    path = tmp_path / "example.db"
    db = await example(path)
    before = await db.list_messages("old")
    # Kill only the child, between the UPDATE and COMMIT.
    child = subprocess.run([sys.executable, "-c", """
import os, signal, sqlite3, sys
from pathlib import Path
from hypergravity_server import packing

original = sqlite3.connect
def connection(*args, **kwargs):
    conn = original(*args, **kwargs)
    conn.create_function("stop_here", 0, lambda: os.kill(os.getpid(), getattr(signal, "SIGKILL", signal.SIGTERM)))
    conn.execute("CREATE TEMP TRIGGER stop AFTER UPDATE ON messages BEGIN SELECT stop_here(); END")
    return conn

sqlite3.connect = connection
packing.batch(Path(sys.argv[1]), 0)
""", str(path)], timeout=15)
    # On Windows SIGTERM ends a program just as hard.
    assert child.returncode == (signal.SIGTERM if sys.platform == "win32" else -signal.SIGKILL)
    assert await Database(path).list_messages("old") == before
    packing.batch(path, 0)
    assert await Database(path).list_messages("old") == before


async def test_resume_after_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "example.db"
    await example(path)
    monkeypatch.setattr(packing, "_BATCH", 1)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("UPDATE sessions SET updated_at='2020-01-01'")
    assert packing.batch(path) == 1
    await Database(path).init()
    assert packing.batch(path) == 2
    assert packing.batch(path, 0) == 1
    assert packing.batch(path) == 3
    assert packing.batch(path) is None
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT id FROM messages WHERE typeof(tool_calls_json)='text'").fetchall() == [("busy",)]
    assert packing.batch(path) == 1


async def test_reclaim_more_than_one_slice(tmp_path: Path) -> None:
    path = tmp_path / "example.db"
    await Database(path).init()
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE scratch AS SELECT zeroblob(4000000)")
        conn.execute("DROP TABLE scratch")
    before = path.stat().st_size
    for i in range(12):
        if packing.batch(path, 0) is None:
            break
    assert 0 < i < 11
    assert before - path.stat().st_size > 3900000
