"""Tests for night-shift queue storage, secret scrubbing, rules_store journal adapter, and planning."""

from __future__ import annotations

import errno
import json
import os
import sqlite3
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from hypergravity_server import words
from hypergravity_server.db import Database, utc_now
from hypergravity_server.files.hiding import Values
from hypergravity_server.files.net import Nets, set_global_source, set_global_values
from hypergravity_server.files.spots import Refused
from hypergravity_server.models import ChatMessage
from hypergravity_server.night_plan import (
    DEFAULT_FIVE_HOUR_SHARE,
    DEFAULT_TASK_MINUTES,
    DEFAULT_WEEKLY_SHARE,
    TaskEstimate,
    compute_morning_target,
    load_agent_estimates,
    plan_shift,
    resolve_estimate,
)
from hypergravity_server.night_store import (
    OWNER_KIND_NIGHT,
    NightConflictError,
    NightNonGitError,
    NightNotFoundError,
    NightStore,
    NightValidationError,
    is_enospc_error,
)
from hypergravity_server.pacing import Pacer
from hypergravity_server.rules_store import WEBHOOK_GLOBAL_SOURCE, RulesStore, load_open_runs

LOCAL_TZ = timezone(timedelta(hours=-7))


def _init_git_repo(path: Path, *, with_commit: bool = True) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=path, check=True)
    if with_commit:
        (path / "README.md").write_text("hello\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=path, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=path, check=True)
    return path


async def _make_store(tmp_path: Path, *, nets: Nets | None = None) -> tuple[Database, RulesStore, NightStore]:
    db = Database(tmp_path / "hypergravity.db")
    await db.init()
    rules_store = RulesStore(db)
    store = NightStore(db, rules_store=rules_store, nets=nets)
    return db, rules_store, store


@pytest.fixture(autouse=True)
def _clean_global_secrets() -> Any:
    set_global_values(None)
    set_global_source(WEBHOOK_GLOBAL_SOURCE, None)
    yield
    set_global_values(None)
    set_global_source(WEBHOOK_GLOBAL_SOURCE, None)


def _all_db_bytes(db: Database) -> bytes:
    data = db.db_path.read_bytes()
    wal = db.db_path.with_name(db.db_path.name + "-wal")
    if wal.exists():
        data += wal.read_bytes()
    return data


async def test_a_database_held_for_a_moment_is_asked_again(tmp_path: Path) -> None:
    class Held:
        def __init__(self, times: int, why: str) -> None:
            self.left, self.why, self.asked = times, why, 0

        async def executescript(self, script: str) -> None:
            self.asked += 1
            assert "synchronous = FULL" in script
            if self.left:
                self.left -= 1
                raise sqlite3.OperationalError(self.why)

    db = Database(tmp_path / "held.db")
    brief = Held(2, "database is locked")
    await db._configure_conn(brief, synchronous="full")  # type: ignore[arg-type]
    assert brief.asked == 3
    for conn, asked in ((Held(9, "database is locked"), 3), (Held(9, "disk I/O error"), 1)):
        with pytest.raises(sqlite3.OperationalError):
            await db._configure_conn(conn, synchronous="full")  # type: ignore[arg-type]
        assert conn.asked == asked
    with pytest.raises(ValueError):
        await db._configure_conn(brief, synchronous="SOMETIMES")  # type: ignore[arg-type]


async def test_an_open_connection_has_all_its_settings(tmp_path: Path) -> None:
    db = Database(tmp_path / "set.db")
    await db.init()
    async with db._connect() as conn:
        await db._configure_conn(conn, synchronous="FULL")
        assert not conn.in_transaction
        for name, value in (("foreign_keys", 1), ("synchronous", 2), ("busy_timeout", 5000), ("journal_size_limit", 4194304)):
            async with conn.execute(f"PRAGMA {name}") as cursor:
                assert await cursor.fetchone() == (value,), name



async def test_lazy_schema_uses_run_write_no_extra_journal_no_session_fk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, _, store = await _make_store(tmp_path)
    async with db._connect() as conn:
        async with conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'") as cur:
            before = {str(r[0]) for r in await cur.fetchall()}
    assert "night_shifts" not in before
    assert "night_tasks" not in before
    assert "night_events" not in before

    write_calls = 0
    real_run_write = db._run_write

    async def spy_run_write(fn: Any) -> Any:
        nonlocal write_calls
        write_calls += 1
        return await real_run_write(fn)

    monkeypatch.setattr(db, "_run_write", spy_run_write)
    await store.ensure_schema()
    assert write_calls == 1
    await store.ensure_schema()
    assert write_calls == 1

    async with db._connect() as conn:
        async with conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'") as cur:
            after = {str(r[0]) for r in await cur.fetchall()}
        assert {"night_shifts", "night_tasks"} <= after
        assert "night_events" not in after
        assert not any(name.startswith("night_journal") for name in after)

        async with conn.execute("PRAGMA foreign_key_list(night_tasks)") as cur:
            assert await cur.fetchall() == []
        async with conn.execute("PRAGMA foreign_key_list(night_shifts)") as cur:
            assert await cur.fetchall() == []

    # Deleting a session row must not delete or modify its night task.
    repo = _init_git_repo(tmp_path / "repo")
    session = await db.create_session(title="Night copy", workspace_path=str(repo), model_id="m1")
    task = await store.add_task(project=str(repo), prompt="Fix CSV header wrap")
    await store.update_task(str(task["id"]), session_id=session.id)

    async with db._connect() as conn:
        await conn.execute("PRAGMA foreign_keys = ON")
        await conn.execute("DELETE FROM sessions WHERE id = ?", (session.id,))
        await conn.commit()

    kept = await store.get_task(str(task["id"]))
    assert kept is not None
    assert kept["session_id"] == session.id
    assert kept["prompt"] == "Fix CSV header wrap"


async def test_non_git_folders_are_refused_and_git_subfolders_resolve_root(tmp_path: Path) -> None:
    _, _, store = await _make_store(tmp_path)
    plain = tmp_path / "plain"
    plain.mkdir()
    missing = tmp_path / "does-not-exist"
    bare = tmp_path / "bare.git"
    subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)

    for folder in (plain, missing, bare, ""):
        with pytest.raises(NightNonGitError) as exc_info:
            await store.add_task(project=str(folder), prompt="Do something")
        assert exc_info.value.status_code == 409
        assert exc_info.value.detail == words.NIGHT_NEEDS_GIT

    assert await store.list_tasks() == []

    repo = _init_git_repo(tmp_path / "harbor-api")
    sub = repo / "src" / "api"
    sub.mkdir(parents=True)
    task = await store.add_task(project=str(sub), prompt="Add retry timeout test")
    assert task["project"] == os.path.realpath(repo)

    # Empty git repo with no commits yet is still recognized as Git at queue time.
    empty_git = _init_git_repo(tmp_path / "empty-git", with_commit=False)
    empty_task = await store.add_task(project=str(empty_git), prompt="First commit task")
    assert empty_task["project"] == os.path.realpath(empty_git)


