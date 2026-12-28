"""Tests for night shift routes, week routes, events, add_always_allowed, and run_spans."""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import subprocess
import threading
import time as real_time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlencode

import aiosqlite
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from hypergravity_server import git_work, work_keeper, words
from hypergravity_server.agent import (
    AgentRunner,
    ApprovalManager,
    QuestionManager,
    SessionBroadcaster,
)
from hypergravity_server.agents.checks import AgentInfo, AgentModel, AgentUsage
from hypergravity_server.config import ServerConfig, decode_key
from hypergravity_server.db import Database
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.main import create_app
from hypergravity_server.models import ApprovalRequest, LastRun, UserQuestion
from hypergravity_server.night_api import ApiNightRunner, register_night_routes
from hypergravity_server.night_power import PowerProbe
from hypergravity_server.night_runner import NightRunner
from hypergravity_server.night_store import NightStore
from hypergravity_server.projects import Projects
from hypergravity_server.rights import route_scopes
from hypergravity_server.week_report import WeekStore
from hypergravity_server.work import Facts, Landed, WorkRecord
from hypergravity_server.work_checks import CheckProblem
from hypergravity_server.work_keeper import WorkKeeper
from hypergravity_server.work_projects import ProjectChange
from tests.phone import DoorPhone, Keys
from tests.test_channel import free_socket

_TOKEN = "night-api-test-token-0123456789abcdef"
_LOCAL = ("127.0.0.1", 50000)
_HEADERS = {"Authorization": f"Bearer {_TOKEN}"}


def _git(folder: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=folder,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _make_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "test@localhost")
    _git(path, "config", "user.name", "Test")
    (path / "app.py").write_text("value = 1\n", encoding="utf-8")
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "init")
    return Path(os.path.realpath(path))


def _probe(
    *,
    disk_gb: float = 42.0,
    batt: str = "Now drawing from 'AC Power'\n -InternalBattery-0\t100%; charged",
    therm: str = "nominal",
    mem_avail: float = 16.0,
    idle: float = 600.0,
    disk_reader: Callable[[str | Path], float | None] | None = None,
) -> PowerProbe:
    return PowerProbe(
        disk_reader=disk_reader or (lambda _p: disk_gb),
        battery_reader=lambda: batt,
        thermal_reader=lambda: therm,
        memory_reader=lambda: {
            "memory_total_gb": 36.0,
            "memory_used_gb": 36.0 - mem_avail,
            "memory_available_gb": mem_avail,
            "swap_used_gb": 0.0,
            "is_memory_short": False,
        },
        idle_reader=lambda: idle,
        presence_reader=lambda: False,
    )


