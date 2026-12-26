"""Weekly summary builder, append-only event tables, scrubbing, and WorkChecker._round recording."""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import aiosqlite
import pytest

from hypergravity_server import words
from hypergravity_server.agent import (
    AgentRunner,
    ApprovalManager,
    QuestionManager,
    SessionBroadcaster,
)
from hypergravity_server.db import Database
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.models import ApprovalRequest, Asked, ChatMessage, UserQuestion
from hypergravity_server.outcomes import Outcomes
from hypergravity_server.projects import ChosenCheck, Projects
from hypergravity_server.week_report import (
    CheckEventDraft,
    WeekStore,
    build_week_report,
    list_week_items,
)
from hypergravity_server.work import Checking, Facts, GuardFinding, Landed, WorkRecord
from hypergravity_server.work_keeper import WorkKeeper

_NOW = datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)
_FORBIDDEN_WORDS = re.compile(
    r"\b(?:awesome|congrats|excellent|amazing|impressive|great job|well done|"
    r"nice job|points?|score|xp|badge|leaderboard|trophy|medal|streaks?|on fire)\b",
    re.IGNORECASE,
)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _git(folder: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=folder, check=True, capture_output=True, text=True
    ).stdout.strip()


def _make_repo(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    _git(folder, "init", "-q")
    _git(folder, "config", "user.name", "Test")
    _git(folder, "config", "user.email", "test@localhost")
    (folder / "app.py").write_text("print('hi')\n")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-qm", "Initial")
    return folder.resolve()


async def _make_db(tmp_path: Path) -> Database:
    db = Database(tmp_path / "test.db")
    await db.init()
    return db


async def _make_runner(tmp_path: Path) -> tuple[Database, AgentRunner]:
    db = await _make_db(tmp_path)
    runner = AgentRunner(
        db=db,
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    return db, runner


async def _query(db: Database, sql: str) -> list[dict[str, Any]]:
    async with aiosqlite.connect(str(db.db_path)) as conn:
        conn.row_factory = aiosqlite.Row
        async with conn.execute(sql) as cur:
            return [dict(row) for row in await cur.fetchall()]


async def _exec(db: Database, sql: str, params: tuple[Any, ...] = ()) -> None:
    async with aiosqlite.connect(str(db.db_path)) as conn:
        await conn.execute(sql, params)
        await conn.commit()


def _assert_no_gamification(payload: Any) -> None:
    text = json.dumps(payload, ensure_ascii=False)
    assert _FORBIDDEN_WORDS.search(text) is None, text
    assert "!" not in text, text
    assert "\u2014" not in text, text
    assert "--" not in text, text


async def test_lazy_schema_uses_run_write_and_has_no_foreign_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = await _make_db(tmp_path)
    store = WeekStore(db)

    tables_before = await _query(
        db,
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ('check_events', 'run_spans')",
    )
    assert tables_before == []

    calls = 0
    real_run_write = db._run_write

    async def counting_run_write(fn: Any) -> Any:
        nonlocal calls
        calls += 1
        return await real_run_write(fn)

    monkeypatch.setattr(db, "_run_write", counting_run_write)

    await store.ensure_tables()
    assert calls == 1
    await store.ensure_tables()
    assert calls == 1

    check_cols = [row["name"] for row in await _query(db, "PRAGMA table_info(check_events)")]
    assert check_cols == [
        "id",
        "session_id",
        "project",
        "check_name",
        "state",
        "failed_count",
        "guard_kind",
        "clear",
        "at",
    ]
    span_cols = [row["name"] for row in await _query(db, "PRAGMA table_info(run_spans)")]
    assert span_cols == [
        "id",
        "session_id",
        "project",
        "agent_id",
        "started_at",
        "ended_at",
        "wait_seconds",
        "outcome",
    ]
    assert await _query(db, "PRAGMA foreign_key_list(check_events)") == []
    assert await _query(db, "PRAGMA foreign_key_list(run_spans)") == []


async def test_empty_week_report_without_session_outcomes_table(tmp_path: Path) -> None:
    db = await _make_db(tmp_path)
    report = await build_week_report(db, days=7, now=_NOW)

    assert report.is_empty is True
    assert report.empty_line == "No finished work in the last 7 days."
    assert report.headings == {
        "in_main": "In main",
        "waiting": "Waiting",
        "caught": "Caught by checks",
        "rework": "Rework by agent",
        "spend": "Spent",
    }
    assert report.in_main.sessions == 0
    assert report.waiting.for_you_seconds == 0
    assert report.waiting.for_agents_seconds == 0
    assert report.caught.total_failures == 0
    assert report.rework.agents == []
    assert report.spend.agents == []
    assert report.spend.total_estimated_usd is None
    _assert_no_gamification(report.model_dump())


async def test_event_tables_scrub_project_secrets_before_storage(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "harbor-api")
    secret = "super-secret-db-value-42"
    (repo / ".env").write_text(f"API_SECRET={secret}\n")

    db = await _make_db(tmp_path)
    store = WeekStore(db)
    await store.record_check_event(
        session_id="s-1",
        project=str(repo),
        check_name=f"pytest --token={secret}",
        state="failed",
        failed_count=2,
        guard_kind=f"removed-{secret}",
        clear=True,
        at=_iso(_NOW - timedelta(hours=1)),
    )
    await store.record_run_span(
        session_id="s-1",
        project=str(repo),
        agent_id=f"custom-{secret}",
        started_at=_iso(_NOW - timedelta(hours=2)),
        ended_at=_iso(_NOW - timedelta(hours=1)),
        wait_seconds=120.0,
        outcome=f"ok-{secret}",
    )

    checks = await _query(db, "SELECT check_name, guard_kind FROM check_events")
    spans = await _query(db, "SELECT agent_id, outcome FROM run_spans")
    assert secret not in json.dumps(checks)
    assert secret not in json.dumps(spans)
    assert "(hidden: API_SECRET)" in checks[0]["check_name"]
    assert "(hidden: API_SECRET)" in checks[0]["guard_kind"]


async def test_work_checker_round_records_checks_and_guard_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path / "repo")
    secret = "check-env-secret-9988"
    (repo / ".env").write_text(f"TEST_TOKEN={secret}\n")
    db, runner = await _make_runner(tmp_path)
    base = datetime.now(UTC).replace(microsecond=0)
    session = await db.create_session(
        title="Guard check test",
        workspace_path=str(repo),
        agent_id="claude",
        model_id="sonnet",
    )

    class _FakeEngine:
        is_there = True

        def __init__(self) -> None:
            self.on_change = lambda _: None
            self.round_num = 1

        async def ask(self, _what: str, /, **kwargs: Any) -> dict[str, Any]:
            if _what == "run_check":
                if self.round_num == 1:
                    if kwargs["check"] == "c-pytest":
                        return {
                            "check": "c-pytest",
                            "name": kwargs["name"],
                            "state": "failed",
                            "is_counted": True,
                            "passed": 3,
                            "failed": 2,
                            "ended_at": _iso(base - timedelta(hours=2, seconds=2)),
                        }
                    if kwargs["check"] == "c-lint":
                        return {
                            "check": "c-lint",
                            "name": kwargs["name"],
                            "state": "failed",
                            "is_counted": False,
                            "ended_at": _iso(base - timedelta(hours=2)),
                        }
                    return {
                        "check": kwargs["check"],
                        "name": kwargs["name"],
                        "state": "blocked",
                        "ended_at": _iso(base - timedelta(hours=2)),
                    }
                return {
                    "check": kwargs["check"],
                    "name": kwargs["name"],
                    "state": "passed",
                    "is_counted": True,
                    "passed": 5,
                    "failed": 0,
                    "ended_at": _iso(base - timedelta(hours=1)),
                }
            if _what == "facts":
                return {
                    "is_repo": True,
                    "project": str(repo),
                    "branch": "hyg/fix",
                    "target": "main",
                    "tip": "tip-1",
                    "tree": f"tree-{self.round_num}",
                    "files": [{"path": "tests/test_a.py"}],
                    "more_files": 0,
                    "open_files": 1,
                    "landed": {"state": "open", "is_complete": True},
                }
            raise AssertionError(f"Unexpected engine call: {_what}")

        async def watch(self, _folders: list[str]) -> None:
            return None

        async def close(self) -> None:
            return None

    engine = _FakeEngine()
    keeper = WorkKeeper(runner, engine, Projects(db))  # type: ignore[arg-type]
    keeper._records[session.id] = WorkRecord(
        folder=str(repo),
        project=str(repo),
        target="main",
        start="base-1",
        touched=["tests/test_a.py"],
        facts=Facts(is_repo=True, files=1, tree="tree-1", landed=Landed(state="open")),
    )
    clear_finding = GuardFinding(
        id="gf-1",
        path="tests/test_a.py",
        name="test_one",
        kind="removed",
        clear=True,
        before="def test_one(): pass",
        before_line=1,
        fact="Test was removed.",
    )
    warn_finding = GuardFinding(
        id="gf-2",
        path="tests/test_a.py",
        name="test_two",
        kind="check_weakened",
        clear=False,
        before="assert x == 1",
        after="assert x",
        before_line=5,
        after_line=5,
        fact="Check accepts more values.",
    )
    compute_guard = AsyncMock(side_effect=[[clear_finding, warn_finding], []])
    monkeypatch.setattr(keeper.checker, "compute_guard", compute_guard)

    checks = [
        ChosenCheck(id="c-pytest", name="pytest", command="pytest"),
        ChosenCheck(id="c-lint", name=f"lint {secret}", command="ruff check"),
        ChosenCheck(id="c-block", name="blocked-check", command="missing"),
    ]
    try:
        # Round 1 fails and records clear + warning guard findings.
        await keeper.checker._round(session, Checking(checks=checks))
        # Round 2 passes with zero guard findings; round 1 rows must stay in check_events.
        engine.round_num = 2
        await keeper.checker._round(session, Checking(checks=[checks[0]]))

        raw = await _query(
            db, "SELECT check_name, state, failed_count, guard_kind, clear FROM check_events ORDER BY id ASC"
        )
        assert len(raw) == 6
        assert secret not in json.dumps(raw)
        assert (raw[0]["check_name"], raw[0]["state"], raw[0]["failed_count"], raw[0]["guard_kind"], raw[0]["clear"]) == (
            "pytest", "failed", 2, None, 0,
        )
        assert raw[1]["state"] == "failed" and raw[1]["failed_count"] == 1
        assert "(hidden: TEST_TOKEN)" in raw[1]["check_name"]
        assert (raw[2]["check_name"], raw[2]["state"], raw[2]["failed_count"]) == ("blocked-check", "blocked", 0)
        assert (raw[3]["check_name"], raw[3]["state"], raw[3]["failed_count"], raw[3]["guard_kind"], raw[3]["clear"]) == (
            "tests_guard", "blocked", 1, "removed", 1,
        )
        assert (raw[4]["check_name"], raw[4]["state"], raw[4]["failed_count"], raw[4]["guard_kind"], raw[4]["clear"]) == (
            "tests_guard", "warned", 0, "check_weakened", 0,
        )
        assert (raw[5]["check_name"], raw[5]["state"], raw[5]["failed_count"]) == ("pytest", "passed", 0)

        report = await build_week_report(db, days=7, path=str(repo), now=base + timedelta(minutes=1))
        assert report.caught.total_runs == 4
        assert report.caught.total_failures == 3
        assert report.caught.guard_stopped == 1
        assert report.caught.guard_warned == 1
        assert "pytest caught 2 failures in 1 session" in report.caught.line
        assert "1 test removal stopped" in report.caught.line
        # Failure followed by passing round marks the session as needing a follow-up fix.
        assert report.rework.total_needed_fixes == 1
        assert report.rework.agents[0].needed_fixes_session_ids == [session.id]
    finally:
        await keeper.close()
        await runner.shutdown()


async def test_build_week_report_all_five_sections_and_drill_down(tmp_path: Path) -> None:
    harbor = _make_repo(tmp_path / "harbor-api")
    billing = _make_repo(tmp_path / "billing")
    db = await _make_db(tmp_path)
    outcomes = Outcomes(db)
    store = WeekStore(db)
    projects = Projects(db)
    await projects.change(str(harbor), always_allowed=[])

    s_codex_landed = await db.create_session(
        title="Retry timeout", workspace_path=str(harbor), agent_id="codex", model_id="gpt-5-codex"
    )
    s_codex_fix = await db.create_session(
        title="CSV wrap", workspace_path=str(harbor), agent_id="codex", model_id="gpt-5-codex"
    )
    s_codex_undone = await db.create_session(
        title="Fee rename", workspace_path=str(harbor), agent_id="codex", model_id="gpt-5-codex"
    )
    s_claude = await db.create_session(
        title="Billing refactor", workspace_path=str(harbor), agent_id="claude", model_id="claude-sonnet-4-5"
    )
    s_local = await db.create_session(
        title="Local tweak", workspace_path=str(harbor), agent_id="local", model_id="qwen3-14b"
    )
    s_other_proj = await db.create_session(
        title="Other project", workspace_path=str(billing), agent_id="claude", model_id="claude-sonnet-4-5"
    )
    s_deleted = await db.create_session(
        title="Deleted work", workspace_path=str(harbor), agent_id="claude", model_id="claude-sonnet-4-5"
    )
    s_old = await db.create_session(
        title="Old work", workspace_path=str(harbor), agent_id="codex", model_id="gpt-5-codex"
    )

    recent = _NOW - timedelta(days=1)
    old = _NOW - timedelta(days=10)

    # Landed work in session_work (harbor only + 1 old session + 1 other project).
    for sid, lines, landed_at, proj in (
        (s_codex_landed.id, 180, recent, harbor),
        (s_codex_fix.id, 120, recent - timedelta(hours=2), harbor),
        (s_claude.id, 110, recent - timedelta(hours=3), harbor),
        (s_other_proj.id, 999, recent, billing),
        (s_old.id, 500, old, harbor),
    ):
        rec = WorkRecord(
            folder=str(proj),
            project=str(proj),
            target="main",
            facts=Facts(
                is_repo=True,
                target="main",
                files=1,
                open_files=0,
                landed=Landed(state="arrived", lines=lines, at=_iso(landed_at)),
            ),
        )
        await db.save_work(sid, rec.model_dump_json(exclude_defaults=True))

    # Outcomes: spend, landed, revert, deleted session, and old session.
    await outcomes.finish_run(
        session_id=s_codex_landed.id,
        run_id="r-codex-1",
        project_path=str(harbor),
        agent_id="codex",
        model_id="gpt-5-codex",
        outcome="completed",
        started_at=_iso(recent - timedelta(minutes=15)),
        ended_at=_iso(recent),
        tokens_in=200_000,
        tokens_cached=100_000,
        tokens_out=20_000,
    )
    await outcomes.record_landed(s_codex_landed.id)

    await outcomes.finish_run(
        session_id=s_codex_fix.id,
        run_id="r-codex-2",
        project_path=str(harbor),
        agent_id="codex",
        model_id="gpt-5-codex",
        outcome="completed",
        started_at=_iso(recent - timedelta(hours=3)),
        ended_at=_iso(recent - timedelta(hours=2)),
        tokens_in=100_000,
        tokens_cached=50_000,
        tokens_out=10_000,
    )
    await outcomes.record_landed(s_codex_fix.id)

    await outcomes.record_revert(
        session_id=s_codex_undone.id,
        project_path=str(harbor),
        agent_id="codex",
        model_id="gpt-5-codex",
        detail="Reverted 1 file",
    )
    await _exec(
        db,
        "UPDATE session_outcomes SET created_at = ?, ended_at = ? WHERE session_id = ?",
        (_iso(recent), _iso(recent), s_codex_undone.id),
    )

    await outcomes.finish_run(
        session_id=s_claude.id,
        run_id="r-claude-1",
        project_path=str(harbor),
        agent_id="claude",
        model_id="claude-sonnet-4-5",
        outcome="completed",
        started_at=_iso(recent - timedelta(hours=4)),
        ended_at=_iso(recent - timedelta(hours=3)),
        tokens_in=1_100_000,
        tokens_cached=900_000,
        tokens_out=50_000,
    )
    await outcomes.record_landed(s_claude.id)

    await outcomes.finish_run(
        session_id=s_local.id,
        run_id="r-local-1",
        project_path=str(harbor),
        agent_id="local",
        model_id="qwen3-14b",
        outcome="completed",
        started_at=_iso(recent - timedelta(minutes=20)),
        ended_at=_iso(recent),
        tokens_in=540_000,
        tokens_cached=200_000,
        tokens_out=15_000,
    )

    await outcomes.finish_run(
        session_id=s_deleted.id,
        run_id="r-del-1",
        project_path=str(harbor),
        agent_id="claude",
        model_id="claude-sonnet-4-5",
        outcome="completed",
        started_at=_iso(recent - timedelta(minutes=10)),
        ended_at=_iso(recent),
        tokens_in=10_000,
        tokens_cached=0,
        tokens_out=1_000,
    )
    await outcomes.record_landed(s_deleted.id)
    assert await db.delete_session(s_deleted.id) is True

    await outcomes.finish_run(
        session_id=s_other_proj.id,
        run_id="r-billing-1",
        project_path=str(billing),
        agent_id="claude",
        model_id="claude-sonnet-4-5",
        outcome="completed",
        started_at=_iso(recent - timedelta(minutes=5)),
        ended_at=_iso(recent),
        tokens_in=50_000,
        tokens_cached=0,
        tokens_out=5_000,
    )
    await outcomes.record_landed(s_other_proj.id)

    await outcomes.finish_run(
        session_id=s_old.id,
        run_id="r-old-1",
        project_path=str(harbor),
        agent_id="codex",
        model_id="gpt-5-codex",
        outcome="completed",
        started_at=_iso(old - timedelta(minutes=10)),
        ended_at=_iso(old),
        tokens_in=999_000,
        tokens_cached=0,
        tokens_out=9_000,
    )

    # Explicit fix_checks message on s_codex_fix.
    await db.add_message(
        ChatMessage(
            id="m-fix-1",
            session_id=s_codex_fix.id,
            role="user",
            content="Fix checks",
            created_at=_iso(recent - timedelta(hours=2)),
            asked=Asked(do="fix_checks", round=1, of_rounds=3, auto=True),
        )
    )

    # Approvals and questions for wait times + top blocker insight.
    await db.create_approval(
        ApprovalRequest(
            id="a-1",
            session_id=s_codex_landed.id,
            tool_call_id="tc-1",
            tool_name="run_command",
            summary="Run npm test",
            arguments_json="{}",
            command="npm test",
            sandboxed=True,
            created_at=_iso(recent - timedelta(hours=2)),
        )
    )
    await db.resolve_approval("a-1", "approve")
    await _exec(
        db,
        "UPDATE approvals SET resolved_at = ? WHERE id = 'a-1'",
        (_iso(recent),),
    )

    await db.create_approval(
        ApprovalRequest(
            id="a-2",
            session_id=s_codex_fix.id,
            tool_call_id="tc-2",
            tool_name="run_command",
            summary="Run npm test",
            arguments_json="{}",
            command="npm test",
            sandboxed=True,
            created_at=_iso(recent - timedelta(hours=1)),
        )
    )
    await db.resolve_approval("a-2", "approve")
    await _exec(
        db,
        "UPDATE approvals SET resolved_at = ? WHERE id = 'a-2'",
        (_iso(recent),),
    )

    await db.create_question(
        UserQuestion(
            id="q-1",
            session_id=s_claude.id,
            tool_call_id="tc-3",
            question="Which format?",
            created_at=_iso(recent - timedelta(minutes=10)),
        )
    )
    await db.resolve_question("q-1", "JSON")
    await _exec(
        db,
        "UPDATE questions SET resolved_at = ? WHERE id = 'q-1'",
        (_iso(recent),),
    )

    # Cancelled approval must not count toward waits.
    await db.create_approval(
        ApprovalRequest(
            id="a-cancel",
            session_id=s_local.id,
            tool_call_id="tc-4",
            tool_name="run_command",
            summary="Run something",
            arguments_json="{}",
            command="sleep 10",
            sandboxed=True,
            created_at=_iso(recent - timedelta(hours=5)),
        )
    )
    await db.cancel_approval("a-cancel")
    await _exec(
        db,
        "UPDATE approvals SET resolved_at = ? WHERE id = 'a-cancel'",
        (_iso(recent),),
    )

    # Active run spans (multi-turn sum per session, excluding approval waits).
    await store.record_run_span(
        session_id=s_codex_landed.id,
        project=str(harbor),
        agent_id="codex",
        started_at=_iso(recent - timedelta(minutes=30)),
        ended_at=_iso(recent - timedelta(minutes=20)),
        wait_seconds=300.0,
        outcome="completed",
    )
    await store.record_run_span(
        session_id=s_codex_landed.id,
        project=str(harbor),
        agent_id="codex",
        started_at=_iso(recent - timedelta(minutes=15)),
        ended_at=_iso(recent - timedelta(minutes=5)),
        wait_seconds=360.0,
        outcome="completed",
    )
    await store.record_run_span(
        session_id=s_claude.id,
        project=str(harbor),
        agent_id="claude",
        started_at=_iso(recent - timedelta(minutes=40)),
        ended_at=_iso(recent - timedelta(minutes=10)),
        wait_seconds=1800.0,
        outcome="completed",
    )
    await store.record_run_span(
        session_id=s_other_proj.id,
        project=str(billing),
        agent_id="claude",
        started_at=_iso(recent - timedelta(minutes=20)),
        ended_at=_iso(recent - timedelta(minutes=10)),
        wait_seconds=600.0,
        outcome="completed",
    )

    # Check events (including 1 outside project and 1 old).
    await store.record_check_events(
        session_id=s_codex_landed.id,
        project=str(harbor),
        events=[
            CheckEventDraft(check_name="pytest", state="failed", failed_count=3, at=_iso(recent)),
            CheckEventDraft(check_name="tests_guard", state="blocked", failed_count=1, guard_kind="removed", clear=True, at=_iso(recent)),
        ],
    )
    await store.record_check_event(
        session_id=s_codex_fix.id,
        project=str(harbor),
        check_name="pytest",
        state="failed",
        failed_count=2,
        at=_iso(recent - timedelta(hours=3)),
    )
    await store.record_check_event(
        session_id=s_old.id,
        project=str(harbor),
        check_name="pytest",
        state="failed",
        failed_count=9,
        at=_iso(old),
    )

    report = await build_week_report(db, days=7, path=str(harbor), now=_NOW)
    assert report.is_empty is False
    assert report.in_main.sessions == 4  # s_codex_landed, s_codex_fix, s_claude, s_deleted
    assert report.in_main.lines_verified == 410
    assert report.in_main.line == "4 sessions reached main, 410 lines verified"
    assert set(report.in_main.session_ids) == {
        s_codex_landed.id,
        s_codex_fix.id,
        s_claude.id,
        s_deleted.id,
    }

    assert report.waiting.for_you_seconds == pytest.approx(3 * 3600 + 600)
    assert report.waiting.top_blocker is not None
    assert report.waiting.top_blocker.command == "npm test"
    assert report.waiting.top_blocker.can_always_allow is True
    assert (
        report.waiting.insight
        == "Sessions waited 3 h 10 min for you, mostly for `npm test`. Always allow it in harbor-api?"
    )
    assert report.waiting.for_agents_seconds == pytest.approx(2460.0)
    assert report.waiting.for_agents_median_seconds == pytest.approx(1230.0)
    assert report.waiting.for_agents_line == "You waited 41 min for agents, 20 min median"

    assert report.caught.total_failures == 5
    assert report.caught.guard_stopped == 1
    assert report.caught.line == "pytest caught 5 failures in 2 sessions, 1 test removal stopped"

    rework_by_id = {row.agent_id: row for row in report.rework.agents}
    assert rework_by_id["codex"].in_main == 2
    assert rework_by_id["codex"].needed_fixes == 1
    assert rework_by_id["codex"].undone == 1
    assert (
        rework_by_id["codex"].line
        == "Codex: 2 in main, 1 needed fix, 1 undone"
    )
    assert rework_by_id["claude"].in_main == 2

    spend_by_id = {row.agent_id: row for row in report.spend.agents}
    assert spend_by_id["claude"].tokens_in == 1_110_000
    assert spend_by_id["claude"].cached_percent == 81
    assert spend_by_id["claude"].line.startswith("Claude Code: 1.1M read, 81% cached, about $")
    assert spend_by_id["local"].tokens_in == 540_000
    assert spend_by_id["local"].estimated_usd == 0.0
    assert spend_by_id["local"].line == "This Mac: 540K read, 37% cached, $0"

    _assert_no_gamification(report.model_dump())

    # Drill-down items preserve deleted sessions and paginate cleanly.
    in_main_items = await list_week_items(db, "in_main", days=7, path=str(harbor), now=_NOW)
    assert in_main_items.total == 4
    by_id = {item.session_id: item for item in in_main_items.items}
    assert by_id[s_deleted.id].deleted is True
    assert by_id[s_deleted.id].title == words.DELETED_SESSION
    assert by_id[s_codex_landed.id].detail == "180 lines verified"

    paged = await list_week_items(db, "in_main", days=7, path=str(harbor), now=_NOW, limit=2, offset=1)
    assert paged.total == 4 and len(paged.items) == 2

    pytest_items = await list_week_items(db, "check:pytest", days=7, path=str(harbor), now=_NOW)
    assert {item.session_id for item in pytest_items.items} == {s_codex_landed.id, s_codex_fix.id}

    guard_items = await list_week_items(db, "guard_stopped", days=7, path=str(harbor), now=_NOW)
    assert [item.session_id for item in guard_items.items] == [s_codex_landed.id]

    fix_items = await list_week_items(db, "fixes:codex", days=7, path=str(harbor), now=_NOW)
    assert [item.session_id for item in fix_items.items] == [s_codex_fix.id]

    undone_items = await list_week_items(db, "undone:codex", days=7, path=str(harbor), now=_NOW)
    assert [item.session_id for item in undone_items.items] == [s_codex_undone.id]

    blocker_items = await list_week_items(db, "blocker", days=7, path=str(harbor), now=_NOW)
    assert {item.session_id for item in blocker_items.items} == {s_codex_landed.id, s_codex_fix.id}

    with pytest.raises(ValueError, match="Unknown week metric"):
        await list_week_items(db, "nonexistent", days=7, path=str(harbor), now=_NOW)

    # Once command is always allowed, top_blocker stops offering Always allow.
    await projects.change(str(harbor), always_allowed=["npm test"])
    after_allow = await build_week_report(db, days=7, path=str(harbor), now=_NOW)
    assert after_allow.waiting.top_blocker is not None
    assert after_allow.waiting.top_blocker.can_always_allow is False
    assert after_allow.waiting.insight == "Sessions waited 3 h 10 min for you, mostly for `npm test`."

    # Paired-phone scoping restricts unfiltered reports to allowed_projects.
    scoped = await build_week_report(
        db, days=7, allowed_projects={os.path.realpath(billing)}, now=_NOW
    )
    assert scoped.in_main.session_ids == [s_other_proj.id]
    empty_scoped = await build_week_report(db, days=7, allowed_projects=set(), now=_NOW)
    assert empty_scoped.is_empty is True


async def test_secret_command_never_offers_always_allow_or_leaks(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "app")
    secret = "rotated-secret-value-777"
    db = await _make_db(tmp_path)
    session = await db.create_session(
        title="Deploy", workspace_path=str(repo), agent_id="claude", model_id="sonnet"
    )
    created = _NOW - timedelta(minutes=30)
    await db.create_approval(
        ApprovalRequest(
            id="a-sec",
            session_id=session.id,
            tool_call_id="tc-sec",
            tool_name="run_command",
            summary="Run deploy",
            arguments_json="{}",
            command=f"API_KEY={secret} deploy",
            sandboxed=True,
            created_at=_iso(created),
        )
    )
    await db.resolve_approval("a-sec", "approve")
    await _exec(db, "UPDATE approvals SET resolved_at = ? WHERE id = 'a-sec'", (_iso(_NOW),))
    # Rotate .env after the approval was saved.
    (repo / ".env").write_text(f"API_KEY={secret}\n")

    report = await build_week_report(db, days=7, path=str(repo), now=_NOW)
    dumped = json.dumps(report.model_dump())
    assert secret not in dumped
    assert report.waiting.top_blocker is not None
    assert report.waiting.top_blocker.can_always_allow is False
    assert "Always allow" not in (report.waiting.insight or "")


async def test_no_false_needed_fixes_from_same_round_or_unrelated_runs(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "repo")
    db, runner = await _make_runner(tmp_path)
    store = WeekStore(db)
    outcomes = Outcomes(db)
    base = datetime.now(UTC).replace(microsecond=0)
    t0 = base - timedelta(hours=3)

    s_staggered = await db.create_session(
        title="Staggered", workspace_path=str(repo), agent_id="codex", model_id="gpt-5-codex"
    )
    await store.record_check_events(
        session_id=s_staggered.id,
        project=str(repo),
        events=[
            CheckEventDraft(check_name="pytest", state="failed", failed_count=1, at=_iso(t0)),
            CheckEventDraft(check_name="ruff", state="passed", at=_iso(t0 + timedelta(seconds=2))),
        ],
    )
    await outcomes.finish_run(
        session_id=s_staggered.id,
        run_id="r-unrelated",
        project_path=str(repo),
        agent_id="codex",
        model_id="gpt-5-codex",
        outcome="completed",
        started_at=_iso(t0 + timedelta(minutes=10)),
        ended_at=_iso(t0 + timedelta(minutes=12)),
    )
    await outcomes.record_landed(s_staggered.id)

    s_guard = await db.create_session(
        title="Guard only", workspace_path=str(repo), agent_id="claude", model_id="sonnet"
    )
    await store.record_check_events(
        session_id=s_guard.id,
        project=str(repo),
        events=[
            CheckEventDraft(
                check_name="tests_guard",
                state="blocked",
                failed_count=1,
                guard_kind="removed",
                clear=True,
                at=_iso(t0),
            ),
            CheckEventDraft(check_name="pytest", state="passed", at=_iso(t0 + timedelta(seconds=5))),
        ],
    )

    s_same_name_round = await db.create_session(
        title="Same name round", workspace_path=str(repo), agent_id="codex", model_id="gpt-5-codex"
    )

    class _SameNameEngine:
        is_there = True

        def __init__(self) -> None:
            self.on_change = lambda _: None

        async def ask(self, _what: str, /, **kwargs: Any) -> dict[str, Any]:
            if _what == "run_check":
                if kwargs["check"] == "c1":
                    return {
                        "check": "c1",
                        "name": "pytest",
                        "state": "failed",
                        "is_counted": True,
                        "failed": 1,
                        "ended_at": _iso(base - timedelta(seconds=10)),
                    }
                return {
                    "check": "c2",
                    "name": "pytest",
                    "state": "passed",
                    "is_counted": True,
                    "passed": 2,
                    "ended_at": _iso(base - timedelta(seconds=5)),
                }
            if _what == "facts":
                return {
                    "is_repo": True,
                    "project": str(repo),
                    "branch": "hyg/same",
                    "target": "main",
                    "tip": "t1",
                    "tree": "tree-same",
                    "files": [{"path": "app.py"}],
                    "more_files": 0,
                    "open_files": 1,
                    "landed": {"state": "open", "is_complete": True},
                }
            raise AssertionError(_what)

        async def watch(self, _folders: list[str]) -> None:
            return None

        async def close(self) -> None:
            return None

    keeper = WorkKeeper(runner, _SameNameEngine(), Projects(db))  # type: ignore[arg-type]
    keeper._records[s_same_name_round.id] = WorkRecord(
        folder=str(repo),
        project=str(repo),
        target="main",
        start="base",
        touched=["app.py"],
        facts=Facts(is_repo=True, files=1, tree="tree-same", landed=Landed(state="open")),
    )
    try:
        keeper.checker.compute_guard = AsyncMock(return_value=[])  # type: ignore[method-assign]
        await keeper.checker._round(
            s_same_name_round,
            Checking(
                checks=[
                    ChosenCheck(id="c1", name="pytest", command="pytest -k a"),
                    ChosenCheck(id="c2", name="pytest", command="pytest -k b"),
                ]
            ),
        )
    finally:
        await keeper.close()
        await runner.shutdown()

    report = await build_week_report(db, days=7, path=str(repo), now=base + timedelta(minutes=1))
    assert report.rework.total_needed_fixes == 0


async def test_guard_findings_not_double_recorded_by_lander_or_reruns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hypergravity_server.work_landing import WorkLander, _Entry
    from hypergravity_server.models import WorkLanding

    repo = _make_repo(tmp_path / "repo")
    db, runner = await _make_runner(tmp_path)
    projects = Projects(db)
    await projects.change(str(repo), checks=[{"id": "c1", "name": "pytest", "command": "pytest"}])
    session = await db.create_session(
        title="Land guard test", workspace_path=str(repo), agent_id="claude", model_id="sonnet"
    )
    base = datetime.now(UTC).replace(microsecond=0)

    class _Engine:
        is_there = True

        def __init__(self) -> None:
            self.on_change = lambda _: None
            self.tree = "tree-1"

        async def ask(self, _what: str, /, **kwargs: Any) -> dict[str, Any]:
            if _what == "run_check":
                return {
                    "check": "c1",
                    "name": "pytest",
                    "state": "passed",
                    "is_counted": True,
                    "passed": 2,
                    "ended_at": _iso(base - timedelta(seconds=5)),
                }
            if _what == "facts":
                return {
                    "is_repo": True,
                    "project": str(repo),
                    "branch": "hyg/land",
                    "target": "main",
                    "tip": "tip-1",
                    "tree": self.tree,
                    "files": [{"path": "tests/test_a.py"}],
                    "more_files": 0,
                    "open_files": 0,
                    "landed": {"state": "open", "is_complete": True},
                    "results": [
                        {
                            "check": "c1",
                            "name": "pytest",
                            "state": "passed",
                            "is_counted": True,
                            "passed": 2,
                            "tree": self.tree,
                        }
                    ],
                }
            raise AssertionError(_what)

        async def watch(self, _folders: list[str]) -> None:
            return None

        async def close(self) -> None:
            return None

    engine = _Engine()
    keeper = WorkKeeper(runner, engine, projects)  # type: ignore[arg-type]
    keeper._records[session.id] = WorkRecord(
        folder=str(repo),
        project=str(repo),
        target="main",
        start="base-1",
        touched=["tests/test_a.py"],
        facts=Facts(is_repo=True, files=1, tree="tree-1", landed=Landed(state="open")),
    )
    finding = GuardFinding(
        id="gf-dup",
        path="tests/test_a.py",
        name="test_one",
        kind="removed",
        clear=True,
        before="def test_one(): pass",
        before_line=1,
        fact="Removed.",
    )
    monkeypatch.setattr(keeper.checker, "compute_guard", AsyncMock(return_value=[finding]))
    lander = WorkLander(runner, projects, keeper)
    try:
        # WorkLander._checked runs _round() for missing checks, then calls guard() on the same tree.
        entry = _Entry(session.id, WorkLanding(step="check", line="Running pytest", at=_iso(base)))
        initial = Facts(is_repo=True, files=1, tree="tree-1", landed=Landed(state="open"), results=[])
        assert await lander._checked(entry, initial) is None

        # Repeating _round() on the unchanged tree must not duplicate the guard finding.
        await keeper.checker._round(
            session, Checking(checks=[ChosenCheck(id="c1", name="pytest", command="pytest")])
        )

        # After a clean guard run clears the snapshot, a later re-introduction records again.
        engine.tree = "tree-2"
        monkeypatch.setattr(keeper.checker, "compute_guard", AsyncMock(return_value=[]))
        await keeper.checker.guard(session, "tree-2")
        engine.tree = "tree-3"
        monkeypatch.setattr(keeper.checker, "compute_guard", AsyncMock(return_value=[finding]))
        await keeper.checker.guard(session, "tree-3")

        guard_rows = await _query(db, "SELECT check_name, guard_kind, clear FROM check_events WHERE guard_kind IS NOT NULL")
        assert len(guard_rows) == 2

        report = await build_week_report(db, days=7, path=str(repo), now=base + timedelta(minutes=1))
        assert report.caught.guard_stopped == 2
        assert "2 test removals stopped" in report.caught.line
    finally:
        await keeper.close()
        await runner.shutdown()


async def test_top_blocker_prefers_largest_wait_bucket(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "repo")
    db = await _make_db(tmp_path)
    session = await db.create_session(
        title="Long question", workspace_path=str(repo), agent_id="claude", model_id="sonnet"
    )
    end = _NOW - timedelta(hours=1)
    await db.create_approval(
        ApprovalRequest(
            id="a-small",
            session_id=session.id,
            tool_call_id="tc-1",
            tool_name="run_command",
            summary="Run npm test",
            arguments_json="{}",
            command="npm test",
            sandboxed=True,
            created_at=_iso(end - timedelta(seconds=5)),
        )
    )
    await db.resolve_approval("a-small", "approve")
    await _exec(db, "UPDATE approvals SET resolved_at = ? WHERE id = 'a-small'", (_iso(end),))

    await db.create_question(
        UserQuestion(
            id="q-big",
            session_id=session.id,
            tool_call_id="tc-2",
            question="Which API version?",
            created_at=_iso(end - timedelta(hours=3)),
        )
    )
    await db.resolve_question("q-big", "v2")
    await _exec(db, "UPDATE questions SET resolved_at = ? WHERE id = 'q-big'", (_iso(end),))

    report = await build_week_report(db, days=7, path=str(repo), now=_NOW)
    assert report.waiting.top_blocker is not None
    assert report.waiting.top_blocker.kind == "question"
    assert report.waiting.top_blocker.wait_seconds == pytest.approx(10800.0)
    assert report.waiting.top_blocker.can_always_allow is False
    assert report.waiting.insight == "Sessions waited 3 h for you."


async def test_can_always_allow_blocks_unsandboxed_tainted_and_readonly_sessions(
    tmp_path: Path,
) -> None:
    repo = _make_repo(tmp_path / "repo")
    db = await _make_db(tmp_path)
    end = _NOW - timedelta(hours=1)

    cases = [
        ("unsandboxed", "agent", [], False),
        ("null_sandbox", "agent", [], None),
        ("tainted", "agent", ["example.com"], True),
        ("ask_mode", "ask", [], True),
        ("plan_mode", "plan", [], True),
    ]
    for idx, (label, mode, taint, sandboxed) in enumerate(cases):
        proj = _make_repo(tmp_path / f"proj-{label}")
        sess = await db.create_session(
            title=label,
            workspace_path=str(proj),
            agent_id="claude",
            agent_mode=mode,  # type: ignore[arg-type]
            model_id="sonnet",
        )
        if taint:
            rec = WorkRecord(folder=str(proj), project=str(proj), tainted_by=taint)
            await db.save_work(sess.id, rec.model_dump_json(exclude_defaults=True))
        await db.create_approval(
            ApprovalRequest(
                id=f"a-{idx}",
                session_id=sess.id,
                tool_call_id=f"tc-{idx}",
                tool_name="run_command",
                summary="Run npm test",
                arguments_json="{}",
                command="npm test",
                sandboxed=sandboxed,
                created_at=_iso(end - timedelta(minutes=10)),
            )
        )
        await db.resolve_approval(f"a-{idx}", "approve")
        await _exec(db, "UPDATE approvals SET resolved_at = ? WHERE id = ?", (_iso(end), f"a-{idx}"))
        report = await build_week_report(db, days=7, path=str(proj), now=_NOW)
        assert report.waiting.top_blocker is not None, label
        assert report.waiting.top_blocker.can_always_allow is False, label
        assert "Always allow" not in (report.waiting.insight or ""), label
    assert repo.is_dir()


async def test_in_main_fallback_excludes_lost_unclear_open_and_open_files(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "repo")
    db = await _make_db(tmp_path)
    outcomes = Outcomes(db)
    recent = _NOW - timedelta(hours=2)

    states = [
        ("lost", Facts(is_repo=True, files=1, open_files=0, landed=Landed(state="lost", missing=5))),
        ("unclear", Facts(is_repo=True, files=1, open_files=0, landed=Landed(state="unclear"))),
        ("open", Facts(is_repo=True, files=1, open_files=0, landed=Landed(state="open"))),
        ("dirty", Facts(is_repo=True, files=1, open_files=2, landed=Landed(state="arrived"))),
    ]
    for idx, (label, facts) in enumerate(states):
        sess = await db.create_session(
            title=label, workspace_path=str(repo), agent_id="codex", model_id="gpt-5-codex"
        )
        rec = WorkRecord(folder=str(repo), project=str(repo), target="main", facts=facts)
        await db.save_work(sess.id, rec.model_dump_json(exclude_defaults=True))
        await outcomes.finish_run(
            session_id=sess.id,
            run_id=f"r-fb-{idx}",
            project_path=str(repo),
            agent_id="codex",
            model_id="gpt-5-codex",
            outcome="completed",
            started_at=_iso(recent - timedelta(minutes=5)),
            ended_at=_iso(recent),
        )
        await outcomes.record_landed(sess.id)

    report = await build_week_report(db, days=7, path=str(repo), now=_NOW)
    assert report.in_main.sessions == 0
    assert report.in_main.session_ids == []


async def test_rework_attributes_switched_agents_per_metric(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "repo")
    db = await _make_db(tmp_path)
    outcomes = Outcomes(db)
    day1 = _NOW - timedelta(days=2)
    day2 = _NOW - timedelta(days=1)

    sess = await db.create_session(
        title="Switched work", workspace_path=str(repo), agent_id="claude", model_id="sonnet"
    )
    rec = WorkRecord(
        folder=str(repo),
        project=str(repo),
        target="main",
        facts=Facts(
            is_repo=True,
            target="main",
            files=1,
            open_files=0,
            landed=Landed(state="arrived", lines=40, at=_iso(day1)),
        ),
    )
    await db.save_work(sess.id, rec.model_dump_json(exclude_defaults=True))
    await outcomes.finish_run(
        session_id=sess.id,
        run_id="r-day1-codex",
        project_path=str(repo),
        agent_id="codex",
        model_id="gpt-5-codex",
        outcome="completed",
        started_at=_iso(day1 - timedelta(minutes=10)),
        ended_at=_iso(day1),
    )
    await outcomes.record_landed(sess.id)

    await db.add_message(
        ChatMessage(
            id="m-day2-fix",
            session_id=sess.id,
            role="user",
            content="Fix checks",
            created_at=_iso(day2 - timedelta(minutes=5)),
            asked=Asked(do="fix_checks"),
        )
    )
    await outcomes.finish_run(
        session_id=sess.id,
        run_id="r-day2-claude",
        project_path=str(repo),
        agent_id="claude",
        model_id="claude-sonnet-4-5",
        outcome="completed",
        started_at=_iso(day2 - timedelta(minutes=4)),
        ended_at=_iso(day2),
    )
    await outcomes.record_revert(
        session_id=sess.id,
        project_path=str(repo),
        agent_id="claude",
        model_id="claude-sonnet-4-5",
        detail="Reverted 1 file",
    )
    await _exec(
        db,
        "UPDATE session_outcomes SET created_at = ?, ended_at = ? WHERE outcome = 'reverted'",
        (_iso(day2 + timedelta(minutes=1)), _iso(day2 + timedelta(minutes=1))),
    )

    report = await build_week_report(db, days=7, path=str(repo), now=_NOW)
    by_id = {row.agent_id: row for row in report.rework.agents}
    assert (by_id["codex"].in_main, by_id["codex"].needed_fixes, by_id["codex"].undone) == (1, 0, 0)
    assert (by_id["claude"].in_main, by_id["claude"].needed_fixes, by_id["claude"].undone) == (0, 1, 1)

    assert [i.session_id for i in (await list_week_items(db, "in_main:codex", days=7, path=str(repo), now=_NOW)).items] == [sess.id]
    assert (await list_week_items(db, "fixes:codex", days=7, path=str(repo), now=_NOW)).items == []
    assert (await list_week_items(db, "undone:codex", days=7, path=str(repo), now=_NOW)).items == []
    assert [i.session_id for i in (await list_week_items(db, "fixes:claude", days=7, path=str(repo), now=_NOW)).items] == [sess.id]
    assert [i.session_id for i in (await list_week_items(db, "undone:claude", days=7, path=str(repo), now=_NOW)).items] == [sess.id]
    assert (await list_week_items(db, "rework:codex", days=7, path=str(repo), now=_NOW)).items[0].detail == "in main"
    assert (await list_week_items(db, "rework:claude", days=7, path=str(repo), now=_NOW)).items[0].detail == "follow-up fix, undone"


async def test_top_blocker_scrubs_copy_only_env_secret(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "harbor-api")
    copy_dir = _make_repo(tmp_path / "copy-s1")
    secret = "rotated-secret-value-777"
    db = await _make_db(tmp_path)
    session = await db.create_session(
        title="Copy deploy",
        workspace_path=str(copy_dir),
        copy_of=str(repo),
        agent_id="claude",
        model_id="sonnet",
    )
    created = _NOW - timedelta(minutes=30)
    await db.create_approval(
        ApprovalRequest(
            id="a-copy-sec",
            session_id=session.id,
            tool_call_id="tc-copy",
            tool_name="run_command",
            summary="Deploy",
            arguments_json="{}",
            command=f"deploy {secret}",
            sandboxed=True,
            created_at=_iso(created),
        )
    )
    await db.resolve_approval("a-copy-sec", "approve")
    await _exec(db, "UPDATE approvals SET resolved_at = ? WHERE id = 'a-copy-sec'", (_iso(_NOW),))
    # Secret exists only in the session copy, not in the main repository.
    (copy_dir / ".env").write_text(f"API_KEY={secret}\n")

    report = await build_week_report(db, days=7, path=str(repo), now=_NOW)
    dumped = json.dumps(report.model_dump())
    assert secret not in dumped
    assert report.waiting.top_blocker is not None
    assert report.waiting.top_blocker.command == "deploy (hidden: API_KEY)"
    assert report.waiting.top_blocker.can_always_allow is False
    assert "Always allow" not in (report.waiting.insight or "")


@pytest.mark.parametrize("case", ["risk", "rule", "serious", "script"])
async def test_week_never_recommends_a_command_that_needs_review(tmp_path: Path, case: str) -> None:
    repo = _make_repo(tmp_path / "repo")
    db = await _make_db(tmp_path)
    session = await db.create_session(title="Task", workspace_path=str(repo), model_id="local")
    end = _NOW - timedelta(hours=1)
    command = "rm -rf dist && pytest" if case == "risk" else "npm test"
    if case == "rule":
        await _exec(db, "INSERT INTO rule_runs(run_id, owner_id, trigger_kind, session_id, state, started_at) "
                    "VALUES ('r','rule','schedule',?,'done',?)", (session.id, _iso(end)))
    if case == "script":
        (repo / "package.json").write_text('{"scripts":{"test":"git push origin main"}}')
    await db.create_approval(ApprovalRequest(
        id="a", session_id=session.id, tool_call_id="tc", tool_name="run_command",
        summary="Run", arguments_json="{}", command=command, sandboxed=True, serious=case == "serious",
        created_at=_iso(end - timedelta(minutes=2)),
    ))
    await db.resolve_approval("a", "approve")
    await _exec(db, "UPDATE approvals SET resolved_at = ? WHERE id = 'a'", (_iso(end),))
    report = await build_week_report(db, days=7, path=str(repo), now=_NOW)
    assert report.waiting.top_blocker and not report.waiting.top_blocker.can_always_allow
    assert "Always allow" not in (report.waiting.insight or "")