async def test_queue_settings_reorder_remove_and_policy_guards(tmp_path: Path) -> None:
    _, _, store = await _make_store(tmp_path)
    repo = _init_git_repo(tmp_path / "harbor-api")

    draft = await store.get_or_create_draft_shift()
    assert draft["state"] == "draft"
    assert draft["morning_hour"] == 7
    assert draft["disk_floor_gb"] == 5.0
    assert draft["only_when_idle"] is False

    for bad_hour in (24, -1, True, 7.5):
        with pytest.raises(NightValidationError):
            await store.update_settings(morning_hour=bad_hour)  # type: ignore[arg-type]
    for bad_floor in (0.5, 101.0, float("nan"), float("inf"), True):
        with pytest.raises(NightValidationError):
            await store.update_settings(disk_floor_gb=bad_floor)  # type: ignore[arg-type]
    with pytest.raises(NightValidationError):
        await store.update_settings(only_when_idle=1)  # type: ignore[arg-type]

    updated_shift = await store.update_settings(morning_hour=6, disk_floor_gb=8.5, only_when_idle=True)
    assert updated_shift["morning_hour"] == 6
    assert updated_shift["disk_floor_gb"] == 8.5
    assert updated_shift["only_when_idle"] is True

    with pytest.raises(NightValidationError):
        await store.add_task(project=str(repo), prompt="Run freely", sandbox_policy="unrestricted")
    with pytest.raises(NightValidationError):
        await store.add_task(project=str(repo), prompt="   ")
    with pytest.raises(NightValidationError):
        await store.add_task(project=str(repo), prompt="Task", source="email")

    t1 = await store.add_task(project=str(repo), prompt="First task", source="composer")
    t2 = await store.add_task(project=str(repo), prompt="Second task", source="issue", source_ref="harbor-api#12")
    t3 = await store.add_task(project=str(repo), prompt="Third task", source="open_point", source_ref="s-1:2")
    assert [t1["position"], t2["position"], t3["position"]] == [1, 2, 3]
    assert t1["agent_mode"] == "agent"
    assert t1["sandbox_policy"] == "workspace"
    assert t1["auto_approve"] is True

    with pytest.raises(NightValidationError):
        await store.update_task(str(t1["id"]), sandbox_policy="unrestricted")
    with pytest.raises(NightValidationError):
        await store.update_task(str(t1["id"]), pending_kind="unknown_kind")
    with pytest.raises(NightValidationError):
        await store.update_task(str(t1["id"]), title=None)

    with pytest.raises(NightValidationError):
        await store.reorder_tasks([str(t1["id"]), str(t1["id"])])
    with pytest.raises(NightValidationError):
        await store.reorder_tasks([str(t1["id"]), str(t2["id"])])

    reordered = await store.reorder_tasks([str(t3["id"]), str(t1["id"]), str(t2["id"])])
    assert [r["id"] for r in reordered] == [t3["id"], t1["id"], t2["id"]]
    assert [r["position"] for r in reordered] == [1, 2, 3]

    await store.update_task(str(t3["id"]), state="running")
    with pytest.raises(NightConflictError):
        await store.remove_task(str(t3["id"]))
    reordered_after = await store.reorder_tasks([str(t2["id"]), str(t1["id"])])
    assert [(r["id"], r["position"]) for r in reordered_after] == [
        (t3["id"], 1),
        (t2["id"], 2),
        (t1["id"], 3),
    ]

    assert await store.remove_task(str(t2["id"])) is True
    assert await store.remove_task(str(t2["id"])) is False
    remaining = await store.list_tasks(shift_id=str(draft["id"]))
    assert [(r["id"], r["position"]) for r in remaining] == [(t3["id"], 1), (t1["id"], 2)]


