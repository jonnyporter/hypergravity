from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from office import client, own_surroundings
from test_agents import Desk, desk


@pytest.mark.parametrize("speed,origin,fast", [
    (False, "user", False), (True, "user", True), (True, "night", False), (True, "rule", False),
])
async def test_speed_follows_the_session_only_for_a_person(
    desk: Desk, speed: bool, origin: str, fast: bool
) -> None:
    session = await desk.session("codex", model_id="gpt-6.3-astra", fast=speed)
    if origin == "night":
        desk.runner.night_tracks = lambda sid: sid == session.id
    if origin == "rule":
        desk.runner.mark_rule_session(session.id)
    assert await desk.says(session, "hello") == "completed"
    found = desk.runner.agents.fast_description
    assert found("codex", session.model_id) == "2x speed, increased usage"
    assert found("codex", "gpt-plain") is None
    starts = [p for m, p in zip(desk.notes("method"), desk.notes("params")) if m == "turn/start"]
    assert [p.get("serviceTierForTurn") for p in starts] == ["priority" if fast else "default"]
    assert (await desk.runner.db.get_session(session.id)).fast == speed
    assert not (await desk.runner.db.update_session(session.id, model_id="gpt-plain")).fast


def test_fast_needs_an_explicit_choice_and_an_offer(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    create = {"workspace_path": str(tmp_path), "agent_id": "codex", "model_id": "model"}
    made = client.post("/api/sessions", json=create).json()
    assert made["fast"] is False
    path = "/api/sessions/" + made["id"]
    assert client.patch(path, json={"fast": "yes"}).status_code == 422
    assert client.patch(path, json={"fast": True}).status_code == 409
    runner = client.app.state.agent
    monkeypatch.setattr(runner.agents, "fast_description", lambda a, m: "2x" if m == "model" else None)
    assert client.patch(path, json={"fast": True}).json()["fast"]
    assert client.patch(path, json={"title": "New"}).json()["fast"]
    assert not client.patch(path, json={"model_id": "other"}).json()["fast"]
