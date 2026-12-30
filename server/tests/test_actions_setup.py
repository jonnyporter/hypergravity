"""Tests for actions, setup hooks, disk space API, and restart reconciliation."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from hypergravity_server import copy_setup, git_work, platform, words
from hypergravity_server.actions_api import register_actions_routes
from hypergravity_server.config import load_or_create_config
from hypergravity_server.db import Database
from hypergravity_server.engine import Engine, EngineGone, EngineProblem
from hypergravity_server.models import LastRun
from hypergravity_server.project_config import action_trust_hash, layout_trust_hash
from hypergravity_server.projects import Projects
from hypergravity_server.rights import route_scopes, verify_route_scopes
from hypergravity_server.work import Facts, Landed
from hypergravity_server.work_keeper import WorkKeeper
from hypergravity_server.work_projects import (
    UNVERIFIED_STARTED_PREFIX,
    Program,
    StopRequest,
    Stopped,
    WorkProjects,
)
from tests.phone import DoorPhone, Keys
from tests.test_channel import free_socket
from tests.test_server import MockLMStudioClient


def _git(folder: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=folder, check=True, capture_output=True, text=True
    ).stdout.strip()


def _make_repo(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    _git(folder, "init", "-q")
    (folder / "app.py").write_text("print('hi')\n", encoding="utf-8")
    (folder / ".gitignore").write_text(".env\nnotes.local\nnode_modules/\n", encoding="utf-8")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-qm", "First")
    return folder.resolve()


@pytest.fixture
def env_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    home = tmp_path / "home"
    home.mkdir()
    project = _make_repo(tmp_path / "project")
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text(
        "[user]\nname = Test\nemail = test@localhost\n[init]\ndefaultBranch = main\n"
        "[commit]\ngpgsign = false\n"
    )
    db_path = tmp_path / "state" / "hypergravity.db"
    cfg_path = tmp_path / "state" / "config.json"
    trash_dir = tmp_path / "trash"
    trash_dir.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(cfg_path))
    monkeypatch.setenv("HYPERGRAVITY_DB", str(db_path))
    monkeypatch.setenv("HYPERGRAVITY_TRASH", str(trash_dir))
    return project, db_path, cfg_path


@asynccontextmanager
async def _running_helper(
    project: Path, db_path: Path, cfg_path: Path
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient, int]]:
    from hypergravity_server.main import create_app

    config = load_or_create_config(cfg_path)
    config.default_workspace = str(project)
    listener = free_socket()
    models = MockLMStudioClient()
    models.base_url = "http://127.0.0.1:9"
    app = create_app(
        config=config,
        db=Database(db_path),
        lmstudio=models,
        enable_mdns=False,
        enable_wormhole=False,
        network=listener,
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://mac",
            headers={"Authorization": f"Bearer {config.token}"},
        ) as mac:
            yield app, mac, listener.getsockname()[1]


async def _pair(mac: httpx.AsyncClient, port: int, *, rights: str) -> tuple[Keys, DoorPhone]:
    res = await mac.post("/api/pairing", json={"kind": "phone", "rights": rights})
    assert res.status_code == 200, res.text
    keys = Keys.from_code(res.json()["pairing_uri"])
    phone = await DoorPhone.connect(keys, port, name=f"Phone-{rights}")
    assert (await phone.get("/api/devices/me")).status == 200
    return keys, phone


# Git Bash runs these lines on Windows, and would take a backslash for a sign of its own.
PYTHON = Path(sys.executable).as_posix()


def _kill_pid(pid: int) -> None:
    if sys.platform == "win32":
        return platform.kill_process_tree(pid)
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)
    with suppress(ProcessLookupError, PermissionError):
        os.kill(pid, signal.SIGKILL)


async def test_session_reports_only_prepared_folders(env_setup: tuple[Path, Path, Path]) -> None:
    project, db_path, cfg_path = env_setup
    (project / ".gitignore").write_text("node_modules/\nobjects/\n")
    _git(project, "commit", "-qam", "Ignore local packages")
    for name in ("node_modules", "objects", "untracked"):
        (project / name).mkdir()
        (project / name / "item").write_text("installed")
    (project / "node_modules/deep").mkdir()
    (project / "untracked/link").symlink_to(project)
    async with _running_helper(project, db_path, cfg_path) as (_, mac, _port):
        params = {"path": str(project)}
        for forbidden in ("untracked", "untracked/link", "../objects", "node_modules/.env"):
            response = await mac.patch("/api/project", params=params, json={"copy_folders": [forbidden]})
            assert response.is_error
        deep = await mac.patch("/api/project", params=params, json={"copy_folders": ["node_modules/deep"]})
        assert deep.status_code == 200 and deep.json()["copy_folders"] == ["node_modules/deep"], deep.text
        changed = await mac.patch("/api/project", params=params, json={"copy_folders": ["objects"]})
        assert changed.status_code == 200, changed.text
        assert changed.json()["copy_folders"] == ["objects"]
        made = await mac.post("/api/sessions", json={"workspace_path": str(project), "own_copy": True})
        assert made.status_code == 200, made.text
        folder = Path(made.json()["workspace_path"])
        assert (folder / "objects/item").read_text() == "installed"
        assert (folder / "node_modules/item").read_text() == "installed"
        assert not (folder / "untracked").exists()
        status = (await mac.get(f"/api/sessions/{made.json()['id']}/setup")).json()
        assert status["state"] == "ready"
        assert status["line"] == words.cloned_folders(["node_modules", "objects"])


def test_action_space_and_setup_route_scopes() -> None:
    app = FastAPI(openapi_url=None)

    async def _noop_auth() -> None:
        return None

    register_actions_routes(app, _noop_auth)
    verify_route_scopes(app)

    found = {
        f"{method} {route.path}": route_scopes(route)
        for route in app.routes
        for method in getattr(route, "methods", [])
    }
    assert found == {
        "GET /api/project/actions": ["look"],
        "POST /api/project/actions": ["mac_only"],
        "POST /api/project/actions/{action_id}/run": ["all"],
        "GET /api/project/space": ["look"],
        "POST /api/project/space/clear": ["all"],
        "GET /api/sessions/{session_id}/setup": ["look"],
        "POST /api/sessions/{session_id}/setup/retry": ["all"],
    }


async def test_phone_known_project_and_terminal_gates(
    env_setup: tuple[Path, Path, Path],
) -> None:
    project, db_path, cfg_path = env_setup
    unknown = _make_repo(project.parent / "unknown")
    sibling = _make_repo(project.parent / "project-other")
    async with _running_helper(project, db_path, cfg_path) as (app, mac, port):
        created = await mac.post(
            "/api/sessions",
            json={"workspace_path": str(project), "own_copy": True},
        )
        assert created.status_code == 200, created.text
        sid = created.json()["id"]

        keys_look, phone_look = await _pair(mac, port, rights="look")
        keys_all, phone_all = await _pair(mac, port, rights="all")
        try:
            # Known project works for look phone; unknown and sibling-prefix folders return 403.
            assert (await phone_look.get(f"/api/project/actions?path={project}")).status == 200
            assert (await phone_look.get(f"/api/project/space?path={project}")).status == 200
            assert (await phone_look.get(f"/api/sessions/{sid}/setup")).status == 200
            for forbidden in (unknown, sibling):
                for route in ("actions", "space"):
                    res = await phone_look.get(f"/api/project/{route}?path={forbidden}")
                    assert res.status == 403
                    assert res.json()["detail"] == words.NO_KNOWN_PROJECT

            # Adding actions is Mac-only even when a phone has all rights and terminal access.
            enabled = await mac.patch(f"/api/devices/{keys_all.id}", json={"allow_terminal": True})
            assert enabled.status_code == 200
            add_res = await phone_all.request(
                "POST",
                "/api/project/actions",
                json={"path": str(project), "name": "Hi", "command": "echo hi"},
            )
            assert add_res.status == 403
            assert add_res.json()["detail"] == "This can only be done on your computer."

            # Revoked phone gets TERMINAL_NOT_ALLOWED on run, clear, and setup retry.
            await mac.patch(f"/api/devices/{keys_all.id}", json={"allow_terminal": False})
            for method, route, payload in (
                ("POST", "/api/project/actions/dev/run", {"path": str(project)}),
                ("POST", "/api/project/space/clear", {"path": str(project), "folders": [], "confirm": True}),
                ("POST", f"/api/sessions/{sid}/setup/retry", {}),
            ):
                res = await phone_all.request(method, route, json=payload)
                assert res.status == 403
                assert res.json()["detail"] == words.TERMINAL_NOT_ALLOWED

            # Allowed phone still cannot touch an unknown project.
            await mac.patch(f"/api/devices/{keys_all.id}", json={"allow_terminal": True})
            unknown_run = await phone_all.request(
                "POST",
                "/api/project/actions/dev/run",
                json={"path": str(unknown)},
            )
            assert unknown_run.status == 403
            assert unknown_run.json()["detail"] == words.NO_KNOWN_PROJECT

            unknown_clear = await phone_all.request(
                "POST",
                "/api/project/space/clear",
                json={"path": str(unknown), "folders": [], "confirm": True},
            )
            assert unknown_clear.status == 403
            assert unknown_clear.json()["detail"] == words.NO_KNOWN_PROJECT

            retry_ok = await phone_all.request("POST", f"/api/sessions/{sid}/setup/retry", json={})
            assert retry_ok.status == 200
        finally:
            await phone_look.leave()
            await phone_all.leave()


async def test_actions_add_suggest_trust_scrub_and_default_env_mode(
    env_setup: tuple[Path, Path, Path],
) -> None:
    project, db_path, cfg_path = env_setup
    other = _make_repo(project.parent / "other-proj")
    secret = "action_secret_token_887766"
    (project / ".env").write_text(f"API_KEY={secret}\n", encoding="utf-8")
    (project / "package.json").write_text(
        json.dumps({"scripts": {"test": "echo ok", "dev": "echo dev"}}), encoding="utf-8"
    )
    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port):
        # Suggestions appear when t3.json is absent.
        suggested = await mac.get("/api/project/actions", params={"path": str(project)})
        assert suggested.status_code == 200
        body = suggested.json()
        assert body["source"] == "suggested"
        assert {item["name"] for item in body["actions"]} == {"test", "dev"}
        assert all(item["trusted"] is False for item in body["actions"])

        # Add writes t3.json without trusting the command.
        added = await mac.post(
            "/api/project/actions",
            json={
                "path": str(project),
                "name": "Echo Secret",
                "command": f"echo {secret}",
                "preview_url": "http://localhost:4100",
                "async": True,
                "stop_on_settle": True,
                "run_on_settle": True,
            },
        )
        assert added.status_code == 200, added.text
        created_action = added.json()
        assert created_action["trusted"] is False
        assert created_action["async"] is True
        assert created_action["stop_on_settle"] is True
        assert created_action["run_on_settle"] is True
        assert created_action["preview_url"] == "http://localhost:4100"
        t3_data = json.loads((project / "t3.json").read_text(encoding="utf-8"))
        assert t3_data["scripts"][0]["async"] is True
        assert t3_data["scripts"][0]["previewUrl"] == "http://localhost:4100"

        # Invalid previewUrl returns 400.
        bad_url = await mac.post(
            "/api/project/actions",
            json={
                "path": str(project),
                "name": "Bad",
                "command": "echo bad",
                "preview_url": "javascript:alert(1)",
            },
        )
        assert bad_url.status_code == 400

        # Foreground action refuses untrusted runs, runs once approved, and scrubs output.
        fg = (
            await mac.post(
                "/api/project/actions",
                json={"path": str(project), "name": "Print", "command": f"echo {secret}"},
            )
        ).json()
        assert (
            await mac.post(
                f"/api/project/actions/{fg['id']}/run",
                json={"path": str(project)},
            )
        ).status_code == 403
        assert (
            await mac.post(
                f"/api/project/actions/{fg['id']}/run",
                json={"path": str(project), "trust_hash": "wrong"},
            )
        ).status_code == 403
        ok = await mac.post(
            f"/api/project/actions/{fg['id']}/run",
            json={"path": str(project), "trust_hash": fg["trust_hash"]},
        )
        assert ok.status_code == 200
        assert ok.json()["status"] == "completed"
        assert secret not in ok.json()["output"]
        assert "(hidden: API_KEY)" in ok.json()["output"]

        # Stale trust_hash is refused even after the action was previously trusted.
        assert (
            await mac.post(
                f"/api/project/actions/{fg['id']}/run",
                json={"path": str(project), "trust_hash": "stale-hash"},
            )
        ).status_code == 403

        # Running against a session from another project returns 403.
        other_sid = (
            await mac.post("/api/sessions", json={"workspace_path": str(other)})
        ).json()["id"]
        cross = await mac.post(
            f"/api/project/actions/{fg['id']}/run",
            json={"path": str(project), "session_id": other_sid},
        )
        assert cross.status_code == 403

        # Modifying the script invalidates approval.
        t3_data = json.loads((project / "t3.json").read_text(encoding="utf-8"))
        t3_data["scripts"][1]["command"] = "echo changed"
        (project / "t3.json").write_text(json.dumps(t3_data), encoding="utf-8")
        assert (
            await mac.post(
                f"/api/project/actions/{fg['id']}/run",
                json={"path": str(project)},
            )
        ).status_code == 403

        # defaultThreadEnvMode is exposed as default_env_mode on GET /api/project.
        t3_data["defaultThreadEnvMode"] = "local"
        (project / "t3.json").write_text(json.dumps(t3_data), encoding="utf-8")
        pic_local = await mac.get("/api/project", params={"path": str(project)})
        assert pic_local.status_code == 200
        assert pic_local.json()["default_env_mode"] == "folder"
        t3_data["defaultThreadEnvMode"] = "worktree"
        (project / "t3.json").write_text(json.dumps(t3_data), encoding="utf-8")
        pic_copy = await mac.get("/api/project", params={"path": str(project)})
        assert pic_copy.json()["default_env_mode"] == "copy"

        # Malformed t3.json returns 409 on Add.
        (project / "t3.json").write_text("{broken", encoding="utf-8")
        bad_add = await mac.post(
            "/api/project/actions",
            json={"path": str(project), "name": "New", "command": "echo hi"},
        )
        assert bad_add.status_code == 409
        assert bad_add.json()["detail"] == words.BAD_T3_JSON


async def test_detached_action_survives_restart_and_reconciles(
    env_setup: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, db_path, cfg_path = env_setup
    cmd = f"{PYTHON} -c 'import time; time.sleep(60)'"
    (project / "t3.json").write_text(
        json.dumps(
            {
                "scripts": [
                    {
                        "name": "Dev",
                        "command": cmd,
                        "async": True,
                        "previewUrl": "http://localhost:5173",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    spawned_pid: int | None = None
    try:
        async with _running_helper(project, db_path, cfg_path) as (app, mac, _port):
            listed = (await mac.get("/api/project/actions", params={"path": str(project)})).json()
            dev = listed["actions"][0]
            ran = await mac.post(
                f"/api/project/actions/{dev['id']}/run",
                json={"path": str(project), "trust_hash": dev["trust_hash"]},
            )
            assert ran.status_code == 200, ran.text
            assert ran.json()["status"] == "running"
            running = ran.json()["running"]
            spawned_pid = int(running["pid"])
            fallback_started_at = str(running["started_at"])
            assert spawned_pid > 0
            assert fallback_started_at.startswith(UNVERIFIED_STARTED_PREFIX)

        # Process stays alive across helper restart.
        assert platform.is_process_alive(spawned_pid)

        engine_started_at = fallback_started_at.removeprefix(UNVERIFIED_STARTED_PREFIX)
        async with _running_helper(project, db_path, cfg_path) as (app2, mac2, _port2):
            # When the engine is unavailable, persisted rows stay active with a warning.
            async def _fail_strict(_projects: list[str] | None = None) -> list[Program]:
                raise EngineGone(words.NO_ENGINE)

            monkeypatch.setattr(app2.state.work.projects, "running_strict", _fail_strict)
            degraded = (await mac2.get("/api/project/actions", params={"path": str(project)})).json()
            assert words.ENGINE_UNAVAILABLE in degraded["warnings"]
            assert degraded["actions"][0]["running"]["pid"] == spawned_pid
            assert degraded["actions"][0]["running"]["ports"] == [5173]

            # When running_strict reports the process with its real OS started_at, the row is upgraded.
            async def _live_strict(_projects: list[str] | None = None) -> list[Program]:
                return [
                    Program(
                        pid=spawned_pid or 0,
                        started_at=engine_started_at,
                        seconds=42,
                        name="python3",
                        command=cmd,
                        folder=str(project),
                        project=str(project),
                        session=None,
                        ports=[5173],
                        cpu=0.1,
                        memory=1024,
                        is_agent=False,
                        is_left_over=False,
                        runs_away=False,
                    )
                ]

            monkeypatch.setattr(app2.state.work.projects, "running_strict", _live_strict)
            live = (await mac2.get("/api/project/actions", params={"path": str(project)})).json()
            assert live["warnings"] == []
            assert live["actions"][0]["running"] == {
                "pid": spawned_pid,
                "started_at": engine_started_at,
                "ports": [5173],
                "seconds": 42,
            }
            stored_after = await app2.state.db.list_running_actions(str(project))
            assert len(stored_after) == 1 and stored_after[0].started_at == engine_started_at

            # stop() with an unverified started_at resolves the engine started_at and ignores unknown PIDs.
            await app2.state.db.save_running_action(
                id=stored_after[0].id,
                project=str(project),
                session_id=None,
                folder=str(project),
                action_id=stored_after[0].action_id,
                name=stored_after[0].name,
                command=stored_after[0].command,
                preview_url=stored_after[0].preview_url,
                pid=spawned_pid,
                started_at=fallback_started_at,
                created_at=stored_after[0].created_at,
            )
            seen_stop: list[dict[str, Any]] = []

            class _StopEngine(Engine):
                @property
                def is_there(self) -> bool:
                    return True

                async def ask(self, what: str, **given: Any) -> dict[str, Any]:
                    if what == "stop":
                        seen_stop.append(given)
                        return {"has_ended": True, "name": "python3", "ports": []}
                    raise AssertionError(f"Unexpected ask: {what}")

                async def close(self) -> None:
                    return None

            orig_engine = app2.state.work.projects._engine
            app2.state.work.projects._engine = _StopEngine()
            try:
                fake_res = await app2.state.work.projects.stop(
                    StopRequest(pid=999999, started_at=f"{UNVERIFIED_STARTED_PREFIX}2026-12-26T00:00:00Z")
                )
                assert fake_res.line == words.HAD_ENDED
                assert seen_stop == []

                # A different process can later have this PID in the very same folder.
                reused = (await _live_strict())[0].model_copy(update={"started_at": "2099-01-01T00:00:00Z"})
                from hypergravity_server.work_projects import matches_launch
                assert not matches_launch(reused, str(project), fallback_started_at)
                stop_res = await app2.state.work.projects.stop(
                    StopRequest(pid=spawned_pid, started_at=fallback_started_at)
                )
                assert stop_res.has_ended is True
                assert seen_stop and seen_stop[0]["started_at"] == engine_started_at
                assert await app2.state.db.list_running_actions(str(project)) == []
            finally:
                app2.state.work.projects._engine = orig_engine

            # Re-running while helper stays alive reaps the child once killed (no zombie).
            ran2 = await mac2.post(
                f"/api/project/actions/{dev['id']}/run",
                json={"path": str(project)},
            )
            assert ran2.status_code == 200
            reaped_pid = int(ran2.json()["running"]["pid"])
            _kill_pid(reaped_pid)
            deadline = time.monotonic() + 3.0
            reaped = False
            while time.monotonic() < deadline:
                if not platform.is_process_alive(reaped_pid):
                    reaped = True
                    break
                await asyncio.sleep(0.02)
            assert reaped is True

            # When running_strict confirms a remaining row is gone, the row is pruned.
            async def _empty_strict(_projects: list[str] | None = None) -> list[Program]:
                return []

            monkeypatch.setattr(app2.state.work.projects, "running_strict", _empty_strict)
            gone = (await mac2.get("/api/project/actions", params={"path": str(project)})).json()
            assert gone["actions"][0]["running"] is None
            assert await app2.state.db.list_running_actions(str(project)) == []
    finally:
        if spawned_pid is not None:
            _kill_pid(spawned_pid)


async def test_space_scan_and_clear_routes(
    env_setup: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, db_path, cfg_path = env_setup
    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port):
        created = await mac.post(
            "/api/sessions",
            json={"workspace_path": str(project), "own_copy": True},
        )
        assert created.status_code == 200
        copy_path = Path(created.json()["workspace_path"])
        pkg_dir = copy_path / "node_modules" / "pkg"
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "index.js").write_bytes(b"x" * 2048)

        report = await mac.get("/api/project/space", params={"path": str(project)})
        assert report.status_code == 200
        data = report.json()
        assert data["copy_count"] == 1
        assert data["clearable_bytes"] >= 2048
        assert data["folders"][0]["copy"] == copy_path.name
        assert data["folders"][0]["path"] == "node_modules"
        assert data["folders"][0]["safe"] is True
        target = f"{copy_path.name}/node_modules"

        # confirm=false is refused.
        no_confirm = await mac.post(
            "/api/project/space/clear",
            json={"path": str(project), "folders": [target], "confirm": False},
        )
        assert no_confirm.status_code == 400

        # Engine failure refuses clearing with 409 ENGINE_UNAVAILABLE.
        async def _fail_strict(_projects: list[str] | None = None) -> list[Program]:
            raise EngineProblem("down")

        monkeypatch.setattr(app.state.work.projects, "running_strict", _fail_strict)
        unavailable = await mac.post(
            "/api/project/space/clear",
            json={"path": str(project), "folders": [target], "confirm": True},
        )
        assert unavailable.status_code == 409
        assert unavailable.json()["detail"] == words.ENGINE_UNAVAILABLE
        assert (copy_path / "node_modules").exists()

        # Succeeds when running_strict reports no active programs.
        async def _empty_strict(_projects: list[str] | None = None) -> list[Program]:
            return []

        monkeypatch.setattr(app.state.work.projects, "running_strict", _empty_strict)
        cleared = await mac.post(
            "/api/project/space/clear",
            json={"path": str(project), "folders": [target, "../escape"], "confirm": True},
        )
        assert cleared.status_code == 200
        assert cleared.json()["freed_bytes"] >= 2048
        assert cleared.json()["cleared"] == [target]
        assert len(cleared.json()["refused"]) == 1
        assert not (copy_path / "node_modules").exists()


async def test_running_strict_folders_and_stop_cleanup(
    env_setup: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, db_path, cfg_path = env_setup
    db = Database(db_path)
    await db.init()
    projects = Projects(db)
    await projects.start()

    class _FakeEngine(Engine):
        def __init__(self, *, there: bool) -> None:
            self._there = there
            self.calls: list[tuple[str, dict[str, Any]]] = []

        @property
        def is_there(self) -> bool:
            return self._there

        async def ask(self, what: str, **given: Any) -> dict[str, Any]:
            self.calls.append((what, given))
            if what == "stop":
                if self.stop_mode == "still":
                    return {"has_ended": False, "name": "dev", "ports": []}
                if self.stop_mode == "gone":
                    raise EngineProblem("gone", why="not_running")
                return {"has_ended": True, "name": "dev", "ports": []}
            raise EngineProblem("boom")

        async def close(self) -> None:
            return None

        stop_mode: str = "ended"

    class _FakeAgent:
        def __init__(self, database: Database) -> None:
            self.db = database

    class _FakeKeeper:
        def project_of(self, session: Any) -> str:
            return str(session.copy_of or session.workspace_path)

    standalone_dir = project.parent / "sessionless-dir"
    standalone_dir.mkdir()
    await db.save_running_action(
        id="r1",
        project=str(project),
        session_id=None,
        folder=str(standalone_dir),
        action_id="api",
        name="API",
        command="python3 api.py",
        pid=99991,
        started_at="2026-12-26T00:00:00Z",
    )

    absent = _FakeEngine(there=False)
    wp_absent = WorkProjects(_FakeAgent(db), absent, projects, _FakeKeeper())  # type: ignore[arg-type]
    with pytest.raises(EngineGone):
        await wp_absent.running_strict([str(project)])
    assert await wp_absent.running([str(project)]) == []

    failing = _FakeEngine(there=True)
    wp = WorkProjects(_FakeAgent(db), failing, projects, _FakeKeeper())  # type: ignore[arg-type]
    with pytest.raises(EngineProblem):
        await wp.running_strict([str(project)])
    assert await wp.running([str(project)]) == []

    folders = await wp._folders(None)
    assert str(standalone_dir) in folders

    # Failed stop leaves row intact.
    failing.stop_mode = "still"
    res_still = await wp.stop(StopRequest(pid=99991, started_at="2026-12-26T00:00:00Z"))
    assert res_still.has_ended is False
    assert await db.get_running_action("r1") is not None

    # Confirmed stop removes row.
    failing.stop_mode = "ended"
    res_ended = await wp.stop(StopRequest(pid=99991, started_at="2026-12-26T00:00:00Z"))
    assert res_ended.has_ended is True
    assert await db.get_running_action("r1") is None

    # not_running also clears stale row.
    await db.save_running_action(
        id="r2",
        project=str(project),
        session_id=None,
        folder=str(standalone_dir),
        action_id="api",
        name="API",
        command="python3 api.py",
        pid=99992,
        started_at="2026-12-26T00:01:00Z",
    )
    failing.stop_mode = "gone"
    res_gone = await wp.stop(StopRequest(pid=99992, started_at="2026-12-26T00:01:00Z"))
    assert res_gone.has_ended is True
    assert res_gone.line == words.HAD_ENDED
    assert await db.get_running_action("r2") is None


async def test_setup_hooks_on_create_retry_and_made_ready(
    env_setup: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, db_path, cfg_path = env_setup
    (project / ".env").write_text("TOKEN=copy_env_val\n", encoding="utf-8")
    (project / "notes.local").write_text("local notes\n", encoding="utf-8")
    (project / ".worktreeinclude").write_text("notes.local\n", encoding="utf-8")
    (project / "t3.json").write_text(
        json.dumps(
            {
                "worktreeLayout": {"remove": "echo should_not_trust_from_retry"},
                "scripts": [
                    {
                        "name": "Setup",
                        "command": "missing_setup_tool_xyz",
                        "runOnWorktreeCreate": True,
                    },
                    {
                        "name": "Settle",
                        "command": "echo settle",
                        "runOnSettle": True,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    _git(project, "add", ".worktreeinclude", "t3.json")
    _git(project, "commit", "-qm", "config")

    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port):
        created = await mac.post(
            "/api/sessions",
            json={"workspace_path": str(project), "own_copy": True},
        )
        assert created.status_code == 200
        sid = created.json()["id"]
        copy_path = Path(created.json()["workspace_path"])
        # .env and .worktreeinclude were both copied by copy_setup.run_after_make.
        assert (copy_path / ".env").read_text(encoding="utf-8") == "TOKEN=copy_env_val\n"
        assert (copy_path / "notes.local").read_text(encoding="utf-8") == "local notes\n"

        setup_hash = action_trust_hash(
            "missing_setup_tool_xyz",
            str(project),
            layout={"remove": "echo should_not_trust_from_retry"},
        )
        settle_hash = action_trust_hash(
            "echo settle",
            str(project),
            layout={"remove": "echo should_not_trust_from_retry"},
        )
        remove_hash = layout_trust_hash("remove", "echo should_not_trust_from_retry", str(project))

        pending = (await mac.get(f"/api/sessions/{sid}/setup")).json()["pending_commands"]
        assert pending == [{"command": "missing_setup_tool_xyz", "trust_hash": setup_hash, "preview_url": None}]
        stale = await mac.post(f"/api/sessions/{sid}/setup/retry", json={"trust_hashes": ["changed"]})
        assert stale.status_code == 403
        # Retry trusts only matching runOnWorktreeCreate hashes, keeping copy usable on failure.
        retried = await mac.post(
            f"/api/sessions/{sid}/setup/retry",
            json={"trust_hashes": [setup_hash, settle_hash, remove_hash]},
        )
        assert retried.status_code == 200
        body = retried.json()
        assert body["state"] == "failed"
        assert body["step"] == "Setup"
        assert any("missing_setup_tool_xyz" in item for item in body["missing"])
        assert copy_path.is_dir()

        prefs = app.state.projects.of(str(project))
        assert prefs.approved_actions == {"setup": setup_hash}
        assert prefs.approved_layout == {}

        fetched = await mac.get(f"/api/sessions/{sid}/setup")
        assert fetched.status_code == 200
        assert fetched.json()["state"] == "failed"
        assert fetched.json()["missing"] == body["missing"]
        log = await mac.get(f"/api/terminals/{body['terminal_id']}/log")
        assert log.status_code == 200 and "missing_setup_tool_xyz" in log.text
        assert "copy_env_val" not in log.text

        # WorkLander.made_ready routes recreated copies through copy_setup.run_after_make.
        calls: list[tuple[str, str, str]] = []
        real_run = copy_setup.run_after_make

        async def _spy_run(root: str, copy: str, **kwargs: Any) -> copy_setup.SetupRun:
            calls.append((root, copy, str(kwargs.get("session_id") or "")))
            return await real_run(root, copy, **kwargs)

        monkeypatch.setattr(copy_setup, "run_after_make", _spy_run)
        _git(project, "worktree", "remove", str(copy_path))
        session = await app.state.db.get_session(sid)
        assert session is not None
        plain_session = session.model_copy(update={"workspace_path": str(project)})
        ready = await app.state.work.lander.made_ready(plain_session)
        assert Path(ready.workspace_path).is_dir()
        assert calls == [(str(project), str(copy_path), sid)]


async def test_remove_copy_layout_hook_and_on_settled_wiring(
    env_setup: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, db_path, cfg_path = env_setup
    layout_marker = project.parent / "layout-removed.txt"
    settle_marker = project.parent / "settled.txt"
    remove_cmd = (
        f"{PYTHON} -c \"from pathlib import Path; import os; "
        f"Path({layout_marker.as_posix()!r}).write_text(os.environ['T3CODE_WORKTREE_PATH'])\""
    )
    settle_cmd = (
        f"{PYTHON} -c \"from pathlib import Path; import os; "
        f"Path({settle_marker.as_posix()!r}).open('a').write(os.environ['T3CODE_WORKTREE_PATH'] + '\\n')\""
    )
    (project / "t3.json").write_text(
        json.dumps(
            {
                "worktreeLayout": {"remove": remove_cmd},
                "scripts": [
                    {"name": "Dev", "command": "python3 dev.py", "stopOnSettle": True, "async": True},
                    {"name": "After", "command": settle_cmd, "runOnSettle": True},
                ],
            }
        ),
        encoding="utf-8",
    )
    _git(project, "add", "t3.json")
    _git(project, "commit", "-qm", "layout and settle")

    # Untrusted worktreeLayout.remove is skipped with a warning.
    copy_untrusted = Path(await git_work.make_copy(str(project), "untrusted"))
    removed_untrusted = await git_work.remove_copy(str(copy_untrusted), project_root=str(project))
    assert removed_untrusted is not None
    assert removed_untrusted.layout_warning is not None
    assert not layout_marker.exists()

    # Dirty copy skips worktreeLayout.remove even when trusted.
    remove_hash = layout_trust_hash("remove", remove_cmd, str(project))
    copy_dirty = Path(await git_work.make_copy(str(project), "dirty"))
    (copy_dirty / "app.py").write_text("dirty\n", encoding="utf-8")
    assert (
        await git_work.remove_copy(
            str(copy_dirty),
            has_landed=True,
            project_root=str(project),
            approved_layout={"remove": remove_hash},
        )
        is None
    )
    assert not layout_marker.exists()
    (copy_dirty / "app.py").write_text("print('hi')\n", encoding="utf-8")

    # Trusted worktreeLayout.remove runs with T3CODE_WORKTREE_PATH.
    removed_trusted = await git_work.remove_copy(
        str(copy_dirty),
        has_landed=True,
        project_root=str(project),
        approved_layout={"remove": remove_hash},
    )
    assert removed_trusted is not None
    assert removed_trusted.layout_warning is None
    assert layout_marker.read_text(encoding="utf-8") == str(copy_dirty.resolve())

    # WorkKeeper.run_on_settled scopes stopOnSettle by session_id + copy_path and gates runOnSettle.
    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port):
        created_a = (
            await mac.post("/api/sessions", json={"workspace_path": str(project), "own_copy": True})
        ).json()
        created_b = (
            await mac.post("/api/sessions", json={"workspace_path": str(project), "own_copy": True})
        ).json()
        sid_a, copy_a = created_a["id"], created_a["workspace_path"]
        sid_b, copy_b = created_b["id"], created_b["workspace_path"]

        await app.state.db.save_running_action(
            id="ra-a",
            project=str(project),
            session_id=sid_a,
            folder=copy_a,
            action_id="dev",
            name="Dev A",
            command="python3 dev.py",
            pid=11111,
            started_at="2026-12-26T00:00:01Z",
        )
        await app.state.db.save_running_action(
            id="ra-b",
            project=str(project),
            session_id=sid_b,
            folder=copy_b,
            action_id="dev",
            name="Dev B",
            command="python3 dev.py",
            pid=22222,
            started_at="2026-12-26T00:00:02Z",
        )
        await app.state.db.save_running_action(
            id="ra-wrong-folder",
            project=str(project),
            session_id=sid_a,
            folder=str(project),
            action_id="dev",
            name="Dev Root",
            command="python3 dev.py",
            pid=33333,
            started_at="2026-12-26T00:00:03Z",
        )

        stopped_pids: list[int] = []

        async def _fake_stop(req: StopRequest) -> Any:
            stopped_pids.append(req.pid)
            await app.state.db.delete_running_action_by_pid(req.pid, req.started_at)
            from hypergravity_server.work_projects import Stopped

            return Stopped(has_ended=True, line="stopped.")

        monkeypatch.setattr(app.state.work.projects, "stop", _fake_stop)

        # Untrusted runOnSettle is skipped; only (sid_a, copy_a) stops.
        first = await app.state.work.run_on_settled(
            sid_a, str(project), copy_a, landed_tip="tip-1"
        )
        assert first.stopped_pids == [11111]
        assert stopped_pids == [11111]
        assert first.skipped == ["after"]
        assert not settle_marker.exists()
        assert await app.state.db.get_running_action("ra-b") is not None
        assert await app.state.db.get_running_action("ra-wrong-folder") is not None

        # Same landed_tip does not run a second time.
        again = await app.state.work.run_on_settled(
            sid_a, str(project), copy_a, landed_tip="tip-1"
        )
        assert again.already_settled is True
        assert again.ran is False

        # Trusting runOnSettle allows it to run on a new tip via WorkKeeper._look_now transition.
        settle_hash = action_trust_hash(
            settle_cmd,
            str(project),
            layout={"remove": remove_cmd},
        )
        await app.state.projects.change(str(project), approved_actions={"after": settle_hash})
        record = app.state.work.record_of(sid_a)
        assert record is not None
        record.facts = Facts(
            is_repo=True,
            branch="feature",
            target="main",
            tip="tip-2",
            landed=Landed(state="open", tip="tip-2", is_complete=True),
        )
        keeper: WorkKeeper = app.state.work

        class _InMainEngine(Engine):
            @property
            def is_there(self) -> bool:
                return True

            async def ask(self, what: str, **given: Any) -> dict[str, Any]:
                return {
                    "is_repo": True,
                    "project": str(project),
                    "branch": "feature",
                    "is_own_folder": True,
                    "target": "main",
                    "target_tip": "tip-2",
                    "tip": "tip-2",
                    "tree": "tree-2",
                    "base": "tip-1",
                    "files": [{"path": "app.py"}],
                    "more_files": 0,
                    "added": 1,
                    "removed": 0,
                    "open_files": 0,
                    "commits": 1,
                    "ahead": 0,
                    "behind": 0,
                    "landed": {"state": "arrived", "tip": "tip-2", "lines": 1, "is_complete": True},
                }

            async def close(self) -> None:
                return None

        keeper._engine = _InMainEngine()
        await keeper._look_now(sid_a, update_read_first=False)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not settle_marker.exists():
            await asyncio.sleep(0.02)
        assert settle_marker.exists()
        assert settle_marker.read_text(encoding="utf-8").splitlines() == [copy_a]


async def test_remove_copy_preserves_ignored_files_and_rejects_failed_delete_hook(
    env_setup: tuple[Path, Path, Path],
) -> None:
    from hypergravity_server.main import _remove_session_files

    project, db_path, cfg_path = env_setup
    trash = Path(os.environ["HYPERGRAVITY_TRASH"])
    rm_hook = (
        f"{PYTHON} -c \"import os, shutil; shutil.rmtree(os.environ['T3CODE_WORKTREE_PATH'])\""
    )
    fail_rm_hook = (
        f"{PYTHON} -c \"import os, shutil, sys; "
        f"shutil.rmtree(os.environ['T3CODE_WORKTREE_PATH']); sys.exit(1)\""
    )

    # Case 1: ignored-only file with trusted rm hook moves to Trash before running the hook.
    (project / "t3.json").write_text(
        json.dumps({"worktreeLayout": {"remove": rm_hook}}), encoding="utf-8"
    )
    _git(project, "add", "t3.json")
    _git(project, "commit", "-qm", "rm hook")
    rm_hash = layout_trust_hash("remove", rm_hook, str(project))
    copy_keep = Path(await git_work.make_copy(str(project), "keepign"))
    (copy_keep / "notes.local").write_text("only here\n", encoding="utf-8")

    removed_keep = await git_work.remove_copy(
        str(copy_keep),
        has_landed=True,
        project_root=str(project),
        approved_layout={"remove": rm_hash},
    )
    assert removed_keep is not None
    assert removed_keep.only_there == "notes.local"
    assert removed_keep.in_trash is True
    assert removed_keep.layout_warning is not None
    assert (trash / copy_keep.name / "notes.local").read_text(encoding="utf-8") == "only here\n"

    # Case 2: failing hook that deleted the copy must not report success or copy_in_trash.
    (project / "t3.json").write_text(
        json.dumps({"worktreeLayout": {"remove": fail_rm_hook}}), encoding="utf-8"
    )
    _git(project, "commit", "-qam", "fail rm hook")
    fail_hash = layout_trust_hash("remove", fail_rm_hook, str(project))
    copy_fail = Path(await git_work.make_copy(str(project), "faildel"))
    assert (
        await git_work.remove_copy(
            str(copy_fail),
            has_landed=True,
            project_root=str(project),
            approved_layout={"remove": fail_hash},
        )
        is None
    )
    assert not copy_fail.exists()

    # Main helper reports copy_in_trash only when in_trash is True.
    async with _running_helper(project, db_path, cfg_path) as (app, _mac, _port):
        dummy_session = await app.state.db.create_session(
            title="Dummy",
            workspace_path=str(copy_fail),
            copy_of=str(project),
            agent_id="local",
            model_id="default",
        )
        kept, note = await _remove_session_files(
            dummy_session,
            app.state.agent,
            project_root=str(project),
            projects=app.state.projects,
        )
        assert kept is None and note is None


async def test_subdirectory_session_setup_and_stop_on_settle(
    env_setup: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, db_path, cfg_path = env_setup
    sub = project / "apps" / "web"
    sub.mkdir(parents=True)
    (sub / "index.js").write_text("console.log('web')\n", encoding="utf-8")
    (project / "notes.local").write_text("root include\n", encoding="utf-8")
    (project / ".worktreeinclude").write_text("notes.local\n", encoding="utf-8")
    marker = project.parent / "sub-setup-cwd.txt"
    setup_cmd = (
        f"{PYTHON} -c \"from pathlib import Path; import os; "
        f"Path({marker.as_posix()!r}).write_text(os.environ['T3CODE_PROJECT_ROOT'] + '|' + os.environ['T3CODE_WORKTREE_PATH'])\""
    )
    (project / "t3.json").write_text(
        json.dumps(
            {
                "scripts": [
                    {"name": "Setup", "command": setup_cmd, "runOnWorktreeCreate": True},
                    {"name": "Dev", "command": "python3 dev.py", "stopOnSettle": True, "async": True},
                ]
            }
        ),
        encoding="utf-8",
    )
    _git(project, "add", "apps/web/index.js", ".worktreeinclude", "t3.json")
    _git(project, "commit", "-qm", "subdir setup")

    setup_hash = action_trust_hash(setup_cmd, str(project))
    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port):
        await app.state.projects.change(str(project), approved_actions={"setup": setup_hash})
        created = await mac.post(
            "/api/sessions",
            json={"workspace_path": str(sub), "own_copy": True},
        )
        assert created.status_code == 200, created.text
        sid = created.json()["id"]
        sub_copy = Path(created.json()["workspace_path"])
        worktree_root = sub_copy.parents[1]
        assert (worktree_root / "notes.local").read_text(encoding="utf-8") == "root include\n"
        assert not (sub_copy / "notes.local").exists()
        assert marker.read_text(encoding="utf-8") == f"{project}|{worktree_root}"

        retried = await mac.post(f"/api/sessions/{sid}/setup/retry", json={})
        assert retried.status_code == 200
        assert retried.json()["state"] == "ready"
        assert retried.json()["copy_path"] == str(worktree_root)

        # Action started in copy/apps/web is still stopped when run_on_settled gets worktree_root.
        await app.state.db.save_running_action(
            id="sub-dev",
            project=str(project),
            session_id=sid,
            folder=str(sub_copy),
            action_id="dev",
            name="Dev",
            command="python3 dev.py",
            pid=44444,
            started_at="2026-12-26T00:00:01Z",
        )
        await app.state.db.save_running_action(
            id="root-dev",
            project=str(project),
            session_id=sid,
            folder=str(sub),
            action_id="dev",
            name="Dev Root",
            command="python3 dev.py",
            pid=55555,
            started_at="2026-12-26T00:00:02Z",
        )
        stopped: list[int] = []

        async def _fake_stop(req: StopRequest) -> Stopped:
            stopped.append(req.pid)
            await app.state.db.delete_running_action_by_pid(req.pid, req.started_at)
            return Stopped(has_ended=True, line="stopped.")

        monkeypatch.setattr(app.state.work.projects, "stop", _fake_stop)
        settled = await app.state.work.run_on_settled(
            sid, str(project), str(worktree_root), landed_tip="sub-tip-1"
        )
        assert settled.stopped_pids == [44444]
        assert stopped == [44444]
        assert await app.state.db.get_running_action("root-dev") is not None


async def test_foreground_action_scrubs_copy_and_new_env_and_reports_error(
    env_setup: tuple[Path, Path, Path],
) -> None:
    project, db_path, cfg_path = env_setup
    copy_secret = "copy_only_bare_token_991122"
    new_secret = "written_during_run_445566"
    write_and_print = (
        f"{PYTHON} -c \"import pathlib; "
        f"pathlib.Path('.env').write_text('NEW_KEY={new_secret}\\n'); "
        f"print('{copy_secret} {new_secret}')\""
    )
    (project / "t3.json").write_text(
        json.dumps(
            {
                "scripts": [
                    {"name": "Emit", "command": write_and_print},
                    {"name": "Missing", "command": "no_such_cmd_hg_test_999"},
                ]
            }
        ),
        encoding="utf-8",
    )
    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port):
        created = await mac.post(
            "/api/sessions",
            json={"workspace_path": str(project), "own_copy": True},
        )
        sid = created.json()["id"]
        copy_path = Path(created.json()["workspace_path"])
        (copy_path / ".env").write_text(f"COPY_KEY={copy_secret}\n", encoding="utf-8")

        listed = (await mac.get("/api/project/actions", params={"path": str(project)})).json()
        emit = next(item for item in listed["actions"] if item["id"] == "emit")
        ran = await mac.post(
            f"/api/project/actions/{emit['id']}/run",
            json={"path": str(project), "session_id": sid, "trust_hash": emit["trust_hash"]},
        )
        assert ran.status_code == 200
        out = ran.json()["output"]
        assert copy_secret not in out
        assert new_secret not in out
        assert "(hidden: COPY_KEY)" in out
        assert "(hidden: NEW_KEY)" in out

        # Spawn failure / timeout returns scrubbed error when stdout and stderr are empty.
        missing = next(item for item in listed["actions"] if item["id"] == "missing")
        failed = await mac.post(
            f"/api/project/actions/{missing['id']}/run",
            json={"path": str(project), "session_id": sid, "trust_hash": missing["trust_hash"]},
        )
        assert failed.status_code == 200
        assert failed.json()["status"] == "failed"
        assert failed.json()["output"]


async def test_folders_includes_orphan_and_soft_deleted_copies_before_seen(
    env_setup: tuple[Path, Path, Path],
) -> None:
    project, db_path, cfg_path = env_setup
    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port):
        orphan = Path(await git_work.make_copy(str(project), "orphan"))
        soft_created = await mac.post(
            "/api/sessions",
            json={"workspace_path": str(project), "own_copy": True},
        )
        soft_sid = soft_created.json()["id"]
        soft_copy = Path(soft_created.json()["workspace_path"])
        deleted = await mac.delete(f"/api/sessions/{soft_sid}?undo=true")
        assert deleted.status_code == 200
        task = app.state.pending_purges.pop(soft_sid)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

        app.state.work.projects._seen.clear()
        folders = await app.state.work.projects._folders([str(project)])
        assert str(orphan.resolve()) in folders
        assert str(soft_copy.resolve()) in folders


async def test_on_settled_malformed_and_stop_failure_semantics(
    env_setup: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, db_path, cfg_path = env_setup
    settle_marker = project.parent / "settle-count.txt"
    settle_cmd = (
        f"{PYTHON} -c \"from pathlib import Path; "
        f"Path({settle_marker.as_posix()!r}).open('a').write('ran\\n')\""
    )
    settle_hash = action_trust_hash(settle_cmd, str(project))
    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port):
        await app.state.projects.change(str(project), approved_actions={"after": settle_hash})
        created = (
            await mac.post("/api/sessions", json={"workspace_path": str(project), "own_copy": True})
        ).json()
        sid, copy_path = created["id"], created["workspace_path"]

        # Case A: malformed t3.json must not stamp settled_tip.
        (project / "t3.json").write_text("{broken", encoding="utf-8")
        bad = await app.state.work.run_on_settled(sid, str(project), copy_path, landed_tip="tip-m")
        assert bad.ran is False
        assert words.BAD_T3_JSON in bad.warnings
        row = await app.state.db.get_copy_setup_run(copy_path)
        assert row is None or row.settled_tip is None

        # Fix t3.json with both stopOnSettle and runOnSettle.
        (project / "t3.json").write_text(
            json.dumps(
                {
                    "scripts": [
                        {"name": "Dev", "command": "python3 dev.py", "stopOnSettle": True, "async": True},
                        {"name": "After", "command": settle_cmd, "runOnSettle": True},
                    ]
                }
            ),
            encoding="utf-8",
        )
        await app.state.db.save_running_action(
            id="ra-stop-fail",
            project=str(project),
            session_id=sid,
            folder=copy_path,
            action_id="dev",
            name="Dev",
            command="python3 dev.py",
            pid=77777,
            started_at="2026-12-26T00:00:01Z",
        )

        # Case B: failing stopOnSettle skips runOnSettle and leaves settled_tip unset.
        allow_stop = False

        async def _flaky_stop(req: StopRequest) -> Stopped:
            if not allow_stop:
                return Stopped(has_ended=False, line="still running.")
            await app.state.db.delete_running_action_by_pid(req.pid, req.started_at)
            return Stopped(has_ended=True, line="stopped.")

        monkeypatch.setattr(app.state.work.projects, "stop", _flaky_stop)
        failed_stop = await app.state.work.run_on_settled(
            sid, str(project), copy_path, landed_tip="tip-m"
        )
        assert failed_stop.errors
        assert not settle_marker.exists()
        row = await app.state.db.get_copy_setup_run(copy_path)
        assert row is None or row.settled_tip is None

        # Retrying once stop succeeds runs runOnSettle exactly once and stamps settled_tip.
        allow_stop = True
        ok = await app.state.work.run_on_settled(
            sid, str(project), copy_path, landed_tip="tip-m"
        )
        assert ok.stopped_pids == [77777]
        assert settle_marker.read_text(encoding="utf-8").splitlines() == ["ran"]
        row = await app.state.db.get_copy_setup_run(copy_path)
        assert row is not None and row.settled_tip == "tip-m"

        again = await app.state.work.run_on_settled(
            sid, str(project), copy_path, landed_tip="tip-m"
        )
        assert again.already_settled is True
        assert settle_marker.read_text(encoding="utf-8").splitlines() == ["ran"]


async def test_delete_session_cancels_async_setup_and_cleans_rows(
    env_setup: tuple[Path, Path, Path],
) -> None:
    project, db_path, cfg_path = env_setup
    started_flag = project.parent / "async-setup-started.txt"
    async_cmd = (
        f"{PYTHON} -c \"from pathlib import Path; import time; "
        f"Path({started_flag.as_posix()!r}).write_text('started'); time.sleep(30)\""
    )
    (project / "t3.json").write_text(
        json.dumps(
            {
                "scripts": [
                    {
                        "name": "Slow",
                        "command": async_cmd,
                        "runOnWorktreeCreate": True,
                        "async": True,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    slow_hash = action_trust_hash(async_cmd, str(project))
    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port):
        await app.state.projects.change(str(project), approved_actions={"slow": slow_hash})
        created = await mac.post(
            "/api/sessions",
            json={"workspace_path": str(project), "own_copy": True},
        )
        assert created.status_code == 200
        sid = created.json()["id"]
        copy_path = os.path.realpath(created.json()["workspace_path"])

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not started_flag.exists():
            await asyncio.sleep(0.02)
        assert started_flag.exists()
        assert sid in app.state.work._setup_tasks

        deleted = await mac.delete(f"/api/sessions/{sid}")
        assert deleted.status_code == 200
        assert sid not in app.state.work._setup_tasks
        assert await app.state.db.get_copy_setup_run(copy_path) is None
        assert await app.state.db.get_copy_setup_run_for_session(sid) is None
        assert copy_path not in app.state.work._settle_locks