async def test_secret_scrubbing_rotated_deleted_heard_query_assign_and_pem(tmp_path: Path) -> None:
    env_old = "cobalt-old-739152-secret"
    env_new = "amber-new-482910-secret"
    heard_secret = "emerald-heard-654321-secret"
    short_overlap = "abc123def4567"
    long_overlap = "abc123def456789012345678"
    global_secret = "whsec_global_night_secret_887766"
    token_secret = "sk_live_51NightTestSecret123456"
    query_secret = "my_secret_123"
    assign_secret = "spaced_pass_987"
    userinfo_secret = "url_pw_456"
    pem_header = "-----BEGIN PRIVATE KEY-----"
    pem_body = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSj"

    repo = _init_git_repo(tmp_path / "billing")
    copy_dir = _init_git_repo(tmp_path / "billing-copy")
    (repo / ".env").write_text(
        f"BILLING_PASS={env_old}\nSHORT_KEY={short_overlap}\n",
        encoding="utf-8",
    )

    hook_vals = Values()
    hook_vals.learn("rules_webhooks", json.dumps({"WEBHOOK_SECRET": global_secret}))
    set_global_source(WEBHOOK_GLOBAL_SOURCE, hook_vals)

    begun: list[tuple[str, tuple[str, ...]]] = []

    class SpyNets(Nets):
        async def begin(self, session_id: str, *folders: str) -> None:
            begun.append((session_id, folders))
            await super().begin(session_id, *folders)

    nets = SpyNets()
    db, rules_store, store = await _make_store(tmp_path, nets=nets)

    # Unstored secret shapes: URL query param, spaced KEY = value, userinfo password, PEM block/header.
    shaped_task = await store.add_task(
        project=str(repo),
        prompt=(
            f"Fix webhook https://example.com/hook?api_key={query_secret}&mode=test "
            f"and https://user:{userinfo_secret}@example.com/api, "
            f"set PASSWORD = {assign_secret}, remove {pem_header}\n{pem_body}\n-----END PRIVATE KEY-----"
        ),
        title=f"Check {pem_header} and api_key={query_secret}",
    )
    assert query_secret not in shaped_task["prompt"]
    assert assign_secret not in shaped_task["prompt"]
    assert userinfo_secret not in shaped_task["prompt"]
    assert pem_header not in shaped_task["prompt"]
    assert pem_body not in shaped_task["prompt"]
    assert pem_header not in shaped_task["title"]
    assert query_secret not in shaped_task["title"]
    assert "mode=test" in shaped_task["prompt"]
    assert "https://user:...@example.com/api" in shaped_task["prompt"]
    assert "PASSWORD = ..." in shaped_task["prompt"]

    # Prime session net with env_old + long_overlap + heard_secret, then rotate and delete .env.
    await nets.begin("sess-night-1", str(copy_dir), str(repo))
    nets.hear("sess-night-1", {"path": ".env", "content": f"HEARD_KEY={heard_secret}\nLONG_KEY={long_overlap}\n"})
    (repo / ".env").write_text(f"BILLING_PASS={env_new}\n", encoding="utf-8")
    (repo / ".env").unlink()

    # Single-folder begin (project only, no copy_path) must still call nets.begin.
    single_task = await store.add_task(project=str(repo), prompt="Single folder check")
    begun.clear()
    await store.update_task(
        str(single_task["id"]),
        session_id="sess-single",
        pending_kind="question",
        pending_text=f"Check {token_secret}?",
    )
    assert begun == [("sess-single", (os.path.realpath(repo),))]

    # Two-folder call must pass (copy_path, project) order and redact rotated/deleted/heard values.
    begun.clear()
    updated = await store.update_task(
        str(shaped_task["id"]),
        session_id="sess-night-1",
        copy_path=str(copy_dir),
        pending_kind="question",
        pending_text=f"Confirm {env_old}, {heard_secret}, {long_overlap}, and {global_secret}?",
        outcome_reason=f"Failed with {env_old} and PASSWORD = {assign_secret} and {pem_header}",
    )
    assert updated is not None
    assert begun[-1] == ("sess-night-1", (os.path.realpath(copy_dir), os.path.realpath(repo)))

    run = await store.start_task_run(
        str(shaped_task["id"]),
        session_id="sess-night-1",
        copy_path=str(copy_dir),
        summary=f"Summary {env_old} {heard_secret} ?api_key={query_secret}",
        detail_json={"note": f"Started {env_old} {long_overlap} PASSWORD = {assign_secret}"},
    )
    step = await store.begin_task_step(
        str(run["run_id"]),
        task_id=str(shaped_task["id"]),
        step_id="agent",
        detail_json={"prompt": f"Step {heard_secret} {pem_header}"},
    )
    await store.update_task_step(
        str(step["step_run_id"]),
        task_id=str(shaped_task["id"]),
        state="failed",
        result_json={"stdout": f"out={env_old} https://example.com/?token={query_secret}"},
        error=f"err {env_old} {heard_secret} {token_secret}",
    )
    # Also test update_shift redacts session-net secrets retained after .env deletion.
    await store.update_shift(
        str(shaped_task["shift_id"]),
        stop_reason=f"Stopped near {env_old} and {heard_secret} and {global_secret}",
        report_json={
            "shift_id": shaped_task["shift_id"],
            "stop_reason": f"Disk near {env_old} PASSWORD = {assign_secret}",
            "needs_you": [
                {
                    "task_id": shaped_task["id"],
                    "question": f"Use {long_overlap} or {heard_secret} or {pem_header}?",
                }
            ],
        },
        report_seen=False,
    )

    stored_task = await store.get_task(str(shaped_task["id"]))
    stored_shift = await store.get_shift(str(shaped_task["shift_id"]))
    events = await rules_store.list_journal_events(
        owner_kind=OWNER_KIND_NIGHT, owner_id=str(shaped_task["id"])
    )
    assert stored_task is not None and stored_shift is not None and events

    combined_text = json.dumps(
        {
            "task": stored_task,
            "shift": stored_shift,
            "run": await rules_store.get_run(str(run["run_id"])),
            "steps": await rules_store.list_steps(str(run["run_id"])),
            "events": events,
        }
    )
    db_bytes = _all_db_bytes(db)
    for secret in (
        env_old,
        heard_secret,
        long_overlap,
        "89012345678",
        global_secret,
        token_secret,
        query_secret,
        assign_secret,
        userinfo_secret,
        pem_header,
        pem_body,
    ):
        assert secret not in combined_text
        assert secret.encode("utf-8") not in db_bytes
    assert json.loads(str(stored_shift["report_json"]))["needs_you"][0]["task_id"] == shaped_task["id"]


