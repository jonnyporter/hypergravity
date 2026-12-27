"""A grant is for the session and the agent that the person saw."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from office import client, own_surroundings
from test_branches import say
from test_outbox import prepare, send
from test_server import _receive_until
from test_sure import see, session, yes

from hypergravity_server import words
from hypergravity_server.callers import FROM_AN_AGENT
from hypergravity_server.config import get_hostname
from hypergravity_server.db import Database, utc_now
from hypergravity_server.models import ApprovalRequest, Asked, SessionSummary

BYPASS = {"agent_mode": "auto", "bypass": True}


def test_create_requires_a_decision_even_without_headers(client: TestClient, tmp_path: Path) -> None:
    assert client.get("/api/status").json()["bypass_modes"] is True
    target = "/api/sessions"
    body = {**BYPASS, "workspace_path": str(tmp_path), "agent_id": "codex", "title": "Play"}
    assert client.post(target, json=body).status_code == 409
    view = see(client, "POST", target, body)
    assert {"Play", "Codex", str(tmp_path.resolve()), get_hostname()} <= set(view["facts"])
    assert view["warning"] == words.SURE_BYPASS
    assert view["title"] == words.sure_bypass("Play") and " for " in view["title"]
    assert view["reversible"] and not view["destructive"] and view["undo"] == words.SURE_UNDO["bypass"]
    local = see(client, "POST", target, {**body, "agent_id": "local"})
    assert words.SURE_LOCAL_MODEL in local["facts"] and "local" not in local["facts"]
    assert client.post(target, headers=yes(view), json={**body, "title": "Other"}).status_code == 409
    assert client.post(target, headers=yes(view), json=body).status_code == 409
    good = yes(see(client, "POST", target, body))
    made = client.post(target, headers=good, json=body)
    assert made.is_success and made.json()["bypass"]
    assert client.post(target, headers=good, json=body).status_code == 409
    assert not client.post(target, json={"agent_mode": "auto"}).json()["bypass"]
    assert not client.post(target, json={}).json()["bypass"]
    assert client.post(target, json={"bypass": True}).status_code == 422
    assert client.post(target, json={**BYPASS, "workspace_path": "hypergravity://question"}).status_code == 422
    assert client.post(target, json={**BYPASS, "bypass": 1}).status_code == 422


@pytest.mark.parametrize("stop", ["auto", "agent", "ask", "plan"])
def test_old_app_can_return_from_bypass(client: TestClient, tmp_path: Path, stop: str) -> None:
    assert client.portal
    path = session(client, tmp_path)
    sid = path.split("/")[-1]
    assert not client.get(path).json()["session"]["bypass"]
    if stop != "auto":
        assert client.patch(path, json={"agent_mode": stop, "bypass": True}).status_code == 422
    assert client.patch(path, json=BYPASS).status_code == 409
    grant = yes(see(client, "PATCH", path, BYPASS))
    allowed = client.patch(path, json=BYPASS, headers=grant)
    assert allowed.is_success and allowed.json()["bypass"]
    assert client.patch(path, json={"pinned": True}).json()["bypass"]
    reopened = Database(client.app.state.db.db_path)
    client.portal.call(reopened.init)
    assert client.portal.call(reopened.get_session, sid).bypass
    assert not see(client, "PATCH", path, {"agent_mode": stop})["required"]
    changed = client.patch(path, json={"agent_mode": stop})
    assert changed.json()["agent_mode"] == stop and not changed.json()["bypass"]
    assert not client.portal.call(reopened.get_session, sid).bypass
    raw = changed.json()
    del raw["bypass"]
    assert not SessionSummary.model_validate(raw).bypass


def test_binding_fork_and_change_of_agent(client: TestClient, tmp_path: Path) -> None:
    path = session(client, tmp_path)
    stale = yes(see(client, "PATCH", path, BYPASS))
    assert client.patch(path, json={"title": "Other work"}).is_success
    assert client.patch(path, json=BYPASS, headers=stale).status_code == 409
    assert client.patch(path, json=BYPASS, headers=yes(see(client, "PATCH", path, BYPASS))).is_success
    say(client, path, "first")
    child = client.post(path + "/fork", json={"message_id": "first"}).json()["fork_id"]
    fork = client.get("/api/sessions/" + child).json()["session"]
    assert fork["agent_mode"] == "auto" and not fork["bypass"]
    assert client.get(path).json()["session"]["bypass"]
    assert not client.patch(path, json={"agent_id": "codex"}).json()["bypass"]
    queued = prepare(client, path, "Continue")
    change = {"bypass": True}
    assert client.patch(path, json=change, headers=yes(see(client, "PATCH", path, change))).json()["bypass"]
    assert send(client, path, queued)["state"] == "changed"
    assert not client.patch(path, json={"bypass": False}).json()["bypass"]


@pytest.mark.parametrize("who", ["rule", "night", "hand_over", "intent", "agent"])
def test_unattended_cannot_grant(client: TestClient, tmp_path: Path, who: str, monkeypatch: pytest.MonkeyPatch) -> None:
    assert client.portal
    path = session(client, tmp_path)
    sid = path.split("/")[-1]
    state = client.app.state
    header = yes(see(client, "PATCH", path, BYPASS))
    if who == "rule":
        state.agent.mark_rule_session(sid)
    elif who == "night":
        monkeypatch.setattr(state.agent, "night_tracks", lambda x: x == sid)
    elif who == "hand_over":
        say(client, path, "Switch", asked=Asked(do="hand_over"))
    elif who == "agent":
        monkeypatch.setattr(state, "callers", AsyncMock())
        state.callers.problem.return_value = FROM_AN_AGENT
    else:
        header["X-Hypergravity-Intent"] = "1"
    assert client.patch(path, json=BYPASS, headers=header).status_code == 403
    assert not client.portal.call(state.db.get_session, sid).bypass


def test_socket_uses_the_same_confirmation_once(client: TestClient, tmp_path: Path) -> None:
    path = session(client, tmp_path)
    grant = see(client, "PATCH", path, BYPASS)
    with client.websocket_connect(path.replace("/api/", "/ws/")) as ws:
        ws.send_json({"type": "set_mode", **BYPASS})
        assert _receive_until(ws, lambda e: e["type"] == "error")[-1]["message"] == words.SURE_NEEDS_YES
        ws.send_json({"type": "set_mode", **BYPASS, "code": grant["code"]})
        ws.send_json({"type": "ping"})
        _receive_until(ws, lambda e: e["type"] == "pong")
        assert client.get(path).json()["session"]["bypass"]
        ws.send_json({"type": "set_mode", "agent_mode": "auto"})
        ws.send_json({"type": "set_mode", **BYPASS, "code": grant["code"]})
        _receive_until(ws, lambda e: e["type"] == "error")
        assert not client.get(path).json()["session"]["bypass"]
        grant = see(client, "PATCH", path, {"bypass": True})
        ws.send_json({"type": "set_mode", "bypass": True, "code": grant["code"]})
        ws.send_json({"type": "ping"})
        _receive_until(ws, lambda e: e["type"] == "pong")
        assert client.get(path).json()["session"]["bypass"]
        ws.send_json({"type": "set_mode", "bypass": False})
        ws.send_json({"type": "ping"})
        _receive_until(ws, lambda e: e["type"] == "pong")
        assert not client.get(path).json()["session"]["bypass"]


def test_switch_while_two_permissions_wait(client: TestClient, tmp_path: Path) -> None:
    assert client.portal
    path = session(client, tmp_path)
    sid = path.rsplit("/", 1)[1]
    runner = client.app.state.agent

    async def waiting(key: str, command: str):
        request = ApprovalRequest(id=key, session_id=sid, tool_name="run_command", tool_call_id=key,
                                  summary=command, arguments_json="{}", command=command, created_at=utc_now())
        future = await runner.wait_for_approval(request, "still_working")
        await runner.db.create_approval(request)
        return future

    plain = client.portal.call(waiting, "1", "npm test")
    force = client.portal.call(waiting, "2", "git push --force origin feature")
    assert client.patch(path, json={"agent_mode": "auto"}).is_success
    assert plain.result() == "approve" and not force.done()
    assert client.patch(path, json=BYPASS, headers=yes(see(client, "PATCH", path, BYPASS))).is_success
    assert force.result() == "approve"
    assert not client.get(path).json()["pending_approvals"]


def test_guest_cannot_spend_a_grant(client: TestClient, tmp_path: Path) -> None:
    path = session(client, tmp_path)
    code = yes(see(client, "PATCH", path, BYPASS))

    async def guest(scope, receive, send):
        await client.app({**scope, "guest": "visitor"}, receive, send)

    other = TestClient(guest)
    assert other.patch(path, headers=code, json=BYPASS).status_code == 403
    assert other.post("/api/sure", json={"method": "PATCH", "path": path, "body": BYPASS}).status_code == 403
    assert not client.get(path).json()["session"]["bypass"]


@pytest.mark.parametrize("path", ["/api/night/tasks", "/api/groups", "/api/races", "/api/rules"])
def test_unattended_creations_cannot_request_bypass(client: TestClient, path: str) -> None:
    assert client.post(path, json=BYPASS).status_code == 403
    if path == "/api/rules":
        assert client.post(path, json={"spec": {"may_do": {"bypass": True}}}).status_code == 403