def _configure_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text(
        "[user]\nname = Test\nemail = test@localhost\n[init]\ndefaultBranch = main\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("HYPERGRAVITY_ENGINE", "none")
    monkeypatch.setattr(
        "hypergravity_server.devices.update_saved_config",
        lambda *_args, **_kwargs: None,
    )


def _make_app(tmp_path: Path, *, db: Database | None = None, network: Any = None) -> Any:
    cfg = ServerConfig(token=_TOKEN, default_workspace=str(tmp_path))
    database = db if db is not None else Database(tmp_path / "home" / "test.db")
    return create_app(
        config=cfg,
        db=database,
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
        network=network,
    )


def _seed_codex_ready(app: Any, monkeypatch: pytest.MonkeyPatch, *, used: float = 0.1) -> None:
    catalog = app.state.agent.agents
    resets = datetime.now(UTC) + timedelta(days=3)
    catalog.pacer.saw(
        "codex",
        [{"name": "Week", "used": used, "resets_at": resets.timestamp()}],
        datetime.now(UTC).timestamp(),
    )
    monkeypatch.setattr(
        catalog,
        "infos",
        lambda: [
            AgentInfo(
                id="codex",
                name="Codex",
                state="ready",
                usage=[AgentUsage(name="Week", used=used, resets_at=resets.timestamp())],
            )
        ],
    )


async def _connect_phone(app: Any, port: int, rights: str) -> DoorPhone:
    devices = app.state.devices
    return await DoorPhone.connect(
        Keys(
            decode_key(devices.public_key),
            decode_key(devices.invite(kind="phone", rights=rights)),
        ),
        port,
    )


async def _drain_keeper(keeper: WorkKeeper) -> None:
    while keeper._work:
        pending = list(keeper._work)
        await asyncio.gather(*pending, return_exceptions=True)


async def _query_rows(db: Database, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    async with aiosqlite.connect(str(db.db_path)) as conn:
        conn.row_factory = aiosqlite.Row
        async with conn.execute(sql, params) as cur:
            return [dict(row) for row in await cur.fetchall()]


def test_scopes_and_separate_rule_suggestion_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_env(tmp_path, monkeypatch)
    app = _make_app(tmp_path)

    expected_scopes = {
        ("GET", "/api/night"): ["look"],
        ("GET", "/api/night/plan"): ["look"],
        ("POST", "/api/night/tasks"): ["all"],
        ("DELETE", "/api/night/tasks/{task_id}"): ["all"],
        ("POST", "/api/night/plan/reorder"): ["all"],
        ("PATCH", "/api/night/settings"): ["mac_only"],
        ("POST", "/api/night/start"): ["all"],
        ("POST", "/api/night/pause"): ["answer"],
        ("POST", "/api/night/stop"): ["answer"],
        ("GET", "/api/night/report"): ["look"],
        ("POST", "/api/night/report/seen"): ["look"],
        ("GET", "/api/week"): ["look"],
        ("GET", "/api/week/items"): ["look"],
    }
    found_scopes = {
        (method, route.path): route_scopes(route)
        for route in app.routes
        if getattr(route, "path", "").startswith(("/api/night", "/api/week"))
        for method in getattr(route, "methods", ())
    }
    assert found_scopes == expected_scopes

    # Night alone exposes no offers. The full app serves them separately through Rules.
    night_only = FastAPI()
    register_night_routes(night_only, lambda: None, lambda: None)
    route_paths = {getattr(route, "path", "") for route in night_only.routes}
    assert not any(path.startswith("/api/rules/suggestions") for path in route_paths)
    assert {
        method: route_scopes(route)
        for route in app.routes if getattr(route, "path", "") == "/api/rules/suggestions"
        for method in route.methods
    } == {"GET": ["look"], "POST": ["mac_only"]}

    with TestClient(app, client=_LOCAL) as client:
        client.headers.update(_HEADERS)
        assert client.get("/api/rules/suggestions").json() == {"suggestions": []}
        night = client.get("/api/night")
        assert night.status_code == 200
        body = night.json()
        assert body["shift"] is None
        assert body["disk_paused"] is False
        assert body["queued_count"] == 0
        assert body["last_report"] is None
        assert body["night_keep_awake"] is False
        assert "suggestions" not in body
        assert "rule_offers" not in body

        week = client.get("/api/week")
        assert week.status_code == 200
        week_body = week.json()
        assert week_body["is_empty"] is True
        assert "suggestions" not in week_body
        assert "rule_offers" not in week_body

        status = client.get("/api/status")
        assert status.status_code == 200
        assert status.json()["night_keep_awake"] is False


async def test_paired_phone_scopes_and_known_project_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_env(tmp_path, monkeypatch)
    known_repo = _make_repo(tmp_path / "known")
    unknown_repo = _make_repo(tmp_path / "unknown")
    listener = free_socket()
    port = listener.getsockname()[1]
    app = _make_app(tmp_path, network=listener)

    async with asyncio.timeout(30), app.router.lifespan_context(app):
        app.state.night_runner.probe = _probe()
        db: Database = app.state.db
        now = datetime.now(UTC) - timedelta(hours=1)
        now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")

        known_session = await db.create_session(
            title="Known work",
            workspace_path=str(known_repo),
            agent_id="claude",
            model_id="default",
        )
        known_rec = WorkRecord(
            folder=str(known_repo),
            project=str(known_repo),
            target="main",
            facts=Facts(
                is_repo=True,
                target="main",
                files=1,
                open_files=0,
                landed=Landed(state="arrived", lines=12, at=now_iso),
            ),
        )
        await db.save_work(known_session.id, known_rec.model_dump_json(exclude_defaults=True))

        ghost_rec = WorkRecord(
            folder=str(unknown_repo),
            project=str(unknown_repo),
            target="main",
            facts=Facts(
                is_repo=True,
                target="main",
                files=1,
                open_files=0,
                landed=Landed(state="arrived", lines=99, at=now_iso),
            ),
        )
        async with aiosqlite.connect(str(db.db_path)) as conn:
            await conn.execute(
                "INSERT INTO session_work (session_id, record_json) VALUES (?, ?)",
                ("ghost-session", ghost_rec.model_dump_json(exclude_defaults=True)),
            )
            await conn.commit()

        look_phone = await _connect_phone(app, port, "look")
        answer_phone = await _connect_phone(app, port, "answer")
        all_phone = await _connect_phone(app, port, "all")
        try:
            assert (await look_phone.get("/api/night")).status == 200
            assert (await look_phone.get("/api/night/plan")).status == 200
            assert (await look_phone.request("POST", "/api/night/report/seen")).status == 200
            assert (
                await look_phone.request(
                    "POST",
                    "/api/night/tasks",
                    json={"project": str(known_repo), "prompt": "Fix bug"},
                )
            ).status == 403
            assert (await look_phone.request("POST", "/api/night/pause")).status == 403
            assert (await look_phone.request("POST", "/api/night/stop")).status == 403
            assert (
                await look_phone.request("PATCH", "/api/night/settings", json={"morning_hour": 6})
            ).status == 403

            assert (await answer_phone.request("POST", "/api/night/pause")).status == 409
            assert (await answer_phone.request("POST", "/api/night/stop")).status == 409
            assert (
                await answer_phone.request(
                    "POST",
                    "/api/night/tasks",
                    json={"project": str(known_repo), "prompt": "Fix bug"},
                )
            ).status == 403
            assert (
                await answer_phone.request("POST", "/api/night/start", json={"plan_hash": "abc"})
            ).status == 403
            assert (
                await answer_phone.request("PATCH", "/api/night/settings", json={"morning_hour": 6})
            ).status == 403

            denied_task = await all_phone.request(
                "POST",
                "/api/night/tasks",
                json={"project": str(unknown_repo), "prompt": "Sneaky"},
            )
            assert denied_task.status == 403
            assert denied_task.json() == {"detail": words.NO_KNOWN_PROJECT}

            allowed_task = await all_phone.request(
                "POST",
                "/api/night/tasks",
                json={"project": str(known_repo), "prompt": "Fix CSV wrap"},
            )
            assert allowed_task.status == 200
            assert allowed_task.json()["project"] == str(known_repo)

            denied_settings = await all_phone.request(
                "PATCH", "/api/night/settings", json={"morning_hour": 8}
            )
            assert denied_settings.status == 403
            assert denied_settings.json() == {"detail": words.MAC_ONLY}

            unfiltered = await look_phone.get("/api/week?days=7")
            assert unfiltered.status == 200
            assert unfiltered.json()["in_main"]["session_ids"] == [known_session.id]

            known_week = await look_phone.get(f"/api/week?{urlencode({'path': str(known_repo)})}")
            assert known_week.status == 200
            assert known_week.json()["in_main"]["sessions"] == 1

            for query in (
                {"path": str(unknown_repo)},
                {"project": str(unknown_repo)},
                {"path": "relative/folder"},
            ):
                blocked = await look_phone.get(f"/api/week?{urlencode(query)}")
                assert blocked.status == 403
                assert blocked.json() == {"detail": words.NO_KNOWN_PROJECT}

            items_all = await look_phone.get("/api/week/items?metric=in_main")
            assert items_all.status == 200
            assert [item["session_id"] for item in items_all.json()["items"]] == [known_session.id]

            for query in (
                {"metric": "in_main", "path": str(unknown_repo)},
                {"metric": "in_main", "project": str(unknown_repo)},
            ):
                blocked_items = await look_phone.get(f"/api/week/items?{urlencode(query)}")
                assert blocked_items.status == 403
                assert blocked_items.json() == {"detail": words.NO_KNOWN_PROJECT}

            bad_metric = await look_phone.get("/api/week/items?metric=nope")
            assert bad_metric.status == 422
        finally:
            await look_phone.leave()
            await answer_phone.leave()
            await all_phone.leave()


def test_night_lifecycle_events_and_no_git_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_env(tmp_path, monkeypatch)
    repo = _make_repo(tmp_path / "repo")
    plain = tmp_path / "plain"
    plain.mkdir()
    app = _make_app(tmp_path)

    with TestClient(app, client=_LOCAL) as client:
        client.headers.update(_HEADERS)
        runner: ApiNightRunner = app.state.night_runner
        runner.probe = _probe()
        _seed_codex_ready(app, monkeypatch)

        with client.websocket_connect("/ws/events", headers=_HEADERS) as ws:
            non_git = client.post(
                "/api/night/tasks",
                json={"project": str(plain), "prompt": "Should fail"},
            )
            assert non_git.status_code == 409
            assert non_git.json() == {"detail": words.NIGHT_NEEDS_GIT}

            first = client.post(
                "/api/night/tasks",
                json={"project": str(repo), "prompt": "First task", "source": "composer"},
            )
            assert first.status_code == 200
            ev1 = ws.receive_json()
            assert ev1["type"] == "night_updated"
            assert "report_json" not in ev1["shift"]

            second = client.post(
                "/api/night/tasks",
                json={
                    "project": str(repo),
                    "prompt": "Second task",
                    "source": "issue",
                    "source_ref": "repo#42",
                    "sandbox_policy": "workspace",
                },
            )
            assert second.status_code == 200
            ev2 = ws.receive_json()
            assert ev2["type"] == "night_updated"

            bad_sandbox = client.post(
                "/api/night/tasks",
                json={
                    "project": str(repo),
                    "prompt": "Unsafe",
                    "sandbox_policy": "unrestricted",
                },
            )
            assert bad_sandbox.status_code == 422

            plan_before = client.get("/api/night/plan").json()
            t1_id, t2_id = first.json()["id"], second.json()["id"]
            reordered = client.post("/api/night/plan/reorder", json={"ids": [t2_id, t1_id]})
            assert reordered.status_code == 200
            assert [item["id"] for item in reordered.json()["items"]] == [t2_id, t1_id]
            assert reordered.json()["plan_hash"] != plan_before["plan_hash"]
            assert ws.receive_json()["type"] == "night_updated"

            assert client.patch("/api/night/settings", json={"morning_hour": 24}).status_code == 422
            assert client.patch("/api/night/settings", json={"disk_floor_gb": 0.5}).status_code == 422
            assert client.patch("/api/night/settings", json={"morning_hour": True}).status_code == 422
            settings = client.patch(
                "/api/night/settings",
                json={"morning_hour": 8, "disk_floor_gb": 6.5, "only_when_idle": True},
            )
            assert settings.status_code == 200
            assert settings.json()["morning_hour"] == 8
            assert settings.json()["disk_floor_gb"] == 6.5
            assert settings.json()["only_when_idle"] is True
            assert ws.receive_json()["type"] == "night_updated"

            deleted = client.delete(f"/api/night/tasks/{t1_id}")
            assert deleted.status_code == 200
            assert ws.receive_json()["type"] == "night_updated"
            assert client.delete(f"/api/night/tasks/{t1_id}").status_code == 404

            def _forbid_git(*_args: Any, **_kwargs: Any) -> Any:
                raise AssertionError("GET /api/night must not probe Git")

            monkeypatch.setattr(git_work, "project_of", _forbid_git)
            assert client.get("/api/night").status_code == 200

            stale = client.post("/api/night/start", json={"plan_hash": "stale-hash"})
            assert stale.status_code == 409
            assert stale.json()["detail"] == words.NIGHT_PLAN_CHANGED
            fresh_hash = stale.json()["plan_hash"]

            runner.probe = _probe(
                batt="Now drawing from 'Battery Power'\n -InternalBattery-0\t72%; discharging"
            )
            blocked = client.post("/api/night/start", json={"plan_hash": fresh_hash})
            assert blocked.status_code == 409
            assert "72%" in blocked.json()["detail"]

            runner.probe = _probe()
            started_ev = asyncio.Event()
            release_ev = asyncio.Event()

            async def fake_start(shift_id: str | None = None) -> None:
                started_ev.set()
                try:
                    await release_ev.wait()
                finally:
                    runner._current_shift_id = None
                    runner._shift_task = None

            real_start = runner.start
            monkeypatch.setattr(runner, "start", fake_start)
            assert client.post("/api/night/start", json={"plan_hash": fresh_hash}).status_code == 200
            assert client.portal is not None
            client.portal.call(started_ev.wait)
            assert client.get("/api/status").json()["night_keep_awake"] is True

            paused = client.post("/api/night/pause")
            assert paused.status_code == 200
            assert paused.json()["status"] == "paused"
            assert client.get("/api/status").json()["night_keep_awake"] is False

            stopped = client.post("/api/night/stop")
            assert stopped.status_code == 200
            assert stopped.json()["status"] == "stopping"
            assert client.get("/api/status").json()["night_keep_awake"] is False

            client.portal.call(release_ev.set)
            monkeypatch.setattr(runner, "start", real_start)

            shift_id = paused.json()["shift"]["id"]

            async def seed_report() -> None:
                await app.state.night_store.update_shift(
                    shift_id,
                    state="completed",
                    ended_at="2026-12-27T05:12:00Z",
                    report_json={
                        "shift_id": shift_id,
                        "is_unread": True,
                        "ended_at": "2026-12-27T05:12:00Z",
                        "stop_reason": None,
                        "ready": [],
                        "needs_you": [],
                        "not_done": [],
                        "cost": {
                            "duration_seconds": 120,
                            "local_tasks": 1,
                            "estimated_usd": 0.0,
                            "by_agent": [],
                        },
                    },
                    report_seen=False,
                )

            client.portal.call(seed_report)
            report = client.get("/api/night/report")
            assert report.status_code == 200
            assert report.json()["is_unread"] is True
            assert client.get("/api/night").json()["last_report"]["is_unread"] is True

            seen = client.post("/api/night/report/seen", json={"shift_id": shift_id})
            assert seen.status_code == 200
            assert seen.json() == {"seen": True, "shift_id": shift_id}
            assert client.get("/api/night/report").json()["is_unread"] is False
            assert client.get("/api/night").json()["last_report"]["is_unread"] is False


async def test_start_serializes_concurrent_edits_and_reserves_shift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_env(tmp_path, monkeypatch)
    repo = _make_repo(tmp_path / "repo")
    app = _make_app(tmp_path)

    async with (
        asyncio.timeout(30),
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=_LOCAL),
            base_url="http://mac",
            headers=_HEADERS,
        ) as client,
    ):
        _seed_codex_ready(app, monkeypatch)
        runner: ApiNightRunner = app.state.night_runner
        store: NightStore = app.state.night_store
        t1 = (
            await client.post(
                "/api/night/tasks", json={"project": str(repo), "prompt": "Approved task"}
            )
        ).json()
        plan = (await client.get("/api/night/plan")).json()
        shift_id = t1["shift_id"]

        loop = asyncio.get_running_loop()
        in_probe = asyncio.Event()
        release_probe = threading.Event()
        real_check = _probe().check

        def gated_check(**kwargs: Any) -> Any:
            loop.call_soon_threadsafe(in_probe.set)
            release_probe.wait(timeout=5.0)
            return real_check(**kwargs)

        runner.probe = _probe()
        monkeypatch.setattr(runner.probe, "check", gated_check)
        launched: list[str] = []
        release_launch = asyncio.Event()

        async def record_launch(sid: str, task: Any) -> None:
            launched.append(str(task["id"]))
            await release_launch.wait()
            await store.update_task(str(task["id"]), state="ready")
            return None

        monkeypatch.setattr(runner, "_launch_task", record_launch)
        start_req = asyncio.create_task(
            client.post("/api/night/start", json={"plan_hash": plan["plan_hash"]})
        )
        await in_probe.wait()

        add_req = asyncio.create_task(
            client.post("/api/night/tasks", json={"project": str(repo), "prompt": "Late task"})
        )
        del_req = asyncio.create_task(client.delete(f"/api/night/tasks/{t1['id']}"))
        reorder_req = asyncio.create_task(
            client.post("/api/night/plan/reorder", json={"ids": [t1["id"]]})
        )
        settings_req = asyncio.create_task(
            client.patch("/api/night/settings", json={"morning_hour": 9})
        )
        await asyncio.sleep(0.05)
        release_probe.set()

        start_res, add_res, del_res, reorder_res, settings_res = await asyncio.gather(
            start_req, add_req, del_req, reorder_req, settings_req
        )
        assert start_res.status_code == 200
        assert add_res.status_code == 200
        assert add_res.json()["shift_id"] != shift_id
        assert del_res.status_code == 409
        assert reorder_res.status_code == 409
        assert settings_res.status_code == 409

        night_task = app.state.night_task
        release_launch.set()
        if night_task is not None:
            await night_task
        assert launched == [t1["id"]]
        shift_after = await store.get_shift(shift_id)
        assert shift_after is not None and shift_after["state"] == "completed"