async def test_atomic_journal_transitions_state_guards_and_step_validation(tmp_path: Path) -> None:
    db, rules_store, store = await _make_store(tmp_path)
    repo = _init_git_repo(tmp_path / "harbor-api")
    task = await store.add_task(project=str(repo), prompt="Fix retry backoff")
    other_task = await store.add_task(project=str(repo), prompt="Other task")
    tid = str(task["id"])
    other_tid = str(other_task["id"])

    session = await db.create_session(title="Night run", workspace_path=str(repo), model_id="m1")
    other_run = await store.start_task_run(
        other_tid, session_id=session.id, copy_path=str(repo), state="session_created"
    )
    other_step = await store.begin_task_step(
        str(other_run["run_id"]), task_id=other_tid, step_id="other-step"
    )

    # Trigger failure on rule_journal_events must roll back start_task_run, begin_task_step,
    # mark_dispatching, update_task_run, and update_task_step atomically.
    assert tid.replace("-", "").isalnum()
    async with db._connect() as conn:
        await conn.execute(
            f"""
            CREATE TRIGGER abort_start_event BEFORE INSERT ON rule_journal_events
            WHEN NEW.event_kind = 'session_created' AND NEW.owner_id = '{tid}'
            BEGIN SELECT RAISE(ABORT, 'journal_abort'); END
            """
        )
        await conn.commit()

    with pytest.raises(sqlite3.IntegrityError, match="journal_abort"):
        await store.start_task_run(tid, session_id=session.id, copy_path=str(repo), state="session_created")
    assert (await store.get_task(tid))["state"] == "queued"
    assert await rules_store.list_runs(owner_kind=OWNER_KIND_NIGHT, owner_id=tid) == []

    async with db._connect() as conn:
        await conn.execute("DROP TRIGGER abort_start_event")
        await conn.commit()

    run = await store.start_task_run(tid, session_id=session.id, copy_path=str(repo), state="session_created")
    rid = str(run["run_id"])
    assert (await store.get_task(tid))["state"] == "session_created"

    # step_started rollback leaves zero orphan rule_step_runs rows.
    async with db._connect() as conn:
        await conn.execute(
            f"""
            CREATE TRIGGER abort_step_event BEFORE INSERT ON rule_journal_events
            WHEN NEW.event_kind = 'step_started' AND NEW.owner_id = '{tid}'
            BEGIN SELECT RAISE(ABORT, 'step_abort'); END
            """
        )
        await conn.commit()

    with pytest.raises(sqlite3.IntegrityError, match="step_abort"):
        await store.begin_task_step(rid, task_id=tid, step_id="implement")
    assert await rules_store.list_steps(rid) == []

    async with db._connect() as conn:
        await conn.execute("DROP TRIGGER abort_step_event")
        await conn.commit()

    step = await store.begin_task_step(rid, task_id=tid, step_id="implement", kind="agent", effect="local_copy")
    step_id = str(step["step_run_id"])

    # mark_dispatching validates step_run_id belongs to (run_id, task_id).
    with pytest.raises(NightNotFoundError):
        await store.mark_dispatching(tid, run_id=rid, session_id=session.id, step_run_id="missing-step")
    with pytest.raises(NightConflictError):
        await store.mark_dispatching(
            tid, run_id=rid, session_id=session.id, step_run_id=str(other_step["step_run_id"])
        )

    # Atomic rollback if journal insert fails during mark_dispatching.
    async with db._connect() as conn:
        await conn.execute(
            f"""
            CREATE TRIGGER abort_dispatch_event BEFORE INSERT ON rule_journal_events
            WHEN NEW.event_kind = 'dispatching' AND NEW.owner_id = '{tid}'
            BEGIN SELECT RAISE(ABORT, 'dispatch_abort'); END
            """
        )
        await conn.commit()

    with pytest.raises(sqlite3.IntegrityError, match="dispatch_abort"):
        await store.mark_dispatching(tid, run_id=rid, session_id=session.id, step_run_id=step_id)
    after_abort = await store.get_task(tid)
    assert after_abort["state"] == "session_created"
    assert after_abort["dispatch_msg_count"] is None
    assert after_abort["run_started_at"] is None
    assert (await rules_store.get_run(rid))["state"] == "session_created"

    async with db._connect() as conn:
        await conn.execute("DROP TRIGGER abort_dispatch_event")
        await conn.commit()

    await db.add_message(
        ChatMessage(id="msg-1", session_id=session.id, role="user", content="Sent once", created_at=utc_now())
    )
    dispatching = await store.mark_dispatching(
        tid, run_id=rid, session_id=session.id, copy_path=str(repo), step_run_id=step_id
    )
    assert dispatching["state"] == "dispatching"
    assert dispatching["dispatch_msg_count"] == 1

    # Retrying mark_dispatching after a message is saved must fail without overwriting dispatch_msg_count.
    await db.add_message(
        ChatMessage(id="msg-2", session_id=session.id, role="user", content="Later", created_at=utc_now())
    )
    with pytest.raises(NightConflictError):
        await store.mark_dispatching(tid, run_id=rid, session_id=session.id, step_run_id=step_id)
    assert (await store.get_task(tid))["dispatch_msg_count"] == 1

    # update_task_run validates step_run_id and rolls back on journal failure.
    with pytest.raises(NightConflictError):
        await store.update_task_run(
            rid, task_id=tid, state="running", step_run_id=str(other_step["step_run_id"])
        )
    assert (await rules_store.get_run(rid))["state"] == "dispatching"

    async with db._connect() as conn:
        await conn.execute(
            f"""
            CREATE TRIGGER abort_step_update BEFORE INSERT ON rule_journal_events
            WHEN NEW.event_kind = 'step_updated' AND NEW.owner_id = '{tid}'
            BEGIN SELECT RAISE(ABORT, 'step_update_abort'); END
            """
        )
        await conn.commit()

    with pytest.raises(sqlite3.IntegrityError, match="step_update_abort"):
        await store.update_task_step(step_id, task_id=tid, state="failed", error="oops")
    assert (await rules_store.get_step(step_id))["state"] == "running"


async def test_journal_adapter_open_runs_and_enospc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, rules_store, store = await _make_store(tmp_path)
    repo = _init_git_repo(tmp_path / "harbor-api")
    task = await store.add_task(project=str(repo), prompt="Fix retry backoff")
    tid = str(task["id"])

    rule_run = await rules_store.create_run(
        owner_kind="rule", owner_id="r-1", rule_id="r-1", trigger_kind="schedule", state="running"
    )
    terminal_night = await rules_store.create_run(
        owner_kind="night",
        owner_id="nt-old",
        trigger_kind="night",
        state="ready",
        ended_at="2026-12-26T05:00:00Z",
    )

    session = await db.create_session(title="Night run", workspace_path=str(repo), model_id="m1")
    await db.add_message(
        ChatMessage(id="msg-prior-1", session_id=session.id, role="user", content="Prior message", created_at=utc_now())
    )
    run = await store.start_task_run(tid, session_id=session.id, copy_path=str(repo), state="session_created")
    rid = str(run["run_id"])
    assert run["owner_kind"] == "night"
    assert run["owner_id"] == tid

    with pytest.raises(NightConflictError):
        await store.mark_dispatching(tid, run_id=str(rule_run["run_id"]), session_id=session.id)
    with pytest.raises(NightConflictError):
        await store.update_task_run(str(rule_run["run_id"]), task_id=tid, state="running")
    with pytest.raises(NightConflictError):
        await store.begin_task_step(str(rule_run["run_id"]), task_id=tid, step_id="s1")

    step = await store.begin_task_step(rid, task_id=tid, step_id="implement", kind="agent", effect="local_copy")
    await store.mark_dispatching(
        tid, run_id=rid, session_id=session.id, copy_path=str(repo), step_run_id=str(step["step_run_id"])
    )

    open_calls: list[str] = []
    real_load_open = rules_store.load_open_runs

    async def spy_load_open(owner_kind: str) -> list[dict[str, Any]]:
        open_calls.append(owner_kind)
        return await real_load_open(owner_kind)

    monkeypatch.setattr(rules_store, "load_open_runs", spy_load_open)
    open_runs = await store.load_open_runs()
    assert open_calls == ["night"]
    assert [r["run_id"] for r in open_runs] == [rid]
    assert str(rule_run["run_id"]) not in {r["run_id"] for r in open_runs}
    assert str(terminal_night["run_id"]) not in {r["run_id"] for r in open_runs}
    assert len(open_runs[0]["steps"]) == 1
    assert [r["run_id"] for r in await load_open_runs(db, "night")] == [rid]

    assert is_enospc_error(OSError(errno.ENOSPC, "No space left on device")) is True
    assert is_enospc_error(OSError(errno.EDQUOT, "Disk quota exceeded")) is True
    assert is_enospc_error(Refused(507, "no space")) is True
    assert is_enospc_error(sqlite3.OperationalError("database or disk is full")) is True
    wrapped = RuntimeError("write failed")
    wrapped.__cause__ = OSError(errno.ENOSPC, "No space left on device")
    assert is_enospc_error(wrapped) is True
    assert is_enospc_error(ValueError("unrelated")) is False

    assert await store.get_disk_paused() is False
    await store.record_disk_full(
        OSError(errno.ENOSPC, "No space left on device"),
        run_id=rid,
        task_id=tid,
        reason="Free disk space fell to 4.8 GB, minimum is 5.0 GB.",
    )
    assert await store.get_disk_paused() is True
    assert (await rules_store.get_globals())["disk_paused"] == 1

    events = await store.list_journal_events(run_id=rid, task_id=tid)
    assert [str(ev["event_kind"]) for ev in events] == [
        "session_created",
        "step_started",
        "dispatching",
        "disk_paused",
    ]
    assert json.loads(str(events[2]["detail_json"]))["dispatch_msg_count"] == 1

    await store.set_disk_paused(False, run_id=rid, task_id=tid, reason="Space freed.")
    assert await store.get_disk_paused() is False

    real_db_write = db._run_write
    fail_once = True

    async def fail_full(fn: Any) -> Any:
        nonlocal fail_once
        if fail_once:
            fail_once = False
            raise sqlite3.OperationalError("database or disk is full")
        return await real_db_write(fn)

    monkeypatch.setattr(db, "_run_write", fail_full)
    with pytest.raises(sqlite3.OperationalError, match="disk is full"):
        await store.update_task(tid, outcome_reason="disk full")
    assert await store.get_disk_paused() is True

    with pytest.raises(NightNotFoundError):
        await store.update_task_run("missing-run", task_id=tid, state="running")

    await store.update_task_run(rid, task_id=tid, detail_json={"note": "heartbeat"})
    assert (await store.list_journal_events(run_id=rid, task_id=tid))[-1]["event_kind"] == "run_updated"


