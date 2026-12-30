"""Tests for Piece 1: schema migrations, approval hook fields, and the origins adapter."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import sqlite3
import subprocess
from pathlib import Path

import pytest

from hypergravity_server import origins as origins_pkg
from hypergravity_server.config import get_db_path
from hypergravity_server.db import Database
from hypergravity_server.models import (
    ApprovalDecisionRequest,
    ApprovalRequest,
    ChatMessage,
    ToolCallItem,
)
from hypergravity_server.work_why import NOTE_CHECKING, NOTE_MISSING, WorkWhy, _db_path_for


def _git(repo: Path, *args: str, fail: bool = False) -> str:
    result = subprocess.run(
        [
            "git",
            "-c",
            "user.name=Sam",
            "-c",
            "user.email=sam@example.org",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "gc.auto=0",
            *args,
        ],
        cwd=repo,
        capture_output=True,
    )
    assert bool(result.returncode) == fail, (args, result.stderr, result.stdout)
    return result.stdout.decode().strip()


def _commit(repo: Path, message: str, *paths: str) -> str:
    if paths:
        _git(repo, "add", "--", *paths)
    else:
        _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", message)
    return _git(repo, "rev-parse", "HEAD")


def _make_repo(tmp_path: Path, name: str = "repo") -> Path:
    root = tmp_path / name
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    return root


def _assert_note_fits(note: str) -> None:
    assert note and note == note.strip()
    assert len(note) <= 60
    assert not note.endswith(".")
    assert "\u2014" not in note and "!" not in note


async def _add_step_message(db: Database, session_id: str, message_id: str, step_id: str) -> None:
    await db.add_message(
        ChatMessage(
            id=message_id,
            session_id=session_id,
            role="assistant",
            tool_calls=[
                ToolCallItem(id=step_id, name="edit_file", arguments_json='{"path": "a.py"}')
            ],
            created_at="2026-12-03T18:09:00Z",
        )
    )


def test_approval_models_support_hooks_and_older_payloads() -> None:
    older = ApprovalRequest(
        id="a1",
        session_id="s1",
        tool_call_id="tc1",
        tool_name="run_command",
        summary="Run npm test",
        arguments_json="{}",
        created_at="2026-12-03T18:00:00Z",
    )
    assert older.hook_name is None
    assert older.hook_summary is None
    assert older.hook_sha256 is None

    hook = ApprovalRequest(
        id="a2",
        session_id="s1",
        tool_call_id="tc2",
        tool_name="git_hook",
        summary="Hook pre-commit",
        arguments_json="{}",
        hook_name="pre-commit",
        hook_summary="npm run lint",
        hook_sha256="a" * 64,
        created_at="2026-12-03T18:00:00Z",
    )
    assert hook.hook_name == "pre-commit"
    assert hook.hook_summary == "npm run lint"
    assert hook.hook_sha256 == "a" * 64
    assert ApprovalDecisionRequest(decision="approve_hook").decision == "approve_hook"


async def test_db_schema_merge_batches_and_approval_hook_migration(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    # Build a pre-migration database without merge_batches or approvals hook/sandboxed columns.
    with contextlib.closing(sqlite3.connect(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                workspace_path TEXT NOT NULL,
                model_id TEXT NOT NULL,
                auto_approve INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE messages (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL DEFAULT '',
                reasoning_content TEXT,
                image_data_urls_json TEXT NOT NULL DEFAULT '[]',
                tool_calls_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                seq INTEGER NOT NULL
            );
            CREATE TABLE approvals (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                tool_call_id TEXT NOT NULL,
                tool_name TEXT NOT NULL,
                summary TEXT NOT NULL,
                arguments_json TEXT NOT NULL,
                diff_preview TEXT,
                command TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                decision TEXT,
                created_at TEXT NOT NULL,
                resolved_at TEXT
            );
            INSERT INTO sessions VALUES ('s1', 'Legacy', '/tmp/proj', 'default', 0, '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z');
            INSERT INTO approvals VALUES ('old-a', 's1', 'tc0', 'run_command', 'old', '{}', NULL, 'ls', 'pending', NULL, '2026-12-01T00:00:00Z', NULL);
            """
        )
        conn.commit()

    db = Database(db_path)
    await db.init()

    with contextlib.closing(sqlite3.connect(db_path)) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert "merge_batches" in tables
        assert "landed_commits" not in tables
        batch_cols = [row[1] for row in conn.execute("PRAGMA table_info(merge_batches)")]
        assert batch_cols == [
            "batch_id",
            "project",
            "target",
            "auto_resolve",
            "state",
            "queue_json",
            "updated_at",
        ]
        approval_cols = {row[1] for row in conn.execute("PRAGMA table_info(approvals)")}
        assert {"sandboxed", "hook_name", "hook_summary", "hook_sha256"} <= approval_cols

    pending = await db.list_pending_approvals("s1")
    assert len(pending) == 1
    assert pending[0].id == "old-a"
    assert pending[0].hook_name is None
    assert pending[0].hook_summary is None
    assert pending[0].hook_sha256 is None

    hook_req = ApprovalRequest(
        id="hook-a",
        session_id="s1",
        tool_call_id="tc-hook",
        tool_name="git_hook",
        summary="Hook pre-commit runs npm test",
        arguments_json="{}",
        hook_name="pre-commit",
        hook_summary="npm test",
        hook_sha256="b" * 64,
        created_at="2026-12-03T18:00:00Z",
    )
    await db.create_approval(hook_req)
    fetched = await db.get_approval("hook-a")
    assert fetched is not None
    assert (fetched["hook_name"], fetched["hook_summary"], fetched["hook_sha256"]) == (
        "pre-commit",
        "npm test",
        "b" * 64,
    )
    assert await db.claim_approval("hook-a", "s1", "approve_hook") is True
    resolved = await db.get_approval("hook-a")
    assert resolved is not None
    assert resolved["status"] == "approved"
    assert resolved["decision"] == "approve_hook"

    queue_first = json.dumps([{"session_id": "s1", "place": 1}])
    await db.save_merge_batch(
        "b1", "/tmp/proj", "main", True, "running", queue_first, "2026-12-03T18:00:00Z"
    )
    row = await db.get_merge_batch("b1")
    assert row is not None
    assert row["project"] == "/tmp/proj"
    assert row["target"] == "main"
    assert bool(row["auto_resolve"]) is True
    assert row["state"] == "running"
    assert row["queue_json"] == queue_first

    await db.save_merge_batch(
        "b1", "/tmp/proj", "main", False, "resolving", "[]", "2026-12-03T18:05:00Z"
    )
    await db.save_merge_batch(
        "b2", "/tmp/other", "main", True, "queued", "[]", "2026-12-03T18:06:00Z"
    )
    assert [b["batch_id"] for b in await db.load_merge_batches("/tmp/proj")] == ["b1"]
    assert [b["batch_id"] for b in await db.load_merge_batches()] == ["b2", "b1"]
    assert await db.delete_merge_batch("b1") is True
    assert await db.delete_merge_batch("b1") is False
    assert await db.get_merge_batch("b1") is None


