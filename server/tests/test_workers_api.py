"""Tests for pacing persistence in AgentCatalog and the /api/workers routes."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from hypergravity_server import words
from hypergravity_server.agents import AgentCatalog, AgentInfo, catalog as catalog_mod, checks as checks_mod
from hypergravity_server.agents.checks import AgentUsage
from hypergravity_server.agents.claude_code import ClaudeCode
from hypergravity_server.agents.codex import Codex
from hypergravity_server.agents.process import RpcError
from hypergravity_server.agents.programs import Place
from hypergravity_server.config import get_config_path, load_or_create_config
from hypergravity_server.db import Database
from hypergravity_server.main import create_app
from hypergravity_server.models import ModelInfo
from hypergravity_server.pacing import Pacer
from tests.test_rights import _with_scope
from tests.test_server import MockLMStudioClient

NOW = 1_800_000_000.0
HOUR = 3600
DAY = 86400
LOCAL = ("127.0.0.1", 50000)
REMOTE = ("192.168.1.40", 50000)


class _OneModelLM(MockLMStudioClient):
    async def list_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(
                id="qwen3-14b",
                display_name="Qwen3 14B",
                state="ready",
                fit="yes",
                uses_tools=True,
                size_bytes=9_000_000_000,
            )
        ]


def _make_app(tmp_path: Path, lm: MockLMStudioClient | None = None):
    cfg = load_or_create_config()
    cfg.default_workspace = str(tmp_path)
    db = Database(tmp_path / "test.db")
    app = create_app(
        config=cfg,
        db=db,
        lmstudio=lm or _OneModelLM(),
        enable_mdns=False,
        enable_wormhole=False,
    )
    return app, cfg


def _mark_ready(catalog: AgentCatalog, *agent_ids: str) -> None:
    now_mono = time.monotonic()
    for agent_id in agent_ids:
        known = catalog._known[agent_id]
        known.info = known.info.model_copy(update={"state": "ready"})
        known.checked_at = now_mono


async def test_get_workers_defaults_and_auth(tmp_path: Path) -> None:
    app, cfg = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {cfg.token}"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=LOCAL), base_url="http://mac"
        ) as client,
    ):
        assert (await client.get("/api/workers")).status_code == 401
        resp = await client.get("/api/workers", headers=headers)
        assert resp.status_code == 200
        body = resp.json()
        assert [a["id"] for a in body["agents"]] == ["claude", "codex", "antigravity"]
        assert body["settings"] == {
            "hand_over_auto": False,
            "suggest_local_when_low": True,
            "fallback_order": ["codex", "antigravity", "local"],
            "guards": {
                "same_error_limit": 4,
                "no_progress_turns": 7,
                "no_progress_share": 0.05,
                "stall_seconds": 180,
                "emptied_min_lines": 200,
                "emptied_min_bytes": 8192,
                "min_free_disk_gb": 2.0,
                "max_run_disk_drop_gb": 5.0,
            },
        }
        assert body["advice"]["because"] == "nothing"


async def test_get_workers_uses_persisted_pacer_and_advice(tmp_path: Path) -> None:
    now = time.time()
    plans_file = get_config_path().parent / "pacing" / "plans.json"
    pacer = Pacer(plans_file)
    pacer.saw(
        "claude",
        [
            {"name": "5 hours", "used": 0.1, "resets_at": now + 2 * HOUR},
            {"name": "Week", "used": 0.6, "resets_at": now + 5 * DAY},
        ],
        now - 60,
    )

    app, cfg = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {cfg.token}"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=LOCAL), base_url="http://mac"
        ) as client,
    ):
        catalog: AgentCatalog = app.state.agent.agents
        _mark_ready(catalog, "claude")
        resp = await client.get("/api/workers", headers=headers)
        assert resp.status_code == 200
        body = resp.json()
        claude = next(a for a in body["agents"] if a["id"] == "claude")
        assert claude["record"] is None and claude["cost"] is None
        assert len(claude["usage"]) == 2
        assert claude["outlook"]["left"] == pytest.approx(0.4)
        assert claude["outlook"]["seen_at"] == pytest.approx(now - 60)
        assert claude["outlook"]["runs_out_at"] is not None
        assert body["advice"]["worker"] == "local"
        assert body["advice"]["because"] == "saving"
        assert body["advice"]["plan"] == "claude"
        assert "Qwen3 14B" in body["advice"]["line"]

        # Turning off local suggestions keeps routine advice on the subscription.
        patch = await client.patch(
            "/api/workers/settings",
            json={"suggest_local_when_low": False},
            headers=headers,
        )
        assert patch.status_code == 200
        after = (await client.get("/api/workers", headers=headers)).json()
        assert after["advice"]["worker"] == "claude"

        # When another agent is ready, fallback_order selects between fallbacks.
        _mark_ready(catalog, "codex", "antigravity")
        await client.patch(
            "/api/workers/settings",
            json={"fallback_order": ["antigravity", "codex", "local"]},
            headers=headers,
        )
        ordered = (await client.get("/api/workers", headers=headers)).json()
        assert ordered["advice"]["worker"] == "antigravity"
        assert ordered["advice"]["because"] == "saving"

        # When claude is signed out, fallback_order also controls the primary ready agent.
        catalog._known["claude"].info = catalog._known["claude"].info.model_copy(
            update={"state": "signed_out"}
        )
        without_claude = (await client.get("/api/workers", headers=headers)).json()
        assert without_claude["advice"]["worker"] == "antigravity"
        assert without_claude["advice"]["plan"] == "antigravity"


async def test_get_workers_project_scope_for_remote_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "harbor-api"
    project.mkdir()
    other = tmp_path / "other"
    other.mkdir()

    app, cfg = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {cfg.token}"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=REMOTE), base_url="http://mac"
        ) as remote,
    ):
        await app.state.db.create_session(
            title="S1", workspace_path=str(project), model_id="qwen3-14b"
        )
        denied = await remote.get(
            "/api/workers", params={"path": str(other)}, headers=headers
        )
        assert denied.status_code == 403
        unpaired = await remote.get("/api/workers", params={"path": str(project)}, headers=headers)
        assert unpaired.status_code == 403

        rights_of = app.state.devices.rights_of
        monkeypatch.setattr(app.state.devices, "rights_of", lambda did: "look" if did == "p1" else rights_of(did))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_with_scope(app, {"phone": "p1"}), client=REMOTE),
            base_url="http://mac",
        ) as phone:
            denied = await phone.get("/api/workers", params={"path": str(other)}, headers=headers)
            assert denied.status_code == 403
            allowed = await phone.get(
                "/api/workers", params={"path": str(project)}, headers=headers
            )
            assert allowed.status_code == 200
            unscoped = await phone.get("/api/workers", headers=headers)
            assert unscoped.status_code == 200


@pytest.mark.parametrize(
    "payload",
    [
        {"guards": {"same_error_limit": 1}},
        {"guards": {"same_error_limit": 21}},
        {"guards": {"no_progress_turns": 2}},
        {"guards": {"no_progress_turns": 31}},
        {"guards": {"no_progress_share": 0.009}},
        {"guards": {"no_progress_share": 0.51}},
        {"guards": {"stall_seconds": 59}},
        {"guards": {"stall_seconds": 1801}},
        {"guards": {"emptied_min_lines": 19}},
        {"guards": {"emptied_min_lines": 5001}},
        {"guards": {"emptied_min_bytes": 511}},
        {"guards": {"emptied_min_bytes": 1048577}},
        {"guards": {"min_free_disk_gb": 0.49}},
        {"guards": {"min_free_disk_gb": 50.1}},
        {"guards": {"max_run_disk_drop_gb": 0.9}},
        {"guards": {"max_run_disk_drop_gb": 100.1}},
        {"guards": {"min_free_disk_gb": True}},
        {"hand_over_auto": "yes"},
        {"fallback_order": ["codex", "codex"]},
        {"fallback_order": ["not-an-agent"]},
    ],
)
async def test_patch_worker_settings_rejects_invalid_values(
    tmp_path: Path, payload: dict[str, Any]
) -> None:
    app, cfg = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {cfg.token}"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=LOCAL), base_url="http://mac"
        ) as client,
    ):
        resp = await client.patch("/api/workers/settings", json=payload, headers=headers)
        assert resp.status_code == 422


async def test_patch_worker_settings_persists_and_requires_this_mac(tmp_path: Path) -> None:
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
        denied = await remote.patch(
            "/api/workers/settings", json={"hand_over_auto": True}, headers=headers
        )
        assert denied.status_code == 403

        first = await local.patch(
            "/api/workers/settings",
            json={
                "hand_over_auto": True,
                "fallback_order": ["opencode", "codex", "local"],
                "guards": {"same_error_limit": 2, "max_run_disk_drop_gb": 100.0},
            },
            headers=headers,
        )
        assert first.status_code == 200
        # Partial update keeps previously saved guard values intact.
        second = await local.patch(
            "/api/workers/settings",
            json={"guards": {"stall_seconds": 60}},
            headers=headers,
        )
        assert second.status_code == 200
        data = second.json()
        assert data["hand_over_auto"] is True
        assert data["suggest_local_when_low"] is True
        assert data["fallback_order"] == ["opencode", "codex", "local"]
        assert data["guards"]["same_error_limit"] == 2
        assert data["guards"]["stall_seconds"] == 60
        assert data["guards"]["max_run_disk_drop_gb"] == 100.0
        assert data["guards"]["no_progress_turns"] == 7

        reloaded = load_or_create_config()
        assert reloaded.workers == data


async def test_concurrent_patch_worker_settings_keeps_both_updates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time as time_mod
    from hypergravity_server import workers_api as workers_api_mod

    app, cfg = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {cfg.token}"}
    real_update = workers_api_mod.update_saved_config

    def slow_update(changes: dict[str, object]) -> None:
        time_mod.sleep(0.05)
        real_update(changes)

    monkeypatch.setattr(workers_api_mod, "update_saved_config", slow_update)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=LOCAL), base_url="http://mac"
        ) as client,
    ):
        resp_a, resp_b = await asyncio.gather(
            client.patch("/api/workers/settings", json={"hand_over_auto": True}, headers=headers),
            client.patch(
                "/api/workers/settings", json={"suggest_local_when_low": False}, headers=headers
            ),
        )
        assert resp_a.status_code == 200 and resp_b.status_code == 200
        assert cfg.workers["hand_over_auto"] is True
        assert cfg.workers["suggest_local_when_low"] is False
        reloaded = load_or_create_config()
        assert reloaded.workers == cfg.workers


async def test_catalog_restores_non_expired_usage_only() -> None:
    now = time.time()
    plans_file = get_config_path().parent / "pacing" / "plans.json"
    pacer = Pacer(plans_file)
    pacer.saw(
        "claude",
        [
            {"name": "5 hours", "used": 1.0, "resets_at": now - 30},
            {"name": "Week", "used": 0.4, "resets_at": now + 5 * DAY},
        ],
        now - 60,
    )
    restarted = AgentCatalog()
    assert [(u.name, u.used) for u in restarted._known["claude"].info.usage] == [("Week", 0.4)]


async def test_catalog_forgets_plan_via_real_checks_restart_and_problem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plans_file = get_config_path().parent / "pacing" / "plans.json"
    accounts_file = plans_file.with_name("accounts.json")
    claude_bin = tmp_path / "bin" / "claude"
    codex_bin = tmp_path / "bin" / "codex"
    claude_bin.parent.mkdir(parents=True)
    for binary in (claude_bin, codex_bin):
        binary.write_text(f"#!{sys.executable}\nprint('ok')\n")
        binary.chmod(0o755)

    async def fake_path() -> str:
        return str(claude_bin.parent)

    def fake_places(name: str, path: str) -> list[Place]:
        if name == "claude":
            return [Place(str(claude_bin))]
        if name == "codex":
            return [Place(str(codex_bin))]
        return []

    monkeypatch.setattr(catalog_mod, "search_path", fake_path)
    monkeypatch.setattr(catalog_mod, "find_places", fake_places)
    monkeypatch.setattr(catalog_mod, "marks_of", lambda name, path: (name,))

    claude_status: dict[str, Any] = {
        "loggedIn": True,
        "subscriptionType": "max",
        "email": "first@example.com",
    }
    claude_mode = "ok"

    async def fake_run(argv: list[str], env: dict[str, str], limit: float = 20) -> tuple[int, str, str]:
        if argv[1:] == ["--version"]:
            return 0, "2.2.0 (Claude Code)", ""
        if argv[-1] == "--help":
            return 0, " ".join(checks_mod.CLAUDE_OPTIONS), ""
        if argv[1:3] == ["auth", "status"]:
            if claude_mode == "timeout":
                raise TimeoutError()
            if claude_mode == "empty":
                return 0, "{}", ""
            return (0 if claude_status.get("loggedIn") else 1), json.dumps(claude_status), ""
        return 1, "", "unexpected"

    async def no_models(program: str, env: dict[str, str]) -> list[Any]:
        return []

    monkeypatch.setattr(checks_mod, "run", fake_run)
    monkeypatch.setattr(checks_mod, "_claude_models", no_models)

    codex_account: dict[str, Any] = {"type": "chatgpt", "email": "first@example.com", "planType": "plus"}
    codex_limits: dict[str, Any] = {}

    class _FakePeer:
        async def ask(self, method: str, params: dict[str, Any], limit: float | None = None) -> dict[str, Any]:
            if method == "account/read":
                return {"requiresOpenaiAuth": True, "account": codex_account}
            if method == "model/list":
                return {"data": []}
            if method == "account/rateLimits/read":
                return {"rateLimits": codex_limits}
            return {}

        async def close(self) -> None:
            pass

    async def fake_start_codex(*args: Any, **kwargs: Any) -> _FakePeer:
        return _FakePeer()

    monkeypatch.setattr(checks_mod, "start_codex", fake_start_codex)

    now = time.time()
    catalog = AgentCatalog()
    await catalog._check("claude")
    await catalog._check("codex")
    assert "first@example.com" not in accounts_file.read_text()
    assert "email" not in catalog._known["claude"].info.model_dump()
    assert "email" not in catalog._known["codex"].info.model_dump()

    catalog.pacer.saw("claude", [{"name": "Week", "used": 0.95, "resets_at": now + 5 * DAY}], now)
    catalog._known["claude"].info.usage = [AgentUsage(name="Week", used=0.95, resets_at=now + 5 * DAY)]
    catalog.pacer.saw("codex", [{"name": "Week", "used": 0.2, "resets_at": now + 5 * DAY}], now)
    catalog._known["codex"].info.usage = [AgentUsage(name="Week", used=0.2, resets_at=now + 5 * DAY)]

    # Transient problem check and exit-0 missing status fields keep saved identity intact.
    claude_mode = "timeout"
    await catalog._check("claude")
    assert catalog._known["claude"].info.state == "problem"
    assert catalog.pacer.outlook("claude", now) is not None
    claude_mode = "empty"
    await catalog._check("claude")
    assert catalog._known["claude"].info.state == "ready"
    assert catalog.pacer.outlook("claude", now) is not None

    # Across restart, switching Claude account clears old pacing without touching Codex.
    claude_mode = "ok"
    claude_status = {
        "loggedIn": True,
        "subscriptionType": "max",
        "email": "second@example.com",
    }
    restarted = AgentCatalog()
    assert [u.name for u in restarted._known["claude"].info.usage] == ["Week"]
    await restarted._check("claude")
    assert restarted.pacer.outlook("claude", now) is None
    assert restarted._known["claude"].info.usage == []
    assert plans_file.exists()
    assert restarted.pacer.outlook("codex", now) is not None

    # Plan change without email still clears saved pacing.
    restarted.pacer.saw("claude", [{"name": "Week", "used": 0.6, "resets_at": now + 5 * DAY}], now + 10)
    restarted._known["claude"].info.usage = [AgentUsage(name="Week", used=0.6, resets_at=now + 5 * DAY)]
    claude_status = {"loggedIn": True, "subscriptionType": "pro"}
    await restarted._check("claude")
    assert restarted.pacer.outlook("claude", now + 10) is None
    assert restarted._known["claude"].info.usage == []

    # Switching Codex account also clears Codex pacing.
    codex_account = {"type": "chatgpt", "email": "second@example.com", "planType": "plus"}
    await restarted._check("codex")
    assert restarted.pacer.outlook("codex", now + 10) is None
    assert restarted._known["codex"].info.usage == []

    # Sign-out clears Claude's plan and keeps Codex's freshly saved plan.
    restarted.pacer.saw("claude", [{"name": "Week", "used": 0.4, "resets_at": now + 5 * DAY}], now + 20)
    restarted.pacer.saw("codex", [{"name": "Week", "used": 0.1, "resets_at": now + 5 * DAY}], now + 20)
    claude_status = {"loggedIn": False}
    await restarted._check("claude")
    assert restarted.pacer.outlook("claude", now + 20) is None
    assert restarted.pacer.outlook("codex", now + 20) is not None


async def test_check_catches_embedded_null_byte_in_version_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for agent_id, name, binary in (
        ("claude", "Claude Code", "/tmp/bad\x00claude"),
        ("opencode", "OpenCode", "/tmp/bad\x00opencode"),
    ):
        info = await checks_mod.check(agent_id, Place(binary), {})
        assert info.state == "problem"
        assert info.detail == words.answers_differently(name, "on your Mac")

    async def fake_path() -> str:
        return str(tmp_path)

    monkeypatch.setattr(catalog_mod, "search_path", fake_path)
    monkeypatch.setattr(
        catalog_mod,
        "find_places",
        lambda name, path: [Place("/tmp/bad\x00claude")] if name == "claude" else [],
    )
    monkeypatch.setattr(catalog_mod, "marks_of", lambda name, path: (name,))
    catalog = AgentCatalog()
    await catalog._check("claude")
    known = catalog._known["claude"]
    assert known.info.state == "problem"
    assert known.info.detail == words.answers_differently("Claude Code", "on your Mac")
    assert known.checked_at is not None


async def test_antigravity_driver_open_and_close_refresh_throttled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0

    async def fake_limits(info: AgentInfo, place: Place, env: dict[str, str]) -> list[AgentUsage]:
        nonlocal calls
        calls += 1
        return [AgentUsage(name="5 hours", used=0.3, resets_at=time.time() + 3 * HOUR)]

    async def fake_path() -> str:
        return str(tmp_path)

    monkeypatch.setattr(catalog_mod, "antigravity_limits", fake_limits)
    monkeypatch.setattr(catalog_mod, "search_path", fake_path)
    monkeypatch.setattr(catalog_mod, "marks_of", lambda name, path: (name,))

    catalog = AgentCatalog()
    known = catalog._known["antigravity"]
    known.info = known.info.model_copy(update={"state": "ready"})
    known.place = Place(str(tmp_path / "agy"))
    known.marks = ("agy",)

    turn_stub = type("_TurnStub", (), {"ask_for_key": lambda self, *_: "", "folder": str(tmp_path)})()
    driver = await catalog.driver("antigravity", turn_stub, None)  # type: ignore[arg-type]
    await asyncio.gather(*list(catalog._tasks))
    assert calls == 1
    assert catalog.pacer.outlook("antigravity", time.time()) is not None

    # Close within 60 s is throttled.
    await driver.close()
    await asyncio.gather(*list(catalog._tasks))
    assert calls == 1

    # Close after 60 s triggers a new refresh.
    known.limits_at = time.monotonic() - 61.0
    await driver.close()
    await asyncio.gather(*list(catalog._tasks))
    assert calls == 2


async def test_driver_callbacks_write_pacer_and_drop_stale_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_path() -> str:
        return str(tmp_path)

    monkeypatch.setattr(catalog_mod, "search_path", fake_path)
    monkeypatch.setattr(catalog_mod, "marks_of", lambda name, path: (name,))

    catalog = AgentCatalog()
    known = catalog._known["claude"]
    known.info = known.info.model_copy(update={"state": "ready"})
    known.place = Place(str(tmp_path / "claude"))
    known.marks = ("claude",)
    turn_stub = type("_TurnStub", (), {"ask_for_key": lambda self, *_: "", "folder": str(tmp_path)})()

    driver = await catalog.driver("claude", turn_stub, None)  # type: ignore[arg-type]
    assert isinstance(driver, ClaudeCode)
    now = time.time()
    driver._note_usage([{"name": "5 hours", "used": 0.5, "resets_at": now + 3 * HOUR}])
    plans_file = get_config_path().parent / "pacing" / "plans.json"
    stored = json.loads(plans_file.read_text())["plans"]["claude"]
    assert set(stored.keys()) == {"at", "limits", "no", "saves"}
    assert set(stored["limits"]["5 hours"].keys()) == {"used", "ends", "span"}

    ending = driver._ending({"is_error": True, "result": "You hit your limit. Resets in 2h."})
    assert ending.outcome == "error"
    look = catalog.pacer.outlook("claude", now)
    assert look is not None and look.used_up_until is not None

    # Simulate sign-out forgetting claude and advancing generation; stale callbacks must drop.
    catalog.pacer.forget("claude")
    known.generation += 1
    known.info = AgentInfo(id="claude", name="Claude Code", state="signed_out")
    driver._note_usage([{"name": "5 hours", "used": 0.9, "resets_at": now + 3 * HOUR}])
    driver._note_limit(now + 4 * HOUR)
    assert catalog.pacer.outlook("claude", now) is None
    assert known.info.usage == []


async def test_codex_complete_and_ask_report_limit_hits() -> None:
    codex_hits: list[float | None] = []
    turn_stub = type("_TurnStub", (), {"ask_for_key": lambda self, *_: ""})()
    codex = Codex("codex", {}, turn_stub, None, note_limit=codex_hits.append)  # type: ignore[arg-type]
    codex._done = asyncio.get_running_loop().create_future()
    codex._turn_id = "t1"
    codex._complete({"id": "t1", "status": "failed", "error": {"message": "Usage limit reached."}})
    assert codex_hits == [None]
    assert codex._done.result().outcome == "error"

    class _FailPeer:
        async def ask(self, method: str, params: dict[str, Any]) -> Any:
            raise RpcError(-32000, "Usage limit reached. Resets in 2h.")

    codex._peer = _FailPeer()  # type: ignore[assignment]
    with pytest.raises(Exception, match="Usage limit"):
        await codex._ask("turn/start", {})
    assert len(codex_hits) == 2 and codex_hits[1] is not None