async def test_stop_and_pause_honor_reserved_start_and_never_overwrite_completed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_env(tmp_path, monkeypatch)
    repo = _make_repo(tmp_path / "repo")
    app = _make_app(tmp_path)

    async with (
        asyncio.timeout(30),
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=_LOCAL),
            base_url="http://mac",
            headers=_HEADERS,
        ) as client,
    ):
        _seed_codex_ready(app, monkeypatch)
        runner: ApiNightRunner = app.state.night_runner
        store: NightStore = app.state.night_store
        runner.probe = _probe()

        t1 = (
            await client.post("/api/night/tasks", json={"project": str(repo), "prompt": "Task 1"})
        ).json()
        plan = (await client.get("/api/night/plan")).json()
        shift_id = t1["shift_id"]
        launched: list[str] = []

        async def record_launch(sid: str, task: Any) -> None:
            launched.append(str(task["id"]))
            return None

        # Hold NightRunner.start at its first get_shift call so stop arrives before line 1261.
        real_get_shift = store.get_shift
        entered_get_shift = asyncio.Event()
        release_get_shift = asyncio.Event()
        hold_once = [True]

        async def delayed_get_shift(sid: str) -> dict[str, Any] | None:
            if (
                hold_once[0]
                and sid == shift_id
                and asyncio.current_task() is app.state.night_task
            ):
                hold_once[0] = False
                entered_get_shift.set()
                await release_get_shift.wait()
            return await real_get_shift(sid)

        monkeypatch.setattr(runner, "_launch_task", record_launch)
        monkeypatch.setattr(store, "get_shift", delayed_get_shift)
        start_res = await client.post("/api/night/start", json={"plan_hash": plan["plan_hash"]})
        assert start_res.status_code == 200
        night_task = app.state.night_task
        await entered_get_shift.wait()
        stop_res = await client.post("/api/night/stop")
        assert stop_res.status_code == 200
        assert stop_res.json()["status"] == "stopping"
        release_get_shift.set()
        monkeypatch.setattr(store, "get_shift", real_get_shift)
        if night_task is not None:
            await night_task

        stopped_shift = await store.get_shift(shift_id)
        assert stopped_shift is not None and stopped_shift["state"] == "stopped"
        assert launched == []

        # Completed shifts must never be overwritten by pause() or stop().
        await store.update_shift(
            shift_id,
            state="completed",
            ended_at="2026-12-27T06:00:00Z",
            stop_reason="Finished cleanly.",
        )
        runner._current_shift_id = shift_id
        await runner.pause()
        await runner.stop()
        runner._current_shift_id = None
        after = await store.get_shift(shift_id)
        assert after is not None
        assert after["state"] == "completed"
        assert after["ended_at"] == "2026-12-27T06:00:00Z"
        assert after["stop_reason"] == "Finished cleanly."