def test_morning_target_local_offset_dst_and_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    evening = datetime(2026, 12, 26, 22, 15, 0, tzinfo=LOCAL_TZ)
    _, target = compute_morning_target(7, now=evening, tz=LOCAL_TZ)
    assert target.isoformat(timespec="seconds") == "2026-12-27T07:00:00-07:00"
    assert not target.isoformat().endswith("Z")

    early = datetime(2026, 12, 27, 4, 30, 0, tzinfo=LOCAL_TZ)
    _, same_day = compute_morning_target(7, now=early, tz=LOCAL_TZ)
    assert same_day.isoformat(timespec="seconds") == "2026-12-27T07:00:00-07:00"

    exact = datetime(2026, 12, 27, 7, 0, 0, tzinfo=LOCAL_TZ)
    _, next_day = compute_morning_target(7, now=exact, tz=LOCAL_TZ)
    assert next_day.isoformat(timespec="seconds") == "2026-12-28T07:00:00-07:00"

    # Somebody who works at night may want it done by six in the evening.
    _, by_six = compute_morning_target(18, now=evening, tz=LOCAL_TZ)
    assert by_six.hour == 18 and by_six > evening.astimezone(LOCAL_TZ)

    for bad_hour in (24, -1, True):
        with pytest.raises(ValueError):
            compute_morning_target(bad_hour, now=evening, tz=LOCAL_TZ)  # type: ignore[arg-type]

    # DST transitions with explicit ZoneInfo.
    denver = ZoneInfo("America/Denver")
    fall_back_now = datetime(2026, 10, 31, 23, 0, 0, tzinfo=denver)  # MDT (-06:00)
    fb_now, fb_target = compute_morning_target(7, now=fall_back_now, tz=denver)
    assert fb_target.isoformat(timespec="seconds") == "2026-11-01T07:00:00-07:00"
    assert (fb_target.timestamp() - fb_now.timestamp()) / 60.0 == pytest.approx(540.0)

    spring_now = datetime(2026, 3, 7, 23, 0, 0, tzinfo=denver)  # MST (-07:00)
    sp_now, sp_target = compute_morning_target(7, now=spring_now, tz=denver)
    assert sp_target.isoformat(timespec="seconds") == "2026-03-08T07:00:00-06:00"
    assert (sp_target.timestamp() - sp_now.timestamp()) / 60.0 == pytest.approx(420.0)

    # DST transitions with tz=None using OS timezone per timestamp.
    if hasattr(time, "tzset"):
        old_tz = os.environ.get("TZ")
        monkeypatch.setenv("TZ", "America/Denver")
        time.tzset()
        try:
            os_fb_now, os_fb_target = compute_morning_target(7, now=datetime(2026, 10, 31, 23, 0, 0))
            assert os_fb_target.isoformat(timespec="seconds") == "2026-11-01T07:00:00-07:00"
            assert (os_fb_target.timestamp() - os_fb_now.timestamp()) / 60.0 == pytest.approx(540.0)

            os_sp_now, os_sp_target = compute_morning_target(7, now=datetime(2026, 3, 7, 23, 0, 0))
            assert os_sp_target.isoformat(timespec="seconds") == "2026-03-08T07:00:00-06:00"
            assert (os_sp_target.timestamp() - os_sp_now.timestamp()) / 60.0 == pytest.approx(420.0)

            # Reset label across fall-back boundary uses offset valid at the reset timestamp.
            reset_ts = datetime(2026, 11, 1, 9, 0, 0, tzinfo=denver).timestamp()
            pacer = Pacer(file=None)
            pacer.said_no("codex", reset_ts, os_fb_now.timestamp())
            dst_plan = plan_shift(
                [{"id": "nt-dst", "project": "/work/a", "title": "Pinned", "prompt": "X", "preferred_agent": "codex"}],
                pacer,
                plans=("codex",),
                morning_hour=7,
                now=datetime(2026, 10, 31, 23, 0, 0),
            )
            assert dst_plan.morning_target == "2026-11-01T07:00:00-07:00"
            assert dst_plan.available_minutes == pytest.approx(540.0)
            assert dst_plan.items[0].reason == "Codex limit resets tomorrow at 9:00 AM"
        finally:
            if old_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old_tz
            time.tzset()


