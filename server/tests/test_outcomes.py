"""Outcome records, token usage capture, pricing estimates, reverts, and secret scrubbing."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiosqlite
import pytest
from fastapi.testclient import TestClient

from hypergravity_server import git_work, words
from hypergravity_server.agent import (
    AgentRunner,
    ApprovalManager,
    QuestionManager,
    SessionBroadcaster,
)
from hypergravity_server.agents.acp import AcpAgent
from hypergravity_server.agents.claude_code import ClaudeCode
from hypergravity_server.agents.codex import Codex
from hypergravity_server.agents.turn import AgentTurn, Ending
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database, utc_now
from hypergravity_server.lmstudio import AccumulatedToolCall, LMStudioClient, StreamEvent
from hypergravity_server.main import create_app
from hypergravity_server.outcomes import Outcomes, estimate_cost_usd
from hypergravity_server.projects import Projects
from hypergravity_server.work import Facts, Landed, WorkRecord
from hypergravity_server.work_keeper import WorkKeeper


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


async def _make_runner(tmp_path: Path) -> tuple[Database, AgentRunner]:
    db = Database(tmp_path / "test.db")
    await db.init()
    runner = AgentRunner(
        db=db,
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    return db, runner


async def _raw_outcomes(db: Database, sql: str = "SELECT * FROM session_outcomes ORDER BY rowid ASC") -> list[dict[str, Any]]:
    async with aiosqlite.connect(str(db.db_path)) as conn:
        conn.row_factory = aiosqlite.Row
        async with conn.execute(sql) as cur:
            return [dict(row) for row in await cur.fetchall()]


def test_ending_carries_usage_counts() -> None:
    empty = Ending("completed")
    assert (empty.tokens_in, empty.tokens_cached, empty.tokens_out) == (None, None, None)

    counted = Ending("completed", tokens_in=1000, tokens_cached=800, tokens_out=120)
    assert (counted.tokens_in, counted.tokens_cached, counted.tokens_out) == (1000, 800, 120)


def test_estimate_cost_usd_rate_table() -> None:
    assert estimate_cost_usd("local", "qwen3-14b", 5000, 3000, 400) == 0.0
    assert estimate_cost_usd("local", "anything", None, None, None) == 0.0
    # Claude Sonnet 4.5: $3/M uncached, $0.30/M cached, $15/M output.
    sonnet = estimate_cost_usd("claude", "claude-sonnet-4-5-20250929", 1_000_000, 800_000, 100_000)
    assert sonnet == pytest.approx(200_000 * 3.0 / 1e6 + 800_000 * 0.3 / 1e6 + 100_000 * 15.0 / 1e6)
    assert estimate_cost_usd("claude", "sonnet", 1_000_000, 0, 0) == pytest.approx(3.0)
    # Codex GPT-5 Codex: $1.25/M uncached, $0.125/M cached, $10/M output.
    codex = estimate_cost_usd("codex", "gpt-5-codex-2025-09-15", 1_000_000, 500_000, 200_000)
    assert codex == pytest.approx(500_000 * 1.25 / 1e6 + 500_000 * 0.125 / 1e6 + 200_000 * 10.0 / 1e6)
    # Unknown models and missing counts return None.
    assert estimate_cost_usd("claude", "unknown-model-9", 1000, 0, 100) is None
    assert estimate_cost_usd("claude", "default", 1000, 0, 100) is None
    assert estimate_cost_usd("codex", "gpt-5-unknown", 1000, 0, 100) is None
    assert estimate_cost_usd("codex", "gpt-5-codex", None, None, None) is None


async def test_claude_code_passes_usage_to_outcomes(tmp_path: Path) -> None:
    db, runner = await _make_runner(tmp_path)
    folder = tmp_path / "proj"
    folder.mkdir()
    session = await runner.db.create_session(
        title="Claude run",
        workspace_path=str(folder),
        agent_id="claude",
        model_id="default",
    )
    turn = AgentTurn(runner, session, "run-claude-1")
    driver = ClaudeCode("claude", {}, turn, None)

    class _FakeProcess:
        is_running = True

        def __init__(self, messages: list[dict[str, Any]]) -> None:
            self._messages = list(messages)

        async def send(self, _payload: dict[str, Any]) -> None:
            return None

        async def read(self) -> dict[str, Any] | None:
            return self._messages.pop(0) if self._messages else None

        def interrupt(self) -> None:
            return None

        async def stop(self, patience: float = 2.0) -> None:
            return None

        def last_error(self) -> str:
            return ""

    driver._config = "dummy.json"
    driver._started_with = driver._arguments(session, [])
    driver._process = _FakeProcess(
        [
            {"type": "system", "subtype": "init", "session_id": "c-1"},
            {
                "type": "result",
                "is_error": False,
                "session_id": "c-1",
                "result": "Done.",
                "usage": {
                    "input_tokens": 120,
                    "cache_creation_input_tokens": 30,
                    "cache_read_input_tokens": 850,
                    "output_tokens": 60,
                },
                "modelUsage": {
                    "claude-sonnet-4-5-20250929": {
                        "inputTokens": 120,
                        "cacheCreationInputTokens": 30,
                        "cacheReadInputTokens": 850,
                        "outputTokens": 60,
                    }
                },
            },
        ]
    )  # type: ignore[assignment]

    ending = await driver.prompt("hi", [])
    assert (ending.outcome, ending.tokens_in, ending.tokens_cached, ending.tokens_out) == (
        "completed",
        1000,
        850,
        60,
    )

    rows = await _raw_outcomes(db)
    assert len(rows) == 1
    row = rows[0]
    assert row["run_id"] == "run-claude-1"
    assert row["model_id"] == "claude-sonnet-4-5-20250929"
    assert (row["tokens_in"], row["tokens_cached"], row["tokens_out"]) == (1000, 850, 60)
    assert row["estimated_usd"] == pytest.approx(
        (150 * 3.0 + 850 * 0.3 + 60 * 15.0) / 1_000_000, abs=1e-6
    )

    # Also verify modelUsage-only fallback and missing-usage handling.
    turn2 = AgentTurn(runner, session, "run-claude-2")
    driver._turn = turn2
    driver._process = _FakeProcess(
        [
            {
                "type": "result",
                "is_error": False,
                "session_id": "c-1",
                "result": "Again.",
                "modelUsage": {
                    "claude-haiku-4-5-20251001": {
                        "inputTokens": 200,
                        "cacheCreationInputTokens": 0,
                        "cacheReadInputTokens": 100,
                        "outputTokens": 50,
                    }
                },
            }
        ]
    )  # type: ignore[assignment]
    ending2 = await driver.prompt("again", [])
    assert (ending2.tokens_in, ending2.tokens_cached, ending2.tokens_out) == (300, 100, 50)

    turn3 = AgentTurn(runner, session, "run-claude-3")
    driver._turn = turn3
    driver._process = _FakeProcess(
        [{"type": "result", "is_error": False, "session_id": "c-1", "result": "Bare."}]
    )  # type: ignore[assignment]
    ending3 = await driver.prompt("bare", [])
    assert (ending3.tokens_in, ending3.tokens_cached, ending3.tokens_out) == (None, None, None)

    rows = await _raw_outcomes(db)
    assert [r["model_id"] for r in rows] == [
        "claude-sonnet-4-5-20250929",
        "claude-haiku-4-5-20251001",
        "default",
    ]
    assert rows[2]["tokens_in"] is None
    assert rows[2]["estimated_usd"] is None


async def test_codex_passes_usage_to_outcomes(tmp_path: Path) -> None:
    db, runner = await _make_runner(tmp_path)
    folder = tmp_path / "proj"
    folder.mkdir()
    session = await runner.db.create_session(
        title="Codex run",
        workspace_path=str(folder),
        agent_id="codex",
        model_id="gpt-5-codex",
    )
    turn = AgentTurn(runner, session, "run-codex-1")
    driver = Codex("codex", {}, turn, "thread-1")
    driver._is_open, driver._started_limits = True, driver._limits(driver._turn.session)

    class _FakePeer:
        def __init__(self, handler: Callable[[Codex, str], Any]) -> None:
            self._handler = handler

        async def ask(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
            if method == "turn/start":
                return self._handler(driver, "t1")
            return {}

        async def until(self, future: asyncio.Future[Ending]) -> Ending:
            return await future

        async def close(self) -> None:
            return None

    def _resumed_last_updates(codex: Codex, turn_id: str) -> dict[str, Any]:
        asyncio.get_running_loop().call_soon(
            lambda: asyncio.create_task(_emit_resumed(codex, turn_id))
        )
        return {"turn": {"id": turn_id}}

    async def _emit_resumed(codex: Codex, turn_id: str) -> None:
        # Non-zero thread total simulates a resumed thread; per-turn count must sum `last`.
        await codex._notice(
            "thread/tokenUsage/updated",
            {
                "threadId": "thread-1",
                "turnId": turn_id,
                "tokenUsage": {
                    "total": {"inputTokens": 5100, "cachedInputTokens": 4040, "outputTokens": 1020},
                    "last": {"inputTokens": 100, "cachedInputTokens": 40, "outputTokens": 20},
                },
            },
        )
        await codex._notice(
            "thread/tokenUsage/updated",
            {
                "threadId": "thread-1",
                "turnId": turn_id,
                "tokenUsage": {
                    "total": {"inputTokens": 5300, "cachedInputTokens": 4190, "outputTokens": 1050},
                    "last": {"inputTokens": 200, "cachedInputTokens": 150, "outputTokens": 30},
                },
            },
        )
        await codex._notice("item/agentMessage/delta", {"threadId": "thread-1", "itemId": "m1", "delta": "ok"})
        await codex._notice("turn/completed", {"threadId": "thread-1", "turn": {"id": turn_id, "status": "completed"}})

    driver._peer = _FakePeer(_resumed_last_updates)  # type: ignore[assignment]
    ending1 = await driver.prompt("first", [])
    assert (ending1.tokens_in, ending1.tokens_cached, ending1.tokens_out) == (300, 190, 50)

    # Next turn reports `total` only; driver must subtract prior total.
    async def _emit_total_only(codex: Codex, turn_id: str) -> None:
        await codex._notice(
            "thread/tokenUsage/updated",
            {
                "threadId": "thread-1",
                "turnId": turn_id,
                "tokenUsage": {
                    "total": {"inputTokens": 5700, "cachedInputTokens": 4390, "outputTokens": 1150},
                },
            },
        )
        await codex._notice("item/agentMessage/delta", {"threadId": "thread-1", "itemId": "m2", "delta": "done"})
        await codex._notice("turn/completed", {"threadId": "thread-1", "turn": {"id": turn_id, "status": "completed"}})

    driver._turn = AgentTurn(runner, session, "run-codex-2")
    driver._peer = _FakePeer(
        lambda codex, tid: (asyncio.get_running_loop().call_soon(lambda: asyncio.create_task(_emit_total_only(codex, "t2"))), {"turn": {"id": "t2"}})[1]
    )  # type: ignore[assignment]
    ending2 = await driver.prompt("second", [])
    assert (ending2.tokens_in, ending2.tokens_cached, ending2.tokens_out) == (400, 200, 100)

    # Fallback when `turn/completed` carries `usage` without a prior notification.
    async def _emit_completed_usage(codex: Codex, turn_id: str) -> None:
        await codex._notice("item/agentMessage/delta", {"threadId": "thread-1", "itemId": "m3", "delta": "hi"})
        await codex._notice(
            "turn/completed",
            {
                "threadId": "thread-1",
                "turn": {
                    "id": turn_id,
                    "status": "completed",
                    "usage": {"input_tokens": 90, "cached_input_tokens": 30, "output_tokens": 15},
                },
            },
        )

    driver._turn = AgentTurn(runner, session, "run-codex-3")
    driver._peer = _FakePeer(
        lambda codex, tid: (asyncio.get_running_loop().call_soon(lambda: asyncio.create_task(_emit_completed_usage(codex, "t3"))), {"turn": {"id": "t3"}})[1]
    )  # type: ignore[assignment]
    ending3 = await driver.prompt("third", [])
    assert (ending3.tokens_in, ending3.tokens_cached, ending3.tokens_out) == (90, 30, 15)

    rows = await _raw_outcomes(db)
    assert [(r["run_id"], r["tokens_in"], r["tokens_cached"], r["tokens_out"]) for r in rows] == [
        ("run-codex-1", 300, 190, 50),
        ("run-codex-2", 400, 200, 100),
        ("run-codex-3", 90, 30, 15),
    ]
    assert all(r["estimated_usd"] is not None for r in rows)


async def test_acp_passes_usage_to_outcomes(tmp_path: Path) -> None:
    db, runner = await _make_runner(tmp_path)
    folder = tmp_path / "proj"
    folder.mkdir()
    session = await runner.db.create_session(
        title="ACP run",
        workspace_path=str(folder),
        agent_id="antigravity",
        model_id="claude-sonnet-4-5",
    )

    class _FakeAcpPeer:
        about: dict[str, Any] = {}

        def __init__(self, reply: dict[str, Any]) -> None:
            self._reply = reply

        async def ask(self, method: str, params: dict[str, Any], limit: float | None = 60) -> dict[str, Any]:
            if method == "session/prompt":
                return self._reply
            return {}

        async def tell(self, method: str, params: dict[str, Any]) -> None:
            return None

        async def close(self) -> None:
            return None

    cases = [
        (
            "run-acp-1",
            {
                "stopReason": "end_turn",
                "usage": {
                    "inputTokens": 100,
                    "cachedReadTokens": 400,
                    "cachedWriteTokens": 50,
                    "outputTokens": 20,
                },
            },
            (550, 400, 20),
        ),
        (
            "run-acp-2",
            {
                "stopReason": "end_turn",
                "usage": {
                    "inputTokens": 500,
                    "cachedReadTokens": 400,
                    "outputTokens": 20,
                    "totalTokens": 520,
                },
            },
            (500, 400, 20),
        ),
        (
            "run-acp-3",
            {
                "stopReason": "end_turn",
                "usage": {"input_tokens": 250, "cached_input_tokens": 100, "output_tokens": 40},
            },
            (250, 100, 40),
        ),
        (
            "run-acp-4",
            {
                "stopReason": "end_turn",
                "usage": {
                    "inputTokens": 500,
                    "cachedReadTokens": 400,
                    "outputTokens": 20,
                    "thoughtTokens": 300,
                    "totalTokens": 820,
                },
            },
            (500, 400, 20),
        ),
        (
            "run-acp-5",
            {
                "stopReason": "end_turn",
                "usage": {
                    "inputTokens": 500,
                    "cachedReadTokens": 400,
                    "cachedWriteTokens": 50,
                    "outputTokens": 20,
                    "totalTokens": 570,
                },
            },
            (550, 400, 20),
        ),
        (
            "run-acp-6",
            {
                "stopReason": "end_turn",
                "usage": {
                    "inputTokens": 500,
                    "cachedReadTokens": 400,
                    "cachedWriteTokens": 50,
                    "outputTokens": 20,
                    "totalTokens": 520,
                },
            },
            (500, 400, 20),
        ),
        (
            "run-acp-7",
            {
                "stopReason": "end_turn",
                "usage": {
                    "inputTokens": 100,
                    "cachedReadTokens": 400,
                    "cachedWriteTokens": 50,
                    "outputTokens": 20,
                    "totalTokens": 570,
                },
            },
            (550, 400, 20),
        ),
        ("run-acp-8", {"stopReason": "end_turn"}, (None, None, None)),
    ]

    for run_id, reply, expected in cases:
        turn = AgentTurn(runner, session, run_id)
        turn._has_spoken = True
        driver = AcpAgent(["agy", "acp"], "Antigravity", "Sign in.", {}, turn, "s-1")
        driver._is_open = True
        driver._needs_rules = False
        driver._peer = _FakeAcpPeer(reply)  # type: ignore[assignment]
        ending = await driver.prompt("hi", [])
        assert (ending.tokens_in, ending.tokens_cached, ending.tokens_out) == expected

    # Resolved ACP model from configOptions or session/set_config_option overrides "default".
    default_session = await runner.db.create_session(
        title="ACP default model",
        workspace_path=str(folder),
        agent_id="antigravity",
        model_id="default",
    )
    resolved_reply = {
        "stopReason": "end_turn",
        "usage": {"inputTokens": 1000, "cachedReadTokens": 0, "outputTokens": 100},
    }
    turn_default = AgentTurn(runner, default_session, "run-acp-default-model")
    turn_default._has_spoken = True
    driver_default = AcpAgent(["agy", "acp"], "Antigravity", "Sign in.", {}, turn_default, "s-2")
    driver_default._is_open = True
    driver_default._needs_rules = False
    driver_default._default_model = "claude-sonnet-4-5"
    driver_default._peer = _FakeAcpPeer(resolved_reply)  # type: ignore[assignment]
    await driver_default.prompt("hi", [])

    turn_set = AgentTurn(runner, default_session, "run-acp-set-model")
    turn_set._has_spoken = True
    driver_set = AcpAgent(["agy", "acp"], "Antigravity", "Sign in.", {}, turn_set, "s-3")
    driver_set._is_open = True
    driver_set._needs_rules = False
    driver_set._default_model = "claude-sonnet-4-5"
    driver_set._set["model"] = "claude-opus-4-6"
    driver_set._peer = _FakeAcpPeer(resolved_reply)  # type: ignore[assignment]
    await driver_set.prompt("hi", [])

    rows = await _raw_outcomes(db)
    assert [(r["run_id"], r["tokens_in"], r["tokens_cached"], r["tokens_out"]) for r in rows[:8]] == [
        ("run-acp-1", 550, 400, 20),
        ("run-acp-2", 500, 400, 20),
        ("run-acp-3", 250, 100, 40),
        ("run-acp-4", 500, 400, 20),
        ("run-acp-5", 550, 400, 20),
        ("run-acp-6", 500, 400, 20),
        ("run-acp-7", 550, 400, 20),
        ("run-acp-8", None, None, None),
    ]
    assert rows[0]["estimated_usd"] is not None
    assert rows[7]["estimated_usd"] is None
    assert rows[8]["model_id"] == "claude-sonnet-4-5"
    assert rows[8]["estimated_usd"] is not None
    assert rows[9]["model_id"] == "claude-opus-4-6"
    assert rows[9]["estimated_usd"] == pytest.approx(
        estimate_cost_usd("antigravity", "claude-opus-4-6", 1000, 0, 100)
    )


async def test_local_loop_accumulates_speed_usage(tmp_path: Path) -> None:
    folder = tmp_path / "proj"
    folder.mkdir()

    class _LocalMock(LMStudioClient):
        def __init__(self) -> None:
            super().__init__(base_url="http://127.0.0.1:9")
            self.calls = 0

        def is_ours(self, model_id: str) -> bool:
            return True

        async def look_for(self, model_id: str) -> None:
            return None

        async def list_models(self) -> list[Any]:
            return []

        async def stream_chat_completion(self, **kwargs: Any) -> AsyncIterator[StreamEvent]:
            self.calls += 1
            if self.calls == 1:
                yield StreamEvent(
                    kind="speed",
                    figures={"kept": 100, "read": 50, "written": 25},
                )
                yield StreamEvent(
                    kind="tool_calls",
                    tool_calls=[
                        AccumulatedToolCall(id="tc-1", name="list_dir", arguments_json="{}")
                    ],
                )
                yield StreamEvent(kind="done", finish_reason="tool_calls")
            else:
                yield StreamEvent(
                    kind="speed",
                    figures={"kept": 200, "read": 40, "written": 35},
                )
                yield StreamEvent(kind="content_delta", text="All set.")
                yield StreamEvent(kind="done", finish_reason="stop")

    db = Database(tmp_path / "test.db")
    await db.init()
    runner = AgentRunner(
        db=db,
        lmstudio=_LocalMock(),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    session = await db.create_session(
        title="Local run",
        workspace_path=str(folder),
        agent_id="local",
        model_id="qwen3-14b",
    )
    idle = asyncio.Event()
    runner.broadcaster.on_event = lambda sid, event: (
        idle.set()
        if sid == session.id and event.get("type") == "status" and event.get("state") == "idle"
        else None
    )
    try:
        await runner.handle_user_message(session.id, "list files")
        await asyncio.wait_for(idle.wait(), timeout=3.0)
        await runner.closed()

        cost = await runner.outcomes.cost_for("local", project_path=str(folder), days=7)
        assert (cost.tokens_in, cost.tokens_cached, cost.tokens_out) == (390, 300, 60)
        assert cost.estimated_usd == 0.0
        assert len(cost.by_day) == 1 and cost.by_day[0].estimated_usd == 0.0
    finally:
        await runner.shutdown()


def test_go_back_records_revert(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "repo")
    app = create_app(
        config=ServerConfig(token="test-token-of-length", default_workspace=str(repo)),
        db=Database(tmp_path / "home" / "test.db"),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
    )
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = "Bearer test-token-of-length"
        made = client.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "agent_id": "claude", "model_id": "sonnet"},
        ).json()
        sid = made["id"]
        assert client.portal is not None

        # Snapshot before edit, then edit file.
        snap = client.portal.call(git_work.take_snapshot, str(repo), sid, "msg-1")
        assert snap is not None
        (repo / "app.py").write_text("print('changed')\n")

        async def get_record() -> Any:
            return await app.state.agent.outcomes.record_for("claude", project_path=str(repo))  # type: ignore[attr-defined]

        async def get_rows() -> list[dict[str, Any]]:
            return await _raw_outcomes(app.state.db)  # type: ignore[attr-defined]

        # Missing snapshot returns 409 and records no revert.
        bad = client.post(f"/api/sessions/{sid}/restore", json={"message_id": "missing"})
        assert bad.status_code == 409
        rec_before = client.portal.call(get_record)
        assert rec_before.undone == 0

        # Real restore reverts app.py and records the revert in session_outcomes.
        res = client.post(f"/api/sessions/{sid}/restore", json={"message_id": "msg-1"})
        assert res.status_code == 200
        assert (repo / "app.py").read_text() == "print('hi')\n"

        rec_after = client.portal.call(get_record)
        assert rec_after.undone == 1

        # Undoing that restore puts the edited file back and clears the revert row.
        undone = client.post(f"/api/sessions/{sid}/restore", json={"message_id": "undo"})
        assert undone.status_code == 200 and len(undone.json()["files"]) == 1
        assert (repo / "app.py").read_text() == "print('changed')\n"
        rec_after_undo = client.portal.call(get_record)
        assert rec_after_undo.undone == 0
        assert client.portal.call(get_rows) == []

        # Restoring again records one revert row; repeating it with no diff adds no second row.
        res2 = client.post(f"/api/sessions/{sid}/restore", json={"message_id": "msg-1"})
        assert res2.status_code == 200 and len(res2.json()["files"]) == 1
        noop = client.post(f"/api/sessions/{sid}/restore", json={"message_id": "msg-1"})
        assert noop.status_code == 200 and noop.json()["files"] == []
        rows = client.portal.call(get_rows)
        assert len(rows) == 1
        assert rows[0]["outcome"] == "reverted"
        assert rows[0]["reverted"] == 1


async def test_work_keeper_records_landed(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "repo")
    db, runner = await _make_runner(tmp_path)
    session = await db.create_session(
        title="Land test",
        workspace_path=str(repo),
        agent_id="claude",
        model_id="sonnet",
    )
    await runner.outcomes.finish_run(
        session_id=session.id,
        run_id="r-land-1",
        project_path=str(repo),
        agent_id="claude",
        model_id="sonnet",
        outcome="completed",
        started_at="2026-12-25T10:00:00Z",
        ended_at="2026-12-25T10:12:00Z",
        tokens_in=1000,
        tokens_cached=500,
        tokens_out=100,
    )

    class _FakeEngine:
        is_there = True

        def __init__(self) -> None:
            self.on_change = lambda _: None
            self.answer: dict[str, Any] = {}

        async def ask(self, _name: str, **_kwargs: Any) -> dict[str, Any]:
            return self.answer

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
        facts=Facts(is_repo=True, files=1, tip="aaa", landed=Landed(state="open")),
    )
    engine.answer = {
        "is_repo": True,
        "project": str(repo),
        "branch": "hyg/test",
        "target": "main",
        "tip": "bbb",
        "files": [{"path": "app.py"}],
        "more_files": 0,
        "open_files": 0,
        "landed": {"state": "arrived", "lines": 5, "tip": "bbb", "is_complete": True},
    }
    try:
        await keeper._look_now(session.id)
        rec = await runner.outcomes.record_for("claude", project_path=str(repo))
        assert (rec.sessions, rec.landed, rec.median_minutes, rec.median_rounds) == (1, 1, 12, 1)

        # Looking again after it already landed stays idempotent.
        await keeper._look_now(session.id)
        rec2 = await runner.outcomes.record_for("claude", project_path=str(repo))
        assert (rec2.sessions, rec2.landed) == (1, 1)
    finally:
        await keeper.close()


async def test_session_outcomes_no_cascading_fk_and_deleted_runs(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "repo")
    db, runner = await _make_runner(tmp_path)
    gone = await db.create_session(
        title="Deleted work",
        workspace_path=str(repo),
        agent_id="claude",
        model_id="sonnet",
    )
    live = await db.create_session(
        title="Live work",
        workspace_path=str(repo),
        agent_id="claude",
        model_id="sonnet",
    )
    for sid, rid in ((gone.id, "r-gone"), (live.id, "r-live")):
        await runner.outcomes.finish_run(
            session_id=sid,
            run_id=rid,
            project_path=str(repo),
            agent_id="claude",
            model_id="sonnet",
            outcome="completed",
            tokens_in=500,
            tokens_cached=250,
            tokens_out=50,
        )
    await runner.outcomes.record_landed(gone.id)

    async with aiosqlite.connect(str(db.db_path)) as conn:
        async with conn.execute("PRAGMA foreign_key_list(session_outcomes)") as cur:
            fks = await cur.fetchall()
    assert fks == []

    # Hard delete removes the session row, keeping outcome stats intact.
    assert await db.delete_session(gone.id) is True
    rec = await runner.outcomes.record_for("claude", project_path=str(repo))
    assert (rec.sessions, rec.landed) == (2, 1)
    cost = await runner.outcomes.cost_for("claude", project_path=str(repo))
    assert cost.tokens_in == 1000

    runs = await runner.outcomes.list_runs(agent_id="claude", project_path=str(repo))
    by_id = {row.session_id: row for row in runs.runs}
    assert by_id[gone.id].deleted is True
    assert by_id[gone.id].title == words.DELETED_SESSION
    assert by_id[live.id].deleted is False
    assert by_id[live.id].title == "Live work"


async def test_writes_go_through_run_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_repo(tmp_path / "repo")
    db = Database(tmp_path / "test.db")
    await db.init()
    outcomes = Outcomes(db)

    calls = 0
    real_run_write = db._run_write

    async def counting_run_write(fn: Any) -> Any:
        nonlocal calls
        calls += 1
        return await real_run_write(fn)

    monkeypatch.setattr(db, "_run_write", counting_run_write)

    await outcomes.record_usage(
        session_id="s1",
        run_id="r1",
        project_path=str(repo),
        agent_id="claude",
        model_id="sonnet",
        tokens_in=100,
        tokens_cached=50,
        tokens_out=10,
    )
    # 1 for lazy schema creation + 1 for upsert.
    assert calls == 2
    await outcomes.finish_run(
        session_id="s1",
        run_id="r1",
        project_path=str(repo),
        agent_id="claude",
        model_id="sonnet",
        outcome="completed",
    )
    assert calls == 3
    await outcomes.record_landed("s1")
    assert calls == 4
    await outcomes.record_revert(
        session_id="s1",
        project_path=str(repo),
        agent_id="claude",
        model_id="sonnet",
        detail="Reverted 1 file",
    )
    assert calls == 5


async def test_scrubs_via_fresh_project_values_without_nets(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "repo")
    token = "sk_live_verysecretvalue1234567890"
    db_pass = "Hunter2SuperSecretPass99"
    json_secret = "tok_json_secret_9988776655443322"
    (repo / ".env").write_text(
        f"STRIPE_SECRET_KEY={token}\nDATABASE_URL=postgres://admin:{db_pass}@db.internal/app\n"
    )
    (repo / "secrets.json").write_text(json.dumps({"api_key": json_secret}))

    # Fresh runner with empty `nets._of` (never called `nets.begin`).
    db, runner = await _make_runner(tmp_path)
    assert not runner.nets.knows("s-secret")

    await runner.outcomes.record_usage(
        session_id="s-secret",
        run_id="r-secret",
        project_path=str(repo),
        agent_id="claude",
        model_id=f"model-{token}",
        outcome="error",
        detail=f"failed with {token} and {db_pass} and {json_secret}",
        tokens_in=100,
        tokens_cached=0,
        tokens_out=10,
    )
    await runner.outcomes.record_revert(
        session_id="s-secret",
        project_path=str(repo),
        agent_id="claude",
        model_id="sonnet",
        detail=f"undo touched {token}",
    )

    rows = await _raw_outcomes(db)
    serialized = json.dumps(rows)
    assert token not in serialized
    assert db_pass not in serialized
    assert json_secret not in serialized
    assert "(hidden:" in rows[0]["detail"]


async def test_record_cost_and_pagination(tmp_path: Path) -> None:
    proj_a = _make_repo(tmp_path / "proj-a")
    proj_b = _make_repo(tmp_path / "proj-b")
    alias_a = tmp_path / "link-a"
    os.symlink(proj_a, alias_a)

    db, runner = await _make_runner(tmp_path)
    for sid in ("s1", "s2", "s3"):
        await db.create_session(
            session_id=sid,
            title=f"Work {sid}",
            workspace_path=str(proj_a),
            agent_id="claude",
            model_id="sonnet",
        )

    # All three runs belong to the same UTC day, even when the test starts near midnight.
    end = (datetime.now(UTC) - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    # s1: steered run (same run_id twice must not double-count rounds) + second run, landed.
    await runner.outcomes.record_usage(
        session_id="s1",
        run_id="r1a",
        project_path=str(alias_a),
        agent_id="claude",
        model_id="claude-sonnet-4-5-20250929",
        tokens_in=1000,
        tokens_cached=800,
        tokens_out=100,
    )
    await runner.outcomes.record_usage(
        session_id="s1",
        run_id="r1a",
        project_path=str(proj_a),
        agent_id="claude",
        model_id="default",
        tokens_in=500,
        tokens_cached=400,
        tokens_out=50,
    )
    await runner.outcomes.finish_run(
        session_id="s1",
        run_id="r1a",
        project_path=str(proj_a),
        agent_id="claude",
        model_id="default",
        outcome="completed",
        started_at=(end - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        ended_at=end.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )
    await runner.outcomes.finish_run(
        session_id="s1",
        run_id="r1b",
        project_path=str(proj_a),
        agent_id="claude",
        model_id="sonnet",
        outcome="completed",
        started_at=(end - timedelta(minutes=4)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        ended_at=end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        tokens_in=500,
        tokens_cached=0,
        tokens_out=50,
    )
    await runner.outcomes.record_landed("s1")

    # s2: one 20-min landed run.
    await runner.outcomes.finish_run(
        session_id="s2",
        run_id="r2",
        project_path=str(proj_a),
        agent_id="claude",
        model_id="sonnet",
        outcome="completed",
        started_at=(end - timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        ended_at=end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        tokens_in=1000,
        tokens_cached=500,
        tokens_out=100,
    )
    await runner.outcomes.record_landed("s2")

    # s3: unlanded run in proj_b.
    await runner.outcomes.finish_run(
        session_id="s3",
        run_id="r3",
        project_path=str(proj_b),
        agent_id="claude",
        model_id="unknown-model-xyz",
        outcome="completed",
        tokens_in=400,
        tokens_cached=0,
        tokens_out=40,
    )

    # Old run outside 7-day window.
    old_start = (datetime.now(UTC) - timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old_end = (datetime.now(UTC) - timedelta(days=10) + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    await runner.outcomes.finish_run(
        session_id="s-old",
        run_id="r-old",
        project_path=str(proj_a),
        agent_id="claude",
        model_id="sonnet",
        outcome="completed",
        started_at=old_start,
        ended_at=old_end,
        tokens_in=9999,
        tokens_cached=0,
        tokens_out=999,
    )

    rec_a = await runner.outcomes.record_for("claude", project_path=str(alias_a), days=7)
    assert (rec_a.sessions, rec_a.landed, rec_a.undone) == (2, 2, 0)
    # s1: 14 min, 2 rounds; s2: 20 min, 1 round -> medians 17 min and round(1.5)=2 rounds.
    assert rec_a.median_minutes == 17
    assert rec_a.median_rounds == 2

    cost_a = await runner.outcomes.cost_for("claude", project_path=str(proj_a), days=7)
    assert (cost_a.tokens_in, cost_a.tokens_cached, cost_a.tokens_out) == (3000, 1700, 300)
    assert cost_a.estimated_usd is not None and cost_a.is_estimate is True
    assert len(cost_a.by_day) == 1

    cost_b = await runner.outcomes.cost_for("claude", project_path=str(proj_b), days=7)
    assert cost_b.tokens_in == 400
    assert cost_b.estimated_usd is None

    s1_cost = await runner.outcomes.session_cost("s1")
    assert (s1_cost["tokens_in"], s1_cost["tokens_cached"], s1_cost["tokens_out"]) == (2000, 1200, 200)
    assert s1_cost["estimated_usd"] is not None

    # All-projects pagination.
    page1 = await runner.outcomes.list_runs(agent_id="claude", project_path=None, days=7, limit=2, offset=0)
    page2 = await runner.outcomes.list_runs(agent_id="claude", project_path=None, days=7, limit=2, offset=2)
    assert page1.total == 3 and len(page1.runs) == 2
    assert page2.total == 3 and len(page2.runs) == 1
    assert not ({r.session_id for r in page1.runs} & {r.session_id for r in page2.runs})


async def test_finish_run_preserves_resolved_model_and_clamps_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = _make_repo(tmp_path / "proj")
    db, runner = await _make_runner(tmp_path)
    session = await db.create_session(
        title="Model keep",
        workspace_path=str(proj),
        agent_id="claude",
        model_id="sonnet",
    )

    await runner.outcomes.record_usage(
        session_id=session.id,
        run_id="r-opus",
        project_path=str(proj),
        agent_id="claude",
        model_id="claude-opus-4-6",
        tokens_in=100,
        tokens_cached=150,
        tokens_out=20,
    )
    expected_usd = estimate_cost_usd("claude", "claude-opus-4-6", 100, 100, 20)

    import hypergravity_server.outcomes as outcomes_mod

    scan_calls = 0
    real_load = outcomes_mod.load_project_values

    async def counting_load(*folders: str) -> Any:
        nonlocal scan_calls
        scan_calls += 1
        return await real_load(*folders)

    monkeypatch.setattr(outcomes_mod, "load_project_values", counting_load)

    await runner.outcomes.finish_run(
        session_id=session.id,
        run_id="r-opus",
        project_path=str(proj),
        agent_id="claude",
        model_id="sonnet",
        outcome="completed",
        started_at="2026-12-25T12:00:00Z",
        ended_at="2026-12-25T12:02:00Z",
    )
    assert scan_calls == 0

    await runner.outcomes.record_revert(
        session_id=session.id,
        project_path=str(proj),
        agent_id="claude",
        model_id="sonnet",
        detail="Reverted 1 file",
    )

    rows = await _raw_outcomes(db)
    run_row = next(r for r in rows if r["run_id"] == "r-opus")
    assert run_row["model_id"] == "claude-opus-4-6"
    assert (run_row["tokens_in"], run_row["tokens_cached"], run_row["tokens_out"]) == (100, 100, 20)
    assert run_row["estimated_usd"] == pytest.approx(expected_usd)

    listed = await runner.outcomes.list_runs(agent_id="claude", project_path=str(proj))
    assert len(listed.runs) == 1
    assert listed.runs[0].model_id == "claude-opus-4-6"
    assert listed.runs[0].undone is True


async def test_codex_usage_edge_cases(tmp_path: Path) -> None:
    db, runner = await _make_runner(tmp_path)
    folder = tmp_path / "proj"
    folder.mkdir()
    session = await runner.db.create_session(
        title="Codex edge cases",
        workspace_path=str(folder),
        agent_id="codex",
        model_id="gpt-5-codex",
    )

    class _FakePeer:
        def __init__(self, on_start: Callable[[Codex], Any]) -> None:
            self._on_start = on_start

        async def ask(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
            if method == "turn/start":
                return await self._on_start(driver)
            return {}

        async def until(self, future: asyncio.Future[Ending]) -> Ending:
            return await future

        async def close(self) -> None:
            return None

    # Case C: first turn on resumed thread with total-only update records None.
    driver = Codex("codex", {}, AgentTurn(runner, session, "r-edge-c"), "thread-1")
    driver._is_open, driver._started_limits = True, driver._limits(driver._turn.session)

    async def _start_case_c(codex: Codex) -> dict[str, Any]:
        async def emit() -> None:
            await codex._notice(
                "thread/tokenUsage/updated",
                {
                    "threadId": "thread-1",
                    "turnId": "tc",
                    "tokenUsage": {
                        "total": {"inputTokens": 50000, "cachedInputTokens": 40000, "outputTokens": 10000}
                    },
                },
            )
            await codex._notice("item/agentMessage/delta", {"threadId": "thread-1", "itemId": "m", "delta": "ok"})
            await codex._notice("turn/completed", {"threadId": "thread-1", "turn": {"id": "tc", "status": "completed"}})

        asyncio.get_running_loop().call_soon(lambda: asyncio.create_task(emit()))
        return {"turn": {"id": "tc"}}

    driver._peer = _FakePeer(_start_case_c)  # type: ignore[assignment]
    end_c = await driver.prompt("first resumed", [])
    assert (end_c.tokens_in, end_c.tokens_cached, end_c.tokens_out) == (None, None, None)

    # Case A: notification without turnId before turn/start returns merges into turnId updates.
    driver._turn = AgentTurn(runner, session, "r-edge-a")
    driver._last_total = None

    async def _start_case_a(codex: Codex) -> dict[str, Any]:
        await codex._notice(
            "thread/tokenUsage/updated",
            {
                "threadId": "thread-1",
                "tokenUsage": {"last": {"inputTokens": 100, "cachedInputTokens": 40, "outputTokens": 20}},
            },
        )

        async def emit() -> None:
            await codex._notice(
                "thread/tokenUsage/updated",
                {
                    "threadId": "thread-1",
                    "turnId": "ta",
                    "tokenUsage": {"last": {"inputTokens": 200, "cachedInputTokens": 150, "outputTokens": 30}},
                },
            )
            await codex._notice("item/agentMessage/delta", {"threadId": "thread-1", "itemId": "ma", "delta": "ok"})
            await codex._notice("turn/completed", {"threadId": "thread-1", "turn": {"id": "ta", "status": "completed"}})

        asyncio.get_running_loop().call_soon(lambda: asyncio.create_task(emit()))
        return {"turn": {"id": "ta"}}

    driver._peer = _FakePeer(_start_case_a)  # type: ignore[assignment]
    end_a = await driver.prompt("split keys", [])
    assert (end_a.tokens_in, end_a.tokens_cached, end_a.tokens_out) == (300, 190, 50)

    # Case B: mixed total-only then last+total updates use delta from _turn_start_total.
    driver._turn = AgentTurn(runner, session, "r-edge-b1")
    driver._last_total = (5000, 4000, 1000)

    async def _start_case_b1(codex: Codex) -> dict[str, Any]:
        async def emit() -> None:
            await codex._notice(
                "thread/tokenUsage/updated",
                {
                    "threadId": "thread-1",
                    "turnId": "tb1",
                    "tokenUsage": {"total": {"inputTokens": 5100, "cachedInputTokens": 4040, "outputTokens": 1020}},
                },
            )
            await codex._notice(
                "thread/tokenUsage/updated",
                {
                    "threadId": "thread-1",
                    "turnId": "tb1",
                    "tokenUsage": {
                        "last": {"inputTokens": 200, "cachedInputTokens": 150, "outputTokens": 30},
                        "total": {"inputTokens": 5300, "cachedInputTokens": 4190, "outputTokens": 1050},
                    },
                },
            )
            await codex._notice("item/agentMessage/delta", {"threadId": "thread-1", "itemId": "mb1", "delta": "ok"})
            await codex._notice("turn/completed", {"threadId": "thread-1", "turn": {"id": "tb1", "status": "completed"}})

        asyncio.get_running_loop().call_soon(lambda: asyncio.create_task(emit()))
        return {"turn": {"id": "tb1"}}

    driver._peer = _FakePeer(_start_case_b1)  # type: ignore[assignment]
    end_b1 = await driver.prompt("mixed b1", [])
    assert (end_b1.tokens_in, end_b1.tokens_cached, end_b1.tokens_out) == (300, 190, 50)

    # Reverse Case B: last+total then total-only.
    driver._turn = AgentTurn(runner, session, "r-edge-b2")
    driver._last_total = (5000, 4000, 1000)

    async def _start_case_b2(codex: Codex) -> dict[str, Any]:
        async def emit() -> None:
            await codex._notice(
                "thread/tokenUsage/updated",
                {
                    "threadId": "thread-1",
                    "turnId": "tb2",
                    "tokenUsage": {
                        "last": {"inputTokens": 200, "cachedInputTokens": 150, "outputTokens": 30},
                        "total": {"inputTokens": 5200, "cachedInputTokens": 4150, "outputTokens": 1030},
                    },
                },
            )
            await codex._notice(
                "thread/tokenUsage/updated",
                {
                    "threadId": "thread-1",
                    "turnId": "tb2",
                    "tokenUsage": {"total": {"inputTokens": 5300, "cachedInputTokens": 4190, "outputTokens": 1050}},
                },
            )
            await codex._notice("item/agentMessage/delta", {"threadId": "thread-1", "itemId": "mb2", "delta": "ok"})
            await codex._notice("turn/completed", {"threadId": "thread-1", "turn": {"id": "tb2", "status": "completed"}})

        asyncio.get_running_loop().call_soon(lambda: asyncio.create_task(emit()))
        return {"turn": {"id": "tb2"}}

    driver._peer = _FakePeer(_start_case_b2)  # type: ignore[assignment]
    end_b2 = await driver.prompt("mixed b2", [])
    assert (end_b2.tokens_in, end_b2.tokens_cached, end_b2.tokens_out) == (300, 190, 50)

    rows = await _raw_outcomes(db)
    by_run = {r["run_id"]: (r["tokens_in"], r["tokens_cached"], r["tokens_out"]) for r in rows}
    assert by_run["r-edge-c"] == (None, None, None)
    assert by_run["r-edge-a"] == (300, 190, 50)
    assert by_run["r-edge-b1"] == (300, 190, 50)
    assert by_run["r-edge-b2"] == (300, 190, 50)


async def test_record_ending_survives_cancel_without_stopping_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, runner = await _make_runner(tmp_path)
    folder = tmp_path / "proj"
    folder.mkdir()
    session = await runner.db.create_session(
        title="Cancel safe",
        workspace_path=str(folder),
        agent_id="claude",
        model_id="default",
    )
    entered = asyncio.Event()
    release = asyncio.Event()
    real_record = runner.outcomes.record_usage

    async def delayed_record(**kwargs: Any) -> None:
        entered.set()
        await release.wait()
        await real_record(**kwargs)

    monkeypatch.setattr(runner.outcomes, "record_usage", delayed_record)

    class _FakeClaudeProcess:
        is_running = True
        interrupted = False
        stopped = False

        def __init__(self) -> None:
            self._messages = [
                {
                    "type": "result",
                    "is_error": False,
                    "session_id": "c-cancel",
                    "result": "Done.",
                    "usage": {"input_tokens": 500, "cache_read_input_tokens": 100, "output_tokens": 50},
                    "modelUsage": {"claude-sonnet-4-5-20250929": {"inputTokens": 500, "outputTokens": 50}},
                }
            ]

        async def send(self, _payload: dict[str, Any]) -> None:
            return None

        async def read(self) -> dict[str, Any] | None:
            return self._messages.pop(0) if self._messages else None

        def interrupt(self) -> None:
            self.interrupted = True

        async def stop(self, patience: float = 2.0) -> None:
            self.stopped = True

        def last_error(self) -> str:
            return ""

    proc = _FakeClaudeProcess()
    driver = ClaudeCode("claude", {}, AgentTurn(runner, session, "r-cancel-claude"), None)
    driver._config = "dummy.json"
    driver._started_with = driver._arguments(session, [])
    driver._process = proc  # type: ignore[assignment]

    prompt_task = asyncio.create_task(driver.prompt("hi", []))
    await asyncio.wait_for(entered.wait(), timeout=2.0)
    prompt_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await prompt_task
    assert not proc.interrupted
    assert not proc.stopped

    # Simulate stop() finalizing the run before the shielded usage write completes.
    await runner.outcomes.finish_run(
        session_id=session.id,
        run_id="r-cancel-claude",
        project_path=str(folder),
        agent_id="claude",
        model_id="default",
        outcome="stopped",
        started_at="2026-12-25T10:00:00Z",
        ended_at="2026-12-25T10:01:00Z",
    )
    release.set()
    await runner.closed()

    rows = await _raw_outcomes(db)
    assert len(rows) == 1
    assert rows[0]["outcome"] == "stopped"
    assert rows[0]["model_id"] == "claude-sonnet-4-5-20250929"
    assert (rows[0]["tokens_in"], rows[0]["tokens_cached"], rows[0]["tokens_out"]) == (600, 100, 50)

    # Also verify Codex does not call _interrupt() when cancelled during record_ending.
    entered.clear()
    release.clear()
    codex = Codex("codex", {}, AgentTurn(runner, session, "r-cancel-codex"), "thread-c")
    codex._is_open, codex._started_limits = True, codex._limits(codex._turn.session)
    interrupted_codex = False

    async def fake_interrupt() -> None:
        nonlocal interrupted_codex
        interrupted_codex = True

    monkeypatch.setattr(codex, "_interrupt", fake_interrupt)

    class _FakeCodexPeer:
        async def ask(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
            if method == "turn/start":
                async def emit() -> None:
                    await codex._notice("item/agentMessage/delta", {"threadId": "thread-c", "itemId": "m", "delta": "ok"})
                    await codex._notice(
                        "turn/completed",
                        {
                            "threadId": "thread-c",
                            "turn": {
                                "id": "tc1",
                                "status": "completed",
                                "usage": {"inputTokens": 200, "cachedInputTokens": 50, "outputTokens": 25},
                            },
                        },
                    )

                asyncio.get_running_loop().call_soon(lambda: asyncio.create_task(emit()))
                return {"turn": {"id": "tc1"}}
            return {}

        async def until(self, future: asyncio.Future[Ending]) -> Ending:
            return await future

        async def close(self) -> None:
            return None

    codex._peer = _FakeCodexPeer()  # type: ignore[assignment]
    codex_task = asyncio.create_task(codex.prompt("hi", []))
    await asyncio.wait_for(entered.wait(), timeout=2.0)
    codex_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await codex_task
    assert not interrupted_codex
    release.set()
    await runner.closed()

    rows = await _raw_outcomes(db)
    codex_row = next(r for r in rows if r["run_id"] == "r-cancel-codex")
    assert (codex_row["tokens_in"], codex_row["tokens_cached"], codex_row["tokens_out"]) == (200, 50, 25)


async def test_record_outcome_does_not_hold_session_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, runner = await _make_runner(tmp_path)
    folder = tmp_path / "proj"
    folder.mkdir()
    session = await db.create_session(
        title="Lock check",
        workspace_path=str(folder),
        agent_id="local",
        model_id="qwen3-14b",
    )
    entered = asyncio.Event()
    release = asyncio.Event()
    real_finish = runner.outcomes.finish_run

    async def delayed_finish(**kwargs: Any) -> None:
        entered.set()
        await release.wait()
        await real_finish(**kwargs)

    monkeypatch.setattr(runner.outcomes, "finish_run", delayed_finish)
    rt = runner._rt(session.id)
    rt.active_run_id = "r-lock"
    await db.begin_run(session.id, utc_now())

    task = asyncio.create_task(runner.finish_run(session.id, "r-lock", "completed", None))
    await asyncio.wait_for(entered.wait(), timeout=2.0)
    await asyncio.wait_for(rt.lock.acquire(), timeout=0.5)
    rt.lock.release()
    release.set()
    assert await task is True


async def test_stale_detail_cleared_and_empty_local_run_omitted(tmp_path: Path) -> None:
    proj = _make_repo(tmp_path / "proj")
    db, runner = await _make_runner(tmp_path)
    await db.create_session(
        session_id="s-detail",
        title="Detail clear",
        workspace_path=str(proj),
        agent_id="claude",
        model_id="sonnet",
    )
    await runner.outcomes.record_usage(
        session_id="s-detail",
        run_id="r-steer-detail",
        project_path=str(proj),
        agent_id="claude",
        model_id="sonnet",
        outcome="error",
        detail="Rate limit hit",
        tokens_in=100,
        tokens_cached=0,
        tokens_out=10,
    )
    await runner.outcomes.record_usage(
        session_id="s-detail",
        run_id="r-steer-detail",
        project_path=str(proj),
        agent_id="claude",
        model_id="sonnet",
        outcome="completed",
        detail=None,
        tokens_in=50,
        tokens_cached=0,
        tokens_out=5,
    )
    await runner.outcomes.record_usage(
        session_id="s-detail",
        run_id="r-finish-detail",
        project_path=str(proj),
        agent_id="claude",
        model_id="sonnet",
        outcome="error",
        detail="Old error",
        tokens_in=10,
        tokens_cached=0,
        tokens_out=1,
    )
    await runner.outcomes.finish_run(
        session_id="s-detail",
        run_id="r-finish-detail",
        project_path=str(proj),
        agent_id="claude",
        model_id="sonnet",
        outcome="completed",
        detail=None,
    )
    await runner.outcomes.finish_run(
        session_id="s-local-empty",
        run_id="r-local-empty",
        project_path=str(proj),
        agent_id="local",
        model_id="qwen3-14b",
        outcome="error",
        detail="Failed before output",
    )

    rows = await _raw_outcomes(db)
    by_run = {r["run_id"]: r for r in rows}
    assert by_run["r-steer-detail"]["detail"] is None
    assert by_run["r-finish-detail"]["detail"] is None
    local_cost = await runner.outcomes.cost_for("local", project_path=str(proj), days=7)
    assert local_cost.tokens_in == 0
    assert local_cost.by_day == []


async def test_mixed_agent_cost_and_model_reset(tmp_path: Path) -> None:
    proj = _make_repo(tmp_path / "proj")
    db, runner = await _make_runner(tmp_path)
    await db.create_session(
        session_id="s-mixed",
        title="Mixed",
        workspace_path=str(proj),
        agent_id="codex",
        model_id="default",
    )
    await runner.outcomes.finish_run(
        session_id="s-mixed",
        run_id="r-mix-1",
        project_path=str(proj),
        agent_id="local",
        model_id="qwen3-14b",
        outcome="completed",
        started_at="2026-12-25T10:00:00Z",
        ended_at="2026-12-25T10:01:00Z",
        tokens_in=200,
        tokens_cached=0,
        tokens_out=20,
    )
    await runner.outcomes.finish_run(
        session_id="s-mixed",
        run_id="r-mix-2",
        project_path=str(proj),
        agent_id="claude",
        model_id="unknown-model",
        outcome="completed",
        started_at="2026-12-25T10:02:00Z",
        ended_at="2026-12-25T10:03:00Z",
        tokens_in=300,
        tokens_cached=0,
        tokens_out=30,
    )
    assert (await runner.outcomes.session_cost("s-mixed"))["estimated_usd"] is None
    listed = await runner.outcomes.list_runs(project_path=str(proj))
    assert listed.runs[0].estimated_usd is None
    assert listed.runs[0].agent_id == "claude"
    assert listed.runs[0].model_id == "unknown-model"

    await runner.outcomes.finish_run(
        session_id="s-mixed",
        run_id="r-mix-3",
        project_path=str(proj),
        agent_id="codex",
        model_id="default",
        outcome="completed",
        started_at="2026-12-25T10:04:00Z",
        ended_at="2026-12-25T10:05:00Z",
    )
    listed2 = await runner.outcomes.list_runs(project_path=str(proj))
    assert listed2.runs[0].agent_id == "codex"
    assert listed2.runs[0].model_id == "default"
    assert listed2.runs[0].estimated_usd is None


async def test_limit_usage_excludes_resets_and_overlapping_runs(tmp_path: Path) -> None:
    db, runner = await _make_runner(tmp_path)
    now = time.time()

    def report(used: float, reset: int = 3600) -> None:
        runner.agents.pacer.saw("claude", [
            {"name": "5 hours", "used": used, "resets_at": now + reset},
            {"name": "Week", "used": used / 2, "resets_at": now + 86400},
        ], now)

    try:
        a, b = [
            await db.create_session(title=name, workspace_path=str(tmp_path), agent_id="claude", model_id="default")
            for name in ("A", "B")
        ]
        report(0.1)
        await runner._start_guard(a, "first")
        report(0.2)
        usage = runner._take_run_usage(a.id)
        assert (usage.five_hours, usage.week) == (0.1, 0.05)
        await runner._stop_guard(a.id, "first")

        await runner._start_guard(a, "reset")
        report(0.3, 7200)
        usage = runner._take_run_usage(a.id)
        assert (usage.five_hours, usage.week) == (None, 0.05)
        await runner._stop_guard(a.id, "reset")

        await runner._start_guard(a, "a")
        await runner._start_guard(b, "b")
        report(0.4, 7200)
        assert runner._take_run_usage(b.id).week is None
        await runner._stop_guard(b.id, "b")
        report(0.5, 7200)
        assert runner._take_run_usage(a.id).five_hours is None
        await runner._stop_guard(a.id, "a")
    finally:
        await runner.shutdown()


async def test_usage_separates_fast_turns(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "proj")
    db, runner = await _make_runner(tmp_path)
    await db.create_session(session_id="s", title="Work", workspace_path=str(repo), agent_id="codex", model_id="model")
    for i in range(2):
        await runner.outcomes.record_usage(
            session_id="s", run_id=f"r{i}", project_path=str(repo), agent_id="codex", model_id="model",
            tokens_in=10 + i, tokens_out=5, fast=bool(i),
        )
    cost = await runner.outcomes.cost_for("codex", project_path=str(repo), days=7)
    assert {m.model_id: m.tokens_in for d in cost.by_day for m in d.by_model} == {"model": 10, "model (Fast)": 11}


async def test_daily_model_cost(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "proj")
    db, runner = await _make_runner(tmp_path)
    await db.create_session(session_id="s", title="Work", workspace_path=str(repo), agent_id="claude", model_id="sonnet")
    for i, name in enumerate(["claude-sonnet-4-5-20250929", "other", "other"]):
        await runner.outcomes.record_usage(
            session_id="s", run_id=f"r{i}", project_path=str(repo), agent_id="claude", model_id=name,
            tokens_in=10, tokens_cached=2, tokens_out=5,
        )
    cost = await runner.outcomes.cost_for("claude", project_path=str(repo), days=7)
    assert sum(model.tokens_in for day in cost.by_day for model in day.by_model) == cost.tokens_in == 30
    assert sum(day.tokens_cached for day in cost.by_day) == 6
    assert sum(day.tokens_out for day in cost.by_day) == 15
    models = {model.model_id: model for day in cost.by_day for model in day.by_model}
    assert models["other"].tokens_cached == 4 and models["other"].tokens_out == 10
    assert cost.estimated_usd is None
    assert all(day.estimated_usd is None for day in cost.by_day if any(
        model.model_id == "other" for model in day.by_model
    ))
    assert models["other"].estimated_usd is None
    known = models["claude-sonnet-4-5-20250929"]
    assert known.is_estimate and known.estimated_usd is not None


async def test_usage_crosses_utc_midnight(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "proj")
    db, runner = await _make_runner(tmp_path)
    await db.create_session(session_id="s", title="Work", workspace_path=str(repo), agent_id="local", model_id="one")
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    for n in (1, 2):
        stamp = (midnight + timedelta(minutes=2 * n - 3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        await runner.outcomes.finish_run(
            session_id="s", run_id=f"r{n}", project_path=str(repo), agent_id="local", model_id="one",
            started_at=stamp, ended_at=stamp, outcome="completed", tokens_in=n, tokens_out=n * 2,
        )
    cost = await runner.outcomes.cost_for("local", project_path=str(repo), days=7)
    assert [(d.tokens_in, d.by_model[0].tokens_out) for d in cost.by_day] == [(1, 2), (2, 4)]
    assert all(d.by_model[0].estimated_usd == 0.0 for d in cost.by_day)


async def test_finishing_reports_the_run_total_once(tmp_path: Path) -> None:
    db, runner = await _make_runner(tmp_path)
    ledger = runner.outcomes
    for _ in range(2):
        await ledger.record_usage(
            session_id="s", run_id="r", project_path=str(tmp_path), agent_id="claude",
            model_id="sonnet", tokens_in=970, tokens_cached=850, tokens_out=60,
        )
    for _ in range(2):
        await ledger.finish_run(
            session_id="s", run_id="r", project_path=str(tmp_path), agent_id="claude",
            model_id="default", outcome="completed", tokens_in=1940, tokens_cached=1700, tokens_out=120,
        )
        row, = await _raw_outcomes(db)
        assert (row["tokens_in"], row["tokens_cached"], row["tokens_out"]) == (1940, 1700, 120)
        assert row["model_id"] == "sonnet"
        assert row["estimated_usd"] == estimate_cost_usd("claude", "sonnet", 1940, 1700, 120)