async def test_disk_paused_exposed_and_cleared_on_explicit_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_env(tmp_path, monkeypatch)
    repo = _make_repo(tmp_path / "repo")
    app = _make_app(tmp_path)

    async with (
        asyncio.timeout(30),
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=_LOCAL),
            base_url="http://mac",
            headers=_HEADERS,
        ) as client,
    ):
        _seed_codex_ready(app, monkeypatch)
        runner: ApiNightRunner = app.state.night_runner
        store: NightStore = app.state.night_store
        t1 = (
            await client.post("/api/night/tasks", json={"project": str(repo), "prompt": "Disk task"})
        ).json()
        run = await store.start_task_run(t1["id"], state="queued")
        await store.set_disk_paused(True, run_id=run["run_id"], task_id=t1["id"], reason="Full")
        assert (await client.get("/api/night")).json()["disk_paused"] is True

        plan = (await client.get("/api/night/plan")).json()
        runner.probe = _probe(disk_gb=2.0)
        low_res = await client.post("/api/night/start", json={"plan_hash": plan["plan_hash"]})
        assert low_res.status_code == 409
        assert await store.get_disk_paused() is True

        async def finish_task(sid: str, task: Any) -> None:
            await store.update_task(str(task["id"]), state="ready")
            return None

        monkeypatch.setattr(runner, "_launch_task", finish_task)
        runner.probe = _probe(disk_gb=42.0)
        ok_res = await client.post("/api/night/start", json={"plan_hash": plan["plan_hash"]})
        assert ok_res.status_code == 200
        assert await store.get_disk_paused() is False
        events = await store.list_journal_events(run_id=run["run_id"], task_id=t1["id"])
        assert any(event["event_kind"] == "disk_resumed" for event in events)
        if app.state.night_task is not None:
            await app.state.night_task


