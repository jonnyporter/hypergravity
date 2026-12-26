"""New phones can connect to helpers from before language switching."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from hypergravity_server.main import dispatch_ws_client_event


@pytest.mark.asyncio
async def test_only_a_capable_session_advertises_locale_changes() -> None:
    send = AsyncMock()
    agent = SimpleNamespace(broadcaster=SimpleNamespace())

    async def ping(**fields: str) -> None:
        await dispatch_ws_client_event(
            session_id="session", payload={"type": "ping", **fields},
            agent=agent, send_json=send, rights="look",
        )

    await ping(locale="ja")
    send.assert_awaited_once_with({"type": "pong"})
    agent.broadcaster.set_locale = AsyncMock()
    await ping()
    send.assert_awaited_with({"type": "pong"})
    await ping(locale="ja")
    send.assert_awaited_with({"type": "pong", "supports_set_locale": True})
