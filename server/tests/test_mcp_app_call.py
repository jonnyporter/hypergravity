"""An app in an answer can only request its own tools, through the usual approvals."""

import asyncio
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from hypergravity_server.mcp_client import McpCallResult, normalize_tools
from hypergravity_server.tools_store import ServerRecord, ToolRecord, _RuntimeState
from tests.test_list_org import KEY, _make_app

URI = "ui://board/page"
SECRET = "private-token-value-123456"
LISTED = [
    {"name": "show", "_meta": {"ui": {"resourceUri": URI}}},
    {"name": "other"},
]


class Board:
    state = "ready"

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_raw_tools(self) -> list[dict[str, Any]]:
        return LISTED

    async def call_tool(self, name: str, arguments: dict[str, Any], *, timeout: float) -> McpCallResult:
        self.calls.append((name, arguments))
        return McpCallResult(f"board {SECRET}")

    async def close(self) -> None:
        pass


@pytest.mark.parametrize("decision", ["reject", "approve", "stop", "replace", "cancel"])
async def test_app_call(tmp_path: Path, decision: str) -> None:
    app = _make_app(tmp_path)
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
    async with (
        asyncio.timeout(15 if sys.platform != "win32" else 60), app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://mac", headers={"Authorization": f"Bearer {KEY}"}) as mac,
    ):
        (tmp_path / ".env").write_text(f"API_TOKEN={SECRET}\n")
        sid = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path), "agent_mode": "agent"})).json()["id"]
        store = app.state.tools
        record = ServerRecord(
            id="board", name="Board", transport="http", enabled=True, url="https://board.example/mcp",
            tools=[ToolRecord(name=t.name, schema_hash=t.schema_hash, enabled=True, mode="ask")
                   for t in normalize_tools(LISTED).tools],
        )
        store.config.servers.append(record)
        store._runtime[record.id] = _RuntimeState("ready")
        board = Board()
        store._clients[record.id] = board
        path = "/api/tools/mcp-app/call"
        body = dict(session=sid, server="board", uri=URI, tool="show", arguments='{"x":1}')
        for change in ({"tool": "other"}, {"server": "wrong"}, {"uri": "ui://other"}):
            assert (await mac.post(path, json=body | change)).status_code == 403
        for mode in ("ask", "plan"):
            await app.state.db.update_session(sid, agent_mode=mode)
            assert (await mac.post(path, json=body)).status_code == 403
        await app.state.db.update_session(sid, agent_mode="agent")
        assert not await app.state.db.list_messages(sid)
        events: list[dict[str, Any]] = []
        broadcaster = app.state.agent.broadcaster
        previous = broadcaster.on_event

        def heard(session: str, event: dict[str, Any]) -> None:
            previous(session, event)
            if session == sid:
                events.append(event)

        broadcaster.on_event = heard
        task = asyncio.create_task(mac.post(path, json=body))
        while not (pending := await app.state.db.list_pending_approvals(sid)):
            if task.done():
                pytest.fail(str(task.result().text))
            await asyncio.sleep(0.01)
        assert len(pending) == 1 and not board.calls
        assert (await mac.post(path, json=body)).status_code == 403
        if decision in ("stop", "cancel"):
            while not any(e["type"] == "approval_required" for e in events):
                await asyncio.sleep(0.01)
            if decision == "stop":
                await app.state.agent.stop(sid)
                assert (await task).status_code == 403
            else:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            assert [e["approval_id"] for e in events if e["type"] == "approval_cancelled"] == [pending[0].id]
            assert not await app.state.db.list_pending_approvals(sid)
            assert not board.calls and not app.state.agent.is_running(sid)
            assert (await app.state.db.list_messages(sid))[-1].tool_calls[0].status == "rejected"
            return
        if decision == "replace":
            store._clients[record.id] = Board()
        answer = "approve" if decision == "replace" else decision
        reply = await mac.post(f"/api/approvals/{pending[0].id}", json={"decision": answer})
        assert reply.is_success, reply.text
        result = await task
        assert result.is_success and SECRET not in result.text
        detail = (await mac.get(f"/api/sessions/{sid}")).json()
        assert not detail["is_active"] and not detail["pending_approvals"]
        step = detail["messages"][-1]["tool_calls"][0]
        assert step["status"] == result.json()["status"]
        if decision == "approve":
            assert board.calls == [("show", {"x": 1})]
            assert "(hidden: API_TOKEN)" in step["output"] and SECRET not in str(detail)
            assert "board" in app.state.work.tainted_by(sid)
        else:
            assert not board.calls and not store._clients[record.id].calls
            assert step["status"] == "rejected"