async def test_no_fitting_tasks_refused_and_waits_tasks_stay_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_env(tmp_path, monkeypatch)
    repo = _make_repo(tmp_path / "repo")
    app = _make_app(tmp_path)

    async with (
        asyncio.timeout(30),
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=_LOCAL),
            base_url="http://mac",
            headers=_HEADERS,
        ) as client,
    ):
        runner: ApiNightRunner = app.state.night_runner
        store: NightStore = app.state.night_store
        # No agents and low memory: must return wait reason, never misleading NIGHT_LOW_MEMORY.
        runner.probe = _probe(mem_avail=1.0)
        t1 = (
            await client.post("/api/night/tasks", json={"project": str(repo), "prompt": "Wait only"})
        ).json()
        plan_empty = (await client.get("/api/night/plan")).json()
        assert plan_empty["items"][0]["assigned_agent"] is None
        refused = await client.post("/api/night/start", json={"plan_hash": plan_empty["plan_hash"]})
        assert refused.status_code == 409
        assert refused.json()["detail"] == words.NIGHT_WAIT_NO_AGENT

        # Add a fitting Codex task and a pinned exhausted Claude task (waits comes first).
        catalog = app.state.agent.agents
        resets = datetime.now(UTC) + timedelta(days=3)
        now_ts = datetime.now(UTC).timestamp()
        catalog.pacer.saw("codex", [{"name": "Week", "used": 0.1, "resets_at": resets.timestamp()}], now_ts)
        catalog.pacer.saw("claude", [{"name": "Week", "used": 1.0, "resets_at": resets.timestamp()}], now_ts)
        monkeypatch.setattr(
            catalog,
            "infos",
            lambda: [
                AgentInfo(
                    id="codex",
                    name="Codex",
                    state="ready",
                    usage=[AgentUsage(name="Week", used=0.1, resets_at=resets.timestamp())],
                ),
                AgentInfo(
                    id="claude",
                    name="Claude Code",
                    state="ready",
                    usage=[AgentUsage(name="Week", used=1.0, resets_at=resets.timestamp())],
                ),
            ],
        )
        runner.probe = _probe(mem_avail=16.0)
        await store.update_task(t1["id"], preferred_agent="claude")
        t2 = (
            await client.post(
                "/api/night/tasks",
                json={"project": str(repo), "prompt": "Fits Codex", "preferred_agent": "codex"},
            )
        ).json()
        plan_mixed = (await client.get("/api/night/plan")).json()
        by_id = {item["id"]: item for item in plan_mixed["items"]}
        assert by_id[t1["id"]]["fit"] == "waits"
        assert by_id[t2["id"]]["fit"] == "fits"

        launched: list[str] = []

        async def record_launch(self: Any, sid: str, task: Any) -> None:
            launched.append(str(task["id"]))
            await store.update_task(str(task["id"]), state="ready")
            return None

        monkeypatch.setattr(NightRunner, "_launch_task", record_launch)
        started = await client.post("/api/night/start", json={"plan_hash": plan_mixed["plan_hash"]})
        assert started.status_code == 200
        if app.state.night_task is not None:
            await app.state.night_task

        assert launched == [t2["id"]]
        t1_after = await store.get_task(t1["id"])
        t2_after = await store.get_task(t2["id"])
        assert t1_after is not None and t1_after["state"] == "waiting"
        assert t2_after is not None and t2_after["state"] == "ready"
        shift_after = await store.get_shift(t1["shift_id"])
        assert shift_after is not None and shift_after["state"] == "paused"
        assert shift_after["report_json"] is not None


