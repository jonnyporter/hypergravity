"""Tests for `hyg mcp` stdio bridging and catalog ID support in `hyg`."""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from hypergravity_server import words
from hypergravity_server.agents.external_mcp import (
    EXTERNAL_MCP_TOOLS,
    EXTERNAL_SERVER_NAME,
    mcp_json_path,
    mcp_token_path,
)
from hypergravity_server.callers import FROM_AN_AGENT
from hypergravity_server.config import ServerConfig, get_db_path
from hypergravity_server.db import Database
from hypergravity_server.hyg import __main__ as main_mod
from hypergravity_server.hyg import commands as c
from hypergravity_server.hyg import mcp as mcp_mod
from hypergravity_server.hyg.__main__ import HELP, read
from hypergravity_server.hyg.mac import HygProblem
from hypergravity_server.hyg.screen import Screen
from hypergravity_server.main import create_app


def _init_repo(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=folder, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=folder, check=True)
    subprocess.run(["git", "config", "user.email", "test@localhost"], cwd=folder, check=True)
    (folder / "hello.txt").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=folder, check=True)
    subprocess.run(["git", "commit", "-qm", "First"], cwd=folder, check=True)
    return folder.resolve()


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _FakeEngine:
    def __init__(self, output: str = "ok API_KEY=fake-secret-value-999") -> None:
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
                "passed": 1,
                "failed": 0,
                "skipped": 0,
                "seconds": 0.1,
                "started_at": "2026-01-01T00:00:00Z",
                "ended_at": "2026-01-01T00:00:01Z",
                "tree": "abc123",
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


async def _spawn_hyg_mcp() -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "hypergravity_server.hyg",
        "mcp",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=os.environ.copy(),
    )


async def _send_json(proc: asyncio.subprocess.Process, payload: dict[str, Any]) -> None:
    assert proc.stdin is not None
    proc.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
    await proc.stdin.drain()


async def _read_json(proc: asyncio.subprocess.Process, timeout: float = 10.0) -> dict[str, Any]:
    assert proc.stdout is not None
    line = await asyncio.wait_for(proc.stdout.readline(), timeout=timeout)
    assert line, "hyg mcp closed stdout unexpectedly"
    return json.loads(line.decode("utf-8"))


async def _wait_for_pending(client: Any, kind: str) -> dict[str, Any]:
    for _ in range(200):
        resp = await client.get("/api/pending")
        assert resp.status_code == 200
        for item in resp.json()["external_requests"]:
            if item["kind"] == kind:
                return item
        await asyncio.sleep(0.01)
    raise AssertionError(f"Timed out waiting for pending {kind} request")


