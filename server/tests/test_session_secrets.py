"""A phone that reconnects sees the same filtered status as a live subscriber."""

from pathlib import Path

from fastapi.testclient import TestClient
from office import client  # noqa: F401


def test_status_at_reconnect(client: TestClient, tmp_path: Path) -> None:
    secret = "private-token-value-123456"
    sid = client.post("/api/sessions", json={"workspace_path": str(tmp_path)}).json()["id"]
    runner = client.app.state.agent

    async def working() -> None:
        runner._rt(sid).active_run_id = "test"
        await runner._set_status_and_broadcast(sid, "thinking", f"Checking {secret}")
        await runner.handle_steer(sid, "Next", attachments=[{"kind": "window", "title": "Window", "text": secret}])
        (tmp_path / ".env").write_text(f"API_TOKEN={secret}\n")
        await runner.nets.begin(sid, str(tmp_path))

    assert client.portal is not None
    client.portal.call(working)
    try:
        detail = client.get(f"/api/sessions/{sid}").json()
        assert detail["queued_steers"][0]["attachments"][0]["text"] == "(hidden: API_TOKEN)"
        assert detail["active_detail"] == "Checking (hidden: API_TOKEN)"
        assert secret not in str(detail)
    finally:
        runner._rt(sid).active_run_id = None