async def test_startup_recovery_runs_in_background_and_reconciles_shift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_env(tmp_path, monkeypatch)
    repo = _make_repo(tmp_path / "repo")
    db_path = tmp_path / "home" / "recover.db"
    db = Database(db_path)
    await db.init()
    seed_store = NightStore(db)
    shift = await seed_store.create_shift(state="working")
    t1 = await seed_store.add_task(
        project=str(repo),
        prompt="Task 1",
        shift_id=shift["id"],
        assigned_agent="codex",
    )
    await seed_store.update_task(t1["id"], state="ready")

    # Stale working shift with only terminal tasks reconciles to completed with a report.
    app = _make_app(tmp_path, db=db)
    async with asyncio.timeout(30), app.router.lifespan_context(app):
        if app.state.night_recovery_task is not None:
            await app.state.night_recovery_task
        reconciled = await app.state.night_store.get_shift(shift["id"])
        assert reconciled is not None
        assert reconciled["state"] == "completed"
        assert reconciled["report_json"] is not None

    # Stale working shift with open run + queued task finishes without blocking lifespan.
    db2 = Database(tmp_path / "home" / "recover2.db")
    await db2.init()
    store2 = NightStore(db2)
    shift2 = await store2.create_shift(state="working")
    t_run = await store2.add_task(
        project=str(repo),
        prompt="Open task",
        shift_id=shift2["id"],
        assigned_agent="codex",
    )
    t_queued = await store2.add_task(
        project=str(repo),
        prompt="Queued task",
        shift_id=shift2["id"],
        assigned_agent="codex",
    )
    await store2.start_task_run(t_run["id"], state="running")
    app2 = _make_app(tmp_path, db=db2)
    app2_launched: list[str] = []

    async def fake_recover(self: Any, *, wait: bool = True) -> Any:
        await self.store.update_task(t_run["id"], state="ready")
        return None

    async def fake_launch(self: Any, sid: str, task: Any) -> None:
        app2_launched.append(str(task["id"]))
        await self.store.update_task(str(task["id"]), state="ready")
        return None

    monkeypatch.setattr(ApiNightRunner, "recover", fake_recover)
    monkeypatch.setattr(NightRunner, "_launch_task", fake_launch)
    monkeypatch.setattr("hypergravity_server.night_api.PowerProbe", _probe)
    monkeypatch.setattr("hypergravity_server.main.PowerProbe", _probe)

    async with asyncio.timeout(30), app2.router.lifespan_context(app2):
        # Lifespan yields before recovery finishes.
        if app2.state.night_recovery_task is not None:
            await app2.state.night_recovery_task
        if app2.state.night_task is not None:
            await app2.state.night_task
        done_shift = await app2.state.night_store.get_shift(shift2["id"])
        assert app2_launched == [t_queued["id"]]
        assert done_shift is not None
        assert done_shift["state"] == "completed"
        assert done_shift["report_json"] is not None