def _tool_payload(reply: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    result = reply["result"]
    return bool(result.get("isError")), json.loads(result["content"][0]["text"])


# ------------------------------------------------------------------ hyg mcp CLI


def test_mcp_help_line_and_parser() -> None:
    help_line = "hyg mcp              connect external agents over MCP, --skill for guide"
    assert len(help_line) == 72
    assert f"  {help_line}\n" in HELP

    name, args, command = read(["mcp"])
    assert name == "mcp" and args.skill is False and command is mcp_mod.run
    _, skill_args, _ = read(["mcp", "--skill"])
    assert skill_args.skill is True
    with pytest.raises(HygProblem):
        read(["mcp", "--unknown"])


def test_mcp_skill_prints_guide_without_files(tmp_path: Path) -> None:
    env = {
        **os.environ,
        "HYPERGRAVITY_CONFIG": str(tmp_path / "missing" / "config.json"),
        "HYPERGRAVITY_DB": str(tmp_path / "missing" / "test.db"),
    }
    done = subprocess.run(
        [sys.executable, "-m", "hypergravity_server.hyg", "mcp", "--skill"],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert done.returncode == 0
    assert done.stderr == ""
    for tool_name in EXTERNAL_MCP_TOOLS:
        assert tool_name in done.stdout
    assert '"command": "hyg"' in done.stdout
    assert '"args": ["mcp"]' in done.stdout
    assert "config.json" not in done.stdout
    assert "\u2014" not in done.stdout
    assert "!" not in done.stdout


def test_mcp_missing_or_damaged_files_fail_cleanly() -> None:
    # Missing mcp.json fails via CLI without touching config.json or launching the app.
    done = subprocess.run(
        [sys.executable, "-m", "hypergravity_server.hyg", "mcp"],
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=15,
    )
    assert done.returncode == 1
    assert done.stdout == ""
    assert "External agents are turned off" in done.stderr

    discovery = mcp_json_path()
    token_file = mcp_token_path()
    discovery.parent.mkdir(parents=True, exist_ok=True)

    # Missing mcp-token.
    discovery.write_text(json.dumps({"port": 8765}), encoding="utf-8")
    with pytest.raises(HygProblem, match="access key is missing"):
        mcp_mod.load_connection()

    # Corrupt mcp.json cases.
    token_file.write_text("valid-test-token-1234", encoding="utf-8")
    for bad in ("{not json", "[]", "{}", '{"port": true}', '{"port": 0}', '{"port": 70000}', '{"port": "8765"}'):
        discovery.write_text(bad, encoding="utf-8")
        with pytest.raises(HygProblem, match="connection file is damaged"):
            mcp_mod.load_connection()

    # Corrupt mcp-token never echoes its contents.
    discovery.write_text(json.dumps({"port": 8765}), encoding="utf-8")
    for bad_token in ("", "   \n", "too-short-key", "bad secret with spaces", "non-ascii-\u00e9"):
        token_file.write_text(bad_token, encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", "mcp"],
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=15,
        )
        assert proc.returncode == 1
        assert proc.stdout == ""
        assert "access key file is damaged" in proc.stderr
        if bad_token.strip():
            assert bad_token.strip() not in proc.stderr


async def test_mcp_stdio_bridge_end_to_end_with_external_mcp(tmp_path: Path) -> None:
    import httpx

    repo = _init_repo(tmp_path / "repo")
    outside = _init_repo(tmp_path / "outside")
    admin_token = "admin-token-for-tests-12345"
    config = ServerConfig(token=admin_token, default_workspace=str(repo))
    app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {admin_token}"}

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
        lander_start = AsyncMock()
        work.lander.start = lander_start

        copy_session = (
            await client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True})
        ).json()
        copy_dir = copy_session["workspace_path"]
        await client.patch("/api/agents/mcp", json={"enabled": True})
        first_token = mcp_token_path().read_text(encoding="utf-8").strip()

        proc = await _spawn_hyg_mcp()
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        try:
            # Malformed and non-dict JSON lines return JSON-RPC errors without stopping the bridge.
            proc.stdin.write(b"{bad json\n[1,2,3]\n")
            await proc.stdin.drain()
            parse_err = await _read_json(proc)
            assert parse_err == {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
            bad_req = await _read_json(proc)
            assert bad_req == {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}

            # Initialize, notification (no reply), ping, and tools/list.
            await _send_json(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            init = await _read_json(proc)
            assert init["id"] == 1
            assert init["result"]["serverInfo"]["name"] == EXTERNAL_SERVER_NAME
            assert init["result"]["capabilities"] == {"tools": {}}

            await _send_json(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
            await _send_json(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            listed = await _read_json(proc)
            assert listed["id"] == 2
            assert [tool["name"] for tool in listed["result"]["tools"]] == list(EXTERNAL_MCP_TOOLS)

            # Non-project path returns isError with 403; known repo works.
            await _send_json(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "check_clash", "arguments": {"path": str(outside)}},
                },
            )
            is_error, data = _tool_payload(await _read_json(proc))
            assert is_error is True and data == {"status": 403, "detail": words.NO_KNOWN_PROJECT}

            await _send_json(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "check_clash", "arguments": {"path": str(repo), "other": "main"}},
                },
            )
            is_error, data = _tool_payload(await _read_json(proc))
            assert is_error is False and data["other"] == "main"

            # run_checks respects chosen checks and scrubs secrets.
            await _send_json(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {"name": "run_checks", "arguments": {"path": str(repo)}},
                },
            )
            is_error, data = _tool_payload(await _read_json(proc))
            assert is_error is True and data == {"status": 409, "detail": words.CHOOSE_IN_A_TERMINAL}

            await app.state.projects.change(
                str(repo),
                checks=[{"id": "c1", "name": "pytest", "command": "pytest", "folder": ""}],
            )
            await _send_json(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {"name": "run_checks", "arguments": {"path": str(repo), "check": "c1"}},
                },
            )
            is_error, data = _tool_payload(await _read_json(proc))
            assert is_error is False and data["results"][0]["state"] == "passed"
            assert "fake-secret-value-999" not in json.dumps(data)

            # make_checkpoint calls engine `save`.
            await _send_json(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {"name": "make_checkpoint", "arguments": {"path": str(repo), "label": "before"}},
                },
            )
            is_error, data = _tool_payload(await _read_json(proc))
            assert is_error is False and data["id"] == "cp-1"

            # Concurrent ping succeeds while ask_person waits on the person.
            await _send_json(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {
                        "name": "ask_person",
                        "arguments": {"path": str(repo), "question": "Proceed?", "options": ["Yes", "No"]},
                    },
                },
            )
            pending_ask = await _wait_for_pending(client, "ask_person")
            await _send_json(proc, {"jsonrpc": "2.0", "id": 11, "method": "ping"})
            ping_reply = await _read_json(proc)
            assert ping_reply == {"jsonrpc": "2.0", "id": 11, "result": {}}

            await client.post(f"/api/agents/mcp/requests/{pending_ask['id']}", json={"answer": "Yes"})
            ask_reply = await _read_json(proc)
            assert ask_reply["id"] == 10
            is_error, data = _tool_payload(ask_reply)
            assert is_error is False and data["answer"] == "Yes"

            # notifications/cancelled drops the client-side wait so no reply is emitted for id 12.
            # Clear the row on the helper too because bridge.py detects EOF on its 10 s heartbeat.
            await _send_json(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 12,
                    "method": "tools/call",
                    "params": {"name": "ask_person", "arguments": {"path": str(repo), "question": "Cancel me?"}},
                },
            )
            cancelled_row = await _wait_for_pending(client, "ask_person")
            await _send_json(
                proc,
                {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 12}},
            )
            await asyncio.sleep(0.05)
            await client.post(f"/api/agents/mcp/requests/{cancelled_row['id']}", json={"answer": "Too late"})
            await _send_json(proc, {"jsonrpc": "2.0", "id": 13, "method": "ping"})
            after_cancel = await _read_json(proc)
            assert after_cancel == {"jsonrpc": "2.0", "id": 13, "result": {}}

            # Rotating mcp-token works without restarting hyg mcp, and unblocks open SSE requests.
            await _send_json(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 14,
                    "method": "tools/call",
                    "params": {"name": "ask_person", "arguments": {"path": str(repo), "question": "Rotated?"}},
                },
            )
            await _wait_for_pending(client, "ask_person")
            await client.post("/api/agents/mcp/rotate")
            second_token = mcp_token_path().read_text(encoding="utf-8").strip()
            assert second_token != first_token
            rotated_reply = await _read_json(proc)
            assert rotated_reply["id"] == 14 and rotated_reply["error"]["code"] == -32001

            # bring_in succeeds after approval using the newly rotated token.
            await _send_json(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 15,
                    "method": "tools/call",
                    "params": {"name": "bring_in", "arguments": {"path": copy_dir, "message": "Ship it"}},
                },
            )
            pending_bring = await _wait_for_pending(client, "bring_in")
            lander_start.assert_not_awaited()
            await client.post(f"/api/agents/mcp/requests/{pending_bring['id']}", json={"decision": "approve"})
            bring_reply = await _read_json(proc)
            assert bring_reply["id"] == 15
            is_error, data = _tool_payload(bring_reply)
            assert is_error is False and data["approved"] is True and data["started"] is True
            lander_start.assert_awaited_once()

            # EOF waits for in-flight requests to flush before exiting 0.
            await _send_json(proc, {"jsonrpc": "2.0", "id": 0, "method": "ping"})
            proc.stdin.close()
            final_reply = await _read_json(proc)
            assert final_reply == {"jsonrpc": "2.0", "id": 0, "result": {}}
            assert await asyncio.wait_for(proc.wait(), timeout=5.0) == 0
            stderr_text = (await proc.stderr.read()).decode("utf-8", errors="replace")
            assert stderr_text == ""
            assert first_token not in stderr_text and second_token not in stderr_text
            assert admin_token not in stderr_text
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()