async def test_outcomes_estimates_fallback_when_l5_3_missing_or_invalid() -> None:
    assert await load_agent_estimates(None, ["codex", "local"]) == {
        "codex": TaskEstimate(DEFAULT_FIVE_HOUR_SHARE, DEFAULT_WEEKLY_SHARE, DEFAULT_TASK_MINUTES),
        "local": TaskEstimate(DEFAULT_FIVE_HOUR_SHARE, DEFAULT_WEEKLY_SHARE, DEFAULT_TASK_MINUTES),
    }

    class BrokenOutcomes:
        async def record_for(self, *_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError("outcomes unavailable")

    broken = await load_agent_estimates(BrokenOutcomes(), ["codex"])
    assert broken["codex"] == TaskEstimate(0.05, 0.01, 10.0)

    class PartialOutcomes:
        async def record_for(self, agent_id: str, **_kwargs: Any) -> Any:
            if agent_id == "codex":
                return SimpleNamespace(
                    median_minutes=14,
                    median_five_hour_share=float("nan"),
                    median_weekly_share=1.5,
                )
            return SimpleNamespace(median_minutes=True, median_five_hour_share=-0.1, median_weekly_share=0.0)

    partial = await load_agent_estimates(PartialOutcomes(), ["codex", "claude"])
    assert partial["codex"] == TaskEstimate(0.05, 0.01, 14.0)
    assert partial["claude"] == TaskEstimate(0.05, 0.01, 10.0)

    bad_map = {"codex": {"five_hour_share": 0.0, "weekly_share": 0.03, "minutes": -5}}
    assert resolve_estimate("codex", "/work/a", bad_map) == TaskEstimate(0.05, 0.03, 10.0)


def test_plan_shift_sequential_deduction_window_reset_routing_and_time_cap() -> None:
    now = datetime(2026, 12, 26, 23, 0, 0, tzinfo=LOCAL_TZ)
    now_ts = now.timestamp()
    morning_ts = datetime(2026, 12, 27, 7, 0, 0, tzinfo=LOCAL_TZ).timestamp()
    three_hours = now_ts + 3 * 3600
    two_days = now_ts + 2 * 86400

    # 1. Expiring 5-hour window (resets before morning) does NOT constrain overnight budget.
    pacer = Pacer(file=None)
    pacer.saw(
        "codex",
        [
            {"name": "5 hours", "used": 0.98, "resets_at": three_hours},
            {"name": "Week", "used": 0.20, "resets_at": two_days},
        ],
        now_ts,
    )
    before_readings = pacer.readings("codex", now_ts)
    tasks = [
        {"id": "nt-1", "project": "/work/a", "title": "Task 1", "prompt": "One"},
        {"id": "nt-2", "project": "/work/a", "title": "Task 2", "prompt": "Two"},
    ]
    plan = plan_shift(
        tasks,
        pacer,
        plans=("codex",),
        local=("local",),
        morning_hour=7,
        now=now,
        tz=LOCAL_TZ,
        local_names={"local": "Qwen3 14B"},
    )
    assert plan.morning_target == "2026-12-27T07:00:00-07:00"
    assert plan.fits_count == 2
    assert plan.waits_count == 0
    assert plan.not_touched == list(words.NIGHT_NOT_TOUCHED)
    assert plan.items[0].assigned_agent == "codex"
    assert plan.items[0].reason == "Fits, 21% used"
    assert plan.items[1].remaining_share == pytest.approx(0.78)
    assert plan.items[1].reason == "Fits, 22% used"
    assert pacer.readings("codex", now_ts) == before_readings

    # 2. Active 5-hour window extending past morning DOES constrain (0.05/task default).
    early_morning = datetime(2026, 12, 27, 6, 15, 0, tzinfo=LOCAL_TZ)
    early_ts = early_morning.timestamp()
    past_morning = morning_ts + 600
    tight_pacer = Pacer(file=None)
    tight_pacer.saw(
        "codex",
        [
            {"name": "5 hours", "used": 0.90, "resets_at": past_morning},
            {"name": "Week", "used": 0.10, "resets_at": two_days},
        ],
        early_ts,
    )
    four_tasks = [
        {"id": f"nt-{i}", "project": "/work/a", "title": f"Task {i}", "prompt": f"Prompt {i}"}
        for i in range(1, 5)
    ]
    tight_plan = plan_shift(
        four_tasks,
        tight_pacer,
        plans=("codex",),
        local=("local",),
        morning_hour=7,
        now=early_morning,
        tz=LOCAL_TZ,
        local_names={"local": "Qwen3 14B"},
    )
    assert tight_plan.items[0].assigned_agent == "codex"
    assert tight_plan.items[0].remaining_share == pytest.approx(0.05)
    assert [it.assigned_agent for it in tight_plan.items[1:]] == ["local", "local", "local"]
    assert tight_plan.items[1].advice_because == "saving"
    assert tight_plan.items[1].agent_name == "Qwen3 14B"
    assert tight_plan.items[1].reason == "Free on this computer"

    no_local_plan = plan_shift(
        four_tasks[:3],
        tight_pacer,
        plans=("codex",),
        local=(),
        morning_hour=7,
        now=early_morning,
        tz=LOCAL_TZ,
    )
    assert [it.fit for it in no_local_plan.items] == ["fits", "fits", "waits"]
    assert no_local_plan.items[2].reason == "Codex limit resets today at 7:10 AM"

    hard_tasks = [
        {"id": f"nt-h{i}", "project": "/work/a", "title": f"Hard {i}", "prompt": f"H{i}", "is_hard": True}
        for i in range(1, 4)
    ]
    hard_plan = plan_shift(
        hard_tasks,
        tight_pacer,
        plans=("codex",),
        local=("local",),
        morning_hour=7,
        now=early_morning,
        tz=LOCAL_TZ,
    )
    assert [it.fit for it in hard_plan.items] == ["fits", "fits", "waits"]
    assert hard_plan.items[2].reason == "Codex limit resets today at 7:10 AM"

    # 3. Behind-pace plan switches routine tasks to local via Pacer.advise ("saving").
    saving_pacer = Pacer(file=None)
    saving_pacer.saw("codex", [{"name": "Week", "used": 0.90, "resets_at": two_days}], now_ts)
    saving_plan = plan_shift(
        [{"id": "nt-s1", "project": "/work/a", "title": "Routine fix", "prompt": "Fix typo"}],
        saving_pacer,
        plans=("codex",),
        local=("local",),
        morning_hour=7,
        now=now,
        tz=LOCAL_TZ,
        local_names={"local": "Qwen3 14B"},
    )
    assert saving_plan.items[0].assigned_agent == "local"
    assert saving_plan.items[0].advice_because == "saving"
    assert saving_plan.items[0].reason == "Free on this computer"

    # 4. Preserves Pacer hysteresis (`saves=True`) and monthly window `span`.
    hyst_pacer = Pacer(file=None)
    half_week = now_ts + 3.5 * 86400
    hyst_pacer.saw("codex", [{"name": "Week", "used": 0.55, "resets_at": half_week}], now_ts - 86400)
    hyst_pacer.saw("codex", [{"name": "Week", "used": 0.55, "resets_at": half_week}], now_ts)
    assert hyst_pacer._plans["codex"]["saves"] is True
    hyst_plan = plan_shift(
        [{"id": "nt-hy", "project": "/work/a", "title": "Routine", "prompt": "R"}],
        hyst_pacer,
        plans=("codex",),
        local=("local",),
        morning_hour=7,
        now=now,
        tz=LOCAL_TZ,
    )
    assert hyst_plan.items[0].assigned_agent == "local"
    assert hyst_plan.items[0].advice_because == "saving"

    # Monthly window learned at 25 days left, now 5 days left with 20% remaining (5/30 = 16.7% to come).
    month_pacer = Pacer(file=None)
    month_end = now_ts + 5 * 86400
    month_pacer.saw("codex", [{"name": "Month", "used": 0.10, "resets_at": month_end}], now_ts - 20 * 86400)
    month_pacer.saw("codex", [{"name": "Month", "used": 0.80, "resets_at": month_end}], now_ts)
    month_plan = plan_shift(
        [{"id": "nt-mo", "project": "/work/a", "title": "Monthly", "prompt": "M"}],
        month_pacer,
        plans=("codex",),
        local=("local",),
        morning_hour=7,
        now=now,
        tz=LOCAL_TZ,
    )
    assert month_plan.items[0].assigned_agent == "codex"
    assert month_plan.items[0].advice_because == "plenty"

    # Pruning the only long window resets `saves=False` on a surviving 5-hour window.
    prune_pacer = Pacer(file=None)
    # Seed Week behind pace so saves=True stays latched, then add a 5-hour window at 07:10
    # (55 min = 18.3% left, 12% remaining -> within -0.10 slack only when saves=False).
    prune_pacer.saw("codex", [{"name": "Week", "used": 0.9999, "resets_at": morning_ts - 600}], early_ts - 2 * 86400)
    prune_pacer.saw("codex", [{"name": "5 hours", "used": 0.88, "resets_at": past_morning}], early_ts)
    assert prune_pacer._plans["codex"]["saves"] is True
    prune_plan = plan_shift(
        [{"id": "nt-pr", "project": "/work/a", "title": "Pruned", "prompt": "P"}],
        prune_pacer,
        plans=("codex",),
        local=("local",),
        morning_hour=7,
        now=early_morning,
        tz=LOCAL_TZ,
    )
    assert prune_plan.items[0].assigned_agent == "codex"
    assert prune_plan.items[0].advice_because == "plenty"

    # 5. Unknown reset time never fabricates morning_target ("Codex limit reached").
    no_reset_pacer = Pacer(file=None)
    no_reset_pacer.saw("codex", [{"name": "Week", "used": 0.995, "resets_at": None}], now_ts)
    no_reset_plan = plan_shift(
        [{"id": "nt-nr", "project": "/work/a", "title": "No reset", "prompt": "X"}],
        no_reset_pacer,
        plans=("codex",),
        local=(),
        morning_hour=7,
        now=now,
        tz=LOCAL_TZ,
    )
    assert no_reset_plan.items[0].fit == "waits"
    assert no_reset_plan.items[0].reason == "Codex limit reached"

    # 6. Unaffordable task skips plan for that task only, leaving budget for cheaper later tasks.
    mixed_pacer = Pacer(file=None)
    mixed_pacer.saw("codex", [{"name": "5 hours", "used": 0.95, "resets_at": past_morning}], early_ts)
    mixed_plan = plan_shift(
        [
            {"id": "nt-big", "project": "/work/big", "title": "Big", "prompt": "B"},
            {"id": "nt-small", "project": "/work/small", "title": "Small", "prompt": "S"},
        ],
        mixed_pacer,
        plans=("codex",),
        local=(),
        morning_hour=7,
        now=early_morning,
        tz=LOCAL_TZ,
        estimates={
            ("codex", "/work/big"): TaskEstimate(0.08, 0.01, 10.0),
            ("codex", "/work/small"): TaskEstimate(0.02, 0.01, 10.0),
        },
    )
    assert mixed_plan.items[0].fit == "waits"
    assert mixed_plan.items[0].reason == "Codex limit resets today at 7:10 AM"
    assert mixed_plan.items[1].fit == "fits"
    assert mixed_plan.items[1].assigned_agent == "codex"
    assert mixed_plan.items[1].remaining_share == pytest.approx(0.03)

    # Hard task waits when all plans are unaffordable even if a local model exists.
    hard_skip_plan = plan_shift(
        [{"id": "nt-hb", "project": "/work/big", "title": "Hard Big", "prompt": "B", "is_hard": True}],
        mixed_pacer,
        plans=("codex",),
        local=("local",),
        morning_hour=7,
        now=early_morning,
        tz=LOCAL_TZ,
        estimates={("codex", "/work/big"): TaskEstimate(0.08, 0.01, 10.0)},
    )
    assert hard_skip_plan.items[0].fit == "waits"
    assert hard_skip_plan.items[0].assigned_agent is None
    assert hard_skip_plan.items[0].reason == "Codex limit resets today at 7:10 AM"

    # 7. Explicit preferred_agent stays pinned and waits when exhausted.
    pinned_pacer = Pacer(file=None)
    pinned_pacer.said_no("codex", two_days, now_ts)
    pinned_plan = plan_shift(
        [{"id": "nt-p1", "project": "/work/a", "title": "Pinned", "prompt": "Do X", "preferred_agent": "codex"}],
        pinned_pacer,
        plans=("codex",),
        local=("local",),
        morning_hour=7,
        now=now,
        tz=LOCAL_TZ,
    )
    assert pinned_plan.items[0].assigned_agent == "codex"
    assert pinned_plan.items[0].fit == "waits"
    assert "Codex limit resets" in pinned_plan.items[0].reason

    # 8. Wall-clock time deduction marks later tasks waits (even for free local tasks).
    almost_morning = datetime(2026, 12, 27, 6, 35, 0, tzinfo=LOCAL_TZ)
    time_plan = plan_shift(
        four_tasks[:3],
        Pacer(file=None),
        plans=(),
        local=("local",),
        morning_hour=7,
        now=almost_morning,
        tz=LOCAL_TZ,
    )
    assert [it.fit for it in time_plan.items] == ["fits", "fits", "waits"]
    assert time_plan.items[2].reason == "Not enough time before 7:00 AM"
    assert time_plan.available_minutes == pytest.approx(25.0)
    assert time_plan.estimated_minutes == pytest.approx(20.0)

    # 9. plan_hash determinism and sensitivity.
    plan_again = plan_shift(
        tasks, pacer, plans=("codex",), local=("local",), morning_hour=7, now=now, tz=LOCAL_TZ
    )
    assert plan_again.plan_hash == plan.plan_hash
    swapped = plan_shift(
        list(reversed(tasks)), pacer, plans=("codex",), local=("local",), morning_hour=7, now=now, tz=LOCAL_TZ
    )
    assert swapped.plan_hash != plan.plan_hash
    changed_prompt = plan_shift(
        [{**tasks[0], "prompt": "Different"}, tasks[1]],
        pacer,
        plans=("codex",),
        local=("local",),
        morning_hour=7,
        now=now,
        tz=LOCAL_TZ,
    )
    assert changed_prompt.plan_hash != plan.plan_hash
    changed_hour = plan_shift(
        tasks, pacer, plans=("codex",), local=("local",), morning_hour=8, now=now, tz=LOCAL_TZ
    )
    assert changed_hour.plan_hash != plan.plan_hash

    # 10. Strict sandbox_policy validation in plan_shift.
    for bad_policy in ("unrestricted", "readonly", "", 123):
        with pytest.raises(ValueError, match="sandbox_policy"):
            plan_shift(
                [{**tasks[0], "sandbox_policy": bad_policy}],
                pacer,
                plans=("codex",),
                now=now,
                tz=LOCAL_TZ,
            )
    ro_plan = plan_shift(
        [{**tasks[0], "sandbox_policy": "read_only"}, {**tasks[1], "sandbox_policy": None}],
        pacer,
        plans=("codex",),
        now=now,
        tz=LOCAL_TZ,
    )
    assert ro_plan.items[0].sandbox_policy == "read_only"
    assert ro_plan.items[1].sandbox_policy == "workspace"


async def test_apply_plan_offsets_past_non_queued_and_omitted_rows(tmp_path: Path) -> None:
    _, _, store = await _make_store(tmp_path)
    repo = _init_git_repo(tmp_path / "harbor-api")
    secret = "violet-pine-553311-plan-secret"
    (repo / ".env").write_text(f"API_SECRET={secret}\n", encoding="utf-8")

    done_task = await store.add_task(project=str(repo), prompt="Already finished")
    await store.update_task(str(done_task["id"]), state="ready", assigned_agent="claude", fit_state="fits")
    t1 = await store.add_task(project=str(repo), prompt="First queued")
    t2 = await store.add_task(project=str(repo), prompt="Second queued")

    now = datetime(2026, 12, 26, 22, 0, 0, tzinfo=LOCAL_TZ)
    # Pass only queued tasks (excluding ready done_task at position 1).
    plan = plan_shift(
        [t2, t1],
        Pacer(file=None),
        plans=(),
        local=("local",),
        morning_hour=7,
        now=now,
        tz=LOCAL_TZ,
    )
    plan.items[0].reason = f"Deferred with {secret}"
    updated = await store.apply_plan(plan, shift_id=str(t1["shift_id"]))
    assert {r["id"] for r in updated} == {t1["id"], t2["id"]}
    all_rows = await store.list_tasks(shift_id=str(t1["shift_id"]))
    assert [(r["id"], r["position"]) for r in all_rows] == [
        (done_task["id"], 1),
        (t2["id"], 2),
        (t1["id"], 3),
    ]
    assert all_rows[0]["assigned_agent"] == "claude"
    assert secret not in str(all_rows[1]["defer_reason"])

    # Subset plan omitting t1 must also avoid colliding with done_task (1) or t1 (3).
    subset_plan = plan_shift([t2], Pacer(file=None), plans=(), local=("local",), morning_hour=7, now=now, tz=LOCAL_TZ)
    await store.apply_plan(subset_plan, shift_id=str(t1["shift_id"]))
    subset_rows = await store.list_tasks(shift_id=str(t1["shift_id"]))
    positions = [r["position"] for r in subset_rows]
    assert len(positions) == len(set(positions))
    assert [(r["id"], r["position"]) for r in subset_rows] == [
        (done_task["id"], 1),
        (t1["id"], 3),
        (t2["id"], 4),
    ]


def test_night_plan_words_follow_voice_rules() -> None:
    samples = (
        words.NIGHT_NEEDS_GIT,
        *words.NIGHT_NOT_TOUCHED,
        words.NIGHT_FIT_FREE,
        words.NIGHT_FIT_UNKNOWN,
        words.NIGHT_WAIT_LIMIT,
        words.NIGHT_WAIT_NO_AGENT,
        words.night_fit_used("29% used"),
        words.night_wait_reset("Codex", "Monday at 9:00 AM"),
        words.night_wait_reset("Codex", None),
        words.night_wait_time("7:00 AM"),
    )
    for text in samples:
        assert "\u2014" not in text
        assert "--" not in text
        assert "!" not in text
        assert "'" not in text


async def test_shift_scrubbing_reuses_unchanged_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server import git_run

    repo = _init_git_repo(tmp_path / "project")
    nested = repo / "nested"
    nested.mkdir()
    key = repo / ".env"
    old, rotated, added = "violet-secret-482613", "orange-secret-593724", "indigo-secret-610245"
    key.write_text(f"API_KEY={old}\n")
    nets = Nets()
    _, _, store = await _make_store(tmp_path, nets=nets)
    task = await store.add_task(project=str(repo), prompt="Check")
    await store.update_task(task["id"], session_id="sid", pending_text="Wait")
    shift = task["shift_id"]
    await store.update_shift(shift, stop_reason="Paused")

    calls = 0
    start = git_run.start

    async def counted(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        return await start(*args, **kwargs)

    monkeypatch.setattr(git_run, "start", counted)
    nets.hear("sid", {"path": ".env", "content": "OTHER_KEY=heard-secret-924681\n"})
    saved = await store.update_shift(shift, stop_reason=f"{old} heard-secret-924681")
    assert saved and old not in saved["stop_reason"] and "heard-secret-924681" not in saved["stop_reason"]
    assert calls == 0

    before = key.stat()
    key.write_text(f"API_KEY={rotated}\n")
    os.utime(key, ns=(before.st_atime_ns, before.st_mtime_ns))
    saved = await store.update_shift(shift, stop_reason=rotated)
    assert saved and rotated not in saved["stop_reason"]
    key.unlink()
    (nested / ".env.local").write_text(f"NEXT_KEY={added}\n")
    saved = await store.update_shift(shift, stop_reason=f"{old} {rotated} {added}")
    assert saved and all(value not in saved["stop_reason"] for value in (old, rotated, added))


async def test_watches_follow_nested_keys_and_reopened_sessions(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "project")
    nested = repo / "child"
    nested.mkdir()
    nets = Nets()
    _, _, store = await _make_store(tmp_path, nets=nets)
    folders = [str(repo)]
    await store.project_values(folders)
    await store.watch_session("sid", folders, nets)
    key = "violet-secret-482613"
    (nested / ".env").write_text(f"API_KEY={key}\n")
    await store.watch_session("sid", folders, nets)
    assert key not in nets.out_of("sid", key)
    await store.project_values(folders)
    await store.watch_session("sid", folders, nets)
    nets.forget("sid")
    await nets.begin("sid")
    await store.watch_session("sid", folders, nets)
    assert key not in nets.out_of("sid", key)
