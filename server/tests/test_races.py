"""Side-by-side races and the global `/ws/events` stream."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import time
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from hypergravity_server import git_work, words
from hypergravity_server.agents.checks import AgentInfo
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.files.hiding import Values
from hypergravity_server.files.net import get_global_values, set_global_values
from hypergravity_server.git_run import GitProblem
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.main import create_app
from hypergravity_server.projects import ChosenCheck
from hypergravity_server.races import Races, _EntryRow, _recommend, _scrub
from hypergravity_server.work import CheckResult, Facts, WorkRecord

KEY = "test-key-of-some-length"


def git(folder: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=folder, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _git_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = tmp_path / "gitconfig"
    settings.write_text(
        "[user]\nname = Test\nemail = test@localhost\n[init]\ndefaultBranch = main\n"
        "[commit]\ngpgsign = false\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    folder = tmp_path / "harbor"
    folder.mkdir()
    git(folder, "init", "-q")
    (folder / "app.py").write_text("line1\nline2\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "Initial")
    return folder.resolve()


@pytest.fixture
def client(tmp_path: Path, repo: Path) -> Iterator[TestClient]:
    app = create_app(
        config=ServerConfig(token=KEY, default_workspace=str(repo)),
        db=Database(tmp_path / "home" / "test.db"),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
    )
    with TestClient(app, client=("127.0.0.1", 50000)) as test_client:
        test_client.headers["Authorization"] = f"Bearer {KEY}"
        yield test_client


def _set_agent(app: Any, agent_id: str, name: str, state: str = "ready", detail: str | None = None) -> None:
    known = app.state.agent.agents._known[agent_id]
    known.info = AgentInfo(id=agent_id, name=name, state=state, detail=detail)  # type: ignore[arg-type]
    known.checked_at = time.monotonic()


def _stub_start(app: Any, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []

    async def fake_send(session_id: str, content: str, images: list[str] | None = None, *, asked: Any = None) -> None:
        sent.append((session_id, content))

    monkeypatch.setattr(app.state.agent, "handle_user_message", fake_send)
    return sent


def _race_body(repo: Path, prompt: str = "Add retry backoff") -> dict[str, Any]:
    return {
        "project": str(repo),
        "prompt": prompt,
        "agents": [
            {"agent_id": "codex", "model_id": "default"},
            {"agent_id": "claude", "model_id": "default"},
        ],
        "agent_mode": "agent",
    }


def _in_trash(copy_path: Path) -> Path:
    return Path(os.environ["HYPERGRAVITY_TRASH"]) / copy_path.name


def test_create_race_rejects_non_git_and_unready_and_cleans_up(
    client: TestClient, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _set_agent(app, "claude", "Claude Code", "signed_out", "Claude Code isn’t signed in.")
    _stub_start(app, monkeypatch)

    plain = tmp_path / "plain"
    plain.mkdir()
    non_git = client.post("/api/races", json=_race_body(plain))
    assert non_git.status_code == 409
    assert non_git.json()["detail"] == words.RACE_NEEDS_GIT

    unready = client.post("/api/races", json=_race_body(repo))
    assert unready.status_code == 409
    assert "Claude Code" in unready.json()["detail"]
    assert client.get("/api/sessions").json()["sessions"] == []
    assert git(repo, "worktree", "list").count("\n") == 0

    _set_agent(app, "claude", "Claude Code", "ready")
    real_make_copy = git_work.make_copy
    calls = 0

    async def fail_second(*args: Any, **kwargs: Any) -> str:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise GitProblem("Disk full.")
        return await real_make_copy(*args, **kwargs)

    monkeypatch.setattr(git_work, "make_copy", fail_second)
    failed = client.post("/api/races", json=_race_body(repo))
    assert failed.status_code == 409
    assert "Disk full." in failed.json()["detail"]
    assert client.get("/api/sessions").json()["sessions"] == []
    assert git(repo, "worktree", "list").count("\n") == 0


def test_race_scrubs_project_secrets_without_nets_cache(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _set_agent(app, "claude", "Claude Code", "ready")
    sent = _stub_start(app, monkeypatch)

    secret = "sk-proj-RaceSecret9876543210"
    (repo / ".env").write_text(f"OPENAI_API_KEY={secret}\n")
    assert not app.state.agent.nets._of

    original_run_write = app.state.db._run_write
    write_names: list[str] = []

    async def count_writes(fn: Any) -> Any:
        write_names.append(getattr(fn, "__qualname__", ""))
        return await original_run_write(fn)

    monkeypatch.setattr(app.state.db, "_run_write", count_writes)

    fresh_races = Races(app.state.agent, app.state.work, lambda _: None)  # type: ignore[arg-type, return-value]
    assert client.portal is not None
    client.portal.call(fresh_races.start)
    assert any("Races._ensure_schema." in name for name in write_names)

    write_names.clear()
    reply = client.post("/api/races", json=_race_body(repo, prompt=f"Rotate {secret} cleanly"))
    assert reply.status_code == 200
    assert any("Races._insert_race." in name for name in write_names)
    race = reply.json()
    assert len(race["entries"]) == 2
    assert all(secret not in text for _, text in sent)
    assert all("(hidden: OPENAI_API_KEY)" in text for _, text in sent)

    write_names.clear()
    kept = client.post(f"/api/races/{race['id']}/keep", json={"session_id": race["entries"][0]["session_id"]})
    assert kept.status_code == 200
    assert any("Races._save_race." in name for name in write_names)

    with sqlite3.connect(app.state.db.db_path) as conn:
        raw_prompt = conn.execute("SELECT prompt FROM races WHERE id = ?", (race["id"],)).fetchone()[0]
        assert secret not in raw_prompt
        assert "(hidden: OPENAI_API_KEY)" in raw_prompt
        titles = [row[0] for row in conn.execute("SELECT title FROM sessions").fetchall()]
        assert all(secret not in title for title in titles)


def test_recommendation_and_metrics_with_guarded_cost_and_limit_share(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Pure ranking check matching the contract example.
    a = _EntryRow("r1", "s-codex", 0, "codex", "default", "/tmp/a", checks_passed=34, checks_failed=0, added=48, removed=12, files=3, seconds=250.0)
    b = _EntryRow("r1", "s-claude", 1, "claude", "default", "/tmp/b", checks_passed=34, checks_failed=0, added=91, removed=20, files=4, seconds=362.0)
    rec_id, why = _recommend([a, b])
    assert rec_id == "s-codex"
    assert why == "Passed all 34 checks with fewer changed lines."

    c = _EntryRow("r1", "s-codex", 0, "codex", "default", "/tmp/a", checks_passed=10, checks_failed=0, added=80, removed=20, files=3, seconds=200.0)
    d = _EntryRow("r1", "s-claude", 1, "claude", "default", "/tmp/b", checks_passed=8, checks_failed=2, added=10, removed=2, files=1, seconds=100.0)
    assert _recommend([c, d])[0] == "s-codex"

    # End-to-end check against real git copies with engine disabled.
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _set_agent(app, "claude", "Claude Code", "ready")
    _stub_start(app, monkeypatch)
    base_commit = git(repo, "rev-parse", "HEAD")

    created = client.post("/api/races", json=_race_body(repo)).json()
    assert created["base_commit"] == base_commit
    s1, s2 = created["entries"][0]["session_id"], created["entries"][1]["session_id"]

    # Advance main after race creation to confirm copies stayed pinned to base_commit.
    (repo / "later.txt").write_text("later\n")
    git(repo, "add", "later.txt")
    git(repo, "commit", "-qm", "Later")

    ses1 = client.get(f"/api/sessions/{s1}").json()["session"]
    ses2 = client.get(f"/api/sessions/{s2}").json()["session"]
    copy1, copy2 = Path(ses1["workspace_path"]), Path(ses2["workspace_path"])
    assert not (copy1 / "later.txt").exists()
    assert not (copy2 / "later.txt").exists()
    assert ses1["work"]["race"] == {"id": created["id"], "recommended": False, "kept": False}

    (copy1 / "app.py").write_text("line1\nline2\nline3\n")
    git(copy1, "commit", "-qam", "Smaller fix")
    (copy2 / "app.py").write_text("line1\nline2\nline3\nline4\nline5\n")
    git(copy2, "commit", "-qam", "Larger fix")

    # Attach check results and run durations through WorkKeeper records.
    test_check = ChosenCheck(id="pytest", name="pytest", command="pytest")
    assert client.portal is not None
    client.portal.call(partial(app.state.projects.change, str(repo), checks=[test_check.model_dump()]))
    for sid, passed, failed in ((s1, 34, 0), (s2, 34, 0)):
        rec = app.state.work.record_of(sid)
        assert rec is not None
        rec.facts = Facts(
            branch="hyg/test",
            is_own_folder=True,
            target="main",
            files=1,
            added=1 if sid == s1 else 3,
            removed=0,
            results=[CheckResult(check="pytest", name="pytest", state="passed", is_counted=True, passed=passed, failed=failed)],
        )
        assert isinstance(rec, WorkRecord)

    fetched = client.get(f"/api/races/{created['id']}")
    assert fetched.status_code == 200
    data = fetched.json()
    assert data["recommended_session_id"] == s1
    assert data["why_recommended"] == "Passed all 34 checks with fewer changed lines."
    for entry in data["entries"]:
        # No usage has been reported for these runs.
        assert entry["estimated_usd"] is None
        assert entry["limit_share"] is None

    winner_session = client.get(f"/api/sessions/{s1}").json()["session"]
    assert winner_session["work"]["race"] == {"id": created["id"], "recommended": True, "kept": False}


def test_keep_and_remove_loser_order_failure_and_metrics_preservation(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _set_agent(app, "claude", "Claude Code", "ready")
    _stub_start(app, monkeypatch)

    created = client.post("/api/races", json=_race_body(repo)).json()
    race_id = created["id"]
    s1, s2 = created["entries"][0]["session_id"], created["entries"][1]["session_id"]
    copy2 = Path(client.get(f"/api/sessions/{s2}").json()["session"]["workspace_path"])

    # Cannot remove loser before picking a winner.
    assert client.post(f"/api/races/{race_id}/remove-loser", json={"confirm": True}).status_code == 409
    assert client.post(f"/api/races/{race_id}/remove-loser", json={}).status_code == 422

    # Prepare committed loser changes and a snapshot.
    (copy2 / "app.py").write_text("line1\nloser\n")
    git(copy2, "commit", "-qam", "Loser attempt")
    assert client.portal is not None
    assert client.portal.call(git_work.take_snapshot, str(copy2), s2, "m1")

    async def record_loser() -> None:
        await app.state.agent.outcomes.finish_run(
            session_id=s2, run_id="loser", agent_id=created["entries"][1]["agent_id"],
            model_id="claude-sonnet-4", project_path=str(repo), outcome="completed",
            tokens_in=5000, tokens_out=200, five_hour_share=0.04,
        )

    client.portal.call(record_loser)
    # Seed a LastRun before keep() so elapsed seconds freeze at decision time.
    with sqlite3.connect(app.state.db.db_path) as conn:
        conn.execute(
            "UPDATE sessions SET run_outcome = 'completed', run_started_at = ?, run_ended_at = ? WHERE id = ?",
            ("2026-12-26T01:00:00Z", "2026-12-26T01:02:05Z", s2),
        )
        conn.commit()

    # Wrong session cannot be kept; valid keep succeeds once and does not touch the loser.
    assert client.post(f"/api/races/{race_id}/keep", json={"session_id": "unknown"}).status_code == 409
    kept = client.post(f"/api/races/{race_id}/keep", json={"session_id": s1})
    assert kept.status_code == 200
    assert kept.json()["kept_session_id"] == s1
    assert kept.json()["loser_removed"] is False
    assert copy2.is_dir()
    assert client.post(f"/api/races/{race_id}/keep", json={"session_id": s2}).status_code == 409

    # Must confirm explicitly.
    assert client.post(f"/api/races/{race_id}/remove-loser", json={"confirm": False}).status_code == 409
    assert copy2.is_dir()

    # If remove_copy fails, copy, snapshot, and unarchived session all remain intact.
    real_remove = git_work.remove_copy

    async def refuse_remove(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(git_work, "remove_copy", refuse_remove)
    failed = client.post(f"/api/races/{race_id}/remove-loser", json={"confirm": True})
    assert failed.status_code == 409
    assert "commits" not in failed.json()["detail"]
    assert copy2.is_dir()
    loser_row = client.get(f"/api/sessions/{s2}").json()["session"]
    assert loser_row["archived_at"] is None
    assert git(repo, "for-each-ref", f"refs/hypergravity/{s2}/")

    # Restore real remove_copy and verify it runs BEFORE archiving, never calling delete_session.
    events: list[str] = []
    real_update = app.state.db.update_session
    real_delete = app.state.db.delete_session

    async def tracked_remove(folder: str, *, has_landed: bool = False) -> Any:
        events.append("remove_copy")
        return await real_remove(folder, has_landed=has_landed)

    async def tracked_update(session_id: str, **updates: Any) -> Any:
        if session_id == s2 and updates.get("archived_at"):
            events.append("archive_session")
        return await real_update(session_id, **updates)

    async def forbidden_delete(*args: Any, **kwargs: Any) -> bool:
        pytest.fail("remove-loser must archive, never delete the session")
        return await real_delete(*args, **kwargs)

    monkeypatch.setattr(git_work, "remove_copy", tracked_remove)
    monkeypatch.setattr(app.state.db, "update_session", tracked_update)
    monkeypatch.setattr(app.state.db, "delete_session", forbidden_delete)

    removed = client.post(f"/api/races/{race_id}/remove-loser", json={"confirm": True})
    assert removed.status_code == 200
    assert events == ["remove_copy", "archive_session"]
    assert not copy2.exists()
    data = removed.json()
    assert data["loser_removed"] is True
    loser_entry = next(e for e in data["entries"] if e["session_id"] == s2)
    assert loser_entry["copy_removed"] is True
    assert loser_entry["added"] == 1
    assert loser_entry["removed"] == 1
    assert loser_entry["files"] == 1
    assert loser_entry["seconds"] == 125.0

    assert loser_entry["limit_share"] == 0.04
    # Archiving a copy preserves its recorded usage.
    with sqlite3.connect(app.state.db.db_path) as conn:
        archived_at, deleted_at, ws_path = conn.execute(
            "SELECT archived_at, deleted_at, workspace_path FROM sessions WHERE id = ?", (s2,)
        ).fetchone()
        assert archived_at is not None
        assert deleted_at is None
        assert ws_path == str(repo)
        assert conn.execute(
            "SELECT tokens_in, five_hour_share FROM session_outcomes WHERE session_id = ?", (s2,)
        ).fetchone() == (5000, 0.04)
        fk_rows = conn.execute("PRAGMA foreign_key_list(session_outcomes)").fetchall()
        assert not any(row[2] == "sessions" and row[6].upper() == "CASCADE" for row in fk_rows)


def test_remove_loser_trashes_ignored_only_copy_and_refuses_dirty(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / ".gitignore").write_text("build/\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "Ignore build")

    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _set_agent(app, "claude", "Claude Code", "ready")
    _stub_start(app, monkeypatch)

    created = client.post("/api/races", json=_race_body(repo)).json()
    race_id = created["id"]
    s1, s2 = created["entries"][0]["session_id"], created["entries"][1]["session_id"]
    copy2 = Path(client.get(f"/api/sessions/{s2}").json()["session"]["workspace_path"])
    assert client.post(f"/api/races/{race_id}/keep", json={"session_id": s1}).status_code == 200

    # Uncommitted edits make remove_copy refuse, leaving copy and session intact.
    (copy2 / "app.py").write_text("dirty\n")
    dirty = client.post(f"/api/races/{race_id}/remove-loser", json={"confirm": True})
    assert dirty.status_code == 409
    assert "uncommitted" in dirty.json()["detail"]
    assert copy2.is_dir()

    # After committing, an ignored-only file routes the copy to the Trash.
    git(copy2, "commit", "-qam", "Commit loser")
    (copy2 / "build").mkdir()
    (copy2 / "build" / "notes.txt").write_text("keep me\n")
    trashed = client.post(f"/api/races/{race_id}/remove-loser", json={"confirm": True})
    assert trashed.status_code == 200
    assert trashed.json()["loser_removed"] is True
    assert not copy2.exists()
    assert (_in_trash(copy2) / "build" / "notes.txt").read_text() == "keep me\n"


def test_events_websocket_emits_race_and_group_updates(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _set_agent(app, "claude", "Claude Code", "ready")
    _stub_start(app, monkeypatch)

    with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect("/ws/events", headers={"Authorization": ""}):
        pytest.fail("Unauthenticated socket should be refused")
    assert refused.value.code == 4401

    with client.websocket_connect("/ws/events", headers={"Authorization": f"Bearer {KEY}"}) as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}

        created_reply = client.post("/api/races", json=_race_body(repo))
        assert created_reply.status_code == 200
        created = created_reply.json()
        event = ws.receive_json()
        assert event["type"] == "race_updated"
        assert event["race"]["id"] == created["id"]
        assert event["race"]["kept_session_id"] is None

        s1 = created["entries"][0]["session_id"]
        kept_reply = client.post(f"/api/races/{created['id']}/keep", json={"session_id": s1})
        assert kept_reply.status_code == 200
        kept_event = ws.receive_json()
        assert kept_event["type"] == "race_updated"
        assert kept_event["race"]["id"] == created["id"]
        assert kept_event["race"]["kept_session_id"] == s1

        removed_reply = client.post(f"/api/races/{created['id']}/remove-loser", json={"confirm": True})
        assert removed_reply.status_code == 200
        removed_event = ws.receive_json()
        assert removed_event["type"] == "race_updated"
        assert removed_event["race"]["id"] == created["id"]
        assert removed_event["race"]["loser_removed"] is True

        assert client.portal is not None
        client.portal.call(
            app.state.events.group_updated,
            {"id": "grp-4a2b", "state": "working", "line": "3 working, 1 waiting for Parse input"},
        )
        group_event = ws.receive_json()
        assert group_event == {
            "type": "group_updated",
            "group": {"id": "grp-4a2b", "state": "working", "line": "3 working, 1 waiting for Parse input"},
        }


def test_scrub_prefers_longest_match_across_project_and_global_values() -> None:
    short = "sk-short-Overlap123456"
    longer = f"prefix-{short}-suffix"
    project = Values()
    project.learn(".env", f"SHORT_KEY={short}\n")
    shared = Values()
    shared.learn(".env", f"LONG_KEY={longer}\n")
    previous = get_global_values()
    set_global_values(shared)
    try:
        assert _scrub(f"value={longer}", project) == "value=(hidden: LONG_KEY)"
    finally:
        set_global_values(previous)


def test_remove_loser_rejects_soft_deleted_and_rechecks_after_closed(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _set_agent(app, "claude", "Claude Code", "ready")
    _stub_start(app, monkeypatch)

    created = client.post("/api/races", json=_race_body(repo)).json()
    race_id = created["id"]
    s1, s2 = created["entries"][0]["session_id"], created["entries"][1]["session_id"]
    copy2 = Path(client.get(f"/api/sessions/{s2}").json()["session"]["workspace_path"])
    assert client.portal is not None
    assert client.portal.call(git_work.take_snapshot, str(copy2), s2, "m1")
    assert client.post(f"/api/races/{race_id}/keep", json={"session_id": s1}).status_code == 200

    # Soft-deleting the loser pauses it; remove-loser must refuse and preserve its copy and snapshots.
    deleted = client.delete(f"/api/sessions/{s2}", params={"undo": "true"})
    assert deleted.status_code == 200
    blocked = client.post(f"/api/races/{race_id}/remove-loser", json={"confirm": True})
    assert blocked.status_code == 409
    assert copy2.is_dir()
    assert git(repo, "for-each-ref", f"refs/hypergravity/{s2}/")
    restored = client.post(f"/api/sessions/{s2}/undo-delete")
    assert restored.status_code == 200

    # If the loser becomes active while awaiting agent.closed(), remove-loser must refuse before removal.
    real_closed = app.state.agent.closed

    async def start_during_closed() -> None:
        await real_closed()
        app.state.agent._rt(s2).active_run_id = "r-concurrent"

    monkeypatch.setattr(app.state.agent, "closed", start_during_closed)
    raced = client.post(f"/api/races/{race_id}/remove-loser", json={"confirm": True})
    assert raced.status_code == 409
    assert copy2.is_dir()
    assert git(repo, "for-each-ref", f"refs/hypergravity/{s2}/")
    app.state.agent._rt(s2).active_run_id = None


def test_race_scrubs_symlinked_env_file(
    client: TestClient, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _set_agent(app, "claude", "Claude Code", "ready")
    sent = _stub_start(app, monkeypatch)

    secret = "sk-proj-SymlinkSecret445566"
    shared_env = tmp_path / "shared.env"
    shared_env.write_text(f"OPENAI_API_KEY={secret}\n")
    (repo / ".env").symlink_to(shared_env)

    reply = client.post("/api/races", json=_race_body(repo, prompt=f"Use {secret} here"))
    assert reply.status_code == 200
    race = reply.json()
    assert all(secret not in text for _, text in sent)
    assert all("(hidden: OPENAI_API_KEY)" in text for _, text in sent)
    with sqlite3.connect(app.state.db.db_path) as conn:
        raw_prompt = conn.execute("SELECT prompt FROM races WHERE id = ?", (race["id"],)).fetchone()[0]
        assert secret not in raw_prompt
        assert "(hidden: OPENAI_API_KEY)" in raw_prompt


def test_refresh_clears_stale_checks_requires_complete_fallback_tracks_untracked_and_freezes(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _set_agent(app, "claude", "Claude Code", "ready")
    _stub_start(app, monkeypatch)

    created = client.post("/api/races", json=_race_body(repo)).json()
    race_id = created["id"]
    s1, s2 = created["entries"][0]["session_id"], created["entries"][1]["session_id"]
    copy1 = Path(client.get(f"/api/sessions/{s1}").json()["session"]["workspace_path"])
    copy2 = Path(client.get(f"/api/sessions/{s2}").json()["session"]["workspace_path"])

    # Untracked files in copy2 are counted by _git_diff_stats.
    (copy2 / "new_file.py").write_text("one\ntwo\nthree\n")

    checks = [
        ChosenCheck(id="pytest", name="pytest", command="pytest"),
        ChosenCheck(id="ruff", name="ruff", command="ruff"),
    ]
    assert client.portal is not None
    client.portal.call(partial(app.state.projects.change, str(repo), checks=[c.model_dump() for c in checks]))

    rec1 = app.state.work.record_of(s1)
    assert rec1 is not None
    rec1.facts = Facts(
        branch="hyg/one",
        is_own_folder=True,
        target="main",
        files=1,
        added=2,
        removed=0,
        results=[
            CheckResult(check="pytest", name="pytest", state="passed", is_counted=True, passed=10, failed=0),
            CheckResult(check="ruff", name="ruff", state="passed", is_counted=True, passed=5, failed=0),
        ],
    )
    first = client.get(f"/api/races/{race_id}").json()
    e1 = next(e for e in first["entries"] if e["session_id"] == s1)
    e2 = next(e for e in first["entries"] if e["session_id"] == s2)
    assert (e1["checks_passed"], e1["checks_failed"]) == (15, 0)
    assert (e2["files"], e2["added"], e2["removed"]) == (1, 3, 0)

    # Partial passing fallback results clear stale passing counts instead of reporting partial passes as complete.
    rec1.facts = rec1.facts.model_copy(
        update={
            "results": [
                CheckResult(check="pytest", name="pytest", state="passed", is_counted=True, passed=10, failed=0)
            ]
        }
    )
    partial_view = client.get(f"/api/races/{race_id}").json()
    e1_partial = next(e for e in partial_view["entries"] if e["session_id"] == s1)
    assert (e1_partial["checks_passed"], e1_partial["checks_failed"]) == (None, None)

    # Restore full passing checks, keep s1, then mutate s1 and confirm frozen metrics stay unchanged.
    rec1.facts = rec1.facts.model_copy(
        update={
            "results": [
                CheckResult(check="pytest", name="pytest", state="passed", is_counted=True, passed=10, failed=0),
                CheckResult(check="ruff", name="ruff", state="passed", is_counted=True, passed=5, failed=0),
            ]
        }
    )
    kept = client.post(f"/api/races/{race_id}/keep", json={"session_id": s1})
    assert kept.status_code == 200
    (copy1 / "app.py").write_text("changed after keep\n")
    rec1.facts = rec1.facts.model_copy(update={"added": 99, "results": []})
    frozen = client.get(f"/api/races/{race_id}").json()
    e1_frozen = next(e for e in frozen["entries"] if e["session_id"] == s1)
    assert (e1_frozen["checks_passed"], e1_frozen["checks_failed"], e1_frozen["added"]) == (15, 0, 2)


def test_recommendation_ranking_and_exact_ties() -> None:
    unchecked_small = _EntryRow("r1", "s1", 0, "codex", "default", "/tmp/a", added=1, removed=0, files=1)
    checked_failed = _EntryRow(
        "r1", "s2", 1, "claude", "default", "/tmp/b", checks_passed=32, checks_failed=2, added=50, removed=0, files=3
    )
    rec_id, why = _recommend([unchecked_small, checked_failed], outcomes={"s1": "error", "s2": "completed"})
    assert rec_id == "s2"
    assert why is not None

    rec_id_no_outcome, _ = _recommend([unchecked_small, checked_failed])
    assert rec_id_no_outcome == "s2"

    tie_a = _EntryRow("r1", "s1", 0, "codex", "default", "/tmp/a", checks_passed=10, checks_failed=0, added=20, removed=5, files=2, seconds=100.0)
    tie_b = _EntryRow("r1", "s2", 1, "claude", "default", "/tmp/b", checks_passed=10, checks_failed=0, added=20, removed=5, files=2, seconds=100.0)
    assert _recommend([tie_a, tie_b]) == (None, None)

    both_bad_a = _EntryRow("r1", "s1", 0, "codex", "default", "/tmp/a", checks_passed=10, checks_failed=0, added=1, removed=0, files=1)
    both_bad_b = _EntryRow("r1", "s2", 1, "claude", "default", "/tmp/b", checks_passed=5, checks_failed=0, added=2, removed=0, files=1)
    assert _recommend([both_bad_a, both_bad_b], outcomes={"s1": "error", "s2": "stopped"}) == (None, None)


def test_validate_agents_settles_checking_state(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "checking")
    _set_agent(app, "claude", "Claude Code", "checking")
    _stub_start(app, monkeypatch)

    settled_calls = 0

    async def fake_settled() -> list[AgentInfo]:
        nonlocal settled_calls
        settled_calls += 1
        _set_agent(app, "codex", "Codex", "ready")
        _set_agent(app, "claude", "Claude Code", "ready")
        return app.state.agent.agents.infos()

    monkeypatch.setattr(app.state.agent.agents, "settled", fake_settled)
    reply = client.post("/api/races", json=_race_body(repo))
    assert reply.status_code == 200
    assert settled_calls == 1


def test_create_race_rolls_back_when_start_raises(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _set_agent(app, "claude", "Claude Code", "ready")

    calls = 0

    async def fail_on_second(session_id: str, content: str, images: list[str] | None = None, *, asked: Any = None) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise GitProblem("Start failed.")

    monkeypatch.setattr(app.state.agent, "handle_user_message", fail_on_second)
    reply = client.post("/api/races", json=_race_body(repo))
    assert reply.status_code == 409
    assert "Start failed." in reply.json()["detail"]
    assert client.get("/api/sessions").json()["sessions"] == []
    assert git(repo, "worktree", "list").count("\n") == 0
    assert app.state.races._races == {}
    assert app.state.races._session_to_race == {}
    with sqlite3.connect(app.state.db.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM races").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM race_entries").fetchone()[0] == 0


def test_events_websocket_refreshes_on_work_tell_and_attaches_work_race(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _set_agent(app, "claude", "Claude Code", "ready")
    _stub_start(app, monkeypatch)

    with client.websocket_connect("/ws/events", headers={"Authorization": f"Bearer {KEY}"}) as ws:
        created_reply = client.post("/api/races", json=_race_body(repo))
        assert created_reply.status_code == 200
        created = created_reply.json()
        assert ws.receive_json()["type"] == "race_updated"
        s1 = created["entries"][0]["session_id"]
        s2 = created["entries"][1]["session_id"]

        # work_for() directly attaches work.race so work_updated events keep it.
        assert client.portal is not None
        session = client.portal.call(app.state.db.get_session, s1)
        assert session is not None
        assert app.state.work.work_for(session).race is not None

        # Without any session socket listener, work.tell() still triggers race_updated on /ws/events.
        assert not app.state.agent.broadcaster.has_listeners(s1)
        rec = app.state.work.record_of(s1)
        rec2 = app.state.work.record_of(s2)
        assert rec is not None and rec2 is not None
        rec.facts = Facts(branch="hyg/one", is_own_folder=True, target="main", files=1, added=4, removed=1)
        rec2.facts = Facts(branch="hyg/two", is_own_folder=True, target="main", files=1, added=8, removed=2)
        client.portal.call(app.state.work.tell, s1)
        refreshed = ws.receive_json()
        assert refreshed["type"] == "race_updated"
        assert refreshed["race"]["id"] == created["id"]
        assert refreshed["race"]["recommended_session_id"] == s1
