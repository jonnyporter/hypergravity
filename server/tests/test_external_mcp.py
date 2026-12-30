"""Tests for the external MCP loopback server, DB persistence, deny rules, and API routes."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from support.programs import private

from hypergravity_server import tools as tools_mod, words
from hypergravity_server.agents import bridge as bridge_mod, external_mcp as external_mcp_mod
from hypergravity_server.agents.claude_code import ClaudeCode, _in_rules
from hypergravity_server.agents.external_mcp import (
    EXTERNAL_MCP_TOOLS,
    mcp_json_path,
    mcp_token_path,
)
from hypergravity_server.callers import FROM_AN_AGENT, Callers
from hypergravity_server.config import ServerConfig, get_config_path, get_db_path
from hypergravity_server.db import Database
from hypergravity_server.git_run import GitProblem
from hypergravity_server.lifecycle import STARTED_BY_APP
from hypergravity_server.main import create_app
from hypergravity_server.models import SessionSummary
from hypergravity_server.work import Facts


def _init_repo(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=folder, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=folder, check=True)
    subprocess.run(["git", "config", "user.email", "test@localhost"], cwd=folder, check=True)
    (folder / "hello.txt").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=folder, check=True)
    subprocess.run(["git", "commit", "-qm", "First"], cwd=folder, check=True)
    return folder.resolve()


async def _raw_mcp(
    port: int,
    *,
    method: str = "POST",
    path: str = "/mcp",
    token: str | None = None,
    extra_headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
) -> tuple[int, str]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else b""
    headers = {"Content-Length": str(len(body)), "Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if extra_headers:
        headers.update(extra_headers)
    head = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n"
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(head.encode("utf-8") + body)
        await writer.drain()
        raw = await asyncio.wait_for(reader.read(), timeout=15.0)
    finally:
        writer.close()
    text = raw.decode("utf-8", errors="replace")
    first = text.splitlines()[0] if text else ""
    parts = first.split(" ", 2)
    code = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
    return code, text


def _sse_json(raw: str) -> dict[str, Any]:
    for line in raw.splitlines():
        if line.startswith("data: "):
            return json.loads(line[6:])
    raise AssertionError(f"No SSE data line in response: {raw!r}")


def _tool_result(raw: str) -> tuple[bool, dict[str, Any]]:
    reply = _sse_json(raw)
    result = reply["result"]
    text = result["content"][0]["text"]
    return bool(result.get("isError")), json.loads(text)


async def _call_tool(
    port: int,
    token: str,
    name: str,
    arguments: dict[str, Any],
) -> tuple[int, bool, dict[str, Any]]:
    code, raw = await _raw_mcp(
        port,
        token=token,
        payload={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    if code != 200:
        return code, True, {"raw": raw}
    is_error, data = _tool_result(raw)
    return code, is_error, data


async def _wait_for_pending(
    client: httpx.AsyncClient, request_kind: str
) -> dict[str, Any]:
    for _ in range(200):
        resp = await client.get("/api/pending")
        assert resp.status_code == 200
        for item in resp.json()["external_requests"]:
            if item["kind"] == request_kind:
                return item
        await asyncio.sleep(0.01)
    raise AssertionError(f"Timed out waiting for pending external request: {request_kind}")


class _FakeEngine:
    def __init__(self, output: str = "ok API_KEY=fake-secret-value-999 aB3dE5fG7hJ9kL1mN3pQ5") -> None:
        self.is_there = True
        self.output = output
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def ask(self, what: str, **given: Any) -> dict[str, Any]:
        self.calls.append((what, given))
        if what == "clash":
            return {"places": [], "whole_files": []}
        if what == "run_check":
            return {
                "check": given["check"],
                "name": given["name"],
                "state": "passed",
                "passed": 2,
                "failed": 0,
                "skipped": 0,
                "seconds": 0.1,
                "started_at": "2026-01-01T00:00:00Z",
                "ended_at": "2026-01-01T00:00:01Z",
                "tree": "abc123def456",
                "where": "copy",
                "output": self.output,
                "first_failure": self.output,
                "failures": [self.output],
            }
        if what == "save":
            return {
                "id": "cp-1",
                "title": given.get("label") or "Saved",
                "kind": "by_hand",
                "at": "2026-01-01T00:00:00Z",
                "branch": "main",
                "tree": "abc123",
                "files": 1,
            }
        raise AssertionError(f"Unexpected engine call: {what}")

    async def close(self) -> None:
        pass


async def test_mcp_settings_and_requests_persist() -> None:
    db_path = get_db_path()
    db = Database(db_path)
    await db.init()
    assert await db.get_mcp_enabled() is False
    assert await db.list_pending_external_mcp_requests() == []

    await db.set_mcp_enabled(True)
    created = await db.create_external_mcp_request(
        request_id="req-1",
        project_path="/tmp/demo",
        session_id=None,
        kind="ask_person",
        prompt="Use API_KEY=fake-secret-value-999?",
        options=["Yes", "No"],
        message=None,
    )
    assert created["session_id"] is None
    assert created["status"] == "pending"
    assert created["options"] == ["Yes", "No"]
    assert "fake-secret-value-999" not in created["prompt"]

    # Re-open from disk to prove persistence without synthetic sessions.
    reopened = Database(db_path)
    assert await reopened.get_mcp_enabled() is True
    pending = await reopened.list_pending_external_mcp_requests()
    assert [row["id"] for row in pending] == ["req-1"]

    claimed = await reopened.claim_external_mcp_request("req-1", status="answered", answer="Yes")
    assert claimed is not None and claimed["status"] == "answered" and claimed["answer"] == "Yes"
    assert await reopened.claim_external_mcp_request("req-1", status="answered", answer="No") is None
    assert await reopened.list_pending_external_mcp_requests() == []

    await reopened.create_external_mcp_request(
        request_id="req-2",
        project_path="/tmp/demo",
        session_id=None,
        kind="ask_person",
        prompt="Still waiting?",
    )
    assert await reopened.cancel_pending_external_mcp_requests() == 1
    cancelled = await reopened.get_external_mcp_request("req-2")
    assert cancelled is not None and cancelled["status"] == "cancelled"
    kept = await reopened.get_external_mcp_request("req-1")
    assert kept is not None and kept["status"] == "answered"


def test_claude_code_denies_mcp_token_and_mcp_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server import update_paths
    from hypergravity_server.config import get_db_path

    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(cfg_dir / "config.json"))
    expected = [
        str((cfg_dir / "config.json").resolve()),
        str((cfg_dir / "mcp-token").resolve()),
        str((cfg_dir / "mcp.json").resolve()),
        str((get_db_path().parent / "computer").resolve()),
    ]
    expected = [_in_rules(path) for path in expected]
    turn = SimpleNamespace(_runner=SimpleNamespace(tainted_by=lambda _sid: []), given_folder=lambda: None)
    claude = ClaudeCode("claude", {}, turn, None)  # type: ignore[arg-type]

    auto_session = SessionSummary(
        id="s1",
        title="Test",
        workspace_path=str(tmp_path),
        model_id="default",
        agent_id="claude",
        agent_mode="auto",
        sandbox_policy="workspace",
        created_at="",
        updated_at="",
    )
    args = claude._arguments(auto_session)
    settings = json.loads(args[args.index("--settings") + 1])
    deny = settings["permissions"]["deny"]
    assert deny[0] == f"Read(/{expected[0]})"
    for path in expected:
        assert f"Read(/{path})" in deny
        assert f"Edit(/{path})" in deny
    updates = [*map(_in_rules, sorted(map(str, update_paths.roots()))), *(_in_rules(p) + "*" for p in sorted(update_paths.shelves()))]
    assert "sandbox" not in settings
    assert args[args.index("--permission-mode") + 1] == "auto"

    for path in updates:
        assert f"Read(/{path}/**)" in deny
        assert f"Edit(/{path}/**)" in deny
    for mode, policy in (
        ("agent", "workspace"), ("agent", "unrestricted"), ("auto", "unrestricted"),
        ("auto", "read_only"), ("plan", "workspace"), ("ask", "workspace"),
    ):
        session = auto_session.model_copy(update={"agent_mode": mode, "sandbox_policy": policy})
        args = claude._arguments(session)
        other = json.loads(args[args.index("--settings") + 1])
        assert other["permissions"]["deny"] == deny
        assert "sandbox" not in other


async def test_mcp_toggle_files_modes_rotate_and_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = "admin-token-for-tests-12345"
    config = ServerConfig(token=token, default_workspace=str(tmp_path))
    db = Database(get_db_path())
    app = create_app(config=config, db=db, enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {token}"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        app.state.work.external_mcp._callers_factory = lambda _port: None

        status = (await client.get("/api/agents/mcp")).json()
        assert status == {
            "enabled": False,
            "port": None,
            "connected_clients": 0,
            "tools": list(EXTERNAL_MCP_TOOLS),
        }
        assert not mcp_token_path().exists()
        assert not mcp_json_path().exists()

        enabled_resp = await client.patch("/api/agents/mcp", json={"enabled": True})
        assert enabled_resp.status_code == 200
        assert enabled_resp.headers["cache-control"] == "no-store"
        enabled = enabled_resp.json()
        port = enabled["port"]
        assert enabled["enabled"] is True and isinstance(port, int)
        assert enabled["tools"] == list(EXTERNAL_MCP_TOOLS)
        assert "hyg" in enabled["config_snippet"] and "mcp" in enabled["config_snippet"]

        token_file = mcp_token_path()
        discovery_file = mcp_json_path()
        assert token_file.parent == get_config_path().parent
        assert discovery_file.parent == get_config_path().parent
        assert private(token_file, 0o600)
        assert private(discovery_file, 0o600)

        mcp_token = token_file.read_text(encoding="utf-8").strip()
        assert json.loads(discovery_file.read_text(encoding="utf-8")) == {"port": port}
        assert token not in enabled["config_snippet"]
        assert mcp_token not in enabled["config_snippet"]

        # Admin token, wrong token, Origin header, and foreign Host are rejected.
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        assert (await _raw_mcp(port, token=token, payload=ping))[0] == 401
        assert (await _raw_mcp(port, token="wrong-token", payload=ping))[0] == 401
        assert (await _raw_mcp(port, token=mcp_token, extra_headers={"Origin": "https://x"}, payload=ping))[0] == 403
        assert (await _raw_mcp(port, token=mcp_token, extra_headers={"Host": "evil.example"}, payload=ping))[0] == 403

        code, raw = await _raw_mcp(
            port, token=mcp_token, payload={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
        )
        assert code == 200
        tool_names = [tool["name"] for tool in _sse_json(raw)["result"]["tools"]]
        assert tool_names == list(EXTERNAL_MCP_TOOLS)

        # Rotation updates the running listener immediately without exposing the secret.
        rotated = await client.post("/api/agents/mcp/rotate")
        assert rotated.status_code == 200
        assert rotated.headers["cache-control"] == "no-store"
        assert rotated.json() == {"rotated": True}
        assert private(token_file, 0o600)
        new_token = token_file.read_text(encoding="utf-8").strip()
        assert new_token != mcp_token
        assert (await _raw_mcp(port, token=mcp_token, payload=ping))[0] == 401
        assert (await _raw_mcp(port, token=new_token, payload=ping))[0] == 200

    # Discovery file is removed on clean shutdown; mcp_settings stays enabled for restart.
    assert not mcp_json_path().exists()
    assert mcp_token_path().exists()

    seen_callers: list[tuple[int, bool]] = []
    real_when_possible = Callers.when_possible

    def record_callers(port: int, *, started_by_app: bool) -> Callers | None:
        seen_callers.append((port, started_by_app))
        return real_when_possible(port, started_by_app=started_by_app)

    monkeypatch.setattr(external_mcp_mod.Callers, "when_possible", staticmethod(record_callers))

    restarted = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    restarted.state.started_by = STARTED_BY_APP
    async with (
        restarted.router.lifespan_context(restarted),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=restarted, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        state = (await client.get("/api/agents/mcp")).json()
        assert state["enabled"] is True and isinstance(state["port"], int)
        assert mcp_json_path().exists()
        assert private(mcp_json_path(), 0o600)
        assert json.loads(mcp_json_path().read_text(encoding="utf-8")) == {"port": state["port"]}

        # PATCH {"enabled": true} and POST /rotate refresh Callers when started_by_app drifts.
        # Boot-time propagation awaits a follow-up change in main.py (outside this piece's file list).
        restarted.state.work.external_mcp.set_started_by_app(False)
        seen_callers.clear()
        refreshed = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()
        assert refreshed["port"] == state["port"]
        assert seen_callers == [(state["port"], True)]

        restarted.state.work.external_mcp.set_started_by_app(False)
        seen_callers.clear()
        rotated_after = await client.post("/api/agents/mcp/rotate")
        assert rotated_after.status_code == 200
        assert seen_callers == [(state["port"], True)]

        # Explicit set_started_by_app(True) before start() passes started_by_app=True on boot.
        await restarted.state.work.external_mcp.close()
        seen_callers.clear()
        restarted.state.work.external_mcp.set_started_by_app(True)
        await restarted.state.work.external_mcp.start()
        boot_port = restarted.state.work.external_mcp.status()["port"]
        assert isinstance(boot_port, int)
        assert seen_callers == [(boot_port, True)]

        disabled = (await client.patch("/api/agents/mcp", json={"enabled": False})).json()
        assert disabled["enabled"] is False and disabled["port"] is None
        assert not mcp_json_path().exists()
        assert mcp_token_path().exists()


async def test_mcp_listener_enforces_callers(tmp_path: Path) -> None:
    token = "admin-token-for-tests-12345"
    config = ServerConfig(token=token, default_workspace=str(tmp_path))
    headers = {"Authorization": f"Bearer {token}"}

    # Verify _start_listener itself wires callers_factory before serving any request.
    wired_ports: list[int] = []
    wired_app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    async with (
        wired_app.router.lifespan_context(wired_app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=wired_app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        def rejecting_factory(port: int) -> Any:
            wired_ports.append(port)
            return AsyncMock(return_value=FROM_AN_AGENT)

        wired_app.state.work.external_mcp._callers_factory = rejecting_factory
        port = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()["port"]
        mcp_token = mcp_token_path().read_text(encoding="utf-8").strip()
        assert wired_ports == [port]

        code, raw = await _raw_mcp(
            port, token=mcp_token, payload={"jsonrpc": "2.0", "id": 1, "method": "ping"}
        )
        assert code == 403
        assert json.loads(raw.split("\r\n\r\n", 1)[1]) == {"detail": FROM_AN_AGENT}
        await client.patch("/api/agents/mcp", json={"enabled": False})

    # Verify production Callers wiring (no factory override) rejects a child subprocess.
    real_app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    async with (
        real_app.router.lifespan_context(real_app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=real_app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        port = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()["port"]
        mcp_token = mcp_token_path().read_text(encoding="utf-8").strip()
        if Callers.when_possible(port, started_by_app=False) is None:
            pytest.skip("libproc caller inspection is unavailable on this host")
        script = (
            "import json, sys, urllib.error, urllib.request\n"
            "url, tok = sys.argv[1], sys.argv[2]\n"
            "body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}).encode()\n"
            "req = urllib.request.Request(url, body, {'Content-Type': 'application/json', 'Authorization': f'Bearer {tok}'})\n"
            "try:\n"
            "    with urllib.request.urlopen(req, timeout=10) as resp:\n"
            "        print(resp.status)\n"
            "        print(resp.read().decode())\n"
            "except urllib.error.HTTPError as err:\n"
            "    print(err.code)\n"
            "    print(err.read().decode())\n"
        )
        proc = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-c", script, f"http://127.0.0.1:{port}/mcp", mcp_token],
            capture_output=True,
            text=True,
            check=True,
        )
        lines = proc.stdout.splitlines()
        assert lines[0] == "403"
        assert json.loads("\n".join(lines[1:])) == {"detail": FROM_AN_AGENT}


async def test_rotate_token_revokes_open_sse_request(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    token = "admin-token-for-tests-12345"
    config = ServerConfig(token=token, default_workspace=str(repo))
    app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {token}"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        app.state.work.external_mcp._callers_factory = lambda _port: None
        await client.post("/api/sessions", json={"workspace_path": str(repo)})
        port = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()["port"]
        old_token = mcp_token_path().read_text(encoding="utf-8").strip()

        waiting = asyncio.create_task(
            _raw_mcp(
                port,
                token=old_token,
                payload={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "ask_person", "arguments": {"path": str(repo), "question": "Still open?"}},
                },
            )
        )
        pending = await _wait_for_pending(client, "ask_person")

        rotated = await client.post("/api/agents/mcp/rotate")
        assert rotated.status_code == 200
        new_token = mcp_token_path().read_text(encoding="utf-8").strip()
        assert new_token != old_token

        code, raw = await asyncio.wait_for(waiting, timeout=5.0)
        assert code == 200
        assert "event: message" not in raw
        assert "data: " not in raw
        assert (await client.get("/api/pending")).json()["external_requests"] == []
        late = await client.post(f"/api/agents/mcp/requests/{pending['id']}", json={"answer": "Yes"})
        assert late.status_code == 409

        # The listening port stays valid for the rotated key.
        ping = {"jsonrpc": "2.0", "id": 2, "method": "ping"}
        assert (await _raw_mcp(port, token=old_token, payload=ping))[0] == 401
        assert (await _raw_mcp(port, token=new_token, payload=ping))[0] == 200


async def test_ask_person_race_on_commit_and_shutdown(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    token = "admin-token-for-tests-12345"
    config = ServerConfig(token=token, default_workspace=str(repo))
    app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {token}"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        app.state.work.external_mcp._callers_factory = lambda _port: None
        await client.post("/api/sessions", json={"workspace_path": str(repo)})
        port = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()["port"]
        mcp_token = mcp_token_path().read_text(encoding="utf-8").strip()
        orig_create = app.state.db.create_external_mcp_request

        # Resolve right after DB commit before create_external_mcp_request returns.
        async def create_then_resolve(**kwargs: Any) -> dict[str, Any]:
            row = await orig_create(**kwargs)
            resp = await client.post(
                f"/api/agents/mcp/requests/{row['id']}", json={"answer": "Instant"}
            )
            assert resp.status_code == 200
            return row

        app.state.db.create_external_mcp_request = create_then_resolve
        code, is_error, data = await asyncio.wait_for(
            _call_tool(port, mcp_token, "ask_person", {"path": str(repo), "question": "Fast?"}),
            timeout=5.0,
        )
        assert code == 200 and is_error is False and data["answer"] == "Instant"

        # Disable right after DB commit before create_external_mcp_request returns.
        disable_task: asyncio.Task[httpx.Response] | None = None

        async def create_then_disable(**kwargs: Any) -> dict[str, Any]:
            nonlocal disable_task
            row = await orig_create(**kwargs)
            disable_task = asyncio.create_task(client.patch("/api/agents/mcp", json={"enabled": False}))
            await asyncio.sleep(0.05)
            return row

        app.state.db.create_external_mcp_request = create_then_disable
        code, raw = await asyncio.wait_for(
            _raw_mcp(
                port,
                token=mcp_token,
                payload={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "ask_person", "arguments": {"path": str(repo), "question": "Closing?"}},
                },
            ),
            timeout=5.0,
        )
        assert code == 200
        assert "event: message" not in raw
        assert "data: " not in raw
        assert disable_task is not None
        assert (await disable_task).status_code == 200
        assert (await client.get("/api/pending")).json()["external_requests"] == []


async def test_non_project_path_returns_403_for_all_tools(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    outside = _init_repo(tmp_path / "outside")
    escape = repo / "escape"
    os.symlink(outside, escape)

    token = "admin-token-for-tests-12345"
    config = ServerConfig(token=token, default_workspace=str(repo))
    app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {token}"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        app.state.work.external_mcp._callers_factory = lambda _port: None
        await client.post("/api/sessions", json={"workspace_path": str(repo)})
        port = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()["port"]
        mcp_token = mcp_token_path().read_text(encoding="utf-8").strip()

        calls = [
            ("check_clash", {"path": str(outside)}),
            ("run_checks", {"path": str(outside)}),
            ("make_checkpoint", {"path": str(outside), "label": "before"}),
            ("ask_person", {"path": str(outside), "question": "Proceed?"}),
            ("bring_in", {"path": str(outside)}),
            ("ask_person", {"path": str(escape), "question": "Proceed?"}),
        ]
        for tool_name, arguments in calls:
            code, is_error, data = await _call_tool(port, mcp_token, tool_name, arguments)
            assert code == 200 and is_error is True
            assert data == {"status": 403, "detail": words.NO_KNOWN_PROJECT}

        assert (await client.get("/api/pending")).json()["external_requests"] == []


async def test_check_clash_run_checks_and_make_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo(tmp_path / "repo")
    (repo / ".env").write_text("CUSTOM_VAR=aB3dE5fG7hJ9kL1mN3pQ5\n", encoding="utf-8")
    outside = _init_repo(tmp_path / "outside")

    token = "admin-token-for-tests-12345"
    config = ServerConfig(token=token, default_workspace=str(repo))
    app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {token}"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        fake = _FakeEngine()
        work = app.state.work
        work._engine = fake
        work.external_mcp._engine = fake
        work.checkpoints._engine = fake
        work.external_mcp._callers_factory = lambda _port: None

        await client.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "sandbox_policy": "unrestricted"},
        )
        port = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()["port"]
        mcp_token = mcp_token_path().read_text(encoding="utf-8").strip()

        # Without chosen checks, run_checks refuses with CHOOSE_IN_A_TERMINAL.
        _, is_error, data = await _call_tool(port, mcp_token, "run_checks", {"path": str(repo)})
        assert is_error is True and data == {"status": 409, "detail": words.CHOOSE_IN_A_TERMINAL}
        assert fake.calls == []

        # Choosing a check allows only that check; unchosen checks are refused.
        await app.state.projects.change(
            str(repo),
            checks=[{"id": "c1", "name": "pytest", "command": "pytest", "folder": ""}],
        )
        _, is_error, data = await _call_tool(port, mcp_token, "run_checks", {"path": str(repo), "check": "other"})
        assert is_error is True and data == {"status": 403, "detail": words.NO_SUCH_CHECK}
        assert fake.calls == []

        seen_policies: list[str] = []
        monkeypatch.setattr(
            external_mcp_mod,
            "command_profile",
            lambda policy: seen_policies.append(policy) or f"profile:{policy}",
        )
        _, is_error, data = await _call_tool(port, mcp_token, "run_checks", {"path": str(repo), "check": "c1"})
        assert is_error is False
        assert data["results"][0]["state"] == "passed"
        assert "fake-secret-value-999" not in json.dumps(data)
        assert "aB3dE5fG7hJ9kL1mN3pQ5" not in json.dumps(data)
        assert "(hidden: CUSTOM_VAR)" in data["results"][0]["output"]
        assert fake.calls[-1][0] == "run_check"
        assert seen_policies == ["workspace"]
        sandbox = fake.calls[-1][1]["sandbox"]
        assert sandbox.startswith("profile:workspace")
        assert json.dumps(str(mcp_token_path().resolve())) in sandbox
        assert json.dumps(str(mcp_json_path().resolve())) in sandbox

        # check_clash rejects outside paths in `other` and forwards valid branch names.
        _, is_error, data = await _call_tool(port, mcp_token, "check_clash", {"path": str(repo), "other": str(outside)})
        assert is_error is True and data == {"status": 403, "detail": words.NO_KNOWN_PROJECT}

        _, is_error, data = await _call_tool(port, mcp_token, "check_clash", {"path": str(repo), "other": "main"})
        assert is_error is False and data["other"] == "main"
        assert fake.calls[-1] == ("clash", {"path": str(repo), "other": "main"})

        # make_checkpoint calls engine `save`.
        _, is_error, data = await _call_tool(port, mcp_token, "make_checkpoint", {"path": str(repo), "label": "before"})
        assert is_error is False and data["id"] == "cp-1" and data["title"] == "before"
        assert fake.calls[-1][0] == "save" and fake.calls[-1][1]["label"] == "before"


async def test_env_scrubbing_without_matching_session_and_for_copy_root(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    sub = repo / "sub"
    sub.mkdir()

    token = "admin-token-for-tests-12345"
    config = ServerConfig(token=token, default_workspace=str(repo))
    app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {token}"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        fake = _FakeEngine(output="failed with shortpw1")
        work = app.state.work
        work._engine = fake
        work.external_mcp._engine = fake
        work.external_mcp._callers_factory = lambda _port: None

        copy_session = (await client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True})).json()
        copy_dir = copy_session["workspace_path"]
        # Add .env after creating the copy so copy_dir itself does not contain it.
        (repo / ".env").write_text("CUSTOM_PASS=shortpw1\n", encoding="utf-8")
        await app.state.projects.change(
            str(repo),
            checks=[{"id": "c1", "name": "pytest", "command": "pytest", "folder": ""}],
        )
        port = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()["port"]
        mcp_token = mcp_token_path().read_text(encoding="utf-8").strip()

        # Scrubs check output on /repo (no non-copy session), /repo/sub, and copy_dir (.env only in /repo).
        for target in (str(repo), str(sub), copy_dir):
            _, is_error, data = await _call_tool(port, mcp_token, "run_checks", {"path": target, "check": "c1"})
            assert is_error is False
            serialized = json.dumps(data)
            assert "shortpw1" not in serialized
            assert "(hidden: CUSTOM_PASS)" in data["results"][0]["output"]
            assert "(hidden: CUSTOM_PASS)" in data["results"][0]["first_failure"]
            assert "(hidden: CUSTOM_PASS)" in data["results"][0]["failures"][0]

        # Scrubs ask_person prompt/options and bring_in message before storing in SQLite.
        ask_task = asyncio.create_task(
            _call_tool(
                port,
                mcp_token,
                "ask_person",
                {"path": str(repo), "question": "Use shortpw1?", "options": ["keep shortpw1", "rotate"]},
            )
        )
        ask_row = await _wait_for_pending(client, "ask_person")
        assert "shortpw1" not in json.dumps(ask_row)
        assert "(hidden: CUSTOM_PASS)" in ask_row["prompt"]
        assert "(hidden: CUSTOM_PASS)" in ask_row["options"][0]
        await client.post(f"/api/agents/mcp/requests/{ask_row['id']}", json={"answer": "rotate"})
        await asyncio.wait_for(ask_task, timeout=5.0)

        bring_task = asyncio.create_task(
            _call_tool(port, mcp_token, "bring_in", {"path": copy_dir, "message": "notes shortpw1"})
        )
        bring_row = await _wait_for_pending(client, "bring_in")
        assert "shortpw1" not in json.dumps(bring_row)
        assert "(hidden: CUSTOM_PASS)" in bring_row["message"]
        await client.post(f"/api/agents/mcp/requests/{bring_row['id']}", json={"decision": "reject"})
        await asyncio.wait_for(bring_task, timeout=5.0)


async def test_ask_person_pending_and_resolution(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    token = "admin-token-for-tests-12345"
    config = ServerConfig(token=token, default_workspace=str(repo))
    app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {token}"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        app.state.work.external_mcp._callers_factory = lambda _port: None
        await client.post("/api/sessions", json={"workspace_path": str(repo)})
        port = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()["port"]
        mcp_token = mcp_token_path().read_text(encoding="utf-8").strip()

        task = asyncio.create_task(
            _call_tool(
                port,
                mcp_token,
                "ask_person",
                {"path": str(repo), "question": "Keep the old route?", "options": ["Yes", "No"]},
            )
        )
        pending = await _wait_for_pending(client, "ask_person")
        assert pending["project_path"] == str(repo)
        assert pending["session_id"] is None
        assert pending["prompt"] == "Keep the old route?"
        assert pending["options"] == ["Yes", "No"]

        live_status = (await client.get("/api/agents/mcp")).json()
        assert live_status["connected_clients"] >= 1

        bad_blank = await client.post(f"/api/agents/mcp/requests/{pending['id']}", json={"answer": "   "})
        assert bad_blank.status_code == 400
        bad_kind = await client.post(f"/api/agents/mcp/requests/{pending['id']}", json={"decision": "approve"})
        assert bad_kind.status_code == 400

        resolved = await client.post(
            f"/api/agents/mcp/requests/{pending['id']}", json={"answer": "Yes"}
        )
        assert resolved.status_code == 200
        assert resolved.json()["answer"] == "Yes"

        code, is_error, data = await asyncio.wait_for(task, timeout=10.0)
        assert code == 200 and is_error is False
        assert data["answered"] is True and data["answer"] == "Yes"

        assert (await client.get("/api/pending")).json()["external_requests"] == []
        again = await client.post(
            f"/api/agents/mcp/requests/{pending['id']}", json={"answer": "No"}
        )
        assert again.status_code == 409


async def test_bring_in_requires_session_and_approval_before_landing(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    token = "admin-token-for-tests-12345"
    config = ServerConfig(token=token, default_workspace=str(repo))
    app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {token}"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        app.state.work.external_mcp._callers_factory = lambda _port: None
        lander_start = AsyncMock()
        app.state.work.lander.start = lander_start

        copy_session = (await client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True})).json()
        copy_dir = copy_session["workspace_path"]
        port = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()["port"]
        mcp_token = mcp_token_path().read_text(encoding="utf-8").strip()

        # No session directly at `repo` (only the copy exists), so bring_in refuses.
        _, is_error, data = await _call_tool(port, mcp_token, "bring_in", {"path": str(repo)})
        assert is_error is True and data == {"status": 409, "detail": words.NO_SESSION_FOR_COPY}
        lander_start.assert_not_awaited()

        # Rejecting bring_in never calls WorkLander.start.
        reject_task = asyncio.create_task(
            _call_tool(port, mcp_token, "bring_in", {"path": copy_dir, "message": "Ship it"})
        )
        pending = await _wait_for_pending(client, "bring_in")
        assert pending["session_id"] == copy_session["id"]
        assert pending["prompt"].startswith("Waiting to merge ")
        assert pending["prompt"].endswith(" for an external agent")
        attack = {"id": pending["id"], "decision": "approve"}
        _, refused, detail = await _call_tool(port, mcp_token, "wait_events", attack)
        assert refused and detail["status"] == 422
        for name in ("approval_decision", "approve", "resolve_request"):
            code, raw = await _raw_mcp(port, token=mcp_token, payload={
                "jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": name, "arguments": attack},
            })
            assert code == 200 and _sse_json(raw)["error"]["code"] == -32601
        denied = await client.post(
            f"/api/agents/mcp/requests/{pending['id']}", headers={"Authorization": f"Bearer {mcp_token}"}, json=attack
        )
        assert denied.status_code == 401
        assert not reject_task.done()
        lander_start.assert_not_awaited()

        rejected = await client.post(
            f"/api/agents/mcp/requests/{pending['id']}", json={"decision": "reject"}
        )
        assert rejected.status_code == 200
        _, is_error, data = await asyncio.wait_for(reject_task, timeout=10.0)
        assert is_error is False and data["approved"] is False and data["started"] is False
        lander_start.assert_not_awaited()

        # Approving bring_in invokes WorkLander.start once with the approved session and message.
        approve_task = asyncio.create_task(
            _call_tool(port, mcp_token, "bring_in", {"path": copy_dir, "message": "Ship it"})
        )
        pending = await _wait_for_pending(client, "bring_in")
        lander_start.assert_not_awaited()

        approved = await client.post(
            f"/api/agents/mcp/requests/{pending['id']}", json={"decision": "approve"}
        )
        assert approved.status_code == 200
        _, is_error, data = await asyncio.wait_for(approve_task, timeout=10.0)
        assert is_error is False and data["approved"] is True and data["started"] is True
        lander_start.assert_awaited_once()
        started_session, started_message = lander_start.await_args.args
        assert started_session.id == copy_session["id"]
        assert started_message == "Ship it"


async def test_bring_in_guards_and_start_failure_states(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo(tmp_path / "repo")
    token = "admin-token-for-tests-12345"
    config = ServerConfig(token=token, default_workspace=str(repo))
    app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {token}"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        app.state.work.external_mcp._callers_factory = lambda _port: None
        main_session = (await client.post("/api/sessions", json={"workspace_path": str(repo)})).json()
        copy_session = (await client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True})).json()
        copy_dir = copy_session["workspace_path"]
        port = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()["port"]
        mcp_token = mcp_token_path().read_text(encoding="utf-8").strip()

        # Non-copy session on target branch `main` is refused both when requested and on approval.
        _, is_error, data = await _call_tool(port, mcp_token, "bring_in", {"path": str(repo)})
        assert is_error is True and data == {"status": 409, "detail": words.ALREADY_ON_TARGET}

        # Active run blocks bring_in at request time and again under the lock on approval.
        monkeypatch.setattr(app.state.agent, "is_running", lambda sid: sid == copy_session["id"])
        _, is_error, data = await _call_tool(port, mcp_token, "bring_in", {"path": copy_dir})
        assert is_error is True and data == {"status": 409, "detail": words.STOP_BEFORE_MERGE}
        monkeypatch.setattr(app.state.agent, "is_running", lambda _sid: False)

        # Active checks block bring_in.
        app.state.work.live(copy_session["id"]).checking = object()
        _, is_error, data = await _call_tool(port, mcp_token, "bring_in", {"path": copy_dir})
        assert is_error is True and data == {"status": 409, "detail": words.CHECKS_ARE_RUNNING}
        app.state.work.live(copy_session["id"]).checking = None

        # GitProblem during lander.start marks DB row `failed` and wakes MCP with isError=True.
        app.state.work.lander.start = AsyncMock(side_effect=GitProblem("Restore in progress."))
        fail_task = asyncio.create_task(_call_tool(port, mcp_token, "bring_in", {"path": copy_dir}))
        pending = await _wait_for_pending(client, "bring_in")
        resp = await client.post(f"/api/agents/mcp/requests/{pending['id']}", json={"decision": "approve"})
        assert resp.status_code == 409
        _, is_error, data = await asyncio.wait_for(fail_task, timeout=5.0)
        assert is_error is True and data == {"status": 409, "detail": "Restore in progress."}
        saved = await app.state.db.get_external_mcp_request(pending["id"])
        assert saved is not None and saved["status"] == "failed"

        # Unexpected exception during lander.start still wakes MCP with isError=True and marks row `failed`.
        app.state.work.lander.start = AsyncMock(side_effect=RuntimeError("disk exploded"))
        boom_task = asyncio.create_task(_call_tool(port, mcp_token, "bring_in", {"path": copy_dir}))
        pending = await _wait_for_pending(client, "bring_in")
        with pytest.raises(RuntimeError, match="disk exploded"):
            await app.state.work.external_mcp.resolve_request(
                pending["id"],
                decision="approve",
                start_land=app.state.steps.land_external,
            )
        _, is_error, data = await asyncio.wait_for(boom_task, timeout=5.0)
        assert is_error is True and data["status"] == 500
        saved = await app.state.db.get_external_mcp_request(pending["id"])
        assert saved is not None and saved["status"] == "failed"

        # Also verify main_session row cannot land directly on target even if queued manually.
        await app.state.db.create_external_mcp_request(
            request_id="direct-main",
            project_path=str(repo),
            session_id=main_session["id"],
            kind="bring_in",
            prompt="Direct merge",
            options=["approve", "reject"],
        )
        direct_resp = await client.post("/api/agents/mcp/requests/direct-main", json={"decision": "approve"})
        assert direct_resp.status_code == 409
        assert direct_resp.json()["detail"] == words.ALREADY_ON_TARGET
        saved_direct = await app.state.db.get_external_mcp_request("direct-main")
        assert saved_direct is not None and saved_direct["status"] == "failed"


async def test_bring_in_rejects_stale_branch_landing_restore_and_empty(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    token = "admin-token-for-tests-12345"
    config = ServerConfig(token=token, default_workspace=str(repo))
    app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {token}"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        app.state.work.external_mcp._callers_factory = lambda _port: None
        lander_start = AsyncMock()
        app.state.work.lander.start = lander_start

        main_session = (await client.post("/api/sessions", json={"workspace_path": str(repo)})).json()
        copy_session = (await client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True})).json()
        copy_dir = copy_session["workspace_path"]
        port = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()["port"]
        mcp_token = mcp_token_path().read_text(encoding="utf-8").strip()

        # Stale cached facts claim feature-x while repo is actually checked out on main.
        main_record = app.state.work.record_of(main_session["id"])
        assert main_record is not None
        main_record.facts = Facts(
            branch="feature-x",
            target="main",
            is_own_folder=False,
            files=1,
            open_files=1,
        )
        _, is_error, data = await _call_tool(port, mcp_token, "bring_in", {"path": str(repo)})
        assert is_error is True and data == {"status": 409, "detail": words.ALREADY_ON_TARGET}
        await app.state.db.create_external_mcp_request(
            request_id="stale-main",
            project_path=str(repo),
            session_id=main_session["id"],
            kind="bring_in",
            prompt="Stale merge",
            options=["approve", "reject"],
        )
        stale_resp = await client.post("/api/agents/mcp/requests/stale-main", json={"decision": "approve"})
        assert stale_resp.status_code == 409
        assert stale_resp.json()["detail"] == words.ALREADY_ON_TARGET
        saved_stale = await app.state.db.get_external_mcp_request("stale-main")
        assert saved_stale is not None and saved_stale["status"] == "failed"

        # Active landing blocks bring_in.
        app.state.work.live(copy_session["id"]).landing = object()
        _, is_error, data = await _call_tool(port, mcp_token, "bring_in", {"path": copy_dir})
        assert is_error is True and data == {"status": 409, "detail": words.NOT_OFFERED}
        app.state.work.live(copy_session["id"]).landing = None

        # Active checkpoint restore blocks bring_in.
        app.state.work.checkpoints._restoring.add(str(repo))
        _, is_error, data = await _call_tool(port, mcp_token, "bring_in", {"path": copy_dir})
        assert is_error is True and data == {"status": 409, "detail": words.RESTORE_IN_PROGRESS}
        app.state.work.checkpoints._restoring.discard(str(repo))

        # Copy with no unlanded files is rejected before queueing.
        copy_record = app.state.work.record_of(copy_session["id"])
        assert copy_record is not None
        copy_record.facts = Facts(branch="hg-copy", target="main", is_own_folder=True, files=0)
        _, is_error, data = await _call_tool(port, mcp_token, "bring_in", {"path": copy_dir})
        assert is_error is True and data == {"status": 409, "detail": words.NOT_OFFERED}
        lander_start.assert_not_awaited()


def test_check_sandbox_protects_mcp_files_and_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    config_file = cfg_dir / "config.json"
    token_file = cfg_dir / "mcp-token"
    discovery_file = cfg_dir / "mcp.json"
    config_file.write_text('{"token": "admin"}\n', encoding="utf-8")
    token_file.write_text("secret-token-value-123456\n", encoding="utf-8")
    discovery_file.write_text('{"port": 12345}\n', encoding="utf-8")
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(config_file))
    monkeypatch.setattr(tools_mod, "_probe_sandbox_exec", lambda: True)
    monkeypatch.setattr(sys, "platform", "darwin")
    if os.name == "nt":  # The program itself is only on a Mac. The rules for it can be read anywhere.
        monkeypatch.setattr(tools_mod, "is_shell_sandbox_enabled", lambda policy: policy != "unrestricted")

    profile = external_mcp_mod._check_sandbox("workspace")
    assert profile is not None
    for path in (config_file, token_file, discovery_file):
        assert json.dumps(str(path)) in profile
        assert json.dumps(str(path.resolve())) in profile

    # Read-only check profile grants no write access to FOLDER or SCRATCH and denies MCP files.
    read_only = external_mcp_mod._check_sandbox("read_only")
    assert read_only is not None
    assert '(param "FOLDER")' not in read_only
    assert '(param "SCRATCH")' not in read_only
    assert json.dumps(str(token_file.resolve())) in read_only
    assert json.dumps(str(discovery_file.resolve())) in read_only

    # Hard links to mcp-token or mcp.json refuse check execution.
    hardlink = tmp_path / "mcp-link"
    os.link(token_file, hardlink)
    with pytest.raises(external_mcp_mod.ExternalMcpError) as exc_info:
        external_mcp_mod._check_sandbox("workspace")
    assert exc_info.value.status == 409
    hardlink.unlink()

    hardlink_json = tmp_path / "mcp-json-link"
    os.link(discovery_file, hardlink_json)
    with pytest.raises(external_mcp_mod.ExternalMcpError) as exc_info:
        external_mcp_mod._check_sandbox("workspace")
    assert exc_info.value.status == 409
    hardlink_json.unlink()


async def test_check_clash_checkpoint_answer_and_errors_scrub_secrets(
    tmp_path: Path,
) -> None:
    repo = _init_repo(tmp_path / "repo")
    (repo / ".env").write_text("CUSTOM_PASS=shortpw1\n", encoding="utf-8")
    token = "admin-token-for-tests-12345"
    config = ServerConfig(token=token, default_workspace=str(repo))
    app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {token}"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        work = app.state.work
        work.external_mcp._callers_factory = lambda _port: None

        class _ClashAndSaveEngine(_FakeEngine):
            async def ask(self, what: str, **given: Any) -> dict[str, Any]:
                self.calls.append((what, given))
                if what == "clash":
                    return {
                        "places": [
                            {
                                "id": 1,
                                "path": "app.py",
                                "before": ["line shortpw1"],
                                "base": ["API_KEY=fake-secret-value-999"],
                                "first": ["pw = shortpw1"],
                                "second": ["pw = other"],
                                "after": ["end"],
                            },
                            {
                                "id": 2,
                                "path": "credentials.json",
                                "before": ["topsecretline"],
                                "base": ["topsecretline"],
                                "first": ["topsecretline"],
                                "second": ["othersecretline"],
                                "after": ["end"],
                            },
                        ],
                        "whole_files": ["config-shortpw1.bin"],
                    }
                return await super().ask(what, **given)

        fake = _ClashAndSaveEngine()
        work._engine = fake
        work.external_mcp._engine = fake
        work.checkpoints._engine = fake

        copy_session = (await client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True})).json()
        copy_dir = copy_session["workspace_path"]
        port = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()["port"]
        mcp_token = mcp_token_path().read_text(encoding="utf-8").strip()

        # check_clash scrubs .env/regex secrets and clears line arrays for secret files.
        _, is_error, clash_data = await _call_tool(port, mcp_token, "check_clash", {"path": str(repo), "other": "main"})
        assert is_error is False
        dumped_clash = json.dumps(clash_data)
        assert "shortpw1" not in dumped_clash
        assert "fake-secret-value-999" not in dumped_clash
        assert "topsecretline" not in dumped_clash
        assert "othersecretline" not in dumped_clash
        assert "(hidden: CUSTOM_PASS)" in clash_data["places"][0]["before"][0]
        assert clash_data["places"][1]["before"] == []
        assert clash_data["places"][1]["first"] == []
        assert clash_data["whole_files"] == ["config-(hidden: CUSTOM_PASS).bin"]

        # make_checkpoint scrubs label before passing it to the engine.
        _, is_error, cp_data = await _call_tool(
            port, mcp_token, "make_checkpoint", {"path": str(repo), "label": "before shortpw1 API_KEY=fake-secret-value-999"}
        )
        assert is_error is False
        saved_label = fake.calls[-1][1]["label"]
        assert "shortpw1" not in saved_label and "fake-secret-value-999" not in saved_label
        assert "(hidden: CUSTOM_PASS)" in saved_label
        assert cp_data["title"] == saved_label

        # ask_person answer scrubs project .env values before DB storage, HTTP, and MCP return.
        ask_task = asyncio.create_task(
            _call_tool(port, mcp_token, "ask_person", {"path": str(repo), "question": "Which value?"})
        )
        pending_ask = await _wait_for_pending(client, "ask_person")
        ans_resp = await client.post(
            f"/api/agents/mcp/requests/{pending_ask['id']}", json={"answer": "use shortpw1"}
        )
        assert ans_resp.status_code == 200
        assert "shortpw1" not in ans_resp.text
        assert "(hidden: CUSTOM_PASS)" in ans_resp.json()["answer"]
        _, is_error, ans_data = await asyncio.wait_for(ask_task, timeout=5.0)
        assert is_error is False and "(hidden: CUSTOM_PASS)" in ans_data["answer"]
        stored_ask = await app.state.db.get_external_mcp_request(pending_ask["id"])
        assert stored_ask is not None and "shortpw1" not in (stored_ask["answer"] or "")

        # Tool and bring_in GitProblem details scrub project .env values too.
        work.checkpoints.save = AsyncMock(side_effect=GitProblem("save failed with shortpw1"))
        _, is_error, cp_err = await _call_tool(port, mcp_token, "make_checkpoint", {"path": str(repo), "label": "x"})
        assert is_error is True and "shortpw1" not in cp_err["detail"]
        assert "(hidden: CUSTOM_PASS)" in cp_err["detail"]

        work.lander.start = AsyncMock(side_effect=GitProblem("land failed with shortpw1"))
        bring_task = asyncio.create_task(_call_tool(port, mcp_token, "bring_in", {"path": copy_dir}))
        pending_bring = await _wait_for_pending(client, "bring_in")
        fail_resp = await client.post(
            f"/api/agents/mcp/requests/{pending_bring['id']}", json={"decision": "approve"}
        )
        assert fail_resp.status_code == 409
        assert "shortpw1" not in fail_resp.text
        assert "(hidden: CUSTOM_PASS)" in fail_resp.json()["detail"]
        _, is_error, bring_err = await asyncio.wait_for(bring_task, timeout=5.0)
        assert is_error is True and "shortpw1" not in bring_err["detail"]
        assert "(hidden: CUSTOM_PASS)" in bring_err["detail"]
        saved_bring = await app.state.db.get_external_mcp_request(pending_bring["id"])
        assert saved_bring is not None and "shortpw1" not in (saved_bring["answer"] or "")


async def test_scrubber_finds_new_subdir_env_and_copy_only_env(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    token = "admin-token-for-tests-12345"
    config = ServerConfig(token=token, default_workspace=str(repo))
    app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {token}"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        fake = _FakeEngine(output="hit subpw999")
        work = app.state.work
        work._engine = fake
        work.external_mcp._engine = fake
        work.external_mcp._callers_factory = lambda _port: None

        copy_session = (await client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True})).json()
        copy_dir = Path(copy_session["workspace_path"])
        await app.state.projects.change(
            str(repo),
            checks=[{"id": "c1", "name": "pytest", "command": "pytest", "folder": ""}],
        )
        port = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()["port"]
        mcp_token = mcp_token_path().read_text(encoding="utf-8").strip()

        # Prime scrubber cache before adding nested .env.
        await _call_tool(port, mcp_token, "run_checks", {"path": str(repo), "check": "c1"})
        sub = repo / "sub"
        sub.mkdir()
        (sub / ".env").write_text("SUB_PASS=subpw999\n", encoding="utf-8")

        _, is_error, check_data = await _call_tool(port, mcp_token, "run_checks", {"path": str(repo), "check": "c1"})
        assert is_error is False
        assert "subpw999" not in json.dumps(check_data)
        assert "(hidden: SUB_PASS)" in check_data["results"][0]["output"]

        ask_sub = asyncio.create_task(
            _call_tool(port, mcp_token, "ask_person", {"path": str(repo), "question": "Use subpw999?"})
        )
        sub_row = await _wait_for_pending(client, "ask_person")
        assert "subpw999" not in sub_row["prompt"]
        assert "(hidden: SUB_PASS)" in sub_row["prompt"]
        await client.post(f"/api/agents/mcp/requests/{sub_row['id']}", json={"answer": "no"})
        await asyncio.wait_for(ask_sub, timeout=5.0)

        # Copy-only .env is scrubbed in both ask_person prompts and answers.
        (copy_dir / ".env").write_text("COPY_PASS=copypw777\n", encoding="utf-8")
        ask_copy = asyncio.create_task(
            _call_tool(
                port,
                mcp_token,
                "ask_person",
                {"path": str(copy_dir), "question": "Keep copypw777?", "options": ["copypw777"]},
            )
        )
        copy_row = await _wait_for_pending(client, "ask_person")
        assert "copypw777" not in json.dumps(copy_row)
        assert "(hidden: COPY_PASS)" in copy_row["prompt"]
        assert "(hidden: COPY_PASS)" in copy_row["options"][0]
        copy_ans = await client.post(
            f"/api/agents/mcp/requests/{copy_row['id']}", json={"answer": "copypw777"}
        )
        assert copy_ans.status_code == 200
        assert "copypw777" not in copy_ans.text
        assert "(hidden: COPY_PASS)" in copy_ans.json()["answer"]
        await asyncio.wait_for(ask_copy, timeout=5.0)


async def test_run_checks_uses_read_only_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo(tmp_path / "repo")
    token = "admin-token-for-tests-12345"
    config = ServerConfig(token=token, default_workspace=str(repo))
    app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {token}"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        fake = _FakeEngine(output="ok")
        work = app.state.work
        work._engine = fake
        work.external_mcp._engine = fake
        work.external_mcp._callers_factory = lambda _port: None

        await client.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "sandbox_policy": "read_only"},
        )
        await app.state.projects.change(
            str(repo),
            checks=[{"id": "c1", "name": "pytest", "command": "pytest", "folder": ""}],
        )
        monkeypatch.setattr(tools_mod, "_probe_sandbox_exec", lambda: True)
        if sys.platform == "win32":  # The whole helper runs here, and cannot do so as if on a Mac.
            monkeypatch.setattr(external_mcp_mod, "command_profile", lambda policy: f"({policy})")
        else:
            monkeypatch.setattr(sys, "platform", "darwin")
        port = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()["port"]
        mcp_token = mcp_token_path().read_text(encoding="utf-8").strip()

        _, is_error, _ = await _call_tool(port, mcp_token, "run_checks", {"path": str(repo), "check": "c1"})
        assert is_error is False
        profile = fake.calls[-1][1]["sandbox"]
        assert profile is not None
        assert '(param "FOLDER")' not in profile
        assert '(param "SCRATCH")' not in profile
        assert json.dumps(str(mcp_token_path().resolve())) in profile
        assert json.dumps(str(mcp_json_path().resolve())) in profile


async def test_idle_unauthenticated_socket_times_out_and_not_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bridge_mod, "_READ_TIMEOUT", 0.2)
    token = "admin-token-for-tests-12345"
    config = ServerConfig(token=token, default_workspace=str(tmp_path))
    app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {token}"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        app.state.work.external_mcp._callers_factory = lambda _port: None
        port = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()["port"]
        mcp_token = mcp_token_path().read_text(encoding="utf-8").strip()

        r1, w1 = await asyncio.open_connection("127.0.0.1", port)
        r2, w2 = await asyncio.open_connection("127.0.0.1", port)
        r3, w3 = await asyncio.open_connection("127.0.0.1", port)
        try:
            w2.write(b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1")
            await w2.drain()
            w3.write(
                (
                    f"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                    f"Authorization: Bearer {mcp_token}\r\n"
                    "Content-Length: 50\r\n\r\n{}"
                ).encode("utf-8")
            )
            await w3.drain()
            await asyncio.sleep(0.05)
            status = (await client.get("/api/agents/mcp")).json()
            assert status["connected_clients"] == 0

            # All three stalled connections close on timeout (EOF or RST from abort).
            for reader in (r1, r2, r3):
                try:
                    assert await asyncio.wait_for(reader.read(), timeout=2.0) == b""
                except ConnectionResetError:
                    pass
            await asyncio.sleep(0.05)
            assert app.state.work.external_mcp._bridge is not None
            assert len(app.state.work.external_mcp._bridge._open) == 0
        finally:
            for writer in (w1, w2, w3):
                writer.close()
