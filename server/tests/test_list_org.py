"""Session organization: migrations, pin/later/archive, pagination, and undoable delete."""

from __future__ import annotations

import asyncio
import os
import sqlite3
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from office import git, make_repo, own_surroundings  # noqa: F401
from starlette.websockets import WebSocketDisconnect

from hypergravity_server import git_work, main, words, work_steps
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database, utc_now
from hypergravity_server.git_work import GitProblem
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.models import (
    ApprovalRequest,
    ChatMessage,
    UserQuestion,
    WorkAsks,
    WorkLanding,
)
from hypergravity_server.projects import ChosenCheck
from hypergravity_server.work import Checking, Facts, Landed, OtherWork
from hypergravity_server.work_landing import _Entry
from hypergravity_server.work_steps import StepRefused, StepRequest

KEY = "test-key-of-some-length"


def _make_app(tmp_path: Path, db_path: Path | None = None) -> Any:
    return main.create_app(
        config=ServerConfig(token=KEY, default_workspace=str(tmp_path)),
        db=Database(db_path or (tmp_path / "home" / "test.db")),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
    )


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(_make_app(tmp_path)) as test_client:
        test_client.headers["Authorization"] = f"Bearer {KEY}"
        yield test_client


async def test_session_migration_adds_org_columns_without_exposing_deleted_at(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE sessions (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            workspace_path TEXT NOT NULL,
            model_id TEXT NOT NULL,
            reasoning_effort TEXT NOT NULL DEFAULT 'medium',
            agent_mode TEXT NOT NULL DEFAULT 'agent',
            sandbox_policy TEXT NOT NULL DEFAULT 'workspace',
            context_length INTEGER NOT NULL DEFAULT 32768,
            auto_approve INTEGER NOT NULL DEFAULT 0,
            plan_steps_json TEXT NOT NULL DEFAULT '[]',
            current_focus TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        INSERT INTO sessions (
            id, title, workspace_path, model_id, created_at, updated_at
        ) VALUES ('old-1', 'Legacy', ?, 'm', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
        """,
        (str(tmp_path),),
    )
    conn.commit()
    conn.close()

    db = Database(db_path)
    await db.init()
    await db.init()

    conn = sqlite3.connect(db_path)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(sessions)").fetchall()}
    conn.close()
    assert {"pinned", "later_until", "archived_at", "deleted_at", "bypass"} <= cols

    found = await db.get_session("old-1")
    assert found is not None
    assert found.bypass is False
    assert found.pinned is False
    assert found.later_until is None
    assert found.archived_at is None
    assert "deleted_at" not in found.model_dump()
    assert WorkAsks(kind="approval", id="a1").same_count == 0


def test_200_sessions_with_pinned_needs_you_all_returned(
    client: TestClient, tmp_path: Path
) -> None:
    target_id = "session-60"

    # Keep the database and its changing journal outside the project being indexed.
    project = tmp_path / "project"
    project.mkdir()

    async def fill() -> None:
        db: Database = client.app.state.db  # type: ignore[attr-defined]
        work = client.app.state.work  # type: ignore[attr-defined]
        for number in range(200):
            sid = f"session-{number}"
            made = await db.create_session(
                session_id=sid,
                title=f"Session {number}",
                workspace_path=str(project),
                agent_id="claude",
                agent_mode="agent",
                model_id="default",
            )
            await work.created(made)
            if number == 60:
                await db.update_session(sid, pinned=True)
                await db.begin_run(sid, utc_now())
                await db.end_run(sid, "error", "Something broke.")
                work.record_of(sid).facts = Facts(branch="hyg/pinned-60")
        for number in range(3):
            arch = await db.create_session(
                session_id=f"archived-{number}",
                title=f"Archived {number}",
                workspace_path=str(project),
                agent_id="claude",
                agent_mode="agent",
                model_id="default",
            )
            await db.update_session(arch.id, archived_at="2026-12-01T00:00:00Z")

    assert client.portal is not None
    client.portal.call(fill)

    body = client.get("/api/sessions").json()
    sessions = body["sessions"]
    assert len(sessions) == 200
    assert body["archived_count"] == 3

    item = next(s for s in sessions if s["id"] == target_id)
    assert item["pinned"] is True
    assert item["work"]["state"] == "needs_you"
    assert item["project_path"] == os.path.realpath(project)
    assert item["branch"] == "hyg/pinned-60"
    assert item["work"]["asks"] is None

    # Archived sessions remain accessible by ID and via include_archived=true.
    assert client.get("/api/sessions/archived-0").status_code == 200
    all_rows = client.get("/api/sessions", params={"include_archived": "true"}).json()
    assert len(all_rows["sessions"]) == 203
    assert all_rows["archived_count"] == 3


def test_archived_only_pagination(client: TestClient, tmp_path: Path) -> None:
    async def fill() -> None:
        db: Database = client.app.state.db  # type: ignore[attr-defined]
        for i in range(55):
            made = await db.create_session(
                session_id=f"arch-{i:02d}",
                title=f"Arch {i}",
                workspace_path=str(tmp_path),
                agent_id="claude",
                agent_mode="agent",
                model_id="default",
            )
            await db.update_session(
                made.id, archived_at=f"2026-12-01T00:00:{i:02d}Z"
            )

    assert client.portal is not None
    client.portal.call(fill)

    default = client.get("/api/sessions").json()
    assert default["sessions"] == []
    assert default["archived_count"] == 55

    page1 = client.get("/api/sessions", params={"archived_only": "true"}).json()
    assert len(page1["sessions"]) == 50
    assert page1["archived_count"] == 55
    assert page1["has_more"] is True
    assert page1["sessions"][0]["id"] == "arch-54"
    assert page1["sessions"][-1]["id"] == "arch-05"

    page2 = client.get(
        "/api/sessions", params={"archived_only": "true", "offset": 50}
    ).json()
    assert [s["id"] for s in page2["sessions"]] == [f"arch-{i:02d}" for i in range(4, -1, -1)]
    assert page2["has_more"] is False
    assert page2["archived_count"] == 55

    custom = client.get(
        "/api/sessions", params={"archived_only": "true", "limit": 10, "offset": 10}
    ).json()
    assert [s["id"] for s in custom["sessions"]] == [f"arch-{i:02d}" for i in range(44, 34, -1)]
    assert custom["has_more"] is True


def test_missing_project_can_be_archived_without_removing_work(client: TestClient, tmp_path: Path) -> None:
    folder = tmp_path / "missing"
    folder.mkdir()
    sid = client.post("/api/sessions", json={"workspace_path": str(folder)}).json()["id"]
    path = client.get("/api/projects").json()["projects"][0]["path"]
    assert path == str(folder.resolve())
    moved = folder.rename(tmp_path / "moved")
    assert client.get("/api/projects").json()["projects"][0]["missing"]
    for bad, change in [(path, {"checks": [], "archived": True}), (path + "/unknown", {"archived": True})]:
        assert client.patch("/api/project", params={"path": bad}, json=change).status_code == 404
    for value in (True, False):
        response = client.patch("/api/project", params={"path": path}, json={"archived": value})
        assert response.status_code == 200, response.text
        assert client.get("/api/projects").json()["projects"][0]["archived"] is value
        assert not folder.exists()
    moved.rename(folder)
    assert not client.get("/api/projects").json()["projects"][0]["missing"]
    assert client.get(f"/api/sessions/{sid}").status_code == 200


def test_patch_org_fields_and_later_validation(
    client: TestClient, tmp_path: Path
) -> None:
    made = client.post("/api/sessions", json={"workspace_path": str(tmp_path)}).json()
    sid = made["id"]
    original_updated = made["updated_at"]

    pinned = client.patch(f"/api/sessions/{sid}", json={"pinned": True}).json()
    assert pinned["pinned"] is True
    assert pinned["updated_at"] == original_updated

    snoozed = client.patch(f"/api/sessions/{sid}", json={"later": "needs_you"}).json()
    assert snoozed["later_until"] == "needs_you"
    assert snoozed["updated_at"] == original_updated

    future = (datetime.now(UTC) + timedelta(hours=2)).replace(microsecond=0)
    offset_stamp = future.astimezone().isoformat()
    later = client.patch(f"/api/sessions/{sid}", json={"later": offset_stamp}).json()
    assert later["later_until"] == future.strftime("%Y-%m-%dT%H:%M:%SZ")

    off = client.patch(f"/api/sessions/{sid}", json={"later": "off"}).json()
    assert off["later_until"] is None

    archived = client.patch(f"/api/sessions/{sid}", json={"archived": True}).json()
    assert archived["archived_at"] is not None
    assert archived["updated_at"] == original_updated

    unarchived = client.patch(f"/api/sessions/{sid}", json={"archived": False}).json()
    assert unarchived["archived_at"] is None

    for bad in (
        "",
        "not-a-time",
        "2020-01-01T00:00:00Z",
        "2099-01-01",
        "2099-01-01T00:00:00",
    ):
        resp = client.patch(f"/api/sessions/{sid}", json={"later": bad})
        assert resp.status_code == 400, bad
        assert resp.json()["detail"] == words.BAD_LATER_TIME


def test_archive_returns_409_while_checker_lander_or_agent_working(
    client: TestClient, tmp_path: Path
) -> None:
    made = client.post("/api/sessions", json={"workspace_path": str(tmp_path)}).json()
    sid = made["id"]
    work = client.app.state.work  # type: ignore[attr-defined]
    agent = client.app.state.agent  # type: ignore[attr-defined]
    live = work.live(sid)

    live.checking = Checking(
        checks=[ChosenCheck(id="c1", name="pytest", command="pytest")]
    )
    resp = client.patch(f"/api/sessions/{sid}", json={"archived": True})
    assert resp.status_code == 409
    assert resp.json()["detail"] == words.STOP_BEFORE_ARCHIVE
    live.checking = None

    for step in ("compare", "wait"):
        live.landing = WorkLanding(step=step, line="Busy")
        resp = client.patch(f"/api/sessions/{sid}", json={"archived": True})
        assert resp.status_code == 409
        assert resp.json()["detail"] == words.STOP_BEFORE_ARCHIVE
    live.landing = None

    agent._rt(sid).active_run_id = "run-1"
    resp = client.patch(f"/api/sessions/{sid}", json={"archived": True})
    assert resp.status_code == 409
    assert resp.json()["detail"] == words.STOP_BEFORE_ARCHIVE
    agent._rt(sid).active_run_id = None

    ok = client.patch(f"/api/sessions/{sid}", json={"archived": True})
    assert ok.status_code == 200
    assert ok.json()["archived_at"] is not None


def test_delete_undo_returns_409_during_goes_to_its_end(
    client: TestClient, tmp_path: Path
) -> None:
    made = client.post("/api/sessions", json={"workspace_path": str(tmp_path)}).json()
    sid = made["id"]
    work = client.app.state.work  # type: ignore[attr-defined]
    project = work.project_of(
        client.portal.call(client.app.state.db.get_session, sid)  # type: ignore[attr-defined]
    )

    for step in ("merge", "prove"):
        entry = _Entry(sid, WorkLanding(step=step, line="Finishing"))
        work.lander._lines[project] = [entry]
        resp = client.delete(f"/api/sessions/{sid}", params={"undo": "true"})
        assert resp.status_code == 409
        assert resp.json()["detail"] == words.MERGE_IN_PROGRESS
        assert client.get(f"/api/sessions/{sid}").status_code == 200
    work.lander._lines.pop(project, None)


def test_soft_deleted_hidden_on_all_routes_and_ws(
    client: TestClient, tmp_path: Path
) -> None:
    repo = make_repo(tmp_path / "repo")
    one = client.post("/api/sessions", json={"workspace_path": str(repo)}).json()
    two = client.post("/api/sessions", json={"workspace_path": str(repo)}).json()
    sid = one["id"]
    client.patch(f"/api/sessions/{two['id']}", json={"archived": True})

    async def seed_pending() -> None:
        db: Database = client.app.state.db  # type: ignore[attr-defined]
        await db.create_approval(
            ApprovalRequest(
                id="ap-1",
                session_id=sid,
                tool_call_id="tc-1",
                tool_name="run_command",
                summary="Run ls",
                arguments_json='{"command": "ls"}',
                command="ls",
                sandboxed=True,
                created_at=utc_now(),
            )
        )
        await db.create_question(
            UserQuestion(
                id="q-1",
                session_id=sid,
                tool_call_id="tc-2",
                question="Which one?",
                options=["A", "B"],
                allow_custom=True,
                created_at=utc_now(),
            )
        )

    assert client.portal is not None
    client.portal.call(seed_pending)

    assert len(client.get("/api/pending").json()["approvals"]) == 1
    assert len(client.get("/api/pending").json()["questions"]) == 1
    assert len(client.get("/api/projects").json()["projects"]) == 1

    deleted = client.delete(f"/api/sessions/{sid}", params={"undo": "true"}).json()
    assert deleted["deleted"] is True
    assert deleted["undo_until"]
    client.delete(f"/api/sessions/{two['id']}", params={"undo": "true"})

    listed = client.get("/api/sessions").json()
    assert listed["sessions"] == []
    assert listed["archived_count"] == 0
    assert client.get(f"/api/sessions/{sid}").status_code == 404
    assert client.patch(f"/api/sessions/{sid}", json={"pinned": True}).status_code == 404
    pending = client.get("/api/pending").json()
    assert pending["approvals"] == []
    assert pending["questions"] == []
    assert client.get("/api/projects").json()["projects"] == []
    assert client.post(f"/api/sessions/{sid}/do", json={"do": "stop"}).status_code == 404
    assert client.get(f"/api/sessions/{sid}/git").status_code == 404

    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(f"/ws/sessions/{sid}"):
            pass
    assert exc.value.code == 4404

    assert client.portal.call(client.app.state.db.get_session, sid) is None  # type: ignore[attr-defined]
    assert (
        client.portal.call(
            lambda: client.app.state.db.get_session(sid, include_deleted=True)  # type: ignore[attr-defined]
        )
        is not None
    )

    restored = client.post(f"/api/sessions/{sid}/undo-delete")
    assert restored.status_code == 200
    assert restored.json()["id"] == sid
    assert client.get(f"/api/sessions/{sid}").status_code == 200
    assert len(client.get("/api/projects").json()["projects"]) == 1


def test_undo_delete_prechecks_copy_and_preserves_work_record(
    client: TestClient, tmp_path: Path
) -> None:
    repo = make_repo(tmp_path / "repo")
    made = client.post(
        "/api/sessions", json={"workspace_path": str(repo), "own_copy": True}
    ).json()
    sid = made["id"]
    copy = Path(made["workspace_path"])
    work = client.app.state.work  # type: ignore[attr-defined]
    record = work.record_of(sid)
    assert record is not None
    record.touched = ["a.txt"]
    record.proven = "deadbeef"
    record.facts = Facts(branch="hyg/kept-work")
    project = record.project

    # Uncommitted file triggers `kept` without removing the copy.
    (copy / "a.txt").write_text("changed\n")
    gone = client.delete(f"/api/sessions/{sid}", params={"undo": "true"}).json()
    assert gone["deleted"] is True
    assert "uncommitted" in gone["kept"]
    assert copy.exists()
    assert sid in work._paused
    assert sid in work._records
    assert sid not in work.records_in(project)

    restored = client.post(f"/api/sessions/{sid}/undo-delete")
    assert restored.status_code == 200
    assert restored.json()["branch"] == "hyg/kept-work"
    assert sid not in work._paused
    assert work.record_of(sid) is record
    assert record.touched == ["a.txt"]
    assert record.proven == "deadbeef"

    # Ignored-only file triggers `note` without moving copy to Trash before purge.
    (copy / "a.txt").write_text("".join(f"line {n}\n" for n in range(1, 21)))
    (copy / "build").mkdir()
    (copy / "build" / "notes").write_text("only here\n")
    gone = client.delete(f"/api/sessions/{sid}", params={"undo": "true"}).json()
    assert gone["deleted"] is True
    assert "kept" not in gone
    assert gone["note"] == words.copy_in_trash("build/notes")
    assert copy.exists()
    assert client.post(f"/api/sessions/{sid}/undo-delete").status_code == 200
    assert copy.exists()


@pytest.mark.parametrize("undo", [False, True])
def test_removed_sessions_need_no_work_at_shutdown(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, undo: bool,
) -> None:
    monkeypatch.setattr(main, "UNDO_DELETE_SECONDS", 0.05)
    state = client.app.state  # type: ignore[attr-defined]
    sid = client.post("/api/sessions", json={"workspace_path": str(tmp_path)}).json()["id"]
    assert client.delete(f"/api/sessions/{sid}", params={"undo": undo}).is_success
    assert client.portal is not None
    deadline = time.monotonic() + 4
    while (sid in state.work.records or sid in state.agent._runtimes) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert sid not in state.work.records
    assert sid not in state.agent._runtimes
    assert sid not in state.work._steps


def test_delayed_purge_removes_copy_snapshots_and_broadcasts_new_kept(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main, "UNDO_DELETE_SECONDS", 0.1)
    repo = make_repo(tmp_path / "repo")
    made = client.post(
        "/api/sessions", json={"workspace_path": str(repo), "own_copy": True}
    ).json()
    sid = made["id"]
    copy = Path(made["workspace_path"])
    assert client.portal is not None
    client.portal.call(git_work.take_snapshot, str(repo), sid, "m1")
    assert f"refs/hypergravity/{sid}/m1" in git(repo, "for-each-ref", "--format=%(refname)")

    resp = client.delete(f"/api/sessions/{sid}", params={"undo": "true"}).json()
    assert resp["deleted"] is True and "kept" not in resp

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        found = client.portal.call(
            lambda: client.app.state.db.get_session(sid, include_deleted=True)  # type: ignore[attr-defined]
        )
        if found is None and not copy.exists():
            break
        time.sleep(0.05)

    assert not copy.exists()
    assert f"refs/hypergravity/{sid}/m1" not in git(repo, "for-each-ref", "--format=%(refname)")
    assert (
        client.portal.call(
            lambda: client.app.state.db.get_session(sid, include_deleted=True)  # type: ignore[attr-defined]
        )
        is None
    )
    restore = client.post(f"/api/sessions/{sid}/undo-delete")
    assert restore.status_code == 404
    assert restore.json()["detail"] == words.CANNOT_RESTORE_SESSION

    # If remove_copy fails later during purge, connected sessions hear `session_purged`.
    sibling = client.post("/api/sessions", json={"workspace_path": str(repo)}).json()
    doomed = client.post(
        "/api/sessions", json={"workspace_path": str(repo), "own_copy": True}
    ).json()

    async def fail_remove(*args: object, **kwargs: object) -> None:
        return None

    monkeypatch.setattr(main, "remove_copy", fail_remove)
    with client.websocket_connect(f"/ws/sessions/{sibling['id']}") as ws:
        client.delete(f"/api/sessions/{doomed['id']}", params={"undo": "true"})
        event = ws.receive_json()
        assert event["type"] == "session_purged"
        assert event["session_id"] == doomed["id"]
        assert doomed["workspace_path"] in event["kept"]


def test_startup_purge_removes_copy_snapshots_and_row(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    db_path = tmp_path / "home" / "shared.db"
    with TestClient(_make_app(tmp_path, db_path)) as c1:
        c1.headers["Authorization"] = f"Bearer {KEY}"
        made = c1.post(
            "/api/sessions", json={"workspace_path": str(repo), "own_copy": True}
        ).json()
        sid = made["id"]
        copy = Path(made["workspace_path"])
        assert c1.portal is not None
        c1.portal.call(git_work.take_snapshot, str(repo), sid, "m1")
        c1.portal.call(c1.app.state.db.soft_delete_session, sid, utc_now())  # type: ignore[attr-defined]
        assert copy.exists()

    with TestClient(_make_app(tmp_path, db_path)) as c2:
        assert c2.portal is not None
        assert (
            c2.portal.call(
                lambda: c2.app.state.db.get_session(sid, include_deleted=True)  # type: ignore[attr-defined]
            )
            is None
        )
    assert not copy.exists()
    assert f"refs/hypergravity/{sid}/m1" not in git(repo, "for-each-ref", "--format=%(refname)")


def test_auto_wake_and_user_message_clear_later_and_archived(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(work_steps, "_LOOK_EVERY", 0.05)
    made = client.post("/api/sessions", json={"workspace_path": str(tmp_path)}).json()
    sid = made["id"]
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    work = client.app.state.work  # type: ignore[attr-defined]
    assert client.portal is not None

    # User message clears both later_until and archived_at.
    client.patch(f"/api/sessions/{sid}", json={"later": "needs_you", "archived": True})

    async def send_user_message() -> None:
        await db.add_message(
            ChatMessage(
                id=str(uuid.uuid4()),
                session_id=sid,
                role="user",
                content="Hello",
                created_at=utc_now(),
            )
        )

    client.portal.call(send_user_message)
    after_msg = client.get(f"/api/sessions/{sid}").json()["session"]
    assert after_msg["later_until"] is None
    assert after_msg["archived_at"] is None

    # Entering needs_you clears later_until even with no open WebSocket listener.
    client.patch(f"/api/sessions/{sid}", json={"later": "needs_you"})

    async def enter_needs_you() -> None:
        await db.begin_run(sid, utc_now())
        await db.end_run(sid, "error", "Failed.")
        work.tell(sid)
        for _ in range(100):
            s = await db.get_session(sid)
            if s is not None and s.later_until is None:
                return
            await asyncio.sleep(0.02)

    client.portal.call(enter_needs_you)
    assert client.get(f"/api/sessions/{sid}").json()["session"]["later_until"] is None

    # Snoozing a session that is already needs_you keeps it snoozed until a new event.
    client.patch(f"/api/sessions/{sid}", json={"later": "needs_you"})
    assert client.get(f"/api/sessions/{sid}").json()["session"]["later_until"] == "needs_you"

    async def retell() -> None:
        work.tell(sid)
        await asyncio.sleep(0.15)

    client.portal.call(retell)
    assert client.get(f"/api/sessions/{sid}").json()["session"]["later_until"] == "needs_you"

    # Expired later_until timestamp is cleared by WorkSteps._watch_the_clock.
    past = (datetime.now(UTC) - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    client.portal.call(lambda: db.update_session(sid, later_until=past))

    async def restart_clock_and_wait() -> None:
        steps = client.app.state.steps  # type: ignore[attr-defined]
        await steps.close()
        await steps.start()
        for _ in range(100):
            s = await db.get_session(sid)
            if s is not None and s.later_until is None:
                return
            await asyncio.sleep(0.02)

    client.portal.call(restart_clock_and_wait)
    assert client.get(f"/api/sessions/{sid}").json()["session"]["later_until"] is None


def test_bare_delete_remains_immediate(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    made = client.post(
        "/api/sessions", json={"workspace_path": str(repo), "own_copy": True}
    ).json()
    sid = made["id"]
    copy = Path(made["workspace_path"])
    assert client.portal is not None
    client.portal.call(git_work.take_snapshot, str(repo), sid, "m1")

    gone = client.delete(f"/api/sessions/{sid}").json()
    assert gone == {"deleted": True}
    assert not copy.exists()
    assert f"refs/hypergravity/{sid}/m1" not in git(repo, "for-each-ref", "--format=%(refname)")
    assert (
        client.portal.call(
            lambda: client.app.state.db.get_session(sid, include_deleted=True)  # type: ignore[attr-defined]
        )
        is None
    )
    restore = client.post(f"/api/sessions/{sid}/undo-delete")
    assert restore.status_code == 404
    assert restore.json()["detail"] == words.CANNOT_RESTORE_SESSION


def test_bare_delete_leaves_soft_deleted_session_intact(
    client: TestClient, tmp_path: Path
) -> None:
    repo = make_repo(tmp_path / "repo")
    made = client.post(
        "/api/sessions", json={"workspace_path": str(repo), "own_copy": True}
    ).json()
    sid = made["id"]
    copy = Path(made["workspace_path"])
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    assert client.portal is not None
    client.portal.call(git_work.take_snapshot, str(repo), sid, "m1")

    assert client.delete(f"/api/sessions/{sid}", params={"undo": "true"}).status_code == 200
    assert client.delete(f"/api/sessions/{sid}").status_code == 404
    assert client.portal.call(lambda: db.get_session(sid, include_deleted=True)) is not None
    assert client.portal.call(lambda: db.delete_session(sid, only_live=True)) is False
    assert copy.exists()
    assert f"refs/hypergravity/{sid}/m1" in git(repo, "for-each-ref", "--format=%(refname)")
    assert client.post(f"/api/sessions/{sid}/undo-delete").status_code == 200


def test_archive_returns_409_while_active_agent_waits_for_approval(
    client: TestClient, tmp_path: Path
) -> None:
    made = client.post("/api/sessions", json={"workspace_path": str(tmp_path)}).json()
    sid = made["id"]
    agent = client.app.state.agent  # type: ignore[attr-defined]
    work = client.app.state.work  # type: ignore[attr-defined]
    approval = ApprovalRequest(
        id="ap-live",
        session_id=sid,
        tool_call_id="tc-1",
        tool_name="run_command",
        summary="Run ls",
        arguments_json='{"command": "ls"}',
        command="ls",
        sandboxed=True,
        created_at=utc_now(),
    )
    assert client.portal is not None

    async def set_waiting() -> None:
        agent._rt(sid).active_run_id = "run-wait"
        await agent.wait_for_approval(approval, run_id="run-wait")
        work.live(sid).asking[approval.id] = (
            WorkAsks(kind="approval", id=approval.id),
            "Waiting to run `ls`",
            False,
        )

    client.portal.call(set_waiting)
    try:
        shown = client.get(f"/api/sessions/{sid}").json()["session"]
        assert shown["is_active"] is True
        assert shown["work"]["state"] == "needs_you"
        resp = client.patch(f"/api/sessions/{sid}", json={"archived": True})
        assert resp.status_code == 409
        assert resp.json()["detail"] == words.STOP_BEFORE_ARCHIVE
        assert client.get(f"/api/sessions/{sid}").json()["session"]["archived_at"] is None
    finally:
        agent.approvals.cancel_for_session(sid)
        agent._rt(sid).active_run_id = None
        work.live(sid).asking.pop(approval.id, None)


def test_purge_failure_after_file_removal_blocks_undo_delete(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main, "UNDO_DELETE_SECONDS", 0.05)
    repo = make_repo(tmp_path / "repo")
    made = client.post(
        "/api/sessions", json={"workspace_path": str(repo), "own_copy": True}
    ).json()
    sid = made["id"]
    copy = Path(made["workspace_path"])
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    assert client.portal is not None
    client.portal.call(git_work.take_snapshot, str(repo), sid, "m1")

    async def fail_delete(*args: object, **kwargs: object) -> bool:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(db, "delete_session", fail_delete)
    assert client.delete(f"/api/sessions/{sid}", params={"undo": "true"}).status_code == 200

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if not copy.exists() and not client.app.state.active_purges:  # type: ignore[attr-defined]
            break
        time.sleep(0.02)

    assert not copy.exists()
    assert sid in client.app.state.purging_sessions  # type: ignore[attr-defined]
    assert sid not in client.app.state.delete_tokens  # type: ignore[attr-defined]
    assert client.portal.call(lambda: db.get_session(sid, include_deleted=True)) is not None
    restore = client.post(f"/api/sessions/{sid}/undo-delete")
    assert restore.status_code == 404
    assert restore.json()["detail"] == words.CANNOT_RESTORE_SESSION
    assert client.portal.call(db.get_session, sid) is None


def test_delete_undo_rechecks_goes_to_its_end_and_blocks_paused_step(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = client.post("/api/sessions", json={"workspace_path": str(tmp_path)}).json()
    sid = made["id"]
    work = client.app.state.work  # type: ignore[attr-defined]
    steps = client.app.state.steps  # type: ignore[attr-defined]
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    assert client.portal is not None

    agent = client.app.state.agent  # type: ignore[attr-defined]
    stop_calls: list[str] = []
    real_stop = agent.stop

    async def spy_stop(session_id: str, **kwargs: Any) -> None:
        stop_calls.append(session_id)
        await real_stop(session_id, **kwargs)

    async def enter_merge(session_id: str) -> None:
        work.live(session_id).landing = WorkLanding(step="merge", line="Merging")

    monkeypatch.setattr(agent, "stop", spy_stop)
    monkeypatch.setattr(work.checker, "stop", enter_merge)
    resp = client.delete(f"/api/sessions/{sid}", params={"undo": "true"})
    assert resp.status_code == 409
    assert resp.json()["detail"] == words.MERGE_IN_PROGRESS
    assert stop_calls == []
    assert client.get(f"/api/sessions/{sid}").status_code == 200
    assert not work.is_paused(sid)
    work.live(sid).landing = None

    client.portal.call(work.pause, sid)
    session = client.portal.call(db.get_session, sid)
    with pytest.raises(StepRefused, match=words.NOT_OFFERED):
        client.portal.call(lambda: steps.do(session, StepRequest(do="land"), rights="all"))
    assert client.portal.call(work._look_now, sid) is None


async def test_superseded_precheck_does_not_overwrite_or_report_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path)
    entered = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def slow_precheck(session: Any) -> tuple[str | None, str | None]:
        nonlocal calls
        calls += 1
        if calls == 1:
            entered.set()
            await release.wait()
        return None, None

    monkeypatch.setattr(main, "_precheck_copy", slow_precheck)
    async with app.router.lifespan_context(app):
        headers = {"Authorization": f"Bearer {KEY}"}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers=headers,
        ) as ac:
            made = (
                await ac.post("/api/sessions", json={"workspace_path": str(tmp_path)})
            ).json()
            sid = made["id"]
            first = asyncio.create_task(
                ac.delete(f"/api/sessions/{sid}", params={"undo": "true"})
            )
            await asyncio.wait_for(entered.wait(), timeout=2.0)

            assert (await ac.post(f"/api/sessions/{sid}/undo-delete")).status_code == 200
            second = await ac.delete(f"/api/sessions/{sid}", params={"undo": "true"})
            assert second.status_code == 200
            second_task = app.state.pending_purges[sid]

            release.set()
            first_resp = await first
            assert first_resp.status_code == 409
            assert first_resp.json()["detail"] == words.NOT_OFFERED
            assert app.state.pending_purges[sid] is second_task


def test_patch_later_survives_in_flight_tell_and_baseline_none(
    client: TestClient, tmp_path: Path
) -> None:
    made = client.post("/api/sessions", json={"workspace_path": str(tmp_path)}).json()
    sid = made["id"]
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    work = client.app.state.work  # type: ignore[attr-defined]
    assert client.portal is not None

    with client.websocket_connect(f"/ws/sessions/{sid}"):

        async def trigger_in_flight_tell() -> None:
            await db.begin_run(sid, utc_now())
            await db.end_run(sid, "error", "Boom.")
            work.tell(sid)

        assert work.live(sid).last_work_state is None
        client.portal.call(trigger_in_flight_tell)
        resp = client.patch(f"/api/sessions/{sid}", json={"later": "needs_you"})
        assert resp.status_code == 200
        assert resp.json()["later_until"] == "needs_you"
        client.portal.call(asyncio.sleep, 0.15)
        assert client.portal.call(db.get_session, sid).later_until == "needs_you"

        work.live(sid).last_work_state = None
        client.portal.call(work.tell, sid)
        client.portal.call(asyncio.sleep, 0.15)
        assert client.portal.call(db.get_session, sid).later_until == "needs_you"


def test_paused_and_startup_deleted_sessions_skipped_by_requests_and_watch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    db_path = tmp_path / "home" / "req.db"
    with TestClient(_make_app(tmp_path, db_path)) as c1:
        c1.headers["Authorization"] = f"Bearer {KEY}"
        made = c1.post("/api/sessions", json={"workspace_path": str(repo)}).json()
        sid = made["id"]
        work = c1.app.state.work  # type: ignore[attr-defined]
        record = work.record_of(sid)
        assert record is not None
        record.facts = Facts(
            is_repo=True,
            branch="hyg/pr",
            target="main",
            remote="github.com/a/b",
            commits=1,
            unpushed=0,
            open_files=0,
            takes_requests=True,
            landed=Landed(state="open"),
        )
        assert c1.portal is not None
        c1.portal.call(work.save, sid)
        assert sid in work.records
        nxt = work.requests._next()
        assert nxt is not None and nxt[1] == sid

        assert c1.delete(f"/api/sessions/{sid}", params={"undo": "true"}).status_code == 200
        assert sid not in work.records
        assert work.requests._next() is None

        assert c1.post(f"/api/sessions/{sid}/undo-delete").status_code == 200
        assert sid in work.records
        c1.portal.call(c1.app.state.db.soft_delete_session, sid, utc_now())  # type: ignore[attr-defined]

    seen_during_startup: list[tuple[bool, bool]] = []
    real_purge = main._purge_session

    async def inspect_purge(app: Any, session_id: str, **kwargs: Any) -> Any:
        seen_during_startup.append(
            (app.state.work.is_paused(session_id), session_id in app.state.work.records)
        )
        return await real_purge(app, session_id, **kwargs)

    monkeypatch.setattr(main, "_purge_session", inspect_purge)
    with TestClient(_make_app(tmp_path, db_path)):
        pass
    assert seen_during_startup == [(True, False)]


def test_soft_deleted_hidden_from_sibling_clash_immediately(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    one = client.post("/api/sessions", json={"workspace_path": str(repo)}).json()
    two = client.post("/api/sessions", json={"workspace_path": str(repo)}).json()
    aid, bid = one["id"], two["id"]
    work = client.app.state.work  # type: ignore[attr-defined]
    monkeypatch.setattr(work._engine, "_program", Path(__file__))

    async def noop_watch(*args: object, **kwargs: object) -> None:
        return None

    monkeypatch.setattr(work._engine, "watch", noop_watch)
    monkeypatch.setattr(work.clashes, "compare_later", lambda *args: None)
    rec_a = work.record_of(aid)
    assert rec_a is not None
    rec_a.facts = Facts(files=1, paths=["a.txt"])
    rec_a.others = [OtherWork(id=bid, files=["a.txt"], kind="lines")]
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    assert client.portal is not None

    async def mark_completed() -> None:
        await db.begin_run(aid, utc_now())
        await db.end_run(aid, "completed")

    client.portal.call(mark_completed)

    def clash_ids() -> list[str]:
        rows = client.get("/api/sessions").json()["sessions"]
        row_a = next(row for row in rows if row["id"] == aid)
        return [entry["id"] for entry in row_a["work"]["clash"]["with"]]

    assert clash_ids() == [bid]
    assert client.delete(f"/api/sessions/{bid}", params={"undo": "true"}).status_code == 200
    assert clash_ids() == []
    assert client.post(f"/api/sessions/{bid}/undo-delete").status_code == 200
    assert clash_ids() == [bid]


async def test_handle_user_message_does_not_mutate_soft_deleted_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    app = _make_app(tmp_path)
    async with app.router.lifespan_context(app):
        headers = {"Authorization": f"Bearer {KEY}"}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers=headers,
        ) as ac:
            db: Database = app.state.db
            agent = app.state.agent
            work = app.state.work

            # Direct add_message on a soft-deleted session inserts nothing and keeps org fields.
            made = (await ac.post("/api/sessions", json={"workspace_path": str(repo)})).json()
            sid = made["id"]
            await ac.patch(f"/api/sessions/{sid}", json={"later": "needs_you", "archived": True})
            await db.soft_delete_session(sid, utc_now())
            msg = ChatMessage(
                id="msg-deleted",
                session_id=sid,
                role="user",
                content="Should not land",
                created_at=utc_now(),
            )
            assert await db.add_message(msg) is None
            assert await db.list_messages(sid) == []
            restored = (await ac.post(f"/api/sessions/{sid}/undo-delete")).json()
            assert restored["later_until"] == "needs_you"
            assert restored["archived_at"] is not None

            # Paused before_message leaves WorkRecord intact.
            rec = work.record_of(sid)
            assert rec is not None
            rec.seen = False
            rec.not_landed = "Earlier problem"
            work.pause(sid)
            await work.before_message(
                await db.get_session(sid),  # type: ignore[arg-type]
                begins_run=True,
            )
            assert rec.seen is False
            assert rec.not_landed == "Earlier problem"
            work.resume(sid)

            # In-flight handle_user_message suspended in made_ready is stopped cleanly on undo-delete.
            entered = asyncio.Event()
            release = asyncio.Event()

            async def paused_made_ready(session: Any) -> Any:
                entered.set()
                await release.wait()
                return session

            monkeypatch.setattr(work.lander, "made_ready", paused_made_ready)
            msg_task = asyncio.create_task(agent.handle_user_message(sid, "Late message"))
            await asyncio.wait_for(entered.wait(), timeout=2.0)

            deleted = await ac.delete(f"/api/sessions/{sid}", params={"undo": "true"})
            assert deleted.status_code == 200
            release.set()
            await asyncio.wait_for(msg_task, timeout=2.0)
            active_task = agent._rt(sid).active_task
            if active_task is not None:
                await asyncio.wait_for(active_task, timeout=2.0)

            restored = (await ac.post(f"/api/sessions/{sid}/undo-delete")).json()
            assert restored["later_until"] == "needs_you"
            assert restored["archived_at"] is not None
            assert await db.list_messages(sid) == []
            assert rec.seen is False
            assert rec.not_landed == "Earlier problem"
            assert restored["active_state"] == "idle"
            assert restored["last_run"] is None or restored["last_run"]["outcome"] == "stopped"


async def test_clear_later_preserves_concurrent_resnooze(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path)
    async with app.router.lifespan_context(app):
        db: Database = app.state.db
        work = app.state.work
        made = await db.create_session(
            title="Snoozed",
            workspace_path=str(tmp_path),
            agent_id="claude",
            model_id="default",
        )
        await work.created(made)
        sid = made.id
        old_until = (datetime.now(UTC) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        new_until = (datetime.now(UTC) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

        await db.update_session(sid, later_until=new_until)
        work.track_later(sid)
        assert await db.clear_later(sid, expected_until=old_until) is None
        assert await work.wake_later(sid, expected_until=old_until) is None
        assert (await db.get_session(sid)).later_until == new_until  # type: ignore[union-attr]
        assert sid in work._later_sessions

        # Concurrent re-snooze between get_session and clear_later in tell() stays intact.
        await db.update_session(sid, later_until="needs_you")
        await db.begin_run(sid, utc_now())
        await db.end_run(sid, "error", "Failed.")
        work.live(sid).last_work_state = "done"
        work.live(sid).last_work_event = "prev"
        work.track_later(sid)

        real_clear = db.clear_later
        called = False

        async def resnooze_then_clear(target_id: str, *, expected_until: str) -> Any:
            nonlocal called
            if target_id == sid and expected_until == "needs_you":
                called = True
                await db.update_session(sid, later_until=new_until)
            return await real_clear(target_id, expected_until=expected_until)

        monkeypatch.setattr(db, "clear_later", resnooze_then_clear)
        work.tell(sid)
        await asyncio.sleep(0.15)
        assert called is True
        assert (await db.get_session(sid)).later_until == new_until  # type: ignore[union-attr]
        assert sid in work._later_sessions


async def test_delete_undo_schedules_purge_before_precheck_and_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main, "UNDO_DELETE_SECONDS", 0.25)
    monkeypatch.setattr(main, "UNDO_PURGE_RETRY_SECONDS", 0.05)
    app = _make_app(tmp_path)
    async with app.router.lifespan_context(app):
        headers = {"Authorization": f"Bearer {KEY}"}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers=headers,
        ) as ac:
            db: Database = app.state.db

            # Cancelled request during _precheck_copy still leaves a scheduled purge task.
            one = (await ac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()
            sid1 = one["id"]
            entered = asyncio.Event()
            release = asyncio.Event()

            async def slow_precheck(session: Any) -> tuple[str | None, str | None]:
                entered.set()
                await release.wait()
                return None, None

            monkeypatch.setattr(main, "_precheck_copy", slow_precheck)
            delete_task = asyncio.create_task(
                ac.delete(f"/api/sessions/{sid1}", params={"undo": "true"})
            )
            await asyncio.wait_for(entered.wait(), timeout=2.0)
            assert sid1 in app.state.pending_purges
            delete_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await delete_task
            release.set()

            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if await db.get_session(sid1, include_deleted=True) is None:
                    break
                await asyncio.sleep(0.02)
            assert await db.get_session(sid1, include_deleted=True) is None
            assert sid1 not in app.state.delete_tokens

            # Slow _precheck_copy shares the deadline with undo_until instead of resetting 10 s.
            monkeypatch.setattr(main, "UNDO_DELETE_SECONDS", 0.35)

            purge_started = asyncio.Event()
            finish_purge = asyncio.Event()
            purge = main._purge_session

            async def held_purge(*args: Any, **kwargs: Any) -> None:
                purge_started.set()
                await finish_purge.wait()
                await purge(*args, **kwargs)

            async def timed_precheck(session: Any) -> tuple[str | None, str | None]:
                await asyncio.wait_for(purge_started.wait(), timeout=5)
                return None, None

            monkeypatch.setattr(main, "_precheck_copy", timed_precheck)
            two = (await ac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()
            sid2 = two["id"]
            with monkeypatch.context() as hold:
                hold.setattr(main, "_purge_session", held_purge)
                try:
                    resp = await ac.delete(f"/api/sessions/{sid2}", params={"undo": "true"})
                    assert resp.status_code == 200
                    task = app.state.pending_purges[sid2]
                finally:
                    finish_purge.set()
                await asyncio.wait_for(task, timeout=5)
            assert await db.get_session(sid2, include_deleted=True) is None

            # Transient pre-removal DB error retries and finishes purging.
            monkeypatch.setattr(main, "UNDO_DELETE_SECONDS", 0.1)

            async def noop_precheck(session: Any) -> tuple[str | None, str | None]:
                return None, None

            monkeypatch.setattr(main, "_precheck_copy", noop_precheck)
            three = (await ac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()
            sid3 = three["id"]
            real_is_deleted = db.is_soft_deleted
            attempts = 0

            async def flaky_is_deleted(target_id: str) -> bool:
                nonlocal attempts
                if target_id == sid3 and sid3 in app.state.purging_sessions and attempts < 1:
                    attempts += 1
                    raise sqlite3.OperationalError("database is locked")
                return await real_is_deleted(target_id)

            monkeypatch.setattr(db, "is_soft_deleted", flaky_is_deleted)
            assert (await ac.delete(f"/api/sessions/{sid3}", params={"undo": "true"})).status_code == 200

            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if await db.get_session(sid3, include_deleted=True) is None:
                    break
                await asyncio.sleep(0.02)
            assert attempts == 1
            assert await db.get_session(sid3, include_deleted=True) is None
            assert sid3 not in app.state.purging_sessions
            assert sid3 not in app.state.delete_tokens


def test_remove_session_files_forgets_snapshots_when_copy_missing_or_fails(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil

    repo = make_repo(tmp_path / "repo")
    assert client.portal is not None

    # External copy deletion still forgets snapshots cleanly.
    one = client.post(
        "/api/sessions", json={"workspace_path": str(repo), "own_copy": True}
    ).json()
    sid1 = one["id"]
    copy1 = Path(one["workspace_path"])
    client.portal.call(git_work.take_snapshot, str(repo), sid1, "m1")
    shutil.rmtree(copy1)
    assert client.portal.call(git_work.why_keep_copy, str(copy1)) is None
    gone1 = client.delete(f"/api/sessions/{sid1}").json()
    assert gone1 == {"deleted": True}
    assert f"refs/hypergravity/{sid1}/m1" not in git(repo, "for-each-ref", "--format=%(refname)")

    # GitProblem during remove_copy still forgets snapshots and reports kept.
    two = client.post(
        "/api/sessions", json={"workspace_path": str(repo), "own_copy": True}
    ).json()
    sid2 = two["id"]
    copy2 = Path(two["workspace_path"])
    client.portal.call(git_work.take_snapshot, str(repo), sid2, "m1")

    async def boom_remove(*args: object, **kwargs: object) -> Any:
        raise GitProblem("remove timed out")

    monkeypatch.setattr(main, "remove_copy", boom_remove)
    gone2 = client.delete(f"/api/sessions/{sid2}").json()
    assert gone2["deleted"] is True
    assert str(copy2) in gone2["kept"]
    assert f"refs/hypergravity/{sid2}/m1" not in git(repo, "for-each-ref", "--format=%(refname)")


async def test_delete_undo_pauses_before_agent_stop_preserving_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path)
    async with app.router.lifespan_context(app):
        headers = {"Authorization": f"Bearer {KEY}"}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers=headers,
        ) as ac:
            made = (await ac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()
            sid = made["id"]
            db: Database = app.state.db
            work = app.state.work
            agent = app.state.agent

            await ac.patch(f"/api/sessions/{sid}", json={"later": "needs_you"})
            rec = work.record_of(sid)
            assert rec is not None
            rec.run_files = 1
            work.live(sid).last_work_state = "working"

            async def slow_stop(session_id: str, **kwargs: Any) -> None:
                await db.begin_run(session_id, utc_now())
                last_run = await db.end_run(session_id, "stopped")
                await agent.broadcaster.broadcast(
                    session_id,
                    {
                        "type": "status",
                        "state": "idle",
                        "detail": "Stopped",
                        "started_at": None,
                        "last_run": last_run.model_dump() if last_run else None,
                    },
                )
                await asyncio.sleep(0.15)

            monkeypatch.setattr(agent, "stop", slow_stop)
            assert (await ac.delete(f"/api/sessions/{sid}", params={"undo": "true"})).status_code == 200
            restored = (await ac.post(f"/api/sessions/{sid}/undo-delete")).json()
            assert restored["later_until"] == "needs_you"


async def test_patch_archive_serializes_with_steps_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path)
    async with app.router.lifespan_context(app):
        headers = {"Authorization": f"Bearer {KEY}"}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers=headers,
        ) as ac:
            made = (await ac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()
            sid = made["id"]
            work = app.state.work
            steps = app.state.steps
            db: Database = app.state.db

            # Archive waits on steps.lock_for and sees landing started under the lock.
            async with steps.lock_for(sid):
                patch_task = asyncio.create_task(
                    ac.patch(f"/api/sessions/{sid}", json={"archived": True})
                )
                await asyncio.sleep(0.05)
                assert not patch_task.done()
                work.live(sid).landing = WorkLanding(step="compare", line="Comparing")
            resp = await patch_task
            assert resp.status_code == 409
            assert resp.json()["detail"] == words.STOP_BEFORE_ARCHIVE
            work.live(sid).landing = None

            # Failed concurrent PATCH later does not clobber a newer successful snooze baseline.
            first_entered = asyncio.Event()
            release_first = asyncio.Event()
            real_update = db.update_session
            future1 = (datetime.now(UTC) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
            future2 = (datetime.now(UTC) + timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M:%SZ")

            async def failing_first_update(target_id: str, **kwargs: Any) -> Any:
                if target_id == sid and kwargs.get("later_until") == future1:
                    first_entered.set()
                    await release_first.wait()
                    raise sqlite3.OperationalError("boom")
                return await real_update(target_id, **kwargs)

            monkeypatch.setattr(db, "update_session", failing_first_update)
            p1 = asyncio.create_task(ac.patch(f"/api/sessions/{sid}", json={"later": future1}))
            await asyncio.wait_for(first_entered.wait(), timeout=2.0)
            p2 = asyncio.create_task(ac.patch(f"/api/sessions/{sid}", json={"later": future2}))
            await asyncio.sleep(0.05)
            assert not p2.done()
            release_first.set()
            with pytest.raises(sqlite3.OperationalError):
                await p1
            assert (await p2).status_code == 200
            assert (await db.get_session(sid)).later_until == future2  # type: ignore[union-attr]
            assert sid in work._later_sessions


async def test_look_now_stops_when_paused_during_turn_or_engine_ask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path)
    async with app.router.lifespan_context(app):
        db: Database = app.state.db
        work = app.state.work
        made = await db.create_session(
            title="Paused look",
            workspace_path=str(tmp_path),
            agent_id="claude",
            model_id="default",
        )
        sid = made.id
        rec = work.record_of(sid)
        assert rec is None
        await work.created(made)
        rec = work.record_of(sid)
        assert rec is not None
        rec.seen = True
        await work.save(sid)
        monkeypatch.setattr(work._engine, "_program", Path(__file__))

        asked_count = 0

        async def fake_ask(what: str, **kwargs: Any) -> dict[str, Any]:
            nonlocal asked_count
            asked_count += 1
            work.pause(sid)
            return {
                "is_repo": True,
                "project": str(tmp_path),
                "files": [{"path": "a.txt"}],
                "more_files": 0,
                "landed": {"state": "open", "is_complete": True},
            }

        monkeypatch.setattr(work._engine, "ask", fake_ask)

        # Pausing while waiting for turn() skips engine.ask completely.
        async with work.turn(rec.project or rec.folder):
            look_task = asyncio.create_task(work._look_now(sid))
            await asyncio.sleep(0.05)
            work.pause(sid)
        assert await look_task is None
        assert asked_count == 0
        work.resume(sid)

        # Pausing while awaiting engine.ask("facts") does not mutate record.
        assert await work._look_now(sid) is None
        assert asked_count == 1
        assert rec.facts is None
        assert rec.seen is True


async def test_empty_later_queue_waits_for_a_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(work_steps, "_LOOK_EVERY", 0.05)
    app = _make_app(tmp_path)
    async with app.router.lifespan_context(app):
        db = app.state.db
        steps = app.state.steps
        await steps.close()
        made = await db.create_session(title="Clock", workspace_path=str(tmp_path), agent_id="claude", model_id="default")
        reads = 0
        waiting = db.sessions_waiting_later

        async def counted() -> list[tuple[str, str]]:
            nonlocal reads
            reads += 1
            return await waiting()

        monkeypatch.setattr(db, "sessions_waiting_later", counted)
        await steps.start()
        await asyncio.sleep(0.2)
        assert reads == 1
        past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
        await db.update_session(made.id, later_until=past)
        async with asyncio.timeout(3):
            while (await db.get_session(made.id)).later_until is not None:
                await asyncio.sleep(0.02)
        assert reads >= 2


async def test_watch_the_clock_survives_transient_sessions_waiting_later_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(work_steps, "_LOOK_EVERY", 0.05)
    app = _make_app(tmp_path)
    async with app.router.lifespan_context(app):
        db: Database = app.state.db
        steps = app.state.steps
        made = await db.create_session(
            title="Clock",
            workspace_path=str(tmp_path),
            agent_id="claude",
            model_id="default",
        )
        sid = made.id
        past = (datetime.now(UTC) - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        await db.update_session(sid, later_until=past)

        real_waiting = db.sessions_waiting_later
        calls = 0

        async def flaky_waiting() -> list[tuple[str, str]]:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise sqlite3.OperationalError("database is locked")
            return await real_waiting()

        monkeypatch.setattr(db, "sessions_waiting_later", flaky_waiting)
        await steps.close()
        await steps.start()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            session = await db.get_session(sid)
            if session is not None and session.later_until is None:
                break
            await asyncio.sleep(0.02)
        assert calls >= 2
        assert (await db.get_session(sid)).later_until is None  # type: ignore[union-attr]


def test_purge_failure_after_row_deletion_clears_purging_and_delete_tokens(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main, "UNDO_DELETE_SECONDS", 0.05)
    made = client.post("/api/sessions", json={"workspace_path": str(tmp_path)}).json()
    sid = made["id"]
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    notifications = client.app.state.notifications  # type: ignore[attr-defined]
    assert client.portal is not None

    async def fail_notify(target_id: str) -> None:
        if target_id == sid:
            raise RuntimeError("post-delete notification failed")

    monkeypatch.setattr(notifications, "on_session_deleted", fail_notify)
    assert client.delete(f"/api/sessions/{sid}", params={"undo": "true"}).status_code == 200

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if (
            sid not in client.app.state.pending_purges  # type: ignore[attr-defined]
            and not client.app.state.active_purges  # type: ignore[attr-defined]
        ):
            break
        time.sleep(0.02)

    assert client.portal.call(lambda: db.get_session(sid, include_deleted=True)) is None
    assert sid not in client.app.state.purging_sessions  # type: ignore[attr-defined]
    assert sid not in client.app.state.delete_tokens  # type: ignore[attr-defined]