async def test_mcp_stdio_bridge_handles_403_401_and_unreachable_port(tmp_path: Path) -> None:
    import httpx

    admin_token = "admin-token-for-tests-12345"
    config = ServerConfig(token=admin_token, default_workspace=str(tmp_path))
    app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {admin_token}"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        app.state.work.external_mcp._callers_factory = lambda _port: AsyncMock(return_value=FROM_AN_AGENT)
        await client.patch("/api/agents/mcp", json={"enabled": True})
        real_token = mcp_token_path().read_text(encoding="utf-8").strip()

        proc = await _spawn_hyg_mcp()
        assert proc.stdin is not None and proc.stderr is not None
        try:
            await _send_json(proc, {"jsonrpc": "2.0", "id": 1, "method": "ping"})
            denied = await _read_json(proc)
            assert denied == {
                "jsonrpc": "2.0",
                "id": 1,
                "error": {"code": -32003, "message": FROM_AN_AGENT},
            }

            # Wrong token produces -32001 without leaking either token.
            mcp_token_path().write_text("wrong-token-value-12345", encoding="utf-8")
            await _send_json(proc, {"jsonrpc": "2.0", "id": 2, "method": "ping"})
            rejected = await _read_json(proc)
            assert rejected["id"] == 2 and rejected["error"]["code"] == -32001
            assert real_token not in json.dumps(rejected)
            assert "wrong-token-value-12345" not in json.dumps(rejected)

            # Unreachable port produces -32000 cleanly.
            mcp_json_path().write_text(json.dumps({"port": _free_port()}), encoding="utf-8")
            await _send_json(proc, {"jsonrpc": "2.0", "id": 3, "method": "ping"})
            unreachable = await _read_json(proc)
            assert unreachable["id"] == 3 and unreachable["error"]["code"] == -32000

            proc.stdin.close()
            assert await asyncio.wait_for(proc.wait(), timeout=5.0) == 0
            assert real_token not in (await proc.stderr.read()).decode("utf-8", errors="replace")
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()