async def test_db_find_message_for_step(tmp_path: Path) -> None:
    db = Database(tmp_path / "messages.db")
    await db.init()
    await db.create_session(
        session_id="s1", title="Work", workspace_path="/tmp/proj", model_id="default"
    )
    await db.add_message(
        ChatMessage(
            id="m-noise",
            session_id="s1",
            role="assistant",
            tool_calls=[
                ToolCallItem(id="tc-1", name="read_file", arguments_json='{"path": "tc-14"}')
            ],
            created_at="2026-12-03T18:00:00Z",
        )
    )
    await _add_step_message(db, "s1", "m-14", "tc-14")
    await db.add_message(
        ChatMessage(
            id="m-direct",
            session_id="s1",
            role="assistant",
            content="done",
            created_at="2026-12-03T18:02:00Z",
        )
    )
    assert await db.find_message_for_step("s1", "tc-14") == "m-14"
    assert await db.find_message_for_step("s1", "m-direct") == "m-direct"
    assert await db.find_message_for_step("s1", "missing") is None
    assert await db.find_message_for_step("", "tc-14") is None


def test_work_why_drops_rev_parameter() -> None:
    assert "rev" not in inspect.signature(WorkWhy.why).parameters


async def test_work_why_maps_origins_rewrites_worktrees_and_forget(tmp_path: Path) -> None:
    db = Database(get_db_path())
    await db.init()
    repo = _make_repo(tmp_path)
    target = repo / "src" / "router.ts"
    target.parent.mkdir()
    base = "export const limit = 0;\n"
    target.write_text(base)
    first_commit = _commit(repo, "Initial router (#214)")

    copy = tmp_path / "copy"
    _git(repo, "worktree", "add", "-q", "-b", "hyg/limits", str(copy), "HEAD")

    await db.create_session(
        session_id="s-limits",
        title="Rate limits",
        workspace_path=str(copy),
        copy_of=str(repo),
        agent_id="codex",
        model_id="default",
    )
    await _add_step_message(db, "s-limits", "m-14", "tc-14")
    await _add_step_message(db, "s-limits", "m-15", "tc-15")

    why = WorkWhy(db=db)
    try:
        step1 = "export const limit = 10;\n"
        (copy / "src" / "router.ts").write_text(step1)
        await why.wrote(
            "s-limits",
            "Cap each IP to 10 requests per minute",
            "tc-14",
            "codex",
            "src/router.ts",
            base,
            step1,
            folder=copy,
        )

        # Uncommitted edit is visible inside the session copy with resolved message_id.
        uncommitted = await why.why(copy, "src/router.ts", 1, step1)
        assert not uncommitted.is_looking
        assert uncommitted.kind == "step"
        assert uncommitted.commit is None
        assert uncommitted.session == "s-limits"
        assert uncommitted.step == "tc-14"
        assert uncommitted.message_id == "m-14"
        assert uncommitted.worker == "codex"
        assert uncommitted.message == "Cap each IP to 10 requests per minute"
        assert "Codex wrote it" in uncommitted.note
        _assert_note_fits(uncommitted.note)

        # Origins database stays outside the repository.
        db_file = _db_path_for(str(repo), None)
        assert db_file.exists()
        assert not db_file.resolve().is_relative_to(repo.resolve())
        with contextlib.closing(sqlite3.connect(db_file)) as conn:
            tables = {
                row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            assert "landed_commits" not in tables

        # Land first commit with structured checks summary.
        branch_sha = _commit(copy, "Rate limit 10")
        checks = {
            "state": "passed",
            "name": "pytest",
            "passed": 34,
            "failed": 0,
            "seconds": 12.1,
            "at": "2026-12-25T18:09:40Z",
        }
        await why.landed("s-limits", branch_sha, checks, folder=copy)

        # Second step changes the same line so origins[] holds newest first.
        step2 = "export const limit = 20;\n"
        (copy / "src" / "router.ts").write_text(step2)
        await why.wrote(
            "s-limits",
            "Raise the cap to 20",
            "tc-15",
            "claude",
            "src/router.ts",
            step1,
            step2,
            folder=copy,
        )
        second_sha = _commit(copy, "Rate limit 20")
        await why.landed("s-limits", second_sha, checks, folder=copy)

        # Squash rewrite updates the tracked commit SHA through followed().
        _git(copy, "reset", "--soft", first_commit)
        squashed_sha = _commit(copy, "Rate limits squashed")
        await why.followed(branch_sha, squashed_sha)
        await why.followed(second_sha, squashed_sha)

        # Main merges with a two-parent commit (no followed() call needed).
        _git(repo, "merge", "--no-ff", "-m", "Merge rate limits", "hyg/limits")

        result = await why.why(repo, "src/router.ts", 1, step2)
        assert not result.is_looking
        assert result.file == "src/router.ts"
        assert result.line == 1
        assert result.kind == "step"
        assert result.commit == squashed_sha
        assert result.step == "tc-15"
        assert result.message_id == "m-15"
        assert result.message == "Raise the cap to 20"
        assert result.worker == "claude"
        assert result.checks == checks
        assert "Claude Code wrote it" in result.note
        assert "34 checks passed" in result.note
        _assert_note_fits(result.note)
        assert len(result.origins) >= 2
        assert result.origins[0].message == result.message
        assert result.origins[0].step == result.step
        assert result.origins[0].commit == squashed_sha
        assert result.origins[1].message == "Cap each IP to 10 requests per minute"
        assert result.origins[1].worker == "codex"
        assert result.origins[1].commit == squashed_sha

        # Empty, out-of-range, binary, and escaping paths map to Not committed yet.
        for bad_path, bad_line, bad_content in (
            ("src/router.ts", 99, step2),
            ("src/router.ts", 1, b"a\0b"),
            ("../escape.ts", 1, step2),
            ("/etc/passwd", 1, step2),
        ):
            missing = await why.why(repo, bad_path, bad_line, bad_content)
            assert not missing.is_looking
            assert missing.origins == []
            assert missing.note == NOTE_MISSING

        # Forget drops prompt text and clears the private Nets entry while keeping metadata.
        await why.forget("s-limits")
        assert why._nets.knows("s-limits") is False
        assert b"Raise the cap to 20" not in db_file.read_bytes()
        after_forget = await why.why(repo, "src/router.ts", 1, step2)
        assert after_forget.message is None
        assert after_forget.worker == "claude"
        assert after_forget.date is not None
        assert after_forget.commit == squashed_sha
    finally:
        await why.close()
        await why.close()


async def test_work_why_subdirectory_workspace_and_committed_hand_edit(tmp_path: Path) -> None:
    db = Database(get_db_path())
    await db.init()
    repo = _make_repo(tmp_path)
    api_dir = repo / "packages" / "api"
    (api_dir / "src").mkdir(parents=True)
    router = api_dir / "src" / "router.ts"
    base = "export const timeoutMs = 1000;\n"
    router.write_text(base)
    _commit(repo, "Initial api router")

    copy = tmp_path / "copy"
    _git(repo, "worktree", "add", "-q", "-b", "hyg/api-sub", str(copy), "HEAD")
    copy_api = copy / "packages" / "api"
    copy_router = copy_api / "src" / "router.ts"

    await db.create_session(
        session_id="s-sub",
        title="Subdir work",
        workspace_path=str(copy_api),
        copy_of=str(api_dir),
        agent_id="codex",
        model_id="default",
    )
    await _add_step_message(db, "s-sub", "m-sub-1", "tc-sub-1")
    await _add_step_message(db, "s-sub", "m-sub-2", "tc-sub-2")

    why = WorkWhy(db=db)
    try:
        after_step1 = base + "export const maxBurst = 5;\n"
        copy_router.write_text(after_step1)
        await why.wrote(
            "s-sub",
            "Add burst limit",
            "tc-sub-1",
            "codex",
            "src/router.ts",
            base,
            after_step1,
            folder=copy_api,
        )
        # Hand edit inside the session copy before the next agent step.
        after_hand = after_step1 + "export const manualOverride = true;\n"
        after_step2 = after_hand + "export const retryCount = 3;\n"
        copy_router.write_text(after_step2)
        await why.wrote(
            "s-sub",
            "Add retry count",
            "tc-sub-2",
            "codex",
            "src/router.ts",
            after_hand,
            after_step2,
            folder=copy_api,
        )
        # Query from subdirectory before committing.
        sub_open = await why.why(copy_api, "src/router.ts", 2, after_step2)
        assert sub_open.file == "packages/api/src/router.ts"
        assert sub_open.kind == "step"
        assert sub_open.message_id == "m-sub-1"

        branch_sha = _commit(copy, "Burst, manual override, and retry")
        await why.landed("s-sub", branch_sha, folder=copy_api)
        _git(repo, "merge", "--no-ff", "-m", "Merge subdir work", "hyg/api-sub")

        # Subdir relative path, subdir absolute path, and repo-root path all match.
        for folder, query_path in (
            (api_dir, "src/router.ts"),
            (api_dir, str(router)),
            (repo, "packages/api/src/router.ts"),
        ):
            found = await why.why(folder, query_path, 4, after_step2)
            assert found.file == "packages/api/src/router.ts"
            assert found.kind == "step"
            assert found.commit == branch_sha
            assert found.message_id == "m-sub-2"

        # Committed in-session hand edit stays labeled as changed by hand.
        hand = await why.why(api_dir, "src/router.ts", 3, after_step2)
        assert hand.kind == "hand"
        assert hand.commit == branch_sha
        assert hand.note.startswith("Changed by hand")
        assert "outside Hypergravity" not in hand.note
        _assert_note_fits(hand.note)
    finally:
        await why.close()


@pytest.mark.parametrize(("convert", "rule", "kept"), [
    ("true", "", b"\n"),  # As Git for Windows is set up.
    ("false", "* text=auto\n", b"\n"),
    ("false", "", b"\r\n"),
    ("true", "* -text\n", b"\r\n"),
])  # fmt: skip
async def test_work_why_knows_a_step_whatever_git_does_to_the_line_ends(
    tmp_path: Path, convert: str, rule: str, kept: bytes
) -> None:
    db = Database(get_db_path())
    await db.init()
    repo = _make_repo(tmp_path)
    _git(repo, "config", "core.autocrlf", convert)
    if rule:
        (repo / ".gitattributes").write_bytes(rule.encode())
    first, second = b"const wait = 1000;\r\n", b"const wait = 1000;\r\nconst burstLimitForEveryCaller = 5;\r\n"
    limits, fresh = repo / "limits.ts", repo / "new.ts"
    limits.write_bytes(first)
    _commit(repo, "Limits")
    await db.create_session(
        session_id="s-ends", title="Line ends", workspace_path=str(repo), agent_id="codex", model_id="default"
    )
    await _add_step_message(db, "s-ends", "m-ends", "tc-ends")
    why = WorkWhy(db=db)
    try:
        limits.write_bytes(second)
        await why.wrote("s-ends", "Add a burst limit", "tc-ends", "codex", "limits.ts", first, second, folder=repo)
        fresh.write_bytes(second)
        await why.wrote("s-ends", "Add a burst limit", "tc-ends", "codex", "new.ts", b"", second, folder=repo)
        before = await why.why(repo, "limits.ts", 2, second)
        assert (before.kind, before.confidence) == ("step", "exact")
        sha = _commit(repo, "Burst limit")
        for name in ("limits.ts", "new.ts"):
            stored = subprocess.run(["git", "cat-file", "blob", f"HEAD:{name}"], cwd=repo, capture_output=True, check=True).stdout
            assert stored == second.replace(b"\r\n", kept)
        # The app was not told of the commit, so only the file itself says that it is the same.
        for shown in (second, second.decode()):
            for name in ("limits.ts", "new.ts"):
                found = await why.why(repo, name, 2, shown)
                assert (found.kind, found.confidence, found.commit, found.message_id) == ("step", "exact", sha, "m-ends")
        old = await why.why(repo, "limits.ts", 1, second)
        assert old.kind == "git" and old.commit != sha
    finally:
        await why.close()


async def test_old_projects_release_history_files_and_keep_their_lines(tmp_path: Path) -> None:
    why = WorkWhy(store_dir=tmp_path / "history")
    first = None
    try:
        for i in range(8):
            repo = _make_repo(tmp_path, f"project-{i}")
            text = f"total = {i}\n"
            await why.wrote(f"s{i}", f"Count {i}", "edit", "codex", "count.py", "", text, project=repo)
            if i == 0:
                first = next(iter(why._origins.values()))._journal.db
            (repo / "count.py").write_text(text)
            await why.landed(f"s{i}", _commit(repo, "Count"), project=repo)

        assert first is not None
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            first.execute("SELECT 1")
        found = await why.why(tmp_path / "project-0", "count.py", 1, "total = 0\n")
        assert (found.kind, found.session, found.message) == ("step", "s0", "Count 0")
        assert len(why._origins) <= 4
    finally:
        await why.close()


async def test_work_why_forget_and_followed_survive_restart_and_multiple_projects(
    tmp_path: Path,
) -> None:
    db = Database(get_db_path())
    await db.init()
    repo_a = _make_repo(tmp_path, "repo-a")
    repo_b = _make_repo(tmp_path, "repo-b")
    empty_repo = _make_repo(tmp_path, "empty-repo")
    (repo_a / "a.py").write_text("alpha_value = 1\n")
    base_a = _commit(repo_a, "Init A")
    (repo_b / "b.py").write_text("beta_value = 1\n")
    base_b = _commit(repo_b, "Init B")

    await db.create_session(
        session_id="s-restart",
        title="Restart test",
        workspace_path=str(repo_b),
        model_id="default",
    )

    why = WorkWhy(db=db)
    try:
        # Open project A first so both A and B sit in self._origins.
        await why.wrote(
            "s-a", "Alpha prompt", "tc-a", "codex", "a.py", "alpha_value = 1\n",
            "alpha_value = 2\n", project=repo_a,
        )
        (repo_a / "a.py").write_text("alpha_value = 2\n")
        await why.landed("s-a", _commit(repo_a, "Update A"), project=repo_a)

        updated_b = "beta_value = 2\n"
        await why.wrote(
            "s-restart",
            "Erase me after restart",
            "tc-b",
            "codex",
            "b.py",
            "beta_value = 1\n",
            updated_b,
            project=repo_b,
        )
        (repo_b / "b.py").write_text(updated_b)
        old_sha = _commit(repo_b, "Update B")
        await why.landed("s-restart", old_sha, project=repo_b)

        # Simulate uncached old_sha with both A and B open; only B owns old_sha.
        why._commit_projects.clear()
        _git(repo_b, "reset", "--soft", base_b)
        mid_sha = _commit(repo_b, "Rewritten B mid")
        await why.followed(old_sha, mid_sha)
        assert why._commit_projects.get(mid_sha) == str(repo_b.resolve())

        _git(repo_b, "reset", "--soft", base_b)
        final_sha = _commit(repo_b, "Rewritten B final")
        await why.followed(mid_sha, final_sha)
        res_mid = await why.why(repo_b, "b.py", 1, updated_b)
        assert res_mid.commit == final_sha
    finally:
        await why.close()

    # Delete session row and start a fresh WorkWhy (simulating helper restart).
    await db.delete_session("s-restart")
    why_after = WorkWhy(db=db)
    try:
        # Rewriting after restart changes author and message so only followed() can link it.
        _git(repo_b, "reset", "--soft", base_b)
        _git(repo_b, "add", "-A")
        _git(
            repo_b,
            "-c",
            "user.name=Other",
            "-c",
            "user.email=other@example.org",
            "commit",
            "-qm",
            "Completely renamed commit",
        )
        after_restart_sha = _git(repo_b, "rev-parse", "HEAD")
        await why_after.followed(final_sha, after_restart_sha)

        await why_after.forget("s-restart")
        db_b = _db_path_for(str(repo_b), None)
        assert b"Erase me after restart" not in db_b.read_bytes()

        found_b = await why_after.why(repo_b, "b.py", 1, updated_b)
        assert found_b.kind == "step"
        assert found_b.commit == after_restart_sha
        assert found_b.message is None
        assert found_b.worker == "codex"

        # Passing an unknown project to forget must not create an empty sqlite file.
        await why_after.forget("s-never", project=empty_repo)
        assert not _db_path_for(str(empty_repo), None).exists()
        assert base_a != final_sha
    finally:
        await why_after.close()


async def test_work_why_reports_still_reading_and_git_commit_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path)
    src = repo / "app.py"
    src.write_text("value = 1\n")
    commit_sha = _commit(repo, "Add value (#42)")

    why = WorkWhy()
    try:
        monkeypatch.setattr(origins_pkg, "_PATIENCE", 0)
        pending = await why.why(repo, "app.py", 1, "value = 1\n")
        assert pending.is_looking is True
        assert pending.origins == []
        assert pending.note == NOTE_CHECKING
        _assert_note_fits(pending.note)

        # Wait for the background reader subprocess by restoring patience.
        monkeypatch.setattr(origins_pkg, "_PATIENCE", 5.0)
        found = await why.why(repo, "app.py", 1, "value = 1\n")
        assert found.is_looking is False
        assert found.kind == "git"
        assert found.commit == commit_sha
        assert found.author == "Sam"
        assert found.pull_request == 42
        assert found.message == "Add value (#42)"
        assert found.note.startswith("Committed by Sam on ")
        assert found.note.endswith("outside Hypergravity")
        _assert_note_fits(found.note)
    finally:
        await why.close()


