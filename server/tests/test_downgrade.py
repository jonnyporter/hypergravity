"""A day back on the previous release must not reset settings it cannot display."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from hypergravity_server.db import Database
from hypergravity_server.projects import Project
from hypergravity_server.work import WorkRecord


def _repositories(root: Path) -> list[dict[str, str]]:
    return [dict(id=name, name=name, rel_path=name, path=str(root / name)) for name in ("api", "app")]


async def test_older_project_edit_keeps_repository_choices_and_disabled_cleanup(tmp_path: Path) -> None:
    db = Database(tmp_path / "tasks.db")
    await db.init()
    path = str(tmp_path)
    project = Project.model_validate(dict(
        auto_trash_hours=None, strip_agent_names=True, repos=_repositories(tmp_path), lands_by="pull_request",
    ))
    await db.save_project(path, project.model_dump_json(exclude_defaults=True))

    # The installed helper writes all the fields it knows, omitting those reset to defaults.
    with closing(sqlite3.connect(db.db_path)) as old, old:
        old.execute("""
            INSERT INTO projects (path, project_json) VALUES (?, ?)
            ON CONFLICT (path) DO UPDATE SET project_json = excluded.project_json
        """, (path, '{"checks_by_itself":false}'))

    await db.init()
    after = Project.model_validate_json((await db.load_projects())[path])
    assert after.repos == project.repos
    assert after.auto_trash_hours is None and after.strip_agent_names
    assert not after.checks_by_itself and after.lands_by == "merge"
    await db.save_project(path, "{}")
    assert Project.model_validate_json((await db.load_projects())[path]) == Project()


async def test_older_session_updates_keep_the_copies_and_review_choices(tmp_path: Path) -> None:
    db = Database(tmp_path / "tasks.db")
    await db.init()
    session = await db.create_session(title="Both", workspace_path=str(tmp_path), model_id="default")
    record = WorkRecord.model_validate(dict(
        folder=str(tmp_path), seen=False, repos=_repositories(tmp_path), landing_id="group",
        tainted_by=["Issue 4"], excluded_parts={"a.txt": ["part"]},
    ))
    await db.save_work(session.id, record.model_dump_json(exclude_defaults=True))
    with closing(sqlite3.connect(db.db_path)) as old, old:
        old.execute("PRAGMA recursive_triggers = ON")
        for touched in ([], ["b.txt"]):
            old.execute("""
                INSERT INTO session_work (session_id, record_json) VALUES (?, ?)
                ON CONFLICT (session_id) DO UPDATE SET record_json = excluded.record_json
            """, (session.id, json.dumps(dict(folder=str(tmp_path), by_hand={"b.txt": None}, touched=touched))))
    await db.init()
    after = WorkRecord.model_validate_json((await db.load_work())[session.id])
    assert after.repos == record.repos and after.landing_id == record.landing_id
    assert after.tainted_by == record.tainted_by and after.excluded_parts == record.excluded_parts
    assert after.seen and after.touched == ["b.txt"] and after.by_hand == {"b.txt": None}
    await db.save_work(session.id, "{}")
    assert WorkRecord.model_validate_json((await db.load_work())[session.id]) == WorkRecord()
