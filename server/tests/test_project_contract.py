"""Project routes use the same access checks as the existing Git controls."""

from pathlib import Path
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from hypergravity_server.hosts.base import HostConflict, HostNotFound
from tests.contracts import mounted
from tests.test_workers_api import _make_app


def test_requests_and_issues_are_mounted() -> None:
    assert {
        "GET /api/project/requests", "GET /api/project/issues", "POST /api/project/issues",
        "PATCH /api/project/issues/{}", "POST /api/requests/open", "POST /api/project/publish",
        "GET /api/sessions/{}/request", "POST /api/sessions/{}/request/{}",
        "POST /api/sessions/{}/git/draft", "GET /api/project/why-line",
    } <= mounted().keys()


def test_moved_head_and_absent_request_are_distinct(tmp_path: Path) -> None:
    app, config = _make_app(tmp_path)
    with TestClient(app, headers={"Authorization": f"Bearer {config.token}"}) as mac:
        session = mac.post("/api/sessions", json={"workspace_path": str(tmp_path), "model_id": "model"}).json()
        path = f"/api/sessions/{session['id']}/request"
        lookup = app.state.work.requests
        lookup.detail = AsyncMock(side_effect=HostNotFound("Missing pull request"))
        lookup.act = AsyncMock(side_effect=HostConflict("Head moved"))
        response = mac.get(path)
        assert response.status_code == 404 and response.json()["detail"] == "Missing pull request"
        assert mac.post(path + "/merge", json={"head_sha": "a" * 40}).status_code == 409
        assert lookup.act.await_args.kwargs["head_sha"] == "a" * 40
        assert mac.post(path + "/future", json={}).status_code == 422
        assert mac.post(path + "/merge", json={"head": "a" * 40}).status_code == 422
        assert lookup.act.await_count == 1


def test_why_stays_in_the_project(tmp_path: Path) -> None:
    app, config = _make_app(tmp_path)
    with TestClient(app, headers={"Authorization": f"Bearer {config.token}"}) as mac:
        project = tmp_path / "one"
        project.mkdir()
        (project / ".env").write_text("API_KEY=anexample\n")
        (project / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        other = tmp_path / "two"
        other.mkdir()
        session = mac.post("/api/sessions", json={"workspace_path": str(other), "model_id": "model"}).json()
        url = "/api/project/why-line"
        params = {"path": str(project), "file": ".env", "line": 1}
        assert mac.get(url, params=params).status_code == 403
        assert mac.get(url, params=params | {"session_id": session["id"]}).status_code == 403
        assert mac.get(url, params=params | {"file": "../two/x"}).status_code in (400, 403, 422)
        binary = mac.get(url, params=params | {"file": "photo.png"})
        assert binary.status_code == 200 and binary.json()["note"]