async def test_mcp_accept_header_and_sse_non_object_payload() -> None:
    import httpx

    mcp_json_path().parent.mkdir(parents=True, exist_ok=True)
    mcp_json_path().write_text(json.dumps({"port": 8765}), encoding="utf-8")
    mcp_token_path().write_text("valid-test-token-1234", encoding="utf-8")

    seen_accept: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_accept.append(request.headers.get("accept", ""))
        params = json.loads(request.content.decode("utf-8"))
        if params["id"] == 1:
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=b"event: message\ndata: 123\n\n")
        if params["id"] == 2:
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=b": waiting\n\n")
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=b'event: message\ndata: {"jsonrpc":"2.0","id":3,"result":{"text":"\\ud800"}}\n\n',
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        non_obj = await mcp_mod._forward(client, {"jsonrpc": "2.0", "id": 1, "method": "ping"})
        assert non_obj == {"jsonrpc": "2.0", "id": 1, "error": {"code": -32603, "message": mcp_mod._UNEXPECTED_REPLY}}

        closed = await mcp_mod._forward(client, {"jsonrpc": "2.0", "id": 2, "method": "ping"})
        assert closed == {"jsonrpc": "2.0", "id": 2, "error": {"code": -32001, "message": mcp_mod._STREAM_CLOSED}}

        surrogate_reply = await mcp_mod._forward(client, {"jsonrpc": "2.0", "id": 3, "method": "ping"})
        assert surrogate_reply == {"jsonrpc": "2.0", "id": 3, "result": {"text": "\ud800"}}

    assert seen_accept == ["text/event-stream", "text/event-stream", "text/event-stream"]


async def test_mcp_surrogates_duplicate_cancel_and_eof_grace(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    mcp_json_path().parent.mkdir(parents=True, exist_ok=True)
    mcp_json_path().write_text(json.dumps({"port": 8765}), encoding="utf-8")
    mcp_token_path().write_text("valid-test-token-1234", encoding="utf-8")
    monkeypatch.setattr(mcp_mod, "_EOF_GRACE_SECONDS", 0.15)

    cancelled_calls = 0
    started = asyncio.Event()
    calls_seen = 0

    async def fake_forward(_client: Any, message: dict[str, Any]) -> dict[str, Any] | None:
        nonlocal cancelled_calls, calls_seen
        if message.get("method") == "slow":
            calls_seen += 1
            if calls_seen == 2:
                started.set()
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                cancelled_calls += 1
                raise
        if message.get("method") == "surrogate_reply":
            return {"jsonrpc": "2.0", "id": message["id"], "result": {"bad": "\ud800"}}
        return {"jsonrpc": "2.0", "id": message["id"], "result": {}}

    monkeypatch.setattr(mcp_mod, "_forward", fake_forward)

    r_fd, w_fd = os.pipe()
    out = io.BytesIO()
    reader = os.fdopen(r_fd, "rb")
    try:
        with os.fdopen(w_fd, "wb") as writer:
            task = asyncio.create_task(mcp_mod.serve_stdio(in_stream=reader, out_stream=out))
            writer.write(b'{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}\n')
            writer.write(b'{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"q":"\\ud800"}}\n')
            writer.write(b'{"jsonrpc":"2.0","id":6,"method":"surrogate_reply"}\n')
            writer.write(b'{"jsonrpc":"2.0","id":20,"method":"slow"}\n')
            writer.write(b'{"jsonrpc":"2.0","id":20,"method":"slow"}\n')
            writer.flush()
            await asyncio.wait_for(started.wait(), timeout=2.0)
            writer.write(b'{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":20}}\n')
            writer.write(b'{"jsonrpc":"2.0","id":21,"method":"ping"}\n')
            writer.flush()
            await asyncio.sleep(0.05)
            # Send another unanswered slow call and close stdin; serve_stdio should exit after grace timeout.
            writer.write(b'{"jsonrpc":"2.0","id":22,"method":"slow"}\n')
            writer.flush()

        code = await asyncio.wait_for(task, timeout=2.0)
    finally:
        reader.close()
    assert code == 0
    assert cancelled_calls == 3
    lines = [json.loads(line.decode("utf-8")) for line in out.getvalue().splitlines()]
    assert lines == [
        {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}},
        {"jsonrpc": "2.0", "id": 5, "error": {"code": -32600, "message": "Invalid Request"}},
        {"jsonrpc": "2.0", "id": 6, "result": {"bad": "\ud800"}},
        {"jsonrpc": "2.0", "id": 21, "result": {}},
    ]


