"""Run a harmless stand-in in a real setup terminal."""
from dataclasses import replace
import time

import pytest
from fastapi.testclient import TestClient
from office import client, own_surroundings
from test_sure import see, yes

from hypergravity_server.agents.adapters import ADAPTERS


def test_install_requires_the_exact_preview(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    path = "/api/agents/fx/install"
    fake = replace(ADAPTERS["fx"], install_command="printf first")
    monkeypatch.setitem(ADAPTERS, "fx", fake)
    assert client.post(path, json={}).status_code == 409
    view = see(client, "POST", path, {})
    assert view["facts"] == ["printf first", "https://fx.sh"]
    monkeypatch.setitem(ADAPTERS, "fx", replace(fake, install_command="printf second"))
    assert client.post(path, json={}, headers=yes(view)).status_code == 409
    assert not client.app.state.terminals.list_terminals("install-fx")
    headers = yes(see(client, "POST", path, {}))
    response = client.post(path, json={}, headers=headers)
    assert response.status_code == 200, response.text
    tab = response.json()
    assert client.post(path, json={}, headers=headers).status_code == 409
    for _ in range(100):
        result = client.get("/api/terminals", params={"session": tab["session_id"]}).json()["terminals"][0]
        if result["status"] != "running":
            break
        time.sleep(0.02)
    assert result["exit_code"] == 0
    assert client.get(f"/api/terminals/{tab['id']}/log?as_text=true").json()["text"] == "second"
