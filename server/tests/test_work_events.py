"""Only a person can decide. Listeners share a bounded history of work."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from office import Office, desk, git, office, own_surroundings  # noqa: F401
from test_external_mcp import _call_tool, _init_repo, _raw_mcp, _sse_json, _wait_for_pending
from test_hyg_mcp import _read_json, _send_json, _spawn_hyg_mcp

from hypergravity_server import git_work, tools
from hypergravity_server.agents.external_mcp import mcp_token_path
from hypergravity_server.config import ServerConfig, get_db_path
from hypergravity_server.db import Database, utc_now
from hypergravity_server.main import create_app
from hypergravity_server.models import Work, WorkChecks
from hypergravity_server.work_checks import WrittenCheck
from hypergravity_server.work_events import RESOURCE, EventWait, WorkEvents, transitions


def _patience(seconds: int) -> int:
    """Programs take longer to start on Windows."""
    return seconds if sys.platform != "win32" else 60


async def listening(feed: WorkEvents, count: int) -> None:
    async with asyncio.timeout(5):
        while feed.listeners != count:
            await asyncio.sleep(0.01)


async def test_ten_waiters_share_one_scan_and_restart_moves_past_old_cursors(tmp_path: Path) -> None:
    path = tmp_path / "events.db"
    db = Database(path)
    await db.init()
    session = await db.create_session(title="Notes", workspace_path=str(tmp_path), model_id="default")
    feed = WorkEvents(db, capacity=3)
    scans: list[str] = []

    async def scan(sid: str) -> None:
        scans.append(sid)

    db.prepare_search = scan
    feed.idle_change()
    assert not scans and not feed.listening()
    async with db._connect() as conn:
        assert not await conn.execute_fetchall("SELECT * FROM event_clock")
    start = (await feed.wait(EventWait(timeout=0)))["cursor"]
    wait = EventWait(since=start, project=str(tmp_path), kind="ready", timeout=3)
    tasks = [asyncio.create_task(feed.wait(wait)) for _ in range(10)]
    await listening(feed, 10)
    await feed.publish(session, str(tmp_path / "other"), "ready", ["ready"])
    await feed.publish(session, str(tmp_path), "needs_you", ["needs_you"])
    assert not any(task.done() for task in tasks)
    await feed.publish(session, str(tmp_path), "ready", ["finished", "ready"])
    results = await asyncio.gather(*tasks)
    assert scans == [session.id] * 3
    assert all(result == results[0] for result in results)
    assert results[0] == {
        "events": [{"number": start + 4, "kind": "ready", "state": "ready", "title": "Notes", "session_id": session.id}],
        "cursor": start + 4, "missed": False,
    }
    assert feed.listeners == 0 and not feed.listening()
    assert (await feed.wait(EventWait(since=start, timeout=0)))["missed"]
    cursor = results[0]["cursor"]
    assert (await feed.wait(EventWait(since=cursor, timeout=0)))["events"] == []
    sleeping = asyncio.create_task(feed.wait(EventWait(since=cursor)))
    await listening(feed, 1)
    sleeping.cancel()
    with pytest.raises(asyncio.CancelledError):
        await sleeping
    assert feed.listeners == 0
    feed.idle_change()
    gap = await feed.wait(EventWait(since=cursor, timeout=0))
    assert gap["missed"] and gap["cursor"] > cursor
    reopened = Database(path)
    await reopened.init()
    new = WorkEvents(reopened)
    lost = await new.wait(EventWait(since=gap["cursor"], timeout=0))
    assert lost["missed"] and lost["cursor"] > gap["cursor"]
    await new.publish(session, str(tmp_path), "done", ["in_main"])
    [event] = (await new.wait(EventWait(since=lost["cursor"], timeout=0)))["events"]
    assert event["number"] > lost["cursor"] and event["kind"] == "in_main"


def test_work_transitions_leave_the_command_and_question_behind() -> None:
    work = Work(state="needs_you", why="checks_failed", line="private", checks=WorkChecks(
        state="failed", name="private command", first_failure="private output", failed=1, at="first",
    ))
    assert transitions(None, work) == ["needs_you", "check_failed"]
    assert transitions(work, work.model_copy(update={"line": "new output"})) == []
    ready = Work(state="ready", why="checked", line="private")
    assert transitions(work, ready) == ["ready"]
    landed = Work(state="done", why="in_main", line="private")
    assert transitions(ready, landed) == ["in_main"]
    assert transitions(landed, landed) == []


async def test_unattended_question_and_completed_run(office: Office) -> None:
    desk = office.desk
    session = await desk.session("claude")
    runner = desk.runner
    sid = session.id
    runner.broadcaster.disconnect(sid, desk.seen)
    assert not runner.broadcaster.has_listeners(sid)
    feed = office.keeper.feed
    cursor = (await feed.wait(EventWait(timeout=0)))["cursor"]
    needs = asyncio.create_task(feed.wait(EventWait(since=cursor, timeout=_patience(5), kind="needs_you")))
    await listening(feed, 1)
    await runner.handle_user_message(sid, "ask")
    page = await needs
    [event] = page["events"]
    assert event["session_id"] == sid and event["state"] == "needs_you"
    assert "colour" not in json.dumps(page)
    work = await office.work(session)
    assert work.asks
    end = asyncio.create_task(feed.wait(EventWait(since=page["cursor"], timeout=_patience(5), kind="finished")))
    await listening(feed, 1)
    await runner.resolve_question(work.asks.id, "Red")
    completed = await end
    assert [item["session_id"] for item in completed["events"]] == [sid]
    assert "Red" not in json.dumps(completed)


async def test_check_failure_does_not_name_a_command(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    session = await office.copy()
    await office.keeper.look(session.id)
    await office.desk.runner.db.begin_run(session.id, utc_now())
    (Path(session.workspace_path) / "change.txt").write_text("change")
    await office.desk.runner.db.end_run(session.id, "completed")
    checker = office.keeper.checker
    checks = await checker.choose(session, [WrittenCheck(command="echo private-command", name="private-build")])
    monkeypatch.setattr("hypergravity_server.work_checks.command_profile", Mock(side_effect=tools.WorkspaceSecurityError()))
    feed = office.keeper.feed
    failure = asyncio.create_task(feed.wait(EventWait(kind="check_failed", timeout=_patience(8))))
    await listening(feed, 1)
    await checker.run(session, checks)
    [event] = (await failure)["events"]
    assert event["state"] == "needs_you" and event["session_id"] == session.id
    assert "private" not in json.dumps(event) and "echo" not in json.dumps(event)


async def test_a_copy_becomes_ready_and_reaches_main(office: Office) -> None:
    session = await office.copy()
    feed = office.keeper.feed
    root = str(office.repo)
    ready = asyncio.create_task(feed.wait(EventWait(kind="ready", project=root, timeout=_patience(15))))
    landed = asyncio.create_task(feed.wait(EventWait(kind="in_main", project=root, timeout=_patience(15))))
    try:
        await listening(feed, 2)
        await office.writes(session)
        [first] = (await ready)["events"]
        assert first["session_id"] == session.id and first["state"] == "ready"
        await git_work.commit(session.workspace_path, "Say hello")
        await office.keeper._look_now(session.id)
        branch = git(Path(session.workspace_path), "branch", "--show-current")
        git(office.repo, "merge", "-q", "--no-ff", "-m", "Bring it in", branch)
        await office.keeper._look_now(session.id)
        [last] = (await landed)["events"]
        assert last["number"] > first["number"] and last["state"] == "done"
        assert root not in json.dumps([first, last])
    finally:
        ready.cancel()
        landed.cancel()
        await asyncio.gather(ready, landed, return_exceptions=True)


async def test_mcp_resource_wait_and_every_decision_stays_with_a_person(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    admin = "admin-token-for-tests-12345"
    config = ServerConfig(token=admin, default_workspace=str(repo))
    app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
                          base_url="http://mac", headers={"Authorization": f"Bearer {admin}"}) as client,
    ):
        work = app.state.work
        work.external_mcp._callers_factory = lambda _port: None
        made = (await client.post("/api/sessions", json={"workspace_path": str(repo), "title": "Notes"})).json()
        session = await app.state.db.get_session(made["id"])
        assert session
        port = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()["port"]
        token = mcp_token_path().read_text().strip()
        outside = {"Authorization": f"Bearer {token}"}
        path = "/api/agents/events"
        assert (await client.get(path, params={"timeout": 0}, headers=outside)).status_code == 401
        page = await client.get(path, params={"timeout": 0})
        assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
        disconnected = asyncio.create_task(client.get(path))
        await listening(work.feed, 1)
        disconnected.cancel()
        with pytest.raises(asyncio.CancelledError):
            await disconnected
        await listening(work.feed, 0)
        for route in ("/ws/events", f"/ws/sessions/{session.id}"):
            with pytest.raises(WebSocketDisconnect) as refused, TestClient(app).websocket_connect(route, headers=outside):
                pytest.fail("An external token opened a socket")
            assert refused.value.code == 4401

        async def call(name: str, **params: Any) -> tuple[int, bool, dict[str, Any]]:
            return await _call_tool(port, token, name, params)

        for bad in ({"timeout": 61}, {"timeout": -1}, {"since": -1}, {"kind": "cmd"}, {"project": "."}):
            assert (await call("wait_events", **bad))[1]
            assert (await client.get(path, params=bad)).status_code == 422

        proc = await _spawn_hyg_mcp()

        async def rpc(method: str, **params: Any) -> dict[str, Any]:
            await _send_json(proc, {"jsonrpc": "2.0", "id": 3, "method": method, "params": params})
            return await _read_json(proc)

        try:
            hello = await rpc("initialize", protocolVersion="2025-06-18")
            assert hello["result"]["capabilities"]["resources"]["subscribe"]
            tools = (await rpc("tools/list"))["result"]["tools"]
            [wait] = [row for row in tools if row["name"] == "wait_events"]
            assert wait["annotations"]["readOnlyHint"] and "Only a person" in wait["description"]
            assert (await rpc("resources/list"))["result"]["resources"][0]["uri"] == RESOURCE
            assert "error" in await rpc("resources/subscribe", uri="file:///unknown")
            assert (await rpc("resources/subscribe", uri=RESOURCE))["result"] == {}
            await listening(work.feed, 1)
            cursor = (await client.get(path, params={"timeout": 0})).json()["cursor"]
            waiter = asyncio.create_task(call("wait_events", timeout=5, since=cursor, project=str(repo), kind="ready"))
            await listening(work.feed, 2)
            await work.feed.publish(session, str(repo), "ready", ["ready"])
            code, error, received = await waiter
            assert code == 200 and not error
            assert (await _read_json(proc)) == {
                "jsonrpc": "2.0", "method": "notifications/resources/updated", "params": {"uri": RESOURCE},
            }
            resource = (await rpc("resources/read", uri=RESOURCE))["result"]["contents"][0]
            assert json.loads(resource["text"]) == received
            assert received == (await client.get(path, params={"timeout": 0, "since": cursor})).json()
            [row] = received["events"]
            assert row == {"number": received["cursor"], "session_id": session.id, "title": "Notes",
                           "state": "ready", "kind": "ready"}
            assert (await rpc("resources/unsubscribe", uri=RESOURCE))["result"] == {}
            await listening(work.feed, 0)
            key = "private-value-4589271"
            (repo / ".env").write_text(f"KEY={key}\n")
            cursor = received["cursor"]
            for title in (f"Run {key}", "cat /private/file", "echo x && touch y"):
                await work.feed.publish(session.model_copy(update={"title": title}), str(repo), "done", ["in_main"])
            recent = (await call("wait_events", since=cursor, timeout=0))[2]
            assert [e["title"] for e in recent["events"]] == ["", "", ""]
            assert key not in json.dumps(recent)

            requesting = asyncio.create_task(call("ask_person", path=str(repo), question="Private choice?"))
            pending = await _wait_for_pending(client, "ask_person")
            for method, data in (("question_answer", {"answer": "Yes"}), ("approval_decision", {"decision": "approve"})):
                params = {"id": pending["id"], **data}
                assert "error" in await rpc(method, **params)
                assert "error" in await rpc("tools/call", name=method, arguments=params)
                assert "error" in await rpc("resources/read", uri=RESOURCE, **params)
                assert "error" in await rpc("resources/subscribe", uri=RESOURCE, **params)
                assert "error" in await rpc("resources/unsubscribe", uri=RESOURCE, **params)
                assert (await call("wait_events", **params))[1]
                assert (await client.get(path, params=params)).status_code == 422
                _, raw = await _raw_mcp(port, token=token, payload={"id": 1, "method": method, "params": params})
                assert "error" in _sse_json(raw)
                for route in ("questions", "approvals", "agents/mcp/requests"):
                    denied = await client.post(f"/api/{route}/{pending['id']}", headers=outside, json=data)
                    assert denied.status_code == 401
                assert not requesting.done()
            assert (await client.post(f"/api/agents/mcp/requests/{pending['id']}", json={"answer": "No"})).is_success
            assert (await requesting)[2]["answer"] == "No"
            assert (await rpc("resources/subscribe", uri=RESOURCE))["result"] == {}
            await listening(work.feed, 1)
        finally:
            assert proc.stdin
            proc.stdin.close()
            assert await asyncio.wait_for(proc.wait(), 8) == 0
            await listening(work.feed, 0)
