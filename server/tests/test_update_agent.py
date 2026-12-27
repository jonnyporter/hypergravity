"""The npm stand-in only writes to the terminal."""

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from office import client, own_surroundings
from test_sure import see, yes

from hypergravity_server.agents import programs, updates


def test_only_update_the_checked_copy_when_idle(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = "/api/agents/pi/update"
    state = client.app.state
    folder = tmp_path / "programs"
    folder.mkdir(exist_ok=True)
    npm = folder / "npm"
    npm.write_text("#!/bin/sh\nprintf '%s' \"$*\"\n")
    npm.chmod(0o755)
    monkeypatch.setattr(programs, "_login_path", str(folder))
    marks = programs.marks_of("npm", str(folder))
    offer = updates.Offer("1.0.1", "1.0.9", f"'{npm}' install -g test@1.0.9", marks, time.monotonic() + 60)
    state.agent.agents.offers["pi"] = offer
    assert client.post(path, json={}).status_code == 409
    view = see(client, "POST", path, {})
    assert view["facts"] == ["1.0.1 → 1.0.9", offer.command]
    made = client.post("/api/sessions", json={"workspace_path": str(tmp_path), "agent_id": "pi", "model_id": "default"})
    assert made.status_code == 200, made.text
    with monkeypatch.context() as patch:
        patch.setattr(state.agent, "is_running", lambda sid: sid == made.json()["id"])
        response = client.post(path, json={}, headers=yes(view))
        assert response.status_code == 409
        assert not state.terminals.list_terminals("install-pi")
    headers = yes(see(client, "POST", path, {}))
    response = client.post(path, json={}, headers=headers)
    assert response.status_code == 200, response.text
    assert "pi" not in state.agent.agents.offers
    for _ in range(100):
        if not state.agent.agents.updating["pi"]():
            break
        time.sleep(0.02)
    assert not state.agent.agents.updating["pi"]()
    log = client.get(f"/api/terminals/{response.json()['id']}/log?as_text=true")
    assert log.json()["text"] == "install -g test@1.0.9"


async def test_only_an_exact_npm_release(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    npm = tmp_path / "npm"
    npm.touch(mode=0o755)
    program = tmp_path / updates.PACKAGES["pi"] / "bin/pi"
    latest = "1.10.0"

    async def run(argv: list[str], env: dict[str, str], limit: int, *, cwd: str) -> tuple[int, str, str]:
        assert "TOKEN" not in env and cwd != str(tmp_path)
        assert argv[0] == str(npm)
        return 0, str(tmp_path) if argv[1] == "root" else latest, ""

    monkeypatch.setattr(updates.process, "run", run)
    offer = await updates.check("pi", "pi", str(program), "1.9.1", str(tmp_path))
    assert offer and offer.command == "npm install -g --ignore-scripts @earendil-works/pi-coding-agent@1.10.0 --registry=https://registry.npmjs.org/"
    assert updates.version(offer.latest) > updates.version(offer.current)
    assert await updates.check("pi", "pi", str(tmp_path / "pi"), "1.9.1", str(tmp_path)) is None
    latest = "1.10.2 extra"
    with pytest.raises(ValueError):
        await updates.check("pi", "pi", str(program), "1.9.1", str(tmp_path))