async def test_mcp_blocked_stdout_write_does_not_stall_signals(monkeypatch: pytest.MonkeyPatch) -> None:
    mcp_json_path().parent.mkdir(parents=True, exist_ok=True)
    mcp_json_path().write_text(json.dumps({"port": 8765}), encoding="utf-8")
    mcp_token_path().write_text("valid-test-token-1234", encoding="utf-8")

    write_entered = threading.Event()
    release_write = threading.Event()

    class _BlockingSink:
        def write(self, data: bytes) -> int:
            write_entered.set()
            release_write.wait(timeout=5.0)
            return len(data)

        def flush(self) -> None:
            pass

    async def fast_reply(_client: Any, message: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": message["id"], "result": {}}

    monkeypatch.setattr(mcp_mod, "_forward", fast_reply)

    r_fd, w_fd = os.pipe()
    reader = os.fdopen(r_fd, "rb")
    try:
        with os.fdopen(w_fd, "wb") as writer:
            task = asyncio.create_task(mcp_mod.serve_stdio(in_stream=reader, out_stream=_BlockingSink()))  # type: ignore[arg-type]
            writer.write(b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
            writer.flush()
            assert await asyncio.to_thread(write_entered.wait, 2.0)
            # Loop remains responsive while sink.write is blocked, and SIGINT exits promptly.
            signal.raise_signal(signal.SIGINT) if sys.platform == "win32" else os.kill(os.getpid(), signal.SIGINT)
            code = await asyncio.wait_for(task, timeout=2.0)
            assert code == 130
    finally:
        release_write.set()
        reader.close()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no signal that asks a program to end")
async def test_mcp_signal_during_eof_grace_exits_promptly(monkeypatch: pytest.MonkeyPatch) -> None:
    started = asyncio.Event()
    cancelled = 0

    async def slow(_client: Any, _message: dict[str, Any]) -> dict[str, Any]:
        nonlocal cancelled
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled += 1
            raise
        raise AssertionError("unreachable")

    monkeypatch.setattr(mcp_mod, "_forward", slow)

    r_fd, w_fd = os.pipe()
    out = io.BytesIO()
    reader = os.fdopen(r_fd, "rb")
    try:
        with os.fdopen(w_fd, "wb") as writer:
            task = asyncio.create_task(mcp_mod.serve_stdio(in_stream=reader, out_stream=out))
            writer.write(b'{"jsonrpc":"2.0","id":1,"method":"slow"}\n')
            writer.flush()
            await asyncio.wait_for(started.wait(), timeout=2.0)
        await asyncio.sleep(0.05)
        sent_at = time.monotonic()
        os.kill(os.getpid(), signal.SIGTERM)
        code = await asyncio.wait_for(task, timeout=2.0)
        elapsed = time.monotonic() - sent_at
    finally:
        reader.close()

    assert code == 143
    assert cancelled == 1
    assert elapsed < 2.0
    assert out.getvalue() == b""


@pytest.mark.parametrize(
    ("error", "expected_code"),
    [
        (BrokenPipeError(), 141),
        (OSError("write failed"), c.FAILED),
    ],
)
async def test_mcp_stdout_write_error_sets_exit_code(
    monkeypatch: pytest.MonkeyPatch, error: OSError, expected_code: int
) -> None:
    class _FailingSink:
        def write(self, _data: bytes) -> int:
            raise error

        def flush(self) -> None:
            pass

    async def fast_reply(_client: Any, message: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": message["id"], "result": {}}

    monkeypatch.setattr(mcp_mod, "_forward", fast_reply)

    r_fd, w_fd = os.pipe()
    reader = os.fdopen(r_fd, "rb")
    try:
        with os.fdopen(w_fd, "wb") as writer:
            task = asyncio.create_task(
                mcp_mod.serve_stdio(in_stream=reader, out_stream=_FailingSink())  # type: ignore[arg-type]
            )
            writer.write(b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
            writer.flush()
            code = await asyncio.wait_for(task, timeout=2.0)
    finally:
        reader.close()

    assert code == expected_code


def test_talk_rejects_mcp_and_allows_skill(monkeypatch: pytest.MonkeyPatch) -> None:
    inputs = iter(["/mcp", "/mcp --skill"])

    def next_message() -> str:
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("talk() must not start stdio MCP bridging")

    monkeypatch.setattr(main_mod, "_one_message", next_message)
    monkeypatch.setattr(mcp_mod, "load_connection", forbidden)
    monkeypatch.setattr(mcp_mod, "serve_stdio", forbidden)

    _, first, _ = read([])
    out, err = io.StringIO(), io.StringIO()
    assert main_mod.talk(first, Screen(out=out, err=err)) == c.DONE
    assert "Run hyg mcp from an MCP client" in err.getvalue()
    assert mcp_mod.SKILL_TEXT.rstrip("\n") in out.getvalue()


# --------------------------------------------------------------- catalog IDs


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("claude", "claude"),
        ("claude-code", "claude"),
        ("codex", "codex"),
        ("antigravity", "antigravity"),
        ("agy", "antigravity"),
        ("opencode", "opencode"),
        ("kiro", "kiro"),
        ("copilot", "copilot"),
        ("grok", "grok"),
        ("mac", "local"),
        ("local", "local"),
        ("claude:work", "claude:work"),
        ("Claude:Work", "claude:work"),
        ("codex:personal", "codex:personal"),
        ("acp:my-acp_1", "acp:my-acp_1"),
        ("api:openrouter", "api:openrouter"),
    ],
)
def test_hyg_agent_flag_accepts_catalog_ids(raw: str, expected: str) -> None:
    _, run_args, _ = read(["-a", raw, "fix it"])
    assert run_args.agent == expected
    _, go_args, _ = read(["go", "-a", raw, "continue"])
    assert go_args.agent == expected


@pytest.mark.parametrize("raw", ["", "   ", "bad agent", "../etc", "-bad", "a" * 65])
def test_hyg_agent_flag_rejects_invalid_ids(raw: str) -> None:
    with pytest.raises(HygProblem, match="invalid agent ID"):
        read([f"-a={raw}", "fix it"])
    with pytest.raises(HygProblem):
        read(["-a", raw, "fix it"])


class _FakeAgentsMac:
    def __init__(self, agents: list[dict[str, Any]], *, session: dict[str, Any] | None = None) -> None:
        self.agents = agents
        self.session = session or {
            "id": "abcd1234",
            "title": "Existing",
            "workspace_path": "/tmp/demo",
            "agent_id": "claude",
            "model_id": "default",
            "agent_mode": "agent",
            "updated_at": "2026-01-01T00:00:00Z",
            "is_active": False,
        }
        self.calls: list[tuple[str, str, Any]] = []
        self.polls = 0

    async def get(self, path: str, **_: Any) -> Any:
        self.calls.append(("GET", path, None))
        if path == "/api/sessions":
            return {"sessions": [self.session]}
        if path == "/api/agents":
            return {"agents": self.agents}
        if path == "/api/agents?in_view=true":
            self.polls += 1
            for agent in self.agents:
                if agent["id"] == "codex:work" and self.polls >= 1:
                    agent["state"] = "ready"
                    agent["sign_in"] = None
            return {"agents": self.agents}
        raise AssertionError(f"Unexpected GET {path}")

    async def post(self, path: str, body: dict[str, Any] | None = None, **_: Any) -> Any:
        self.calls.append(("POST", path, body))
        if path == "/api/sessions":
            return {
                **self.session,
                "agent_id": (body or {})["agent_id"],
                "model_id": (body or {}).get("model_id") or "default",
                "agent_mode": (body or {}).get("agent_mode") or "agent",
            }
        if path.endswith("/sign-in"):
            agent_id = path.removeprefix("/api/agents/").removesuffix("/sign-in")
            target = next((a for a in self.agents if a["id"] == agent_id), None)
            if target is None:
                raise HygProblem("Invalid agent ID.")
            target["sign_in"] = {"state": "waiting", "line": "Open page", "link": "https://example.com", "code": None}
            return dict(target)
        raise AssertionError(f"Unexpected POST {path}")

    async def patch(self, path: str, body: dict[str, Any]) -> Any:
        self.calls.append(("PATCH", path, body))
        self.session.update(body)
        return dict(self.session)

    async def delete(self, path: str) -> Any:
        self.calls.append(("DELETE", path, None))
        return {}


def _desk(mac: _FakeAgentsMac, argv: list[str], folder: Path) -> tuple[c.Desk, io.StringIO, io.StringIO]:
    _, args, _ = read(argv)
    args.folder = str(folder)
    out, err = io.StringIO(), io.StringIO()
    return c.Desk(mac, Screen(out=out, err=err), None, args), out, err  # type: ignore[arg-type]


async def test_begin_go_and_agents_support_catalog_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agents = [
        {
            "id": "claude:work",
            "name": "Claude Code",
            "label": "Work",
            "state": "ready",
            "plan": "Team",
            "found_in": None,
            "usage": [],
            "models": [{"id": "default", "name": "Its default", "efforts": []}],
            "notes": [],
        },
        {
            "id": "api:openrouter",
            "name": "OpenRouter",
            "kind": "api",
            "state": "ready",
            "plan": None,
            "found_in": None,
            "usage": [],
            "models": [{"id": "anthropic/claude-sonnet-4", "name": "Claude Sonnet 4", "efforts": []}],
            "notes": [],
        },
        {
            "id": "acp:missing-tool",
            "name": "Custom ACP",
            "kind": "acp",
            "state": "missing",
            "detail": "Custom ACP isn’t installed.",
            "install": None,
            "sign_in_on": [],
            "usage": [],
            "models": [],
            "notes": [],
        },
    ]
    mac = _FakeAgentsMac(agents)

    desk, _, err = _desk(mac, ["-a", "claude:work", "fix it"], tmp_path)
    created = await c.begin(desk)
    assert created["agent_id"] == "claude:work"
    assert "Claude Code, Work" in err.getvalue()

    desk_api, _, _ = _desk(mac, ["-a", "api:openrouter", "-m", "sonnet", "hi"], tmp_path)
    created_api = await c.begin(desk_api)
    assert created_api["agent_id"] == "api:openrouter"
    assert created_api["model_id"] == "anthropic/claude-sonnet-4"

    # go() resolves catalog IDs when patching an existing session.
    fake_follow = AsyncMock(return_value=0)
    monkeypatch.setattr(c, "follow", fake_follow)
    mac.session["workspace_path"] = str(tmp_path)
    desk_go, _, _ = _desk(mac, ["go", "-a", "claude:work", "next"], tmp_path)
    desk_go.args.session = ["abcd"]
    assert await c.go(desk_go) == 0
    assert ("PATCH", "/api/sessions/abcd1234", {"agent_id": "claude:work"}) in mac.calls
    fake_follow.assert_awaited_once()
    assert fake_follow.await_args.args[1]["agent_id"] == "claude:work"
    assert fake_follow.await_args.args[2] == "next"

    # `hyg agents` prints account label and handles missing ACP entries without install metadata.
    desk_list, out, _ = _desk(mac, ["agents"], tmp_path)
    assert await c.agents(desk_list) == 0
    listing = out.getvalue()
    assert "Claude Code, Work  ready, Team plan" in listing
    assert "Custom ACP  isn’t installed." in listing


async def test_agents_sign_in_accepts_catalog_ids(tmp_path: Path) -> None:
    def make_agents() -> list[dict[str, Any]]:
        return [
            {
                "id": "claude",
                "name": "Claude Code",
                "state": "ready",
                "sign_in_on": [],
                "install": None,
                "detail": None,
                "sign_in": None,
            },
            {
                "id": "codex:work",
                "name": "Codex",
                "label": "Work",
                "state": "signed_out",
                "sign_in_on": ["mac", "phone"],
                "install": None,
                "detail": "Sign in to Codex.",
                "sign_in": None,
            },
            {
                "id": "opencode",
                "name": "OpenCode",
                "state": "signed_out",
                "sign_in_on": ["mac"],
                "install": None,
                "detail": "Sign in to OpenCode.",
                "sign_in": None,
            },
        ]

    mac = _FakeAgentsMac(make_agents())
    desk, out, err = _desk(mac, ["agents", "sign-in", "Codex:Work"], tmp_path)
    assert await c.agents(desk) == 0
    assert ("POST", "/api/agents/codex:work/sign-in", {"on": "mac"}) in mac.calls
    assert "GET" not in [call[0] for call in mac.calls[:1]]
    assert "Open page" in err.getvalue()
    assert "Codex, Work  ready" in out.getvalue()

    # Unknown catalog IDs, local, and malformed IDs fail with plain guidance.
    for bad in ("codex:missing", "local", "../bad"):
        desk_bad, _, _ = _desk(_FakeAgentsMac(make_agents()), ["agents", "sign-in", bad], tmp_path)
        with pytest.raises(HygProblem, match=rf"Unknown agent “{re.escape(bad)}”\. Choose"):
            await c.agents(desk_bad)

    # Fallback choices exclude api/acp entries and cap the list with a pointer to hyg agents.
    crowded = [
        {"id": "api:openrouter", "name": "OpenRouter", "kind": "api"},
        {"id": "acp:custom", "name": "Custom ACP", "kind": "acp"},
        *[{"id": f"codex:acct-{idx}", "name": "Codex", "kind": "account"} for idx in range(10)],
    ]
    desk_crowded, _, _ = _desk(_FakeAgentsMac(crowded), ["agents", "sign-in", "codex:none"], tmp_path)
    with pytest.raises(HygProblem) as crowded_err:
        await c.agents(desk_crowded)
    msg = str(crowded_err.value)
    assert "api:openrouter" not in msg and "acp:custom" not in msg
    assert "codex:acct-0" in msg and "codex:acct-7" in msg and "codex:acct-8" not in msg
    assert "or another ID from hyg agents" in msg

    # Disappearing mid-sign-in raises HygProblem rather than StopIteration.
    class _VanishingMac(_FakeAgentsMac):
        async def get(self, path: str, **_: Any) -> Any:
            if path == "/api/agents?in_view=true":
                return {"agents": []}
            return await super().get(path)

    desk_gone, _, _ = _desk(_VanishingMac(make_agents()), ["agents", "sign-in", "codex:work"], tmp_path)
    with pytest.raises(HygProblem, match="codex:work isn’t available here"):
        await c.agents(desk_gone)

    # Cancellation during sign-in sends DELETE for the catalog ID.
    class _SlowMac(_FakeAgentsMac):
        async def get(self, path: str, **_: Any) -> Any:
            if path == "/api/agents?in_view=true":
                await asyncio.sleep(30)
            return await super().get(path)

    slow_mac = _SlowMac(make_agents())
    desk_cancel, _, _ = _desk(slow_mac, ["agents", "sign-in", "codex:work"], tmp_path)
    task = asyncio.create_task(c.agents(desk_cancel))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert ("DELETE", "/api/agents/codex:work/sign-in", None) in slow_mac.calls


async def test_agents_sign_in_handles_older_helper_422(tmp_path: Path) -> None:
    class _OlderHelperMac(_FakeAgentsMac):
        async def post(self, path: str, body: dict[str, Any] | None = None, **_: Any) -> Any:
            if path.endswith("/sign-in"):
                raise HygProblem("Hypergravity returned error 422.")
            return await super().post(path, body)

    legacy_agents = [
        {"id": "claude", "name": "Claude Code", "state": "ready"},
        {"id": "codex", "name": "Codex", "state": "signed_out"},
        {"id": "antigravity", "name": "Antigravity", "state": "signed_out"},
    ]

    desk_bogus, _, _ = _desk(_OlderHelperMac(legacy_agents), ["agents", "sign-in", "bogus"], tmp_path)
    with pytest.raises(HygProblem, match=r"Unknown agent “bogus”\. Choose claude, codex, or antigravity\."):
        await c.agents(desk_bogus)

    for newer in ("codex:work", "opencode", "kiro", "copilot", "grok"):
        desk_new, _, _ = _desk(_OlderHelperMac(legacy_agents), ["agents", "sign-in", newer], tmp_path)
        with pytest.raises(HygProblem, match="Update Hypergravity on your computer to use this command"):
            await c.agents(desk_new)

    desk_legacy, _, _ = _desk(_OlderHelperMac(legacy_agents), ["agents", "sign-in", "codex"], tmp_path)
    with pytest.raises(HygProblem, match="Hypergravity returned error 422."):
        await c.agents(desk_legacy)


def test_why_not_tolerates_missing_fields() -> None:
    assert c.why_not({"id": "x", "name": "X", "state": "signed_out", "detail": "Sign in."}) == "Sign in."
    assert c.why_not({"id": "x", "name": "X", "state": "too_old", "detail": "Too old."}) == "Too old."
    assert c.why_not({"id": "x", "name": "X", "state": "missing", "detail": "Not installed."}) == "Not installed."
    assert c.why_not({"id": "x", "name": "X", "state": "problem"}) == "X isn’t responding."


@pytest.mark.parametrize("action", ["install", "check", "update"])
async def test_hyg_agent_setup_in_the_terminal(tmp_path: Path, action: str) -> None:
    class Setup(_FakeAgentsMac):
        async def get(self, path: str, **kwargs: Any) -> Any:
            if path == "/api/agents/pi/update":
                return {"latest": "1.2.3"}
            if path == "/api/terminals":
                assert kwargs["params"] == {"session": "install-pi"}
                return {"terminals": [{"id": "tab", "status": "exited", "exit_code": 0}]}
            if path == "/api/terminals/tab/log":
                return {"text": "Terminal output"}
            if path == "/api/agents?again=true":
                return {"agents": self.agents}
            return await super().get(path, **kwargs)

        async def post(self, path: str, body: dict[str, Any] | None = None, **kwargs: Any) -> Any:
            self.calls.append(("POST", path, body))
            return {"id": "tab", "session_id": "install-pi"}

    mac = Setup([{"id": "pi", "state": "ready"}])
    desk, out, err = _desk(mac, ["agents", action, "pi"], tmp_path)
    assert await c.agents(desk) == 0
    writes = [call for call in mac.calls if call[0] == "POST"]
    assert writes == ([] if action == "check" else [("POST", f"/api/agents/pi/{action}", {})])
    assert ("1.2.3" if action == "check" else "Terminal output") in out.getvalue() + err.getvalue()
