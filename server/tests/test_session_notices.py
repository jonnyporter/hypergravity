"""Only a Mac that asked for session changes wakes on a write."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from office import client, own_surroundings

from hypergravity_server.main import EventHub


def test_session_changes_without_a_conversation_open(client: TestClient, tmp_path: Path) -> None:
    ping = {"type": "ping", "watch_sessions": True}
    with client.websocket_connect("/ws/events") as ws:
        ws.send_json(ping)
        assert ws.receive_json() == {"type": "pong"}
        assert ws.receive_json() == {"type": "sessions_changed"}
        response = client.post("/api/sessions", json={"workspace_path": str(tmp_path)})
        assert response.is_success
        # A ping bounds the wait even if the notification is missing.
        assert client.portal
        client.portal.call(asyncio.sleep, 1.2)
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "sessions_changed"}
        assert ws.receive_json() == {"type": "pong"}


async def test_writes_coalesce_and_never_go_to_remote_or_old_clients() -> None:
    hub = EventHub()
    mac, phone, old = AsyncMock(), AsyncMock(), AsyncMock()
    try:
        hub.connect(phone, is_remote=True)
        hub.connect(old)
        hub.watch_sessions(phone)
        hub.changed()
        assert hub._notice is None
        hub.connect(mac)
        hub.watch_sessions(mac)
        for _ in range(100):
            hub.changed()
        await asyncio.sleep(1.2)
        assert mac.send_json.await_count == 2
        mac.send_json.assert_awaited_with({"type": "sessions_changed"})
        phone.send_json.assert_not_awaited()
        old.send_json.assert_not_awaited()
        hub.changed()
    finally:
        hub.close_all()
    assert hub._notice is None
