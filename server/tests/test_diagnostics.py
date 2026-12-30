"""A report keeps the facts without the words that came with them."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from office import client  # noqa: F401

from support.rights import is_private
from hypergravity_server.diagnostics import Diagnostics
from hypergravity_server.engine import EngineProblem


def test_support_report(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    private = "/Users/private/repository/api_key=secret conversation code"
    app = client.app
    program = SimpleNamespace(name=private, folder=private, command=private, pid=41, cpu=1.2, memory=14, seconds=99)
    monkeypatch.setattr(app.state.work.projects, "running_strict", AsyncMock(return_value=[program]))
    logging.getLogger("hypergravity_server.work").error("failed %s", private)
    response = client.get("/api/diagnostics")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["helper"] and data["python"] and data["memory"]
    assert any(row["kind"] == "helper" for row in data["errors"])
    assert data["programs"] == [{"tool": "other", "pid": 41, "seconds": 99, "cpu": 1.2, "memory_bytes": 14}]
    assert all(word not in response.text for word in ("Users", "private", "repository", "secret", "conversation", "api_key"))
    monkeypatch.setattr(app.state.work.projects, "running_strict", AsyncMock(side_effect=EngineProblem(private)))
    failed = client.get("/api/diagnostics")
    assert failed.json()["programs"] is None and "private" not in failed.text


async def test_memory_day_survives_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / "test.db"
    now = int(time.time())
    history = Diagnostics(db)
    history.history.write_text(json.dumps([
        {"utc": now - age, "used_gib": 10, "total_gib": 12, "text": "secret"} for age in (86410, 600)
    ]))
    monkeypatch.setattr("hypergravity_server.diagnostics.get_memory_telemetry",
                        lambda: {"memory_used_gb": 3, "memory_total_gb": 12})
    await history.sample()
    assert [point.used_gib for point in history.memory] == [10, 3]
    assert "secret" not in history.history.read_text()
    assert is_private(history.history)