def test_add_always_allowed_validation_and_secret_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_env(tmp_path, monkeypatch)
    repo = _make_repo(tmp_path / "repo")
    env_secret = "custom-local-env-token-xyzzy"
    (repo / ".env").write_text(f"MY_SECRET={env_secret}\n", encoding="utf-8")
    app = _make_app(tmp_path)

    with TestClient(app, client=_LOCAL) as client:
        client.headers.update(_HEADERS)
        ok = client.patch(
            "/api/project",
            params={"path": str(repo)},
            json={"add_always_allowed": ["npm test", "pytest -q", "npm test"]},
        )
        assert ok.status_code == 200
        assert ok.json()["always_allowed"] == ["npm test", "pytest -q"]

        for bad in (
            "",
            "   ",
            " npm test",
            "npm test ",
            "npm test\nrm -rf /",
            "npm test\rls",
            "x" * 201,
            "API_KEY=sk_live_1234567890abcdef curl https://example.com",
            "echo (hidden: API_KEY)",
        ):
            res = client.patch(
                "/api/project",
                params={"path": str(repo)},
                json={"add_always_allowed": [bad]},
            )
            assert res.status_code == 422, bad

        # Secret matching a live .env value is rejected before reaching SQLite or GET /api/project.
        env_res = client.patch(
            "/api/project",
            params={"path": str(repo)},
            json={"add_always_allowed": [f"echo {env_secret}"]},
        )
        assert env_res.status_code == 409
        assert env_res.json()["detail"] == words.ALWAYS_ALLOWED_HAS_SECRET

        fetched = client.get("/api/project", params={"path": str(repo)}).json()
        assert fetched["always_allowed"] == ["npm test", "pytest -q"]
        assert env_secret not in str(fetched)

        second = client.patch(
            "/api/project",
            params={"path": str(repo)},
            json={
                "no_longer_allowed": ["pytest -q"],
                "add_always_allowed": ["npm test", "ruff check ."],
            },
        )
        assert second.status_code == 200
        assert second.json()["always_allowed"] == ["npm test", "ruff check ."]

        assert ProjectChange(add_always_allowed=["npm run build"]).add_always_allowed == [
            "npm run build"
        ]
        assert client.portal is not None
        with pytest.raises(CheckProblem):
            client.portal.call(
                app.state.work.projects.change,
                str(repo),
                ProjectChange.model_construct(add_always_allowed=[f"echo {env_secret}"]),
            )


