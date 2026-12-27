"""The copies of emptied files go away with their session, or after a month."""
from __future__ import annotations

import os
import time
from pathlib import Path

from hypergravity_server.db import KEPT_BEFORE_DAYS, Database, drop_old_kept_before


def _copy(data: Path, session_id: str, name: str, days_old: float = 0) -> Path:
    path = data / "kept_before" / session_id / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("before")
    then = time.time() - days_old * 86400
    os.utime(path, (then, then))
    return path


async def test_deleting_a_session_takes_its_copies_and_nobody_elses(tmp_path: Path) -> None:
    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    gone = await db.create_session(title="One", workspace_path=str(tmp_path), model_id="m")
    stays = await db.create_session(title="One", workspace_path=str(tmp_path), model_id="m")
    mine = _copy(db.db_path.parent, gone.id, "a.txt")
    other = _copy(db.db_path.parent, stays.id, "b.txt")
    assert await db.delete_session(gone.id)
    assert not mine.parent.exists() and other.read_text() == "before"


def test_old_copies_go_and_young_ones_stay(tmp_path: Path) -> None:
    old = _copy(tmp_path, "one", "old.txt", days_old=KEPT_BEFORE_DAYS + 1)
    young = _copy(tmp_path, "one", "young.txt", days_old=KEPT_BEFORE_DAYS - 1)
    alone = _copy(tmp_path, "two", "old.txt", days_old=KEPT_BEFORE_DAYS + 1)
    drop_old_kept_before(tmp_path)
    assert young.exists() and not old.exists() and not alone.parent.exists()
    drop_old_kept_before(tmp_path / "nothing here")