async def test_work_why_close_waits_for_inflight_and_blocks_new_opens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path)
    (repo / "app.py").write_text("value = 1\n")
    _commit(repo, "Initial")

    why = WorkWhy()
    monkeypatch.setattr(origins_pkg, "_PATIENCE", 0.5)
    task = asyncio.create_task(why.why(repo, "app.py", 1, "value = 1\n"))
    await asyncio.sleep(0.05)
    await why.close()
    result = await task
    assert result.file == "app.py"

    after_close = await why.why(repo, "app.py", 1, "value = 1\n")
    assert after_close.origins == []
    assert after_close.note == NOTE_MISSING
    assert not why._origins


async def test_work_why_hides_held_back_symlinks_and_scrubs_secrets(tmp_path: Path) -> None:
    db = Database(get_db_path())
    await db.init()
    repo = _make_repo(tmp_path)
    env_secret = "zamboni_walrus_otter"
    fresh_env_secret = "marigold_quartz_anchor"
    sub_env_secret = "platypus_cobalt_velvet"
    api_secret = "sk-proj-abcdefghij0123456789"
    (repo / "app.py").write_text("default_rate = 1\n")
    _commit(repo, f"Add app with {env_secret} and {api_secret}", "app.py")
    # Keep .env untracked so the test mirrors a normal project folder.
    (repo / ".env").write_text(f"CUSTOM_SECRET={env_secret}\n")
    # Symlinks inside the repo must not bypass secret-file skipping or containment.
    (repo / "notes.txt").symlink_to(".env")
    (repo / "out.txt").symlink_to("/etc/passwd")

    await db.create_session(
        session_id="s-secret", title="Secret step", workspace_path=str(repo), model_id="default"
    )
    await db.create_session(
        session_id="s-env", title="Env step", workspace_path=str(repo), model_id="default"
    )
    await _add_step_message(db, "s-secret", "m-secret", "tc-secret")
    await _add_step_message(db, "s-env", "m-env", "tc-env")
    await _add_step_message(db, "s-env", "m-env-2", "tc-env-2")

    why = WorkWhy(db=db)
    try:
        # Secret files and symlinks to secrets or outside paths never return origins or record edits.
        for bad in (".env", "notes.txt", "out.txt"):
            res = await why.why(repo, bad, 1, f"CUSTOM_SECRET={env_secret}\n")
            assert res.origins == []
            assert res.note == NOTE_MISSING
        await why.wrote(
            "s-secret",
            "Touch alias",
            "tc-secret",
            "codex",
            "notes.txt",
            None,
            f"CUSTOM_SECRET={env_secret}\n",
            folder=repo,
        )
        db_file = _db_path_for(str(repo), None)
        assert not db_file.exists()

        # Fresh WorkWhy calls nets.begin() automatically so .env values and API keys are scrubbed.
        git_result = await why.why(repo, "app.py", 1, "default_rate = 1\n")
        assert git_result.message is not None
        assert env_secret not in git_result.message
        assert api_secret not in git_result.message
        assert git_result.commit is not None and len(git_result.commit) == 40
        assert env_secret not in git_result.note
        assert api_secret not in git_result.note

        # Held-back step request hides prompt text, step ID, and resolved message_id.
        after = "default_rate = 1\nretry_limit = 5\n"
        await why.wrote(
            "s-secret",
            f"Use the password hunter2 and {api_secret}",
            "tc-secret",
            "codex",
            "app.py",
            "default_rate = 1\n",
            after,
            project=repo,
        )
        held = await why.why(repo, "app.py", 2, after)
        assert held.is_held_back is True
        assert held.message is None
        assert held.step is None
        assert held.message_id is None
        assert held.worker == "codex"
        assert "hunter2" not in held.note
        assert api_secret not in held.note
        assert b"hunter2" not in db_file.read_bytes()
        assert api_secret.encode() not in db_file.read_bytes()

        # New .env values written immediately after the first call (within 0.5s) and in sub/.env are scrubbed.
        (repo / ".env").write_text(
            f"CUSTOM_SECRET={env_secret}\nFRESH_SECRET={fresh_env_secret}\n"
        )
        (repo / "sub").mkdir()
        (repo / "sub" / ".env").write_text(f"SUB_SECRET={sub_env_secret}\n")

        third = after + "config_value = read_setting()\n"
        await why.wrote(
            "s-env",
            f"Read {env_secret}, {fresh_env_secret}, and {sub_env_secret}",
            "tc-env",
            "codex",
            "app.py",
            after,
            third,
            project=repo,
        )
        (repo / "app.py").write_text(third)
        sha = _commit(repo, "Add config value", "app.py")
        await why.landed(
            "s-env",
            sha,
            {
                "state": "failed",
                "failed": 1,
                "first_failure": f"leaked {fresh_env_secret} and {sub_env_secret}",
            },
            project=repo,
        )
        env_step = await why.why(repo, "app.py", 3, third)
        assert env_step.message_id == "m-env"
        assert env_step.message is not None
        for secret in (env_secret, fresh_env_secret, sub_env_secret):
            assert secret not in env_step.message
            assert secret not in env_step.checks["first_failure"]
            assert secret.encode() not in db_file.read_bytes()
        assert "1 check failed" in env_step.note

        # Non-primary held-back origin in origins[1:] also hides prompt text and step ID.
        layered = "default_rate = 1\nretry_limit = 9\nconfig_value = read_setting()\n"
        await why.wrote(
            "s-env",
            "Raise retry limit",
            "tc-env-2",
            "claude",
            "app.py",
            third,
            layered,
            project=repo,
        )
        stacked = await why.why(repo, "app.py", 2, layered)
        assert stacked.message_id == "m-env-2"
        assert any(
            origin.is_held_back and origin.message is None and origin.step is None
            for origin in stacked.origins[1:]
        )
    finally:
        await why.close()
