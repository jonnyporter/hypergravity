"""The checks notice real faults. Nothing personal goes in the preview."""

import io
import os
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from office import client, own_surroundings
from test_sure import CURRENT, see, yes

from hypergravity_server import doctor, lifecycle
from hypergravity_server.agents.checks import AgentInfo
from hypergravity_server.engine import EngineProblem
from hypergravity_server.hyg import __main__ as cli
from hypergravity_server.hyg.commands import Desk
from hypergravity_server.hyg.screen import Screen


def test_bad_file_is_never_replaced(tmp_path: Path) -> None:
    path = tmp_path / "store"
    assert doctor.database(path) == "unavailable" and not path.exists()
    path.write_bytes(b"broken")
    assert doctor.database(path) == "unavailable"
    assert path.read_bytes() == b"broken"


def test_stale_copies(tmp_path: Path) -> None:
    copy = tmp_path / "project-123456"
    copy.mkdir()
    (copy / ".git").write_text("gitdir: somewhere")
    assert not doctor.unclaimed(tmp_path, set())
    old = time.time() - 90000
    os.utime(copy, (old, old))
    assert not doctor.unclaimed(tmp_path, {str(copy / "subfolder")})
    assert doctor.unclaimed(tmp_path, set())
    assert (copy / ".git").is_file()


def test_checks_and_report(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    state = client.app.state
    agents = [
        AgentInfo(id="optional", name="Optional", state="missing"),
        AgentInfo(id="one", name="SpecificName", state="signed_out"),
    ]
    monkeypatch.setattr(state.agent.agents, "settled", AsyncMock(return_value=agents))
    monkeypatch.setattr(state.work._engine, "ask", AsyncMock(side_effect=EngineProblem("secret")))
    monkeypatch.setattr(doctor.disk_space, "free_bytes", lambda _: 100)
    reply = client.get("/api/doctor")
    assert reply.is_success and reply.headers["cache-control"] == "no-store"
    assert "Optional" not in reply.text and "secret" not in reply.text
    rows = {row["part"]: row["result"] for row in reply.json()}
    assert rows == dict(helper="fine", database="fine", git="unavailable", agents="sign_in",
                        phone="unused", relay="off", models="unused", disk="low", copies="fine", processes="fine")
    report = client.get("/api/diagnostics")
    assert "SpecificName" not in report.text and "secret" not in report.text
    assert {r["part"]: r["result"] for r in report.json()["checks"]} == rows


def test_reconnect_only_on_request(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    state = client.app.state
    relay = SimpleNamespace(enabled=True, connected=False, reconnect=AsyncMock())
    monkeypatch.setattr(state, "relay", relay)
    monkeypatch.setattr(state.agent.agents, "settled", AsyncMock(return_value=[]))
    monkeypatch.setattr(state.agent.agents, "look", AsyncMock())
    monkeypatch.setattr(state.devices, "summary", lambda: [{"kind": "phone"}])
    monkeypatch.setattr(doctor.config, "async_get_network_urls", AsyncMock(return_value=("http://127.0.0.1:9", None)))
    rows = client.get("/api/doctor").json()
    assert any(r["part"] == "phone" and r["result"] == "unavailable" for r in rows)
    relay.reconnect.assert_not_called()
    assert client.post("/api/doctor", json={"action": "safe"}).is_success
    relay.reconnect.assert_awaited_once()
    assert not relay.connected


def test_only_confirmed_survivors(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    registry = lifecycle.CommandRegistry()
    registry._survivors = {40: "old", 41: "old", 42: "old"}
    registry._running[42] = "old"
    monkeypatch.setattr(lifecycle.CommandRegistry, "_shared", registry)
    monkeypatch.setattr(lifecycle, "_process_start", lambda pid: "new" if pid == 41 else "old")
    kill = Mock()
    monkeypatch.setattr(lifecycle, "_kill_group", kill)
    monkeypatch.setattr(client.app.state.agent.agents, "settled", AsyncMock(return_value=[]))
    body = {"action": "processes", "confirm": True}
    assert client.post("/api/doctor", json=body).status_code == 409
    assert client.post("/api/doctor", json=body, headers=CURRENT).status_code == 409
    approval = yes(see(client, "POST", "/api/doctor", body))
    registry._survivors[43] = "old"
    assert client.post("/api/doctor", json=body, headers=approval).status_code == 409
    kill.assert_not_called()
    del registry._survivors[43]
    approval = yes(see(client, "POST", "/api/doctor", body))
    assert client.post("/api/doctor", json=body, headers=approval).is_success
    kill.assert_called_once_with(40)


async def test_doctor_in_terminal() -> None:
    screen = Screen(io.StringIO(), io.StringIO())
    mac = SimpleNamespace(get=AsyncMock(return_value=[dict(result="off", text="Relay is off.")]),
                          post=AsyncMock(return_value=[dict(result="low", text="Low space.", action="kept")]))
    name, args, run = cli.read(["doctor"])
    assert name == "doctor"
    assert await run(Desk(mac, screen, None, args)) == 0
    mac.post.assert_not_called()
    _, args, run = cli.read(["doctor", "--fix"])
    desk = Desk(mac, screen, None, args)
    desk.review = AsyncMock(return_value=False)
    assert await run(desk) == 1
    desk.review.assert_awaited_once()
    mac.post.assert_awaited_once_with("/api/doctor", {"action": "safe"}, limit=60)
    assert "Low space" in screen.out.getvalue()