async def test_work_keeper_records_run_spans_excluding_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _configure_env(tmp_path, monkeypatch)
    repo = _make_repo(tmp_path / "repo")
    db = Database(tmp_path / "spans.db")
    await db.init()
    runner = AgentRunner(
        db=db,
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    clock = [0.0]
    monkeypatch.setattr(
        work_keeper,
        "time",
        SimpleNamespace(monotonic=lambda: clock[0], time=real_time.time),
    )

    class _NoEngine:
        is_there = False
        on_change: Callable[[str], None] = lambda _folder: None

        async def watch(self, _folders: list[str]) -> None:
            return None

        async def close(self) -> None:
            return None

    keeper = WorkKeeper(runner, _NoEngine(), Projects(db))  # type: ignore[arg-type]
    try:
        session = await db.create_session(
            title="Span test",
            workspace_path=str(repo),
            agent_id="claude",
            model_id="default",
        )
        # Case 1: overlapping waits (10..30 and 20..40 => 30s union) inside 50s monotonic run,
        # with a 7205s wall-clock ISO gap simulating macOS sleep.
        clock[0] = 0.0
        await keeper.before_message(session, begins_run=True)
        ap = ApprovalRequest(
            id="ap-1",
            session_id=session.id,
            tool_call_id="tc-1",
            tool_name="run_command",
            summary="Run tests",
            arguments_json="{}",
            command="pytest",
            sandboxed=True,
            created_at="2026-12-26T00:00:10Z",
        )
        await db.create_approval(ap)
        runner.approvals.register(ap, run_id="r-1")
        clock[0] = 10.0
        await runner.broadcaster.broadcast(
            session.id, {"type": "approval_required", "approval": ap.model_dump()}
        )

        q = UserQuestion(
            id="q-1",
            session_id=session.id,
            tool_call_id="tc-2",
            question="Proceed?",
            created_at="2026-12-26T00:00:20Z",
        )
        await db.create_question(q)
        runner.questions.register(q, run_id="r-1")
        clock[0] = 20.0
        await runner.broadcaster.broadcast(
            session.id, {"type": "question_required", "question": q.model_dump()}
        )
        clock[0] = 30.0
        assert (await runner.resolve_approval(ap.id, "approve")).ok
        clock[0] = 40.0
        assert (await runner.resolve_question(q.id, "yes")).ok
        clock[0] = 50.0
        await runner.broadcaster.broadcast(
            session.id,
            {
                "type": "status",
                "state": "idle",
                "last_run": LastRun(
                    outcome="completed",
                    started_at="2026-12-26T00:00:00Z",
                    ended_at="2026-12-26T02:00:05Z",
                ).model_dump(),
            },
        )
        await _drain_keeper(keeper)

        # Case 2: cancelled registered approval wait (110..120 => 10s) inside 30s span (100..130).
        clock[0] = 100.0
        await keeper.before_message(session, begins_run=True)
        ap2 = ap.model_copy(update={"id": "ap-2"})
        await db.create_approval(ap2)
        runner.approvals.register(ap2, run_id="r-2")
        clock[0] = 110.0
        await runner.broadcaster.broadcast(
            session.id, {"type": "approval_required", "approval": ap2.model_dump()}
        )
        clock[0] = 120.0
        await runner.broadcaster.broadcast(
            session.id, {"type": "approval_cancelled", "approval_id": "ap-2"}
        )
        clock[0] = 130.0
        await runner.broadcaster.broadcast(
            session.id,
            {
                "type": "status",
                "state": "idle",
                "last_run": LastRun(outcome="stopped").model_dump(),
            },
        )
        await _drain_keeper(keeper)

        rows = await _query_rows(db, "SELECT * FROM run_spans ORDER BY id ASC")
        assert len(rows) == 2
        assert rows[0]["session_id"] == session.id
        assert rows[0]["project"] == str(repo)
        assert rows[0]["agent_id"] == "claude"
        assert rows[0]["outcome"] == "completed"
        assert float(rows[0]["wait_seconds"]) == 20.0

        assert rows[1]["outcome"] == "stopped"
        assert float(rows[1]["wait_seconds"]) == 20.0

        # Case 3: DB write errors are logged and _settle still finishes.
        async def boom(**_kwargs: Any) -> int:
            raise sqlite3.OperationalError("disk busy")

        store = WeekStore(db)
        keeper._week_store = store
        monkeypatch.setattr(store, "record_run_span", boom)
        told_calls: list[str] = []
        real_tell = keeper.tell

        def spy_tell(sid: str) -> None:
            told_calls.append(sid)
            real_tell(sid)

        monkeypatch.setattr(keeper, "tell", spy_tell)
        clock[0] = 200.0
        with caplog.at_level(logging.WARNING, logger="hypergravity_server.work_keeper"):
            await keeper.before_message(session, begins_run=True)
            clock[0] = 205.0
            await runner.broadcaster.broadcast(
                session.id,
                {
                    "type": "status",
                    "state": "idle",
                    "last_run": LastRun(outcome="completed").model_dump(),
                },
            )
            await _drain_keeper(keeper)
        assert any("Could not record run span" in rec.message for rec in caplog.records)
        assert session.id in told_calls
    finally:
        await keeper.close()
        await runner.shutdown()


def test_project_rechecks_a_suggestion_before_saving(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_env(tmp_path, monkeypatch)
    repo = _make_repo(tmp_path / "repo")
    app = _make_app(tmp_path)
    with TestClient(app, client=_LOCAL) as client:
        client.headers.update(_HEADERS)
        params = {"path": str(repo)}
        (repo / "package.json").write_text('{"scripts":{"test":"git push"}}')
        for command in ("rm -rf dist && pytest", "npm test"):
            result = client.patch("/api/project", params=params, json={"add_always_allowed": [command]})
            assert result.status_code == 409
        assert not client.get("/api/project", params=params).json()["always_allowed"]


def test_queue_keeps_only_models_of_the_chosen_agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_env(tmp_path, monkeypatch)
    repo = _make_repo(tmp_path / "repo")
    app = _make_app(tmp_path)
    with TestClient(app, client=_LOCAL) as client:
        client.headers.update(_HEADERS)
        agent = AgentInfo(
            id="helper", name="Helper", kind="acp", state="ready",
            models=[AgentModel(id="fast", name="Fast")],
        )
        monkeypatch.setattr(app.state.agent.agents, "infos", lambda: [agent])
        body = {"project": str(repo), "prompt": "Check", "preferred_agent": "helper", "preferred_model": "fast"}
        wrong = client.post("/api/night/tasks", json={**body, "preferred_agent": "other"})
        assert wrong.status_code == 409
        result = client.post("/api/night/tasks", json=body)
        assert result.status_code == 200
        assert result.json()["preferred_model"] == "fast"
