"""A terminal is a separate decision on the Mac, and needs full rights."""

from pathlib import Path

from fastapi.testclient import TestClient

from tests.test_terminal_perms import _pair
from tests.test_workers_api import _make_app


def test_change_device_access(tmp_path: Path) -> None:
    app, config = _make_app(tmp_path)
    with TestClient(app, headers={"Authorization": f"Bearer {config.token}"}) as mac:
        keys, _ = _pair(app.state.devices)
        route = f"/api/devices/{keys.id}"
        changed = mac.patch(route, json={"allow_terminal": True})
        assert changed.status_code == 200 and changed.json()["allow_terminal"]
        assert changed.json()["rights"] == "all"
        assert mac.patch(route, json={"allow_terminal": "yes"}).status_code == 422
        assert mac.patch(route, json={}).status_code == 422
        limited = mac.patch(route, json={"rights": "look"})
        assert not limited.json()["allow_terminal"]
        assert mac.patch(route, json={"allow_terminal": True}).status_code == 422
        assert mac.patch(route, json={"rights": "answer", "allow_terminal": True}).status_code == 422
        assert app.state.devices.rights_of(keys.id) == "look"
        assert mac.patch(route, json={"rights": "all"}).json()["allow_terminal"] is False
        assert mac.patch("/api/devices/absent", json={"allow_terminal": False}).status_code == 404
