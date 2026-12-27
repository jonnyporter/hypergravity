"""Tests for WorkKeeper helper selection, auto hand-over, /do extensions, and worker outcome routes."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.routing import APIRoute

from hypergravity_server import words
from hypergravity_server.agents import LOCAL_AGENT, AgentCatalog
from hypergravity_server.agents.checks import AgentUsage
from hypergravity_server.config import ServerConfig, default_worker_settings
from hypergravity_server.db import Database, utc_now
from hypergravity_server.guards import GuardSettings, SessionGuard
from hypergravity_server.main import create_app
from hypergravity_server.models import Asked, ChatMessage, ModelInfo, PlanStep
from hypergravity_server.races import RaceComparison, RaceEntry
from hypergravity_server.rights import route_scopes
from hypergravity_server.work import FailedTry
from hypergravity_server.work_details import Guard, Limit
from hypergravity_server.work_keeper import MAX_AUTO_SWITCHES, _LOCAL_MODELS_MAX_FAILURES
from tests.test_server import MockLMStudioClient

LOCAL = ("127.0.0.1", 50000)
REMOTE = ("192.168.1.40", 50000)
HOUR = 3600
DAY = 86400


class _ListLM(MockLMStudioClient):
    def __init__(self, models: list[ModelInfo] | None = None) -> None:
        super().__init__()
        self.models = list(models or [])
        self.list_calls = 0

    async def list_models(self) -> list[ModelInfo]:
        self.list_calls += 1
        return list(self.models)


def _model(
    model_id: str,
    name: str,
    *,
    state: str = "ready",
    fit: str = "yes",
    uses_tools: bool = True,
    loaded: bool = False,
    size_bytes: int = 4_000_000_000,
) -> ModelInfo:
    return ModelInfo(
        id=model_id,
        display_name=name,
        state=state,  # type: ignore[arg-type]
        fit=fit,  # type: ignore[arg-type]
        uses_tools=uses_tools,
        loaded=loaded,
        size_bytes=size_bytes,
    )


def _make_app(tmp_path: Path, lm: _ListLM | None = None, *, workers: dict[str, Any] | None = None):
    cfg = ServerConfig(
        token="test-token-1234",
        default_workspace=str(tmp_path),
        workers=workers if workers is not None else default_worker_settings(),
    )
    db = Database(tmp_path / "test.db")
    app = create_app(
        config=cfg,
        db=db,
        lmstudio=lm or _ListLM(),
        enable_mdns=False,
        enable_wormhole=False,
    )
    return app, cfg


def _mark_ready(catalog: AgentCatalog, *agent_ids: str) -> None:
    now_mono = time.monotonic()
    for agent_id in agent_ids:
        known = catalog._known[agent_id]
        known.info = known.info.model_copy(update={"state": "ready", "usage": []})
        known.checked_at = now_mono


def _mark_signed_out(catalog: AgentCatalog, *agent_ids: str) -> None:
    for agent_id in agent_ids:
        known = catalog._known[agent_id]
        known.info = known.info.model_copy(update={"state": "signed_out", "usage": []})


def _future_iso(seconds: float) -> str:
    return datetime.fromtimestamp(time.time() + seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _past_iso(seconds: float) -> str:
    return datetime.fromtimestamp(time.time() - seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


async def _wait_for(cond: Any, timeout: float = 2.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("Timed out waiting for condition")


async def test_helpers_local_filter_ranking_limits_and_advice(tmp_path: Path) -> None:
    lm = _ListLM(
        [
            _model("tight", "Tight Model", fit="tight", size_bytes=20_000_000_000),
            _model("no-fit", "Too Big", fit="no", size_bytes=30_000_000_000),
            _model("no-tools", "No Tools", uses_tools=False, size_bytes=25_000_000_000),
            _model("downloading", "Downloading", state="downloading", size_bytes=25_000_000_000),
            _model("too-large", "Too Large", state="too_large", size_bytes=25_000_000_000),
            _model("ready-big", "Ready Big", state="ready", size_bytes=14_000_000_000),
            _model("loaded-small", "Loaded Small", state="loaded", loaded=True, size_bytes=7_000_000_000),
            _model("loaded-big", "Loaded Big", state="loaded", loaded=True, size_bytes=12_000_000_000),
        ]
    )
    app, cfg = _make_app(tmp_path, lm)
    async with app.router.lifespan_context(app):
        catalog: AgentCatalog = app.state.agent.agents
        keeper = app.state.work
        catalog.pacer.forget()
        _mark_ready(catalog, "claude", "codex", "antigravity")
        now = time.time()

        # Loaded models beat unloaded ready models, then larger size wins.
        await keeper.refresh_local_models(force=True)
        best = keeper.best_local_model()
        assert best is not None and best.id == "loaded-big"

        session = await app.state.db.create_session(
            title="Work", workspace_path=str(tmp_path), agent_id="claude", model_id="default"
        )
        await keeper.created(session)

        # Codex is behind on pace, antigravity has room, so advice puts antigravity and local ahead of codex.
        catalog.pacer.saw("codex", [{"name": "Week", "used": 0.65, "resets_at": now + 5 * DAY}], now)
        catalog._known["codex"].info.usage = [AgentUsage(name="Week", used=0.65, resets_at=now + 5 * DAY)]
        catalog.pacer.saw("antigravity", [{"name": "Week", "used": 0.1, "resets_at": now + 5 * DAY}], now)
        catalog._known["antigravity"].info.usage = [AgentUsage(name="Week", used=0.1, resets_at=now + 5 * DAY)]

        catalog._known["codex"].info.usage.append(AgentUsage(name="5 hours", used=0.90, resets_at=now + HOUR))
        helpers = keeper._helpers(session)
        assert [h[0] for h in helpers] == ["antigravity", LOCAL_AGENT, "codex"]
        assert helpers[2][2] == pytest.approx(0.35)
        catalog._known["codex"].info.usage.pop()
        assert helpers[1][1] == "Loaded Big"

        codex = catalog._known["codex"]
        original = codex.info
        codex.info = original.model_copy(update={"kind": "api"})
        assert "codex" not in [h[0] for h in keeper._helpers(session)]
        codex.info = original

        # Placing local first in fallback_order puts local ahead of plenty plans too.
        cfg.workers = {**cfg.workers, "fallback_order": [LOCAL_AGENT, "codex", "antigravity"]}
        assert [h[0] for h in keeper._helpers(session)] == [LOCAL_AGENT, "antigravity", "codex"]

        # Expired usage windows do not block, active near-zero left (<= 0.02) does, and said_no blocks until reset.
        cfg.workers = {**cfg.workers, "fallback_order": ["codex", "antigravity", LOCAL_AGENT]}
        catalog.pacer.forget()
        catalog._known["codex"].info.usage = [AgentUsage(name="5 hours", used=1.0, resets_at=now - 30)]
        catalog._known["antigravity"].info.usage = [AgentUsage(name="5 hours", used=0.985, resets_at=now + HOUR)]
        assert [h[0] for h in keeper._helpers(session)] == ["codex", LOCAL_AGENT]

        catalog.pacer.said_no("codex", now + HOUR, now)
        assert [h[0] for h in keeper._helpers(session)] == [LOCAL_AGENT]

        # Moving past resets_at makes the blocked agent eligible again.
        keeper.live(session.id).agent_blocked_until["codex"] = now - 10
        catalog.pacer.forget("codex")
        assert [h[0] for h in keeper._helpers(session)] == ["codex", LOCAL_AGENT]

        # Exhausted Pacer window omitted from a partial info.usage still excludes the agent.
        catalog.pacer.saw("codex", [{"name": "Week", "used": 0.99, "resets_at": now + 5 * DAY}], now)
        catalog._known["codex"].info.usage = [AgentUsage(name="5 hours", used=0.20, resets_at=now + HOUR)]
        assert [h[0] for h in keeper._helpers(session)] == [LOCAL_AGENT]

        # Omitting local from fallback_order keeps it behind saving plans rather than ahead of them.
        cfg.workers = {**cfg.workers, "fallback_order": ["codex", "antigravity"]}
        catalog.pacer.forget()
        catalog.pacer.saw("codex", [{"name": "Week", "used": 0.65, "resets_at": now + 5 * DAY}], now)
        catalog._known["codex"].info.usage = [AgentUsage(name="Week", used=0.65, resets_at=now + 5 * DAY)]
        catalog.pacer.saw("antigravity", [{"name": "Week", "used": 0.65, "resets_at": now + 5 * DAY}], now)
        catalog._known["antigravity"].info.usage = [AgentUsage(name="Week", used=0.65, resets_at=now + 5 * DAY)]
        assert [h[0] for h in keeper._helpers(session)] == ["codex", "antigravity", LOCAL_AGENT]

        # Reading work_for() with a stale local model cache must not trigger a background refresh.
        calls_before_read = lm.list_calls
        keeper._local_models_at = time.monotonic() - 60
        keeper.record_of(session.id).limit = Limit(agent="claude", name="Claude Code", until=_future_iso(HOUR))  # type: ignore[union-attr]
        keeper.work_for(app.state.agent.with_status(session))
        await asyncio.sleep(0.05)
        assert lm.list_calls == calls_before_read


async def test_attempted_agents_reset_on_plain_message_and_limit_reset(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path)
    async with app.router.lifespan_context(app):
        catalog: AgentCatalog = app.state.agent.agents
        keeper = app.state.work
        catalog.pacer.forget()
        _mark_ready(catalog, "claude", "codex", "antigravity")

        session = await app.state.db.create_session(
            title="Work", workspace_path=str(tmp_path), agent_id="claude", model_id="default"
        )
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        record.limit = Limit(agent="claude", name="Claude Code", until=_future_iso(HOUR))
        live = keeper.live(session.id)
        live.attempted_agents.extend(["claude", "codex"])
        live.auto_switches = 2
        live.agent_blocked_until["claude"] = time.time() + HOUR

        assert [h[0] for h in keeper._helpers(session)] == ["antigravity"]

        # A plain user message clears attempted_agents and auto_switches while keeping unexpired reset blocks.
        await keeper.before_message(session, begins_run=True, asked=None)
        assert live.attempted_agents == []
        assert live.auto_switches == 0
        assert "claude" in live.agent_blocked_until
        assert [h[0] for h in keeper._helpers(session)] == ["codex", "antigravity"]

        # goes_on_by_itself clears attempted_agents, auto_switches, and the limit agent's block.
        record.limit = Limit(agent="claude", name="Claude Code", until=_past_iso(30), goes_on=True)
        live.attempted_agents.extend(["claude", "codex"])
        live.auto_switches = 2
        await keeper.goes_on_by_itself(session.id)
        assert live.attempted_agents == []
        assert live.auto_switches == 0
        assert "claude" not in live.agent_blocked_until

        # go_on after an expired limit clears attempted_agents, auto_switches, and that limit agent's block.
        record.limit = Limit(agent="claude", name="Claude Code", until=_past_iso(30))
        live.attempted_agents.extend(["claude", "codex"])
        live.auto_switches = 2
        live.agent_blocked_until["claude"] = time.time() - 5
        await keeper.before_message(session, begins_run=True, asked=Asked(do="go_on"))
        assert live.attempted_agents == []
        assert live.auto_switches == 0
        assert "claude" not in live.agent_blocked_until


async def test_auto_handover_respects_setting_and_two_switch_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lm = _ListLM([_model("qwen3-14b", "Qwen3 14B", state="loaded", loaded=True)])
    app, cfg = _make_app(tmp_path, lm)
    sent: list[tuple[str, str, Asked | None]] = []

    async def fake_default_model(_agent_id: str) -> str:
        return "default"

    async def fake_send(session_id: str, content: str, *, asked: Asked | None = None, **_: Any) -> None:
        session = await app.state.db.get_session(session_id)
        assert session is not None
        await app.state.work.before_message(session, begins_run=True, asked=asked)
        sent.append((session_id, content, asked))

    async def emit_limit(session_id: str) -> None:
        await app.state.db.begin_run(session_id, utc_now())
        await app.state.db.end_run(session_id, "error", "Usage limit reached.")
        keeper.hear(
            session_id,
            {"type": "status", "state": "idle", "last_run": {"outcome": "error", "detail": "Usage limit reached."}},
        )

    async with app.router.lifespan_context(app):
        catalog: AgentCatalog = app.state.agent.agents
        keeper = app.state.work
        catalog.pacer.forget()
        _mark_ready(catalog, "claude", "codex", "antigravity")
        app.state.steps._default_model_of = fake_default_model
        app.state.agent.handle_user_message = fake_send

        session = await app.state.db.create_session(
            title="Auto", workspace_path=str(tmp_path), agent_id="claude", model_id="default"
        )
        await keeper.created(session)

        # Default hand_over_auto is False, so a limit leaves the session paused for the person.
        await emit_limit(session.id)
        await _wait_for(lambda: (rec := keeper.record_of(session.id)) is not None and rec.limit is not None)
        await asyncio.sleep(0.05)
        assert sent == []
        current = await app.state.db.get_session(session.id)
        assert current is not None and current.agent_id == "claude"

        # Turning on hand_over_auto switches at most MAX_AUTO_SWITCHES times per turn.
        cfg.workers = {**cfg.workers, "hand_over_auto": True}
        with monkeypatch.context() as patch:
            patch.setattr(keeper, "move_lock_reason", lambda _: "moving")
            await app.state.steps._auto_handover(session.id)
            assert sent == []
        keeper.clear_attempted_agents(session.id)
        await emit_limit(session.id)
        await _wait_for(lambda: len(sent) == 1)
        after_first = await app.state.db.get_session(session.id)
        assert after_first is not None and after_first.agent_id == "codex"
        assert sent[0][2] == Asked(do="hand_over", auto=True, clean=False)
        work_first = keeper.work_for(app.state.agent.with_status(after_first))
        assert work_first.handover is not None and work_first.handover.auto is True

        await emit_limit(session.id)
        await _wait_for(lambda: len(sent) == MAX_AUTO_SWITCHES)
        after_second = await app.state.db.get_session(session.id)
        assert after_second is not None and after_second.agent_id == "antigravity"
        assert sent[1][2] == Asked(do="hand_over", auto=True, clean=False)

        # Third limit hit stops in needs_you without switching to local.
        await emit_limit(session.id)
        await _wait_for(lambda: (rec := keeper.record_of(session.id)) is not None and rec.limit is not None and rec.limit.agent == "antigravity")
        await asyncio.sleep(0.05)
        assert len(sent) == MAX_AUTO_SWITCHES
        after_third = await app.state.db.get_session(session.id)
        assert after_third is not None and after_third.agent_id == "antigravity"
        work_third = keeper.work_for(app.state.agent.with_status(after_third))
        assert work_third.state == "needs_you" and work_third.why == "limit"

        keeper.clear_attempted_agents(session.id)
        keeper.mark_rule_session(session.id)
        await app.state.steps._auto_handover(session.id)
        assert len(sent) == MAX_AUTO_SWITCHES


async def test_do_switch_clean_validation_rollback_and_kept_attempts(tmp_path: Path) -> None:
    lm = _ListLM([_model("qwen3-14b", "Qwen3 14B", state="loaded", loaded=True)])
    app, cfg = _make_app(tmp_path, lm)
    headers = {"Authorization": f"Bearer {cfg.token}"}
    sent: list[tuple[str, str, Asked | None]] = []
    send_mode = "ok"

    async def fake_default_model(_agent_id: str) -> str:
        return "gpt-5-codex"

    async def fake_send(session_id: str, content: str, *, asked: Asked | None = None, **_: Any) -> None:
        sent.append((session_id, content, asked))
        session = await app.state.db.get_session(session_id)
        assert session is not None
        await app.state.work.before_message(session, begins_run=True, asked=asked)
        if send_mode == "raise":
            raise RuntimeError("boom")
        if send_mode == "silent_error":
            app.state.work.hear(session_id, {"type": "error", "message": "failed"})

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=LOCAL), base_url="http://mac"
        ) as client,
    ):
        catalog: AgentCatalog = app.state.agent.agents
        keeper = app.state.work
        catalog.pacer.forget()
        _mark_ready(catalog, "claude", "codex")
        _mark_signed_out(catalog, "antigravity")
        app.state.steps._default_model_of = fake_default_model
        app.state.agent.handle_user_message = fake_send

        session = await app.state.db.create_session(
            title="Switch", workspace_path=str(tmp_path), agent_id="claude", model_id="claude-sonnet"
        )
        await app.state.db.update_session(
            session.id,
            plan_steps=[
                PlanStep(title="One", status="done"),
                PlanStep(title="Two", status="in_progress"),
                PlanStep(title="Three", status="pending"),
            ],
        )
        await app.state.db.begin_run(session.id, utc_now())
        await app.state.db.end_run(session.id, "error", "Usage limit reached.")
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        record.limit = Limit(agent="claude", name="Claude Code", until=_future_iso(HOUR))
        record.failed_tries = [
            FailedTry(id="old", at=_past_iso(120), agent_id="claude", summary="old try"),
            FailedTry(id="new1", at=_past_iso(30), agent_id="claude", summary="try 1"),
            FailedTry(id="new2", at=_past_iso(10), agent_id="claude", summary="try 2"),
        ]
        await app.state.db.add_message(
            ChatMessage(
                id="m-clean",
                session_id=session.id,
                role="user",
                content="clean",
                asked=Asked(do="hand_over", clean=True),
                created_at=_past_iso(60),
            )
        )
        await keeper.refresh_local_models(force=True)

        # Limit rows offer clean_switch in also (at most 2 items total).
        fresh = await app.state.db.get_session(session.id)
        assert fresh is not None
        limit_work = keeper.work_for(app.state.agent.with_status(fresh))
        assert limit_work.next is not None and limit_work.next.do == "switch"
        assert len(limit_work.also) <= 2
        assert any(step.do == "clean_switch" for step in limit_work.also)

        # Invalid, signed-out, same, and attempted targets return 409 without echoing untrusted IDs.
        keeper.live(session.id).attempted_agents.append("already-tried")
        for bad in ("unknown-secret-id", "antigravity", "claude", "already-tried"):
            resp = await client.post(
                f"/api/sessions/{session.id}/do",
                json={"do": "switch", "why": "limit", "agent": bad},
                headers=headers,
            )
            assert resp.status_code == 409
            assert "unknown-secret-id" not in resp.json()["detail"]
            assert resp.json()["work"]["why"] == "limit"
            after = await app.state.db.get_session(session.id)
            assert after is not None and (after.agent_id, after.model_id) == ("claude", "claude-sonnet")

        # Raising or emitting a silent error rolls back agent, model, limit, handover, attempted_agents, and auto_switches.
        for mode in ("raise", "silent_error"):
            send_mode = mode
            keeper.live(session.id).attempted_agents = ["prior"]
            keeper.live(session.id).auto_switches = 1
            resp = await client.post(
                f"/api/sessions/{session.id}/do",
                json={"do": "switch", "why": "limit", "agent": "codex"},
                headers=headers,
            )
            assert resp.status_code == 409
            after = await app.state.db.get_session(session.id)
            assert after is not None and (after.agent_id, after.model_id) == ("claude", "claude-sonnet")
            assert record.limit is not None and record.limit.agent == "claude"
            live = keeper.live(session.id)
            assert live.handover is None
            assert live.attempted_agents == ["prior"]
            assert live.auto_switches == 1

        # Non-clean switch counts only failed_tries after the latest clean hand-over.
        send_mode = "ok"
        sent.clear()
        resp = await client.post(
            f"/api/sessions/{session.id}/do",
            json={"do": "switch", "why": "limit", "agent": "codex"},
            headers=headers,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["handover"]["to_agent"] == "codex"
        assert body["handover"]["clean"] is False
        assert body["handover"]["kept_attempts"] == 2
        assert body["handover"]["step"] == "step 2 of 3"
        assert sent[-1][2] == Asked(do="hand_over", auto=False, clean=False)
        assert sent[-1][1] == words.hand_over_message("Codex", "step 2 of 3", 2, clean=False)

        # Clean switch on an idle non-limit session works when why matches or is omitted, and uses the best local model.
        idle_resp = await client.post(
            f"/api/sessions/{session.id}/do",
            json={"do": "switch", "agent": LOCAL_AGENT, "clean": True},
            headers=headers,
        )
        assert idle_resp.status_code == 200
        after_local = await app.state.db.get_session(session.id)
        assert after_local is not None and (after_local.agent_id, after_local.model_id) == (LOCAL_AGENT, "qwen3-14b")
        assert idle_resp.json()["handover"]["clean"] is True
        assert idle_resp.json()["handover"]["kept_attempts"] == 0
        assert sent[-1][2] == Asked(do="hand_over", auto=False, clean=True)

        # Stale why or working state refuses clean switch with 409.
        stale = await client.post(
            f"/api/sessions/{session.id}/do",
            json={"do": "switch", "why": "limit", "agent": "codex", "clean": True},
            headers=headers,
        )
        assert stale.status_code == 409

        # clean_switch action on a limit row sends clean=True and kept_attempts=0 without clearing attempted_agents.
        record.limit = Limit(agent=LOCAL_AGENT, name="This Mac", until=_future_iso(HOUR))
        clean_resp = await client.post(
            f"/api/sessions/{session.id}/do",
            json={"do": "clean_switch", "why": "limit"},
            headers=headers,
        )
        assert clean_resp.status_code == 200
        assert clean_resp.json()["handover"]["clean"] is True
        assert clean_resp.json()["handover"]["kept_attempts"] == 0
        assert clean_resp.json()["handover"]["to_agent"] == "codex"


async def test_go_on_with_guard_resets_only_tripped_counter_and_rolls_back(tmp_path: Path) -> None:
    app, cfg = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {cfg.token}"}
    sent: list[Asked | None] = []
    fail_mode = "ok"

    async def fake_send(session_id: str, content: str, *, asked: Asked | None = None, **_: Any) -> None:
        sent.append(asked)
        if fail_mode == "silent_no_start":
            return
        if fail_mode == "silent_error":
            app.state.work.hear(session_id, {"type": "error", "message": "failed"})
            return
        session = await app.state.db.get_session(session_id)
        assert session is not None
        await app.state.work.before_message(session, begins_run=True, asked=asked)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=LOCAL), base_url="http://mac"
        ) as client,
    ):
        keeper = app.state.work
        app.state.agent.handle_user_message = fake_send
        session = await app.state.db.create_session(
            title="Guard", workspace_path=str(tmp_path), agent_id="claude", model_id="default"
        )
        await keeper.created(session)

        # Refused when work.why is not guard.
        wrong = await client.post(
            f"/api/sessions/{session.id}/do",
            json={"do": "go_on", "why": "guard"},
            headers=headers,
        )
        assert wrong.status_code == 409

        rt = app.state.agent._rt(session.id)
        guard_state = SessionGuard(GuardSettings(same_error_limit=2))
        stuck = [guard_state.record_step("run_command", str(n), "boom", failed=True) for n in range(8)]
        tripped = stuck[-1].guard if stuck[-1] else None
        assert tripped is not None
        guard_state.record_step("read_file", "a", "words", failed=False)
        rt.guard = guard_state
        await app.state.db.begin_run(session.id, utc_now())
        await app.state.db.end_run(session.id, "stopped")
        await keeper.record_guard(session.id, tripped)

        # Silent failure and silent non-start restore record.guard, record.seen, and rt.guard counters.
        saved_errors = dict(guard_state._error_counts)
        assert saved_errors
        for mode in ("silent_error", "silent_no_start"):
            fail_mode = mode
            failed = await client.post(
                f"/api/sessions/{session.id}/do",
                json={"do": "go_on", "why": "guard"},
                headers=headers,
            )
            assert failed.status_code == 409
            assert failed.json()["work"]["why"] == "guard"
            rec = keeper.record_of(session.id)
            assert rec is not None and rec.guard is not None and rec.guard.kind == "same_error"
            assert rec.seen is False
            assert guard_state._error_counts == saved_errors
        assert len(sent) == 2

        # Successful continue clears only the tripped guard counter.
        fail_mode = "ok"
        ok = await client.post(
            f"/api/sessions/{session.id}/do",
            json={"do": "go_on", "why": "guard"},
            headers=headers,
        )
        assert ok.status_code == 200
        assert sent[-1] == Asked(do="go_on")
        assert rec.guard is None
        assert guard_state._error_counts == {}
        assert len(guard_state._recent) == 1

        # After a real _stop_guard() clears rt.guard, go_on with why="guard" still clears record.guard cleanly.
        rt.guard_run_id = "r1"
        await app.state.agent._stop_guard(session.id, "r1")
        assert rt.guard is None
        await keeper.record_guard(session.id, tripped)
        after_stop = await client.post(
            f"/api/sessions/{session.id}/do",
            json={"do": "go_on", "why": "guard"},
            headers=headers,
        )
        assert after_stop.status_code == 200
        assert rec.guard is None


async def test_workers_and_worker_runs_wire_outcomes_and_pagination(tmp_path: Path) -> None:
    proj_a = tmp_path / "alpha"
    proj_b = tmp_path / "beta"
    other = tmp_path / "other"
    for folder in (proj_a, proj_b, other):
        folder.mkdir()

    app, cfg = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {cfg.token}"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=LOCAL), base_url="http://mac"
        ) as local,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=REMOTE), base_url="http://mac"
        ) as remote,
    ):
        outcomes = app.state.agent.outcomes
        s1 = await app.state.db.create_session(
            title="Alpha recent", workspace_path=str(proj_a), agent_id="claude", model_id="claude-sonnet-4-5-20250929"
        )
        s2 = await app.state.db.create_session(
            title="Alpha older", workspace_path=str(proj_a), agent_id="claude", model_id="claude-sonnet-4-5-20250929"
        )
        s3 = await app.state.db.create_session(
            title="Beta run", workspace_path=str(proj_b), agent_id="codex", model_id="gpt-5-codex"
        )
        s_other = await app.state.db.create_session(
            title="Deleted project run", workspace_path=str(other), agent_id="antigravity", model_id="default"
        )

        recent_start = _past_iso(600)
        recent_end = _past_iso(300)
        old_start = _past_iso(15 * DAY)
        old_end = _past_iso(15 * DAY - 120)

        await outcomes.finish_run(
            session_id=s1.id,
            run_id="r1",
            project_path=str(proj_a),
            agent_id="claude",
            model_id="claude-sonnet-4-5-20250929",
            outcome="completed",
            started_at=recent_start,
            ended_at=recent_end,
            tokens_in=1000,
            tokens_cached=500,
            tokens_out=100,
        )
        await outcomes.record_landed(s1.id)
        await outcomes.finish_run(
            session_id=s2.id,
            run_id="r2",
            project_path=str(proj_a),
            agent_id="claude",
            model_id="claude-sonnet-4-5-20250929",
            outcome="completed",
            started_at=old_start,
            ended_at=old_end,
            tokens_in=2000,
            tokens_cached=0,
            tokens_out=200,
        )
        await outcomes.finish_run(
            session_id=s3.id,
            run_id="r3",
            project_path=str(proj_b),
            agent_id="codex",
            model_id="gpt-5-codex",
            outcome="completed",
            started_at=recent_start,
            ended_at=recent_end,
            tokens_in=500,
            tokens_cached=100,
            tokens_out=50,
        )
        await outcomes.finish_run(
            session_id=s_other.id,
            run_id="r4",
            project_path=str(other),
            agent_id="antigravity",
            model_id="default",
            outcome="completed",
            started_at=recent_start,
            ended_at=recent_end,
            tokens_in=900,
            tokens_cached=0,
            tokens_out=90,
        )
        await app.state.db.delete_session(s2.id)
        await app.state.db.delete_session(s_other.id)

        # GET /api/workers returns all-time project record and days-scoped cost, None when empty.
        workers = (await local.get("/api/workers", params={"path": str(proj_a), "days": 7}, headers=headers)).json()
        claude = next(a for a in workers["agents"] if a["id"] == "claude")
        codex = next(a for a in workers["agents"] if a["id"] == "codex")
        assert claude["record"]["sessions"] == 2
        assert claude["record"]["landed"] == 1
        assert claude["cost"]["tokens_in"] == 1000
        assert codex["record"] is None and codex["cost"] is None

        # GET /api/workers/runs declares allow("look") and enforces remote project scoping for paired phones.
        runs_route = next(
            r for r in app.routes if isinstance(r, APIRoute) and r.path == "/api/workers/runs" and "GET" in r.methods
        )
        assert route_scopes(runs_route) == ["look"]
        assert (await local.get("/api/workers/runs")).status_code == 401
        assert (await remote.get("/api/workers/runs", params={"path": str(proj_a)}, headers=headers)).status_code == 403

        def _with_scope(raw_app: Any, extra: dict[str, Any]) -> Any:
            async def wrapper(scope: Any, receive: Any, send: Any) -> None:
                scope.update(extra)
                await raw_app(scope, receive, send)

            return wrapper

        orig_rights = app.state.devices.rights_of
        app.state.devices.rights_of = lambda did: "look" if did == "p1" else orig_rights(did)
        async with (
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=_with_scope(app, {"phone": "p1"}), client=REMOTE),
                base_url="http://mac",
            ) as phone,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=_with_scope(app, {"guest": "g1"}), client=LOCAL),
                base_url="http://mac",
            ) as guest,
        ):
            assert (await guest.get("/api/workers/runs", headers=headers)).status_code == 403
            assert (await phone.get("/api/workers/runs", params={"path": str(other)}, headers=headers)).status_code == 403
            assert (await phone.get("/api/workers/runs", params={"path": str(proj_a)}, headers=headers)).status_code == 200

            # Omitting path on a paired phone restricts both routes to projects with live sessions.
            scoped_runs_resp = await phone.get("/api/workers/runs", headers=headers)
            assert scoped_runs_resp.status_code == 200
            scoped_runs = scoped_runs_resp.json()
            assert {r["session_id"] for r in scoped_runs["runs"]} == {s1.id, s2.id, s3.id}
            assert scoped_runs["total"] == 3

            scoped_workers_resp = await phone.get("/api/workers", headers=headers)
            assert scoped_workers_resp.status_code == 200
            by_id = {a["id"]: a for a in scoped_workers_resp.json()["agents"]}
            assert by_id["claude"]["record"]["sessions"] == 2
            assert by_id["codex"]["record"]["sessions"] == 1
            assert by_id["antigravity"]["record"] is None
            assert by_id["antigravity"]["cost"] is None

        # Pagination marks deleted sessions and honors agent, path, and days filters.
        page1 = (
            await local.get(
                "/api/workers/runs",
                params={"agent": "claude", "path": str(proj_a), "limit": 1, "offset": 0},
                headers=headers,
            )
        ).json()
        assert page1["total"] == 2 and page1["has_more"] is True
        assert len(page1["runs"]) == 1
        assert page1["runs"][0]["session_id"] == s1.id
        assert page1["runs"][0]["deleted"] is False

        page2 = (
            await local.get(
                "/api/workers/runs",
                params={"agent": "claude", "path": str(proj_a), "limit": 1, "offset": 1},
                headers=headers,
            )
        ).json()
        assert page2["total"] == 2 and page2["has_more"] is False
        assert len(page2["runs"]) == 1
        assert page2["runs"][0]["session_id"] == s2.id
        assert page2["runs"][0]["deleted"] is True
        assert page2["runs"][0]["title"] == words.DELETED_SESSION

        recent_only = (
            await local.get(
                "/api/workers/runs",
                params={"agent": "claude", "path": str(proj_a), "days": 7},
                headers=headers,
            )
        ).json()
        assert recent_only["total"] == 1
        assert recent_only["runs"][0]["session_id"] == s1.id

        # With no live sessions left, a remote phone omitting path sees empty outcomes.
        await app.state.db.delete_session(s1.id)
        await app.state.db.delete_session(s3.id)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_with_scope(app, {"phone": "p1"}), client=REMOTE),
            base_url="http://mac",
        ) as phone:
            empty_runs = (await phone.get("/api/workers/runs", headers=headers)).json()
            assert empty_runs["runs"] == [] and empty_runs["total"] == 0 and empty_runs["has_more"] is False
            empty_workers = (await phone.get("/api/workers", headers=headers)).json()
            assert all(a["record"] is None and a["cost"] is None for a in empty_workers["agents"])


async def test_settle_skips_lm_wait_and_auto_handover_rechecks_after_refresh(tmp_path: Path) -> None:
    entered = asyncio.Event()
    release = asyncio.Event()
    gate_lm = False

    class _SlowLM(_ListLM):
        async def list_models(self) -> list[ModelInfo]:
            if gate_lm:
                self.list_calls += 1
                entered.set()
                await release.wait()
            return list(self.models)

    lm = _SlowLM([_model("qwen3-14b", "Qwen3 14B", state="loaded", loaded=True)])
    app, cfg = _make_app(tmp_path, lm)
    sent: list[Asked | None] = []

    async def fake_send(session_id: str, content: str, *, asked: Asked | None = None, **_: Any) -> None:
        session = await app.state.db.get_session(session_id)
        assert session is not None
        await app.state.work.before_message(session, begins_run=True, asked=asked)
        sent.append(asked)

    async with app.router.lifespan_context(app):
        # PlaceRegistry.start() warms its own list on startup; observe only post-startup calls.
        gate_lm = True
        catalog: AgentCatalog = app.state.agent.agents
        keeper = app.state.work
        catalog.pacer.forget()
        _mark_ready(catalog, "claude", "codex")
        app.state.agent.handle_user_message = fake_send

        session = await app.state.db.create_session(
            title="Race", workspace_path=str(tmp_path), agent_id="claude", model_id="default"
        )
        await keeper.created(session)

        # With auto hand-over off, _settle records the limit without blocking on LM Studio.
        await app.state.db.begin_run(session.id, utc_now())
        await app.state.db.end_run(session.id, "error", "Usage limit reached.")
        keeper.hear(
            session.id,
            {"type": "status", "state": "idle", "last_run": {"outcome": "error", "detail": "Usage limit reached."}},
        )
        await _wait_for(lambda: (rec := keeper.record_of(session.id)) is not None and rec.limit is not None)
        assert lm.list_calls == 0

        # When auto hand-over refreshes models, a plain message arriving mid-await cancels the switch cleanly.
        cfg.workers = {**cfg.workers, "hand_over_auto": True}
        keeper.clear_attempted_agents(session.id)
        await app.state.db.begin_run(session.id, utc_now())
        await app.state.db.end_run(session.id, "error", "Usage limit reached.")
        keeper.hear(
            session.id,
            {"type": "status", "state": "idle", "last_run": {"outcome": "error", "detail": "Usage limit reached."}},
        )
        await asyncio.wait_for(entered.wait(), timeout=2.0)
        await keeper.before_message(session, begins_run=True, asked=None)
        release.set()
        await asyncio.sleep(0.05)
        rec = keeper.record_of(session.id)
        assert rec is not None and rec.limit is None
        assert sent == []
        after = await app.state.db.get_session(session.id)
        assert after is not None and after.agent_id == "claude"


async def test_switch_rollback_restores_record_and_rejects_silent_non_start_and_phone(tmp_path: Path) -> None:
    lm = _ListLM([_model("qwen3-14b", "Qwen3 14B", state="loaded", loaded=True)])
    app, cfg = _make_app(tmp_path, lm)
    headers = {"Authorization": f"Bearer {cfg.token}"}
    send_mode = "silent_no_start"

    async def fake_default_model(_agent_id: str) -> str:
        return "gpt-5-codex"

    async def fake_send(session_id: str, content: str, *, asked: Asked | None = None, **_: Any) -> None:
        if send_mode == "silent_no_start":
            return
        session = await app.state.db.get_session(session_id)
        assert session is not None
        await app.state.work.before_message(session, begins_run=True, asked=asked)
        if send_mode == "raise":
            raise RuntimeError("boom")

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=LOCAL), base_url="http://mac"
        ) as client,
    ):
        catalog: AgentCatalog = app.state.agent.agents
        keeper = app.state.work
        catalog.pacer.forget()
        _mark_ready(catalog, "claude", "codex")
        app.state.steps._default_model_of = fake_default_model
        app.state.agent.handle_user_message = fake_send

        # Read-only imported phone sessions cannot switch agents.
        phone_session = await app.state.db.create_session(
            title="Phone", workspace_path=str(tmp_path), agent_id="phone", model_id="default"
        )
        await app.state.db.begin_run(phone_session.id, utc_now())
        await app.state.db.end_run(phone_session.id, "completed")
        await keeper.created(phone_session)
        for payload in (
            {"do": "switch", "agent": "codex", "clean": True},
            {"do": "clean_switch", "agent": "codex"},
        ):
            refused = await client.post(f"/api/sessions/{phone_session.id}/do", json=payload, headers=headers)
            assert refused.status_code == 409
            still_phone = await app.state.db.get_session(phone_session.id)
            assert still_phone is not None and still_phone.agent_id == "phone"

        # Failed or unstarted clean switch restores all WorkRecord fields cleared by before_message.
        session = await app.state.db.create_session(
            title="Switch", workspace_path=str(tmp_path), agent_id="claude", model_id="claude-sonnet"
        )
        await app.state.db.begin_run(session.id, utc_now())
        await app.state.db.end_run(session.id, "stopped")
        await keeper.created(session)
        guard = Guard(kind="same_error", count=2, at=utc_now(), saved=True)
        record = keeper.record_of(session.id)
        assert record is not None
        record.guard = guard
        record.not_landed = "merge failed"
        record.landing_pending = True
        record.run_files = 3
        record.seen = False

        for mode in ("silent_no_start", "raise"):
            send_mode = mode
            resp = await client.post(
                f"/api/sessions/{session.id}/do",
                json={"do": "switch", "agent": "codex", "clean": True},
                headers=headers,
            )
            assert resp.status_code == 409
            after = await app.state.db.get_session(session.id)
            assert after is not None and (after.agent_id, after.model_id) == ("claude", "claude-sonnet")
            assert record.guard == guard
            assert record.not_landed == "merge failed"
            assert record.landing_pending is True
            assert record.run_files == 3
            assert record.seen is False
            assert keeper.live(session.id).handover is None

        # Manual non-limit switches do not poison attempted_agents.
        send_mode = "ok"
        record.guard = None
        record.not_landed = None
        record.landing_pending = False
        for target in ("codex", "claude", LOCAL_AGENT, "claude"):
            switched = await client.post(
                f"/api/sessions/{session.id}/do",
                json={"do": "switch", "agent": target, "clean": True},
                headers=headers,
            )
            assert switched.status_code == 200
            assert keeper.live(session.id).attempted_agents == []


async def test_refresh_local_models_preserves_cache_and_serializes_overlaps(tmp_path: Path) -> None:
    first_entered = asyncio.Event()
    first_release = asyncio.Event()
    mode = "ok"
    old_model = _model("old-model", "Old Model", state="loaded", loaded=True)
    new_model = _model("new-model", "New Model", state="loaded", loaded=True)

    class _ControlledLM(_ListLM):
        async def list_models(self) -> list[ModelInfo]:
            self.list_calls += 1
            if mode == "timeout":
                raise TimeoutError("slow")
            if mode == "connect_error":
                raise ConnectionError("offline")
            if mode == "first":
                first_entered.set()
                await first_release.wait()
                return [old_model]
            if mode == "second":
                return [new_model]
            return list(self.models)

    lm = _ControlledLM([_model("loaded-big", "Loaded Big", state="loaded", loaded=True)])
    app, _ = _make_app(tmp_path, lm)
    async with app.router.lifespan_context(app):
        keeper = app.state.work
        await keeper.refresh_local_models(force=True)
        assert (best := keeper.best_local_model()) is not None and best.id == "loaded-big"

        # Transient timeout keeps cached models and applies retry backoff for non-forced refreshes.
        mode = "timeout"
        calls_before = lm.list_calls
        await keeper.refresh_local_models(force=True)
        assert lm.list_calls == calls_before + 1
        assert (best := keeper.best_local_model()) is not None and best.id == "loaded-big"
        await keeper.refresh_local_models()
        assert lm.list_calls == calls_before + 1

        # Overlapping forced refreshes execute in order so the newer call wins.
        mode = "first"
        t1 = asyncio.create_task(keeper.refresh_local_models(force=True))
        await asyncio.wait_for(first_entered.wait(), timeout=2.0)
        mode = "second"
        t2 = asyncio.create_task(keeper.refresh_local_models(force=True))
        await asyncio.sleep(0.02)
        first_release.set()
        await asyncio.gather(t1, t2)
        assert (best := keeper.best_local_model()) is not None and best.id == "new-model"

        # Repeated timeouts reaching the bound clear the cached model list.
        mode = "timeout"
        for _ in range(_LOCAL_MODELS_MAX_FAILURES):
            await keeper.refresh_local_models(force=True)
        assert keeper.best_local_model() is None

        # Non-timeout errors clear the cached model list immediately so offline engines are dropped.
        mode = "ok"
        await keeper.refresh_local_models(force=True)
        assert (best := keeper.best_local_model()) is not None and best.id == "loaded-big"
        mode = "connect_error"
        await keeper.refresh_local_models(force=True)
        assert keeper.best_local_model() is None


async def test_switch_refreshes_local_models_only_for_implicit_or_local_target(tmp_path: Path) -> None:
    block_lm = False
    lm_release = asyncio.Event()

    class _BlockableLM(_ListLM):
        async def list_models(self) -> list[ModelInfo]:
            self.list_calls += 1
            if block_lm:
                await lm_release.wait()
            return list(self.models)

    lm = _BlockableLM([_model("qwen3-14b", "Qwen3 14B", state="loaded", loaded=True)])
    app, cfg = _make_app(tmp_path, lm)
    headers = {"Authorization": f"Bearer {cfg.token}"}

    async def fake_default_model(_agent_id: str) -> str:
        return "default"

    async def fake_send(session_id: str, content: str, *, asked: Asked | None = None, **_: Any) -> None:
        session = await app.state.db.get_session(session_id)
        assert session is not None
        await app.state.work.before_message(session, begins_run=True, asked=asked)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=LOCAL), base_url="http://mac"
        ) as client,
    ):
        # PlaceRegistry.start() warms its own list on startup; count only switch calls here.
        lm.list_calls = 0
        catalog: AgentCatalog = app.state.agent.agents
        keeper = app.state.work
        catalog.pacer.forget()
        _mark_ready(catalog, "claude")
        _mark_signed_out(catalog, "codex", "antigravity")
        app.state.steps._default_model_of = fake_default_model
        app.state.agent.handle_user_message = fake_send

        session = await app.state.db.create_session(
            title="Implicit", workspace_path=str(tmp_path), agent_id="claude", model_id="default"
        )
        await app.state.db.begin_run(session.id, utc_now())
        await app.state.db.end_run(session.id, "error", "Usage limit reached.")
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        record.limit = Limit(agent="claude", name="Claude Code", until=_future_iso(HOUR))

        # Cold cache with no external helper still discovers local before _is_offered().
        resp = await client.post(
            f"/api/sessions/{session.id}/do",
            json={"do": "switch", "why": "limit"},
            headers=headers,
        )
        assert resp.status_code == 200
        assert lm.list_calls == 1
        after_local = await app.state.db.get_session(session.id)
        assert after_local is not None and (after_local.agent_id, after_local.model_id) == (LOCAL_AGENT, "qwen3-14b")

        # Explicit cloud target does not wait on a stale local model cache refresh.
        _mark_ready(catalog, "codex")
        keeper._local_models_at = time.monotonic() - 60
        keeper.clear_attempted_agents(session.id)
        record.limit = Limit(agent=LOCAL_AGENT, name="This Mac", until=_future_iso(HOUR))
        block_lm = True
        try:
            cloud_resp = await asyncio.wait_for(
                client.post(
                    f"/api/sessions/{session.id}/do",
                    json={"do": "switch", "why": "limit", "agent": "codex"},
                    headers=headers,
                ),
                timeout=1.0,
            )
            assert cloud_resp.status_code == 200
            await asyncio.sleep(0.05)
            assert lm.list_calls == 1
        finally:
            lm_release.set()


async def test_switch_deletes_saved_message_on_rollback_and_keeps_running_task(tmp_path: Path) -> None:
    app, cfg = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {cfg.token}"}
    mode = "fail_after_save"
    task_release = asyncio.Event()
    spawned: asyncio.Task[None] | None = None

    async def fake_default_model(_agent_id: str) -> str:
        return "gpt-5-codex"

    async def fake_send(session_id: str, content: str, *, asked: Asked | None = None, **_: Any) -> None:
        nonlocal spawned
        session = await app.state.db.get_session(session_id)
        assert session is not None
        msg = ChatMessage(
            id=f"m-{mode}",
            session_id=session_id,
            role="user",
            content=content,
            asked=asked,
            created_at=utc_now(),
        )
        await app.state.db.add_message(msg)
        app.state.work.hear(session_id, {"type": "message_created", "message": msg.model_dump()})
        await app.state.work.before_message(session, begins_run=True, asked=asked)
        if mode == "fail_after_save":
            raise RuntimeError("boom after save")
        rt = app.state.agent._rt(session_id)
        spawned = asyncio.create_task(task_release.wait())
        rt.active_task = spawned
        app.state.work.hear(session_id, {"type": "error", "message": "unrelated"})

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=LOCAL), base_url="http://mac"
        ) as client,
    ):
        catalog: AgentCatalog = app.state.agent.agents
        keeper = app.state.work
        catalog.pacer.forget()
        _mark_ready(catalog, "claude", "codex")
        app.state.steps._default_model_of = fake_default_model
        app.state.agent.handle_user_message = fake_send

        session = await app.state.db.create_session(
            title="Rollback msg", workspace_path=str(tmp_path), agent_id="claude", model_id="claude-sonnet"
        )
        await app.state.db.begin_run(session.id, utc_now())
        await app.state.db.end_run(session.id, "error", "Usage limit reached.")
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        record.limit = Limit(agent="claude", name="Claude Code", until=_future_iso(HOUR))

        # Failure after saving the message removes it from SQLite on rollback.
        failed = await client.post(
            f"/api/sessions/{session.id}/do",
            json={"do": "switch", "why": "limit", "agent": "codex"},
            headers=headers,
        )
        assert failed.status_code == 409
        after_fail = await app.state.db.get_session(session.id)
        assert after_fail is not None and after_fail.agent_id == "claude"
        assert await app.state.db.list_messages(session.id) == []

        # An error event once the new run task is live must not roll back agent_id or delete its message.
        mode = "running_with_error"
        try:
            ok = await client.post(
                f"/api/sessions/{session.id}/do",
                json={"do": "switch", "why": "limit", "agent": "codex"},
                headers=headers,
            )
            assert ok.status_code == 200
            after_ok = await app.state.db.get_session(session.id)
            assert after_ok is not None and after_ok.agent_id == "codex"
            assert [m.id for m in await app.state.db.list_messages(session.id)] == ["m-running_with_error"]
        finally:
            task_release.set()
            if spawned is not None:
                await spawned


async def test_auto_handover_skips_racing_session(tmp_path: Path) -> None:
    lm = _ListLM([_model("qwen3-14b", "Qwen3 14B", state="loaded", loaded=True)])
    app, cfg = _make_app(tmp_path, lm)
    sent: list[Asked | None] = []

    async def fake_send(session_id: str, content: str, *, asked: Asked | None = None, **_: Any) -> None:
        sent.append(asked)

    async with app.router.lifespan_context(app):
        lm.list_calls = 0
        catalog: AgentCatalog = app.state.agent.agents
        keeper = app.state.work
        catalog.pacer.forget()
        _mark_ready(catalog, "claude", "codex")
        app.state.agent.handle_user_message = fake_send
        cfg.workers = {**cfg.workers, "hand_over_auto": True}

        session = await app.state.db.create_session(
            title="Racer", workspace_path=str(tmp_path), agent_id="claude", model_id="default"
        )
        await keeper.created(session)
        app.state.races._cache(
            RaceComparison(
                id="race-1",
                project=str(tmp_path),
                base_commit="abc",
                entries=[
                    RaceEntry(session_id=session.id, agent_id="claude", model_id="default"),
                    RaceEntry(session_id="other-racer", agent_id="codex", model_id="default"),
                ],
            )
        )

        await app.state.db.begin_run(session.id, utc_now())
        await app.state.db.end_run(session.id, "error", "Usage limit reached.")
        keeper.hear(
            session.id,
            {"type": "status", "state": "idle", "last_run": {"outcome": "error", "detail": "Usage limit reached."}},
        )
        await _wait_for(lambda: (rec := keeper.record_of(session.id)) is not None and rec.limit is not None)
        await asyncio.sleep(0.05)
        assert sent == []
        assert lm.list_calls == 0
        after = await app.state.db.get_session(session.id)
        assert after is not None and after.agent_id == "claude"
        work = keeper.work_for(app.state.agent.with_status(after))
        assert work.race is not None
        assert work.next and work.next.do not in ("switch", "clean_switch")


async def test_expired_limit_clears_attempted_agent_and_manual_switch_ignores_expired_limit(tmp_path: Path) -> None:
    app, cfg = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {cfg.token}"}

    async def fake_default_model(_agent_id: str) -> str:
        return "default"

    async def fake_send(session_id: str, content: str, *, asked: Asked | None = None, **_: Any) -> None:
        session = await app.state.db.get_session(session_id)
        assert session is not None
        await app.state.work.before_message(session, begins_run=True, asked=asked)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=LOCAL), base_url="http://mac"
        ) as client,
    ):
        catalog: AgentCatalog = app.state.agent.agents
        keeper = app.state.work
        catalog.pacer.forget()
        _mark_ready(catalog, "claude", "codex", "antigravity")
        app.state.steps._default_model_of = fake_default_model
        app.state.agent.handle_user_message = fake_send

        session = await app.state.db.create_session(
            title="Expired", workspace_path=str(tmp_path), agent_id="codex", model_id="default"
        )
        await app.state.db.begin_run(session.id, utc_now())
        await app.state.db.end_run(session.id, "error", "Usage limit reached.")
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        record.limit = Limit(agent="codex", name="Codex", until=_future_iso(HOUR))
        live = keeper.live(session.id)
        live.attempted_agents.extend(["claude", "codex"])
        live.auto_switches = MAX_AUTO_SWITCHES
        live.agent_blocked_until["claude"] = time.time() - 10
        live.agent_blocked_until["codex"] = time.time() + HOUR

        # Expired block removes claude from attempted_agents without resetting auto_switches.
        # Default fallback_order ranks antigravity ahead of unranked claude.
        helpers = keeper._helpers(session)
        assert [h[0] for h in helpers] == ["antigravity", "claude"]
        assert live.attempted_agents == ["codex"]
        assert live.auto_switches == MAX_AUTO_SWITCHES

        # Manual switch on an already-expired limit does not record prev_agent_id or prev_limit.agent.
        live.attempted_agents.clear()
        live.agent_blocked_until.clear()
        record.limit = Limit(agent="codex", name="Codex", until=_past_iso(30))
        resp = await client.post(
            f"/api/sessions/{session.id}/do",
            json={"do": "switch", "agent": "claude", "clean": True},
            headers=headers,
        )
        assert resp.status_code == 200
        assert live.attempted_agents == []


async def test_auto_handover_rechecks_expiry_and_tries_next_helper_after_refusal(tmp_path: Path) -> None:
    delay_lm = False
    refreshed = False

    class _DelayedLM(_ListLM):
        async def list_models(self) -> list[ModelInfo]:
            nonlocal refreshed
            if delay_lm:
                refreshed = True
                await asyncio.sleep(0.25)
            return list(self.models)

    lm = _DelayedLM([_model("qwen3-14b", "Qwen3 14B", state="loaded", loaded=True)])
    app, cfg = _make_app(tmp_path, lm)
    sent: list[tuple[str, Asked | None]] = []
    fail_codex = False

    async def fake_default_model(_agent_id: str) -> str:
        return "default"

    async def fake_send(session_id: str, content: str, *, asked: Asked | None = None, **_: Any) -> None:
        session = await app.state.db.get_session(session_id)
        assert session is not None
        if fail_codex and session.agent_id == "codex":
            raise RuntimeError("codex down")
        await app.state.work.before_message(session, begins_run=True, asked=asked)
        sent.append((session.agent_id, asked))

    async with app.router.lifespan_context(app):
        catalog: AgentCatalog = app.state.agent.agents
        keeper = app.state.work
        catalog.pacer.forget()
        _mark_ready(catalog, "claude", "codex", "antigravity")
        app.state.steps._default_model_of = fake_default_model
        app.state.agent.handle_user_message = fake_send
        cfg.workers = {**cfg.workers, "hand_over_auto": True}

        session = await app.state.db.create_session(
            title="Auto retry", workspace_path=str(tmp_path), agent_id="claude", model_id="default"
        )
        await app.state.db.begin_run(session.id, utc_now())
        await app.state.db.end_run(session.id, "error", "Usage limit reached.")
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None

        # When limit.until expires during model refresh, auto hand-over stops without switching.
        soon = datetime.fromtimestamp(time.time() + 0.15, UTC).isoformat().replace("+00:00", "Z")
        record.limit = Limit(agent="claude", name="Claude Code", until=soon)
        delay_lm = True
        await app.state.steps._auto_handover(session.id)
        delay_lm = False
        assert refreshed is True
        assert sent == []
        still_claude = await app.state.db.get_session(session.id)
        assert still_claude is not None and still_claude.agent_id == "claude"

        # When the first helper fails inside _switch, auto hand-over tries the next helper.
        record.limit = Limit(agent="claude", name="Claude Code", until=_future_iso(HOUR))
        fail_codex = True
        await app.state.steps._auto_handover(session.id)
        after = await app.state.db.get_session(session.id)
        assert after is not None and after.agent_id == "antigravity"
        assert keeper.live(session.id).auto_switches == 1
        assert sent == [("antigravity", Asked(do="hand_over", auto=True, clean=False))]


async def test_another_agent_chosen_after_a_limit_goes_on_at_once(tmp_path: Path) -> None:
    app, cfg = _make_app(tmp_path, _ListLM([]))
    headers = {"Authorization": f"Bearer {cfg.token}"}
    sent: list[str] = []

    async def fake_send(session_id: str, content: str, *, asked: Asked | None = None, **_: Any) -> None:
        session = await app.state.db.get_session(session_id)
        assert session is not None
        sent.append(session.agent_id)
        await app.state.work.before_message(session, begins_run=True, asked=asked)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=LOCAL), base_url="http://mac"
        ) as client,
    ):
        catalog: AgentCatalog = app.state.agent.agents
        keeper = app.state.work
        catalog.pacer.forget()
        _mark_ready(catalog, "claude", "codex", "antigravity")
        app.state.agent.handle_user_message = fake_send
        session = await app.state.db.create_session(
            title="Limit", workspace_path=str(tmp_path), agent_id="claude", model_id="default"
        )
        await app.state.db.begin_run(session.id, utc_now())
        await app.state.db.end_run(session.id, "error", "Usage limit reached.")
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        record.limit = Limit(agent="claude", name="Claude Code", until=_future_iso(HOUR))

        # The one that is offered is chosen by a button. Everybody else is chosen where one always chooses.
        fresh = await app.state.db.get_session(session.id)
        assert fresh is not None
        offered = keeper.work_for(app.state.agent.with_status(fresh))
        assert offered.next is not None and offered.next.do == "switch"
        reply = await client.patch(f"/api/sessions/{session.id}", json={"agent_id": "antigravity"}, headers=headers)
        assert reply.status_code == 200
        work = reply.json()["work"]
        assert (work["why"], work["next"]["do"], work["also"]) == ("limit", "go_on", [])

        reply = await client.post(f"/api/sessions/{session.id}/do", json={"do": "go_on", "why": "limit"}, headers=headers)
        assert reply.status_code == 200
        assert sent == ["antigravity"]
        after = keeper.record_of(session.id)
        assert after is not None and after.limit is None
