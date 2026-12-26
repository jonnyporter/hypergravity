"""Deleting the last open conversation must not hide a copy that stayed on disk."""

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hypergravity_server import main
from tests.test_list_org import client  # noqa: F401


def test_delayed_notice_without_an_open_session(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(main, "UNDO_DELETE_SECONDS", 0.05)

    async def kept(
        session: main.SessionSummary, agent: main.AgentRunner, *, project_root: str | None,
        projects: main.Projects, repos: list[main.RepoRecord] | None,
    ) -> tuple[str, str]:
        assert session.id == sid
        assert projects is client.app.state.projects
        return "Kept the copy", "See the folder"

    monkeypatch.setattr(main, "_remove_session_files", kept)
    sid = client.post("/api/sessions", json={"workspace_path": str(tmp_path)}).json()["id"]
    with client.websocket_connect("/ws/events") as events:
        reply = client.delete(f"/api/sessions/{sid}?undo=true")
        assert reply.json()["deleted"] and "kept" not in reply.json()

        async def purged() -> None:
            async with asyncio.timeout(5):
                while sid in client.app.state.pending_purges:
                    await asyncio.sleep(0.01)

        assert client.portal is not None
        client.portal.call(purged)
        events.send_json({"type": "ping"})
        assert events.receive_json() == {
            "type": "session_purged", "session_id": sid, "kept": "Kept the copy", "note": "See the folder",
        }
        assert events.receive_json() == {"type": "pong"}
